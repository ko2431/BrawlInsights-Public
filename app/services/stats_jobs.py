"""管理者向け統計の worker のタスク（docs/plans/admin_stats_plan_2026-12-06.md 10.4・10.5）。

- stats_rollup（毎時7分）: DB・Redis の状態をゲージで記録し、終わった時間のカウンターを Redis から DB に移す。
- stats_daily_snapshot（毎日 JST 4:10）: 前日（JST）の DAU・WAU・MAU と、その時点の断面を stats_daily に書く。
  前日までの3日分の「その日に起きた件数」（stats_flow。13章）を数え直す。大きな表の件数は stats_totals の別タスクで記録する。
  あわせて、バージョン履歴・企画・公式大会の期間を注釈（stats_annotations）に足す。
どれも小さい表（users 約8.5万行など）か、集計済みの表・システムの統計だけを読む。battles などの大きい表は読まない。
"""
from __future__ import annotations

import datetime
import json
import os
import shutil
from pathlib import Path
from typing import Any

import asyncpg

from app.core.cache import get_redis
from app.core.config import settings
from app.core.logger import logger
from app.services import stats_collector, stats_flow
from app.services.stats_collector import JST, set_daily

VERSION_HISTORY_PATH = Path(__file__).resolve().parent.parent / "data" / "version_history.json"
TABLE_SIZE_MIN_BYTES = 10 * 1024 * 1024  # これより小さい表は容量の推移に出さない
HISTORY_BUCKET_SQL = """CASE
    WHEN jsonb_array_length(viewed_accounts) = 0 THEN '0'
    WHEN jsonb_array_length(viewed_accounts) < 10 THEN '1-9'
    WHEN jsonb_array_length(viewed_accounts) < 25 THEN '10-24'
    WHEN jsonb_array_length(viewed_accounts) < 50 THEN '25-49'
    WHEN jsonb_array_length(viewed_accounts) < 100 THEN '50-99'
    WHEN jsonb_array_length(viewed_accounts) < 250 THEN '100-249'
    WHEN jsonb_array_length(viewed_accounts) < 500 THEN '250-499'
    ELSE '500+' END"""
ACTIVE_DAYS = 30
ACTIVITY_LIVE_START = datetime.date(2026, 12, 6)  # 01:47頃に通常計測を開始
CUTOVER_MARK = "backfill.cutover"
CUTOVER_END = ACTIVITY_LIVE_START + datetime.timedelta(days=29)
ACTIVITY_METRICS = ("users.dau", "users.dau_pv", "users.wau", "users.mau", "users.activity_days_recorded")
PLATFORM_BITS = {"web": 1, "ios": 2, "android": 4, "app": 8}


def jst_yesterday(now: datetime.datetime | None = None) -> datetime.date:
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return now.astimezone(JST).date() - datetime.timedelta(days=1)


# ---------- 毎時 ----------
async def record_db_gauges(db: asyncpg.Connection) -> None:
    """DB の状態（S4）。*_total は統計のリセットからの累計なので、見るときは前の時間との差を使う。"""
    row = await db.fetchrow(
        """
        SELECT pg_database_size(current_database()) AS size_bytes,
               numbackends, xact_commit, xact_rollback, blks_read, blks_hit, temp_files, temp_bytes, deadlocks
        FROM pg_stat_database WHERE datname = current_database()
        """
    )
    if row:
        stats_collector.gauge("db.size_bytes", row["size_bytes"])
        stats_collector.gauge("db.connections", row["numbackends"])
        for key in ("xact_commit", "xact_rollback", "blks_read", "blks_hit", "temp_files", "temp_bytes", "deadlocks"):
            stats_collector.gauge(f"db.{key}_total", row[key] or 0)
    for state_row in await db.fetch(
        "SELECT COALESCE(state, 'unknown') AS state, count(*) AS n FROM pg_stat_activity "
        "WHERE datname = current_database() GROUP BY 1"
    ):
        stats_collector.gauge("db.connections_by_state", state_row["n"], state=state_row["state"])


