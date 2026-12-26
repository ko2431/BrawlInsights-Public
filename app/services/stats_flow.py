"""その日に起きた件数（流れ）を DB の表から数える（docs/plans/admin_stats_plan_2026-12-06.md 13章）。

- 毎日の記録（stats_jobs.stats_daily_snapshot_task）は前日までの3日分を数え直し、出どころ live で書く。
- 遡り（scripts/stats/backfill_db.py）は同じ定義で過去の日を数え、出どころ db で書く。
- 書き方: 日・表ごとに、その表の指標の行を消してから書き直す（内訳が減っても古い行が残らないように）。
- 「記録なし」と「0」: 表の最初の行の日より前は書かない。それ以降は、件数・合計の内訳なしの行を0でも書く。
  内訳ありの行は0なら書かない。中央値などは対象がなければ書かない。
- 読むのは小さい表だけ（いちばん大きい messages でも約83万行）。日付のインデックスが無い大きめの表は、
  主キーの二分探索で「その日の id の範囲」を求めてから読む。
手動の遡りに限り、旧統計 usage_stats からのコピーも行える。
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Any, Iterable

import asyncpg

from app.core.logger import logger
from app.services.stats_collector import JST, dims_key, set_daily

FLOW_REDO_DAYS = 3          # 毎日の記録で数え直す日数（前日を含む）
ID_RANGE_MARGIN = 2000      # id の範囲の前後に足す幅（作成日時と id の順が少し入れ替わっていても取りこぼさないように）
REPLY_WINDOW = "interval '24 hours'"


@dataclass(frozen=True)
class Agg:
    """1つの指標の数え方。

    kind:
      count    件数・合計。内訳があれば内訳なしの合計の行も足す。内訳なしの行は0でも書く。
      distinct 重複を除いた人数など。内訳なしの行は0でも書く（内訳ごとの合計は足さない）。
      stat     中央値など。対象が無ければ書かない。
    """

    metric: str
    value: str                                  # 集計の SQL（count(*)・sum(x)・percentile_cont など）
    dims: tuple[tuple[str, str], ...] = ()      # (内訳の名前, SQL の式)
    fixed: tuple[tuple[str, str], ...] = ()     # 決まった内訳（q=p50 など）
    kind: str = "count"


@dataclass(frozen=True)
class Source:
    """1つの表（または副問い合わせ）と、日を決める列。"""

    name: str
    table: str
    ts: str
    first: str                                  # 最初の日時（utc_date なら日付）を返す SQL
    aggs: tuple[Agg, ...]
    where: str = "TRUE"
    id_table: str | None = None                 # id の範囲で読むときの元の表（主キー id が作成日時の順に増える）
    id_ts: str = "created_at"
    utc_date: bool = False                      # ts が日付の列（UTC の日）。JST に直さずにその日として扱う

    @property
    def metrics(self) -> list[str]:
        return sorted({a.metric for a in self.aggs})


def _p(q: float, expr: str, cond: str = "TRUE") -> str:
    return f"percentile_cont({q}) WITHIN GROUP (ORDER BY {expr}) FILTER (WHERE {cond})"


_IMAGE_DONE = "status = 'completed' AND started_at IS NOT NULL AND completed_at IS NOT NULL"
_WAIT = "extract(epoch FROM started_at - created_at)"
_PROCESS = "extract(epoch FROM completed_at - started_at)"
_REPLIED = f"first_reply_at < created_at + {REPLY_WINDOW}"
_REPLY_MINUTES = "extract(epoch FROM first_reply_at - created_at) / 60"
_MISSION_DIMS = (("mission", "mission"), ("slot", "slot"))
_TOURNAMENT_DIMS = (("format", "format"), ("official", "is_official::int"))

# 投稿ごとに、投稿者以外から最初に普通のメッセージが付いた時刻（messages の (thread_id, created_at) のインデックスで読む）
_POSTS_WITH_REPLY = """(
    SELECT p.id, p.type, p.is_deleted, p.host_id, p.host_anonymous_id, p.created_at,
           (SELECT min(m.created_at) FROM messages m
             WHERE m.thread_id = p.id AND m.message_type = 'message' AND m.user_id IS DISTINCT FROM p.host_id) AS first_reply_at
    FROM posts p
) AS posts"""
_MESSAGES_WITH_THREAD = """(
    SELECT m.id, m.created_at, m.is_deleted, m.message_type, m.user_id, p.type AS thread_type
    FROM messages m LEFT JOIN posts p ON p.id = m.thread_id
) AS messages"""


def _sources() -> list[Source]:
    from app.background_tasks.task_registry import TASKS

    # 短周期・常駐のタスクは worker_task_runs の行の残り方が違うので、毎日のタスクだけを数える
    daily_tasks = sorted(key for key, task in TASKS.items() if str(task.kind).startswith("daily"))
    daily_tasks_sql = "'{" + ",".join(daily_tasks) + "}'::text[]"
    return [
        Source("users", "users", "registration_datetime", "SELECT min(registration_datetime) FROM users", (
            Agg("users.new", "count(*)", dims=(("lang", "lang"),)),
        )),
        Source("image", "image_generation_jobs", "created_at",
               "SELECT created_at FROM image_generation_jobs ORDER BY id LIMIT 1", (
            Agg("image.jobs", "count(*)", dims=(("lang", "lang"), ("platform", "platform"), ("status", "status"),
                                                ("ticket", "consume_ticket::int"), ("type", "image_type"))),
            Agg("image.users", "count(DISTINCT user_id)", kind="distinct"),
            Agg("image.wait_seconds", _p(0.5, _WAIT, _IMAGE_DONE), fixed=(("q", "p50"),), kind="stat"),
            Agg("image.wait_seconds", _p(0.95, _WAIT, _IMAGE_DONE), fixed=(("q", "p95"),), kind="stat"),
            Agg("image.process_seconds", _p(0.5, _PROCESS, _IMAGE_DONE), fixed=(("q", "p50"),), kind="stat"),
            Agg("image.process_seconds", _p(0.95, _PROCESS, _IMAGE_DONE), fixed=(("q", "p95"),), kind="stat"),
        ), id_table="image_generation_jobs"),
        Source("posts", _POSTS_WITH_REPLY, "created_at", "SELECT created_at FROM posts ORDER BY id LIMIT 1", (
            Agg("board.posts", "count(*)", dims=(("deleted", "is_deleted::int"), ("type", "type"))),
            Agg("board.posters", "count(DISTINCT host_id)", fixed=(("auth", "in"),), kind="distinct"),
            Agg("board.posters", "count(DISTINCT host_anonymous_id) FILTER (WHERE host_id IS NULL)",
                fixed=(("auth", "out"),), kind="distinct"),
            Agg("board.replied_24h", f"count(*) FILTER (WHERE {_REPLIED})", dims=(("type", "type"),)),
            Agg("board.first_reply_minutes", _p(0.5, _REPLY_MINUTES, _REPLIED), dims=(("type", "type"),),
                fixed=(("q", "p50"),), kind="stat"),
        ), id_table="posts"),
        Source("messages", _MESSAGES_WITH_THREAD, "created_at", "SELECT created_at FROM messages ORDER BY id LIMIT 1", (
            Agg("board.messages", "count(*)", dims=(("deleted", "is_deleted::int"), ("kind", "message_type"),
                                                    ("thread", "thread_type"))),
            Agg("board.chatters", "count(DISTINCT user_id) FILTER (WHERE message_type = 'message')", kind="distinct"),
        ), id_table="messages"),
        Source("reactions", "reactions", "created_at", "SELECT min(created_at) FROM reactions", (
            Agg("board.reactions", "count(*)"),
        )),
        Source("post_votes", "post_votes", "created_at", "SELECT min(created_at) FROM post_votes", (
            Agg("board.votes", "count(*)", dims=(("vote", "vote_type"),)),
        )),
        Source("post_reposts", "post_reposts", "created_at", "SELECT min(created_at) FROM post_reposts", (
            Agg("board.reposts", "count(*)"),
            Agg("board.repost_tokens", "COALESCE(sum(tokens_spent), 0)"),
        )),
        Source("token_gifts", "token_gifts", "created_at", "SELECT min(created_at) FROM token_gifts", (
            Agg("board.gifts", "count(*)"),
            Agg("board.gift_tokens", "COALESCE(sum(amount), 0)"),
            Agg("board.gift_fees", "COALESCE(sum(fee), 0)"),
            Agg("board.gift_givers", "count(DISTINCT giver_user_id)", kind="distinct"),
        )),
        Source("reports", "reports", "created_at", "SELECT min(created_at) FROM reports", (
            Agg("moderation.reports", "count(*)", dims=(("category", "category"), ("target", "target_type"))),
        )),
        Source("user_blocks", "user_blocks", "created_at", "SELECT min(created_at) FROM user_blocks", (
            Agg("moderation.blocks", "count(*)"),
        )),
        Source("user_penalties", "user_penalties", "created_at", "SELECT min(created_at) FROM user_penalties", (
            Agg("moderation.penalties", "count(*)", dims=(("kind", "action_kind"),)),
        )),
        Source("feedbacks", "feedbacks", "datetime", "SELECT min(datetime) FROM feedbacks", (
            Agg("feedback.new", "count(*)", dims=(("lang", "ui_lang"), ("platform", "platform"), ("type", "feedback_type"))),
        )),
        Source("purchases", "purchase_events", "COALESCE(event_timestamp, created_at)",
               "SELECT min(COALESCE(event_timestamp, created_at)) FROM purchase_events", (
            Agg("purchase.events", "count(*)", dims=(("product", "product_id"), ("type", "event_type"))),
            Agg("purchase.users", "count(DISTINCT user_id)", kind="distinct"),
        ), where="is_sandbox IS NOT TRUE"),
        Source("tournaments_created", "tournaments", "created_at", "SELECT min(created_at) FROM tournaments", (
            Agg("tournament.created", "count(*)", dims=_TOURNAMENT_DIMS),
        )),
        Source("tournaments_published", "tournaments", "published_at", "SELECT min(created_at) FROM tournaments", (
            Agg("tournament.published", "count(*)", dims=_TOURNAMENT_DIMS),
        )),
        Source("tournaments_finished", "tournaments", "finished_at", "SELECT min(created_at) FROM tournaments", (
            Agg("tournament.finished", "count(*)", dims=_TOURNAMENT_DIMS),
        )),
        Source("tournaments_cancelled", "tournaments", "cancelled_at", "SELECT min(created_at) FROM tournaments", (
            Agg("tournament.cancelled", "count(*)", dims=_TOURNAMENT_DIMS),
        )),
        Source("tournament_entries", "tournament_entries", "registered_at",
               "SELECT min(registered_at) FROM tournament_entries", (
            Agg("tournament.entries", "count(*)"),
        )),
        Source("tournament_checkins", "tournament_entries", "checked_in_at",
               "SELECT min(registered_at) FROM tournament_entries", (
            Agg("tournament.checkins", "count(*)"),
        )),
        Source("tournament_tokens", "tournament_token_ledger", "created_at",
               "SELECT min(created_at) FROM tournament_token_ledger", (
            Agg("tournament.tokens", "COALESCE(sum(amount), 0)", dims=(("kind", "kind"),)),
        )),
        Source("minigame_plays", "minigame_plays", "created_at", "SELECT created_at FROM minigame_plays ORDER BY id LIMIT 1", (
            Agg("campaign.minigame_plays", "count(*)", dims=(("method", "play_method"),)),
            Agg("campaign.minigame_players", "count(DISTINCT user_id)", kind="distinct"),
            Agg("campaign.minigame_tokens", "COALESCE(sum(tokens_spent), 0)"),
            Agg("campaign.minigame_tickets", "COALESCE(sum(tickets_spent), 0)"),
        ), where="is_admin_play IS NOT TRUE", id_table="minigame_plays"),
        Source("minigame_bonus", "minigame_bonus_claims", "claimed_at", "SELECT min(claimed_at) FROM minigame_bonus_claims", (
            Agg("campaign.minigame_bonus", "count(*)"),
            Agg("campaign.minigame_bonus_tokens", "COALESCE(sum(tokens), 0)"),
        )),
        Source("giveaway_entries", "giveaway_entries", "day", "SELECT min(day) FROM giveaway_entries", (
            Agg("campaign.giveaway_entries", "COALESCE(sum(count), 0)"),
            Agg("campaign.giveaway_entrants", "count(DISTINCT user_id)", kind="distinct"),
            Agg("campaign.giveaway_tokens", "COALESCE(sum(tokens_spent), 0)"),
        ), utc_date=True),
        # デイリーミッション。日は UTC の日付（割り当てた日）。達成・受け取りは翌日まで増えるので、3日分の数え直しで落ち着く
        Source("missions", "user_daily_missions", "date", "SELECT min(date) FROM user_daily_missions", (
            Agg("mission.assigned", "count(*)", dims=_MISSION_DIMS),
            Agg("mission.done", "count(done_at)", dims=_MISSION_DIMS),
            Agg("mission.claimed", "count(claimed_at)", dims=_MISSION_DIMS),
            Agg("mission.users", "count(DISTINCT user_id) FILTER (WHERE done_at IS NOT NULL)", kind="distinct"),
        ), utc_date=True),
        Source("reward_links", "special_reward_link_claims", "created_at",
               "SELECT min(created_at) FROM special_reward_link_claims", (
            Agg("campaign.reward_link_claims", "count(*)", dims=(("source", "source"),)),
        )),
        Source("player_accounts", "user_player_account_events", "created_at",
               "SELECT min(created_at) FROM user_player_account_events", (
            Agg("account.player_events", "count(*)", dims=(("action", "action"),)),
        )),
        Source("worker", "worker_task_runs", "started_at", "SELECT min(started_at) FROM worker_task_runs", (
            Agg("worker.runs", "count(*)", dims=(("status", "status"), ("task", "task_key"))),
            Agg("worker.seconds", "COALESCE(sum(extract(epoch FROM finished_at - started_at)), 0)",
                dims=(("task", "task_key"),)),
        ), where=f"task_key = ANY({daily_tasks_sql})"),
        Source("announcement_pushes", "announcement_pushes", "finished_at",
               "SELECT min(finished_at) FROM announcement_pushes", (
            Agg("push.announcements", "count(*)"),
            Agg("push.announcement_sent", "COALESCE(sum(sent_count), 0)"),
            Agg("push.announcement_failed", "COALESCE(sum(failed_count), 0)"),
            Agg("push.announcement_gone", "COALESCE(sum(gone_count), 0)"),
        )),
        Source("media", "media", "created_at", "SELECT min(created_at) FROM media", (
            Agg("media.uploads", "count(*)", dims=(("kind", "kind"),)),
        )),
    ]


_SOURCES: list[Source] | None = None


def sources() -> list[Source]:
    global _SOURCES
    if _SOURCES is None:
        _SOURCES = _sources()
    return _SOURCES


def jst_day_bounds(day: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    start = datetime.datetime.combine(day, datetime.time.min, tzinfo=JST)
    return start, start + datetime.timedelta(days=1)


def _days(first_day: datetime.date, last_day: datetime.date) -> list[datetime.date]:
    return [first_day + datetime.timedelta(days=i) for i in range((last_day - first_day).days + 1)]


# ---------- id の範囲 ----------
async def id_range(
    db: asyncpg.Connection, table: str, ts: str, start: datetime.datetime, end: datetime.datetime
) -> tuple[int, int] | None:
    """作成日時の順に id が増える表で、[start, end) の行が入る id の範囲（前後を少し広げたもの）を主キーだけで求める。"""
    bounds = await db.fetchrow(f"SELECT min(id) AS lo, max(id) AS hi FROM {table}")
    if bounds is None or bounds["lo"] is None:
        return None
    lowest, highest = int(bounds["lo"]), int(bounds["hi"])

    async def first_id_from(moment: datetime.datetime) -> int:
        # 「x 以上の最初の行の日時が moment 以降か」は x について単調なので、x を二分探索する
        lo, hi = lowest, highest + 1
        while lo < hi:
            mid = (lo + hi) // 2
            row = await db.fetchrow(f"SELECT id, {ts} AS t FROM {table} WHERE id >= $1 ORDER BY id LIMIT 1", mid)
            if row is None or row["t"] is None or row["t"] >= moment:
                hi = mid
            else:
                lo = int(row["id"]) + 1
        return lo

    return await first_id_from(start) - ID_RANGE_MARGIN, await first_id_from(end) + ID_RANGE_MARGIN


# ---------- 数える ----------
def _to_date(value: Any) -> datetime.date | None:
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=datetime.timezone.utc)
        return value.astimezone(JST).date()
    return value


async def first_day(db: asyncpg.Connection, src: Source) -> datetime.date | None:
    """その表の最初の行の日（JST。utc_date の表はその日付）。行が無ければ None。"""
    return _to_date(await db.fetchval(src.first))


async def collect(
    db: asyncpg.Connection, src: Source, first: datetime.date, last: datetime.date
) -> dict[datetime.date, dict[tuple[str, str], float]]:
    """[first, last]（両端を含む）の日ごとの値を数える。書かない。"""
    days = _days(first, last)
    out: dict[datetime.date, dict[tuple[str, str], float]] = {day: {} for day in days}
    # 0 でも書く行（件数・合計・人数の内訳なしの行）
    for agg in src.aggs:
        if agg.kind in ("count", "distinct") and (agg.kind == "count" or not agg.dims):
            for day in days:
                out[day][(agg.metric, dims_key(dict(agg.fixed)))] = 0.0

    if src.utc_date:
        params: list[Any] = [first, last + datetime.timedelta(days=1)]
        day_sql = src.ts
    else:
        params = [jst_day_bounds(first)[0], jst_day_bounds(last)[1]]
        day_sql = f"(({src.ts}) AT TIME ZONE 'Asia/Tokyo')::date"
    id_sql = ""
    if src.id_table:
        ids = await id_range(db, src.id_table, src.id_ts, params[0], params[1])
        if ids is None:
            return out
        id_sql = " AND id >= $3 AND id < $4"
        params += list(ids)

    # 内訳が同じ指標は1回の問い合わせでまとめて数える
    groups: dict[tuple[tuple[str, str], ...], list[Agg]] = {}
    for agg in src.aggs:
        groups.setdefault(agg.dims, []).append(agg)
    for dims, aggs in groups.items():
        dim_cols = "".join(f", {expr} AS d{i}" for i, (_, expr) in enumerate(dims))
        value_cols = ", ".join(f"{agg.value} AS v{j}" for j, agg in enumerate(aggs))
        group_by = ", ".join(str(i + 1) for i in range(len(dims) + 1))
        sql = (
            f"SELECT {day_sql} AS day{dim_cols}, {value_cols} FROM {src.table} "
            f"WHERE {src.ts} >= $1 AND {src.ts} < $2 AND ({src.where}){id_sql} GROUP BY {group_by}"
        )
        for row in await db.fetch(sql, *params):
            day = row["day"]
            if day not in out:
                continue
            dim_values = {name: row[f"d{i}"] for i, (name, _) in enumerate(dims)}
            for j, agg in enumerate(aggs):
                value = row[f"v{j}"]
                if value is None:
                    continue
                value = float(value)
                fixed = dict(agg.fixed)
                if dims:
                    if value != 0 or agg.kind == "stat":
                        key = (agg.metric, dims_key({**fixed, **dim_values}))
                        out[day][key] = out[day].get(key, 0.0) + value
                    if agg.kind == "count":
                        total_key = (agg.metric, dims_key(fixed))
                        out[day][total_key] = out[day].get(total_key, 0.0) + value
                else:
                    out[day][(agg.metric, dims_key(fixed))] = value
    return out


async def write(
    db: asyncpg.Connection,
    src: Source,
    first: datetime.date,
    last: datetime.date,
    values: dict[datetime.date, dict[tuple[str, str], float]],
    *,
    source: str,
) -> int:
    """[first, last] のこの表の指標の行を消して、values を書く（1つのトランザクション）。"""
    dates: list[datetime.date] = []
    metrics: list[str] = []
    dims: list[str] = []
    numbers: list[float] = []
    for day, items in values.items():
        for (metric, dims_text), value in items.items():
            dates.append(day)
            metrics.append(metric)
            dims.append(dims_text)
            numbers.append(value)
    async with db.transaction():
        await db.execute(
            "DELETE FROM stats_daily WHERE date >= $1 AND date <= $2 AND metric = ANY($3::text[])",
            first, last, src.metrics,
        )
        if dates:
            await db.execute(
                """
                INSERT INTO stats_daily (date, metric, dims, value, source, updated_at)
                SELECT t.d, t.m, t.k, t.v, $5, now()
                FROM unnest($1::date[], $2::text[], $3::text[], $4::float8[]) AS t(d, m, k, v)
                """,
                dates, metrics, dims, numbers, source,
            )
    return len(dates)


async def run_source(
    db: asyncpg.Connection, src: Source, first: datetime.date, last: datetime.date, *, source: str, dry_run: bool = False
) -> int:
    """1つの表について [first, last] を数えて書く（表の最初の行の日より前は書かない）。書いた（書く）行数を返す。"""
    begin = await first_day(db, src)
    if begin is None:
        return 0
    first = max(first, begin)
    if first > last:
        return 0
    values = await collect(db, src, first, last)
    if dry_run:
        return sum(len(items) for items in values.values())
    return await write(db, src, first, last, values, source=source)


async def run_flow(
    db: asyncpg.Connection,
    first: datetime.date,
    last: datetime.date,
    *,
    source: str = "live",
    only: Iterable[str] | None = None,
) -> int:
    """すべての表について [first, last] を数え直して書く。1つでも失敗したら、残りを終えてから例外にする。"""
    names = set(only) if only else None
    written = 0
    failed: list[str] = []
    for src in sources():
        if names is not None and src.name not in names:
            continue
        try:
            written += await run_source(db, src, first, last, source=source)
        except Exception as e:
            failed.append(src.name)
            logger.error(f"統計フロー集計中にエラーが発生しました (source={src.name}): {e}", exc_info=True)
    if failed:
        raise RuntimeError(f"流れの集計の一部が失敗しました（{', '.join(failed)}）。書けたもの: {written}行")
    return written


# ---------- usage_stats を写す ----------
# 日次の直接記録に移す前の旧統計。値は削除・無効を除いた累計など
USAGE_ALWAYS: tuple[tuple[str, dict[str, str], str], ...] = (
    ("users.pv_total", {}, "total_user_pv_count"),
    ("players.total", {}, "players"),
    ("players.viewed", {}, "viewed_players"),
    ("players.auto_acquire", {}, "acquire_automatically_players"),
    ("players.invalid", {}, "invalid_players"),
    ("players.inactive", {}, "inactive_players"),
    ("player_logs.total", {}, "player_logs"),
    ("battles.total_estimate", {}, "battles"),
    ("clubs.total", {}, "clubs"),
    ("board.posts_total", {}, "posts"),
    ("board.posts_total", {"type": "team"}, "team_posts"),
    ("board.posts_total", {"type": "friend"}, "friend_posts"),
    ("board.posts_total", {"type": "club"}, "club_posts"),
    ("board.posts_total", {"type": "general"}, "general_posts"),
    ("board.messages_total", {}, "messages"),
    ("board.reactions_total", {}, "reactions"),
)
# 列を足す前の行は 0 が入っているので、0 は「記録なし」として書かない
USAGE_SKIP_ZERO = {"board.posts_total", "board.messages_total", "board.reactions_total"}
# 段階1の毎日の記録と重なるもの（毎日の記録が始まる前の日だけ写す）
USAGE_BEFORE_LIVE: tuple[tuple[str, dict[str, str], str], ...] = (
    ("users.total", {}, "users"),
    ("users.total", {"lang": "ja"}, "ja_users"),
    ("users.total", {"lang": "en"}, "en_users"),
    ("users.invalid", {}, "invalid_users"),
    ("users.delete_ads", {}, "delete_ads_users"),
)


async def copy_usage_stats(
    db: asyncpg.Connection,
    first: datetime.date | None = None,
    last: datetime.date | None = None,
    *,
    dry_run: bool = False,
) -> int:
    """usage_stats の [first, last] の行を stats_daily に写す（出どころ db）。書いた（書く）行数を返す。

    usage_stats の日付は UTC の日で、値はその日の JST 16時ごろの時点。
    """
    live_from = await db.fetchval(
        "SELECT min(date) FROM stats_daily WHERE metric = 'users.total' AND source = 'live'"
    )
    rows = await db.fetch(
        "SELECT * FROM usage_stats WHERE ($1::date IS NULL OR date >= $1) AND ($2::date IS NULL OR date <= $2) ORDER BY date",
        first, last,
    )
    written = 0
    for row in rows:
        items = [
            (metric, dims, row[column])
            for metric, dims, column in USAGE_ALWAYS
            if not (metric in USAGE_SKIP_ZERO and not row[column])
        ]
        if live_from is None or row["date"] < live_from:
            items += [(metric, dims, row[column]) for metric, dims, column in USAGE_BEFORE_LIVE]
        if dry_run:
            written += sum(1 for item in items if item[2] is not None)
        else:
            written += await set_daily(db, row["date"], items, source="db")
    return written