async def record_redis_gauges() -> None:
    """Redis の状態（S5）。"""
    r = get_redis()
    if r is None:
        return
    info = await r.info()
    for key in ("used_memory", "used_memory_rss", "used_memory_peak", "connected_clients", "evicted_keys",
                "expired_keys", "keyspace_hits", "keyspace_misses", "instantaneous_ops_per_sec"):
        value = info.get(key)
        if isinstance(value, (int, float)):
            name = key if key not in ("evicted_keys", "expired_keys", "keyspace_hits", "keyspace_misses") else f"{key}_total"
            stats_collector.gauge(f"redis.{name}", value)
    keys = 0
    for name, value in info.items():
        if str(name).startswith("db") and isinstance(value, dict):
            keys += int(value.get("keys", 0))
    stats_collector.gauge("redis.keys", keys)


def record_host_gauges() -> None:
    """このサーバーの状態（S6）。各サーバーで1時間に1プロセスだけ呼ぶ（stats_collector の送信のループから）。"""
    server = settings.SERVER_NAME or "Main"
    try:
        load1, load5, load15 = os.getloadavg()
        stats_collector.gauge("host.load1", load1, server=server)
        stats_collector.gauge("host.load5", load5, server=server)
        stats_collector.gauge("host.load15", load15, server=server)
        stats_collector.gauge("host.cpus", os.cpu_count() or 0, server=server)
    except OSError:
        pass
    try:
        meminfo: dict[str, int] = {}
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                name, _, rest = line.partition(":")
                parts = rest.split()
                if parts:
                    meminfo[name] = int(parts[0]) * 1024
        for key, metric in (("MemTotal", "mem_total"), ("MemAvailable", "mem_available"),
                            ("SwapTotal", "swap_total"), ("SwapFree", "swap_free")):
            if key in meminfo:
                stats_collector.gauge(f"host.{metric}_bytes", meminfo[key], server=server)
    except OSError:
        pass  # Linux 以外（開発の Mac）
    try:
        usage = shutil.disk_usage("/")
        stats_collector.gauge("host.disk_total_bytes", usage.total, server=server)
        stats_collector.gauge("host.disk_used_bytes", usage.used, server=server)
    except OSError:
        pass


async def stats_rollup_task(db: asyncpg.Connection, ctx=None) -> dict[str, Any]:
    """毎時: DB・Redis の状態を記録し、終わった時間のカウンターを DB に移す。"""
    try:
        await record_db_gauges(db)
    except Exception as e:
        logger.warning(f"統計: DB状態の記録に失敗しました: {e}")
    try:
        await record_redis_gauges()
    except Exception as e:
        logger.warning(f"統計: Redis状態の記録に失敗しました: {e}")
    result = await stats_collector.rollup(db)
    logger.info(
        f"統計カウンターをDBへ反映しました (hours={result['hours']}, rows={result['rows']}, deleted_hourly={result['deleted_hourly']})"
    )
    return result


# ---------- 毎日 ----------
async def _activity_rows(db: asyncpg.Connection, day: datetime.date) -> list[tuple[str, dict, float]]:
    """前日の DAU・WAU・MAU（U3・U4）。user_activity_daily から。

    計測を始める前の日は書かない（「0」ではなく「記録なし」。AS15）。WAU は7日・MAU は30日の記録がそろうまで書かない。
    """
    rows: list[tuple[str, dict, float]] = []
    # 復元途中の古い1日だけで、通常計測の開始日や集計窓を広げない。
    first = await db.fetchval(
        "SELECT min(date) FROM user_activity_daily WHERE date >= $1",
        min(day, ACTIVITY_LIVE_START),
    )
    if first is None or day < first:
        return rows
    dau = await db.fetchrow(
        """
        SELECT count(*) AS n, COALESCE(sum(pv), 0) AS pv,
               count(*) FILTER (WHERE platforms & 1 <> 0) AS web,
               count(*) FILTER (WHERE platforms & 2 <> 0) AS ios,
               count(*) FILTER (WHERE platforms & 4 <> 0) AS android,
               count(*) FILTER (WHERE platforms & 8 <> 0) AS app
        FROM user_activity_daily WHERE date = $1
        """,
        day,
    )
    # 活動は増分同期のため、行がない場合は記録漏れと0人を区別できない。
    if not dau["n"]:
        return rows
    rows.append(("users.dau", {}, dau["n"]))
    rows.append(("users.dau_pv", {}, dau["pv"]))
    for platform in ("web", "ios", "android", "app"):
        rows.append(("users.dau", {"platform": platform}, dau[platform]))
    for lang_row in await db.fetch(
        "SELECT u.lang, count(*) AS n FROM user_activity_daily a JOIN users u ON u.id = a.user_id "
        "WHERE a.date = $1 GROUP BY u.lang",
        day,
    ):
        rows.append(("users.dau", {"lang": lang_row["lang"]}, lang_row["n"]))
    for metric, days in (("users.wau", 7), ("users.mau", 30)):
        window_start = day - datetime.timedelta(days=days - 1)
        if window_start < first:
            continue
        # 欠測日のない窓のみ採用する。初日の部分記録は参照時に表示する。
        n = await db.fetchval(
            """SELECT count(DISTINCT user_id) FROM user_activity_daily
               WHERE date BETWEEN $1 AND $2 HAVING count(DISTINCT date) = $3""",
            window_start, day, days,
        )
        if n is not None:
            rows.append((metric, {}, n))
    rows.append(("users.activity_days_recorded", {}, (day - first).days + 1))
    return rows


async def lock_activity_day(db: asyncpg.Connection, day: datetime.date) -> None:
    """呼び出し側のトランザクション内で、復元と通常の活動再集計を直列化する。"""
    await db.execute("SELECT pg_advisory_xact_lock(8304, $1::int)", day.toordinal())


async def cutover_complete(db: asyncpg.Connection) -> bool:
    return await db.fetchval(
        """SELECT EXISTS(SELECT FROM stats_daily WHERE date=$1 AND metric=$2
           AND source='log' AND value=1 AND dims ~ '^[0-9a-f]{128}$')""",
        ACTIVITY_LIVE_START, CUTOVER_MARK,
    )


async def activity_protected(db: asyncpg.Connection, day: datetime.date) -> bool:
    """実測以外の活動指標や復元済みの日を、日次処理で書き換えない。"""
    return await db.fetchval(
        """SELECT EXISTS(SELECT 1 FROM stats_daily WHERE date=$1 AND source <> 'live'
           AND (metric = ANY($2::text[]) OR metric='backfill.owner'))""",
        day, list(ACTIVITY_METRICS),
    )


async def write_activity(db: asyncpg.Connection, day: datetime.date) -> int:
    """その日の DAU などを書き直す（前の行を消してから書く。書かない指標の古い行を残さないため）。"""
    async with db.transaction():
        if day <= CUTOVER_END:
            await lock_activity_day(db, day)
        if await activity_protected(db, day):
            return 0
        rows = await _activity_rows(db, day)
        # 増分同期側で活動行を確認できない場合も既存の実測値を残す。
        if not rows and await db.fetchval(
            """SELECT EXISTS(SELECT 1 FROM stats_daily WHERE date=$1 AND metric=ANY($2::text[])
               AND source='live' AND value <> 0)""", day, list(ACTIVITY_METRICS)
        ):
            return 0
        await db.execute(
            "DELETE FROM stats_daily WHERE date = $1 AND metric = ANY($2::text[]) AND source='live'",
            day, list(ACTIVITY_METRICS)
        )
        # 通常集計で初めて7日・30日がそろう窓にも補完元を引き継ぐ。
        boundary = {ACTIVITY_LIVE_START + datetime.timedelta(days=6): "users.wau",
                    CUTOVER_END: "users.mau"}.get(day)
        if boundary and await cutover_complete(db):
            mixed = [r for r in rows if r[0] == boundary]
            return (await set_daily(db, day, (r for r in rows if r[0] != boundary))
                    + await set_daily(db, day, mixed, source="mixed"))
        return await set_daily(db, day, rows)


async def _user_rows(db: asyncpg.Connection, day: datetime.date) -> list[tuple[str, dict, float]]:
    """ユーザーの断面（U7・U8・U9・E2）。users は約8.5万行なので、まとめて1回ずつ読む。新規登録（U1）は stats_flow で数える。"""
    rows: list[tuple[str, dict, float]] = []
    active_since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=ACTIVE_DAYS)
    u = await db.fetchrow(
        """
        SELECT
            count(*) FILTER (WHERE NOT is_invalid) AS total,
            COALESCE(sum(pv_count) FILTER (WHERE NOT is_invalid), 0) AS pv_total,
            count(*) FILTER (WHERE NOT is_invalid AND lang = 'ja') AS ja,
            count(*) FILTER (WHERE NOT is_invalid AND lang = 'en') AS en,
            count(*) FILTER (WHERE is_invalid) AS invalid,
            count(*) FILTER (WHERE NOT is_invalid AND is_delete_ads) AS delete_ads,
            count(*) FILTER (WHERE NOT is_invalid AND last_viewd_datetime >= $1) AS active30,
            count(*) FILTER (WHERE NOT is_invalid AND last_viewd_datetime >= $1 AND is_delete_ads) AS active30_delete_ads,
            COALESCE(sum(tokens) FILTER (WHERE NOT is_invalid), 0) AS tokens_sum,
            count(*) FILTER (WHERE NOT is_invalid AND tokens > 0) AS tokens_holders,
            count(*) FILTER (WHERE NOT is_invalid AND token_limit IS NOT NULL AND tokens >= token_limit) AS tokens_at_limit,
            COALESCE(sum(ad_skip_tickets) FILTER (WHERE NOT is_invalid), 0) AS tickets_sum,
            count(*) FILTER (WHERE NOT is_invalid AND ad_skip_tickets > 0) AS tickets_holders,
            COALESCE(sum(auto_track_elixirs) FILTER (WHERE NOT is_invalid), 0) AS elixirs_sum,
            count(*) FILTER (WHERE NOT is_invalid AND auto_track_elixirs > 0) AS elixirs_holders,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY tokens) FILTER (WHERE NOT is_invalid AND last_viewd_datetime >= $1) AS tokens_p50,
            percentile_cont(0.9) WITHIN GROUP (ORDER BY tokens) FILTER (WHERE NOT is_invalid AND last_viewd_datetime >= $1) AS tokens_p90,
            count(*) FILTER (WHERE NOT is_invalid AND last_viewd_datetime >= $1
                             AND saved_accounts_limit > 0 AND jsonb_array_length(saved_accounts) >= saved_accounts_limit) AS bookmarks_at_limit,
            -- 閲覧履歴は表示の上限（viewed_accounts_limit。0 なら25）より多く持っている。上限まで埋まっている人 = 上限を増やすと見える件数が増える人
            count(*) FILTER (WHERE NOT is_invalid AND last_viewd_datetime >= $1
                             AND jsonb_array_length(viewed_accounts) >= COALESCE(NULLIF(viewed_accounts_limit, 0), 25)) AS history_at_limit
        FROM users
        """,
        active_since,
    )
    rows += [
        ("users.total", {}, u["total"]),
        ("users.pv_total", {}, u["pv_total"]),
        ("users.total", {"lang": "ja"}, u["ja"]),
        ("users.total", {"lang": "en"}, u["en"]),
        ("users.invalid", {}, u["invalid"]),
        ("users.delete_ads", {}, u["delete_ads"]),
        ("users.active30", {}, u["active30"]),
        ("users.active30_delete_ads", {}, u["active30_delete_ads"]),
        ("users.bookmarks_at_limit", {}, u["bookmarks_at_limit"]),
        ("users.history_at_limit", {}, u["history_at_limit"]),
        ("economy.balance", {"currency": "token"}, u["tokens_sum"]),
        ("economy.holders", {"currency": "token"}, u["tokens_holders"]),
        ("economy.at_limit", {"currency": "token"}, u["tokens_at_limit"]),
        ("economy.balance_p50", {"currency": "token"}, u["tokens_p50"]),
        ("economy.balance_p90", {"currency": "token"}, u["tokens_p90"]),
        ("economy.balance", {"currency": "ticket"}, u["tickets_sum"]),
        ("economy.holders", {"currency": "ticket"}, u["tickets_holders"]),
        ("economy.balance", {"currency": "elixir"}, u["elixirs_sum"]),
        ("economy.holders", {"currency": "elixir"}, u["elixirs_holders"]),
    ]

    # 30日以内に来た人の、ブックマーク・閲覧履歴・サブアカウントの使い方（U8・U9）
    dist_sql = """
        SELECT {expr} AS v, count(*) AS n FROM users
        WHERE NOT is_invalid AND last_viewd_datetime >= $1 GROUP BY 1
    """
    for metric, expr in (
        ("users.bookmarks", "jsonb_array_length(saved_accounts)"),
        # 実際に持っている閲覧履歴の件数（最大1000件なので幅でまとめる）
        ("users.history", HISTORY_BUCKET_SQL),
        ("users.bookmark_limit", "saved_accounts_limit"),
        ("users.history_limit", "viewed_accounts_limit"),
        ("users.club_bookmarks", "jsonb_array_length(saved_clubs)"),
        ("users.sub_accounts", "jsonb_array_length(sub_accounts)"),
        ("users.sub_accounts_limit", "sub_accounts_limit"),
    ):
        for r in await db.fetch(dist_sql.format(expr=expr), active_since):
            rows.append((metric, {"n": r["v"]}, r["n"]))
    rows += await _streak_rows(db, day)
    return rows


async def _setting_rows(db: asyncpg.Connection) -> list[tuple[str, dict, float]]:
    """30日以内に来た人のうち、通知の設定をオンにしている人の数（U10）と、チュートリアルミッションの達成（U11）。"""
    rows: list[tuple[str, dict, float]] = []
    columns = [
        r["column_name"]
        for r in await db.fetch(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'users' AND data_type = 'boolean'
              AND (column_name LIKE 'push\\_%\\_enabled' OR column_name LIKE 'notification\\_%\\_enabled')
            ORDER BY column_name
            """
        )
    ]
    if columns:
        active_since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=ACTIVE_DAYS)
        select = ", ".join(f'count(*) FILTER (WHERE "{c}") AS "{c}"' for c in columns)
        r = await db.fetchrow(
            f"SELECT {select} FROM users WHERE NOT is_invalid AND last_viewd_datetime >= $1", active_since
        )
        for c in columns:
            rows.append(("users.setting_on", {"key": c.removesuffix("_enabled")}, r[c]))
    for r in await db.fetch(
        """
        SELECT t.key, count(*) AS n FROM users u, jsonb_each(u.tutorial_missions) AS t(key, value)
        WHERE NOT u.is_invalid AND t.value = 'true'::jsonb GROUP BY t.key
        """
    ):
        rows.append(("users.tutorial_done", {"key": r["key"]}, r["n"]))
    return rows


async def _streak_rows(db: asyncpg.Connection, day: datetime.date) -> list[tuple[str, dict, float]]:
    """連続ログインの日数の分布（その日に来た人）。公開する前は行がないので、何も記録しない。"""
    return [("streak.users", {"days": r["bucket"]}, r["n"]) for r in await db.fetch(
        """
        SELECT CASE WHEN days >= 100 THEN '100+' WHEN days >= 30 THEN '30-99' WHEN days >= 14 THEN '14-29'
                    WHEN days >= 7 THEN '7-13' WHEN days >= 2 THEN '2-6' ELSE '1' END AS bucket, count(*) AS n
        FROM user_login_streaks WHERE last_date >= $1 GROUP BY 1
        """, day)]


async def _push_device_rows(db: asyncpg.Connection) -> list[tuple[str, dict, float]]:
    """プッシュの登録端末（F3）。無効になった端末は行ごと消えるので、断面でしか数えられない。"""
    rows: list[tuple[str, dict, float]] = []
    active_since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=ACTIVE_DAYS)
    for r in await db.fetch(
        "SELECT platform, count(*) AS n, count(*) FILTER (WHERE last_seen_at >= $1) AS active, "
        "count(DISTINCT user_id) AS users FROM push_devices GROUP BY platform",
        active_since,
    ):
        rows.append(("push.devices", {"platform": r["platform"]}, r["n"]))
        rows.append(("push.devices_active30", {"platform": r["platform"]}, r["active"]))
        rows.append(("push.users", {"platform": r["platform"]}, r["users"]))
    return rows


async def _table_rows(db: asyncpg.Connection) -> list[tuple[str, dict, float]]:
    """テーブルごとの容量と推計行数（D6）。行数は pg_class.reltuples（VACUUM・ANALYZE の時点の推計）。"""
    rows: list[tuple[str, dict, float]] = []
    for r in await db.fetch(
        """
        SELECT c.relname, pg_total_relation_size(c.oid) AS bytes, GREATEST(c.reltuples, 0)::bigint AS est_rows
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND (c.relname = 'battles' OR pg_total_relation_size(c.oid) >= $1)
        """,
        TABLE_SIZE_MIN_BYTES,
    ):
        rows.append(("db.table_bytes", {"table": r["relname"]}, r["bytes"]))
        rows.append(("db.table_rows", {"table": r["relname"]}, r["est_rows"]))
        if r["relname"] == "battles":
            # 旧統計の系列も同じ推計行数で継続する。バトル本体は読まない。
            rows.append(("battles.total_estimate", {}, r["est_rows"]))
    return rows


async def _write_tables(db: asyncpg.Connection, day: datetime.date) -> int:
    rows = await _table_rows(db)
    async with db.transaction():
        written = await set_daily(db, day, (r for r in rows if r[0] == "db.table_bytes"))
        return written + await set_daily(db, day, (r for r in rows if r[0] != "db.table_bytes"), source="estimate")


# ---------- 注釈 ----------
async def add_annotation(
    db: asyncpg.Connection,
    *,
    start_at: datetime.datetime,
    kind: str,
    title: str,
    detail: str | None = None,
    end_at: datetime.datetime | None = None,
    source: str = "auto",
    ref: str | None = None,
    created_by: int | None = None,
) -> bool:
    """注釈を足す。ref が同じものがあれば、期間・題名・詳細だけ新しくする（足したら True）。"""
    status = await db.execute(
        """
        INSERT INTO stats_annotations (start_at, end_at, kind, title, detail, source, ref, created_by)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        ON CONFLICT (ref) DO UPDATE SET start_at = EXCLUDED.start_at, end_at = EXCLUDED.end_at,
            title = EXCLUDED.title, detail = EXCLUDED.detail
        """,
        start_at, end_at, kind, title[:200], detail, source, ref, created_by,
    )
    return status.endswith("1")


async def sync_auto_annotations(db: asyncpg.Connection) -> int:
    """バージョン履歴・企画・公式大会の期間を注釈に写す（毎日。ref で重複させない）。"""
    count = 0
    try:
        data = json.loads(VERSION_HISTORY_PATH.read_text(encoding="utf-8"))
        for v in data.get("versions", []):
            version, date = v.get("version"), v.get("date")
            if not version or not date:
                continue
            start = datetime.datetime.combine(datetime.date.fromisoformat(date), datetime.time(12, 0), tzinfo=JST)
            summary = (v.get("summary") or {}).get("ja") or ""
            await add_annotation(db, start_at=start, kind="release", title=f"Ver {version}", detail=summary or None,
                                 ref=f"release:{version}")
            count += 1
    except (OSError, ValueError) as e:
        logger.warning(f"統計注釈: バージョン履歴の読み込みに失敗しました: {e}")

    campaign_tables = (
        ("board_campaigns", "掲示板企画", "board_campaign"),
        ("giveaway_campaigns", "事前応募型企画", "giveaway"),
        ("minigame_campaigns", "ミニゲーム企画", "minigame"),
    )
    for table, label, ref_kind in campaign_tables:
        for r in await db.fetch(
            f"SELECT id, name_ja, starts_at, ends_at FROM {table} WHERE is_published AND starts_at IS NOT NULL"
        ):
            await add_annotation(db, start_at=r["starts_at"], end_at=r["ends_at"], kind="campaign",
                                 title=f"{label}「{r['name_ja']}」", ref=f"{ref_kind}:{r['id']}")
            count += 1
    for r in await db.fetch(
        "SELECT id, title, start_at, COALESCE(finished_at, cancelled_at) AS end_at FROM tournaments "
        "WHERE is_official AND published_at IS NOT NULL AND NOT is_deleted AND start_at IS NOT NULL"
    ):
        await add_annotation(db, start_at=r["start_at"], end_at=r["end_at"], kind="tournament",
                             title=f"公式大会「{r['title']}」", ref=f"tournament:{r['id']}")
        count += 1
    return count


async def stats_daily_snapshot_task(db: asyncpg.Connection, ctx=None, *, day: datetime.date | None = None) -> dict[str, Any]:
    """毎日: 前日（JST）の DAU などと、今の断面を stats_daily に書く。断面は実行した時点の値を前日の行に入れる。"""
    day = day or jst_yesterday()
    redo_from = day - datetime.timedelta(days=stats_flow.FLOW_REDO_DAYS - 1)
    written = 0
    failed: list[str] = []

    async def snapshot(build) -> int:
        return await set_daily(db, day, await build())

    for name, run in (
        ("activity", lambda: write_activity(db, day)),
        ("users", lambda: snapshot(lambda: _user_rows(db, day))),
        ("settings", lambda: snapshot(lambda: _setting_rows(db))),
        ("push_devices", lambda: snapshot(lambda: _push_device_rows(db))),
        ("tables", lambda: _write_tables(db, day)),
        # その日に起きた件数（前日までの3日分を数え直す。あとから決まるもの＝画像生成の完了・24時間以内の返信などをそろえる）
        ("flow", lambda: stats_flow.run_flow(db, redo_from, day, source="live")),
    ):
        try:
            written += await run()
        except Exception as e:
            failed.append(name)
            logger.error(f"日次統計の記録中にエラーが発生しました (job={name}): {e}", exc_info=True)
    try:
        annotations = await sync_auto_annotations(db)
    except Exception as e:
        annotations = 0
        failed.append("annotations")
        logger.error(f"統計注釈の同期中にエラーが発生しました: {e}", exc_info=True)
    logger.info(f"日次統計を記録しました (day={day}, rows={written}, annotations={annotations}" + (f", failed={','.join(failed)}" if failed else "") + ")")
    if failed:
        # 1つでも失敗したらタスクを失敗にする（同じ UTC の日のうち＝JST 9時までは追い実行で前日分をやり直す。
        # 書く値はどれも上書きなので、やり直しても二重にならない）
        raise RuntimeError(f"統計の毎日の記録の一部が失敗しました（{', '.join(failed)}）。書けたもの: {written}行")
    return {"day": day.isoformat(), "rows": written, "annotations": annotations, "failed": failed}
