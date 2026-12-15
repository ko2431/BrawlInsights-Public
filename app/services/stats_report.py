"""管理者向け統計の期間比較。日次集計の未反映・計測前・補完値は実測の0と区別する。"""
from __future__ import annotations

import datetime
from collections import Counter

from app.db.db import acquire_shared_db
from app.services import stats_query, stats_registry
from app.services.stats_collector import JST

KEYS = (
    "users.dau", "users.new", "users.total", "image.jobs", "req.count",
    "board.posts", "board.messages", "campaign.minigame_plays",
    "token.in", "token.out", "ticket.in", "ticket.out",
    "purchase.events", "users.delete_ads", "battles.saved", "worker.runs",
)
DAY = datetime.timedelta(days=1)
MAX_DAYS = 90
EVENTS = {
    "release": "リリース", "game_update": "ゲームアップデート", "outage": "障害",
    "notice": "お知らせ", "campaign": "企画", "tournament": "大会", "deploy": "デプロイ", "config": "設定変更",
}


def latest_day(now: datetime.datetime) -> datetime.date:
    local = now.astimezone(JST)
    # 4:10開始の集計に余裕を持たせる。遅延や失敗は指標ごとの欠測として表示する。
    return local.date() - (2 if local.time() < datetime.time(4, 15) else 1) * DAY


def _summary(metric, points, days):
    values = [v for _, v, source in points if v is not None and source != "fill"]
    if len(values) != days:
        return None, f"記録 {len(values)}/{days}日"
    if metric.kind == "snapshot":
        value = values[-1]
    elif metric.kind == "distinct":
        value = sum(values) / days
    else:
        value = sum(values)
    formatted = f"{value:,.1f}" if value % 1 else f"{value:,.0f}"
    sources = {s for _, _, s in points}
    suffix = ""
    if "log" in sources or "mixed" in sources:
        suffix = "（ログ復元）" if sources == {"log"} else "（混在）"
    return value, f"{formatted}{metric.unit}{suffix}"


def render(start, end, results, events) -> str:
    days = (end - start).days + 1
    rows = [
        "# Brawl Insights 統計レポート", "",
        f"対象期間 {start}〜{end}（JST・{days}日間）  ",
        f"比較期間 {start - days * DAY}〜{start - DAY}（JST）", "",
        "## 主要指標", "",
        "| 指標 | 対象期間 | 比較期間 | 増減率 | 初回記録日 |",
        "|---|---:|---:|---:|---|",
    ]
    changes = []
    notes = set()
    for result in results:
        metric = stats_registry.METRICS[result["metric"]]
        points = result["series"][0]["points"] if result["series"] else []
        prev, prev_text = _summary(metric, points[:days], days)
        cur, cur_text = _summary(metric, points[days:], days)
        method = {"snapshot": "期末", "distinct": "日平均"}.get(metric.kind, "合計")
        label = metric.label + ("（ボットを含む）" if metric.key == "req.count" else "")
        change = "—"
        # 初日の計測が途中からの指標を増減ランキングに含めない
        if metric.key.startswith("log."):
            notes.add("ログ復元は日英のアクセスログで観測できた範囲です。実測とは対象経路が異なります。")
        partial = None
        if metric.since == stats_registry.LIVE_1206 or (
            metric.key == "users.dau" and any(t == "2026-12-06" and src == "live" for t, _, src in points)
        ):
            partial = datetime.date(2026, 12, 6)
        elif metric.since == stats_registry.LIVE_1207:
            partial = datetime.date(2026, 12, 7)
        if partial and start - days * DAY <= partial <= end:
            notes.add(f"{partial}は一部の指標が途中からの計測のため、該当指標は比較対象外です。")
        elif result["series"] and result["series"][0].get("partial"):
            notes.add(f"{label}は部分記録のため比較対象外です。")
        elif any(src in ("log", "mixed") for _, _, src in points) and {s for _, v, s in points if v is not None} != {"log"}:
            notes.add(f"{label}は計測方法が異なるため比較対象外です。")
        elif cur is not None and prev:
            pct = (cur / prev - 1) * 100
            change = f"{pct:+.1f}%"
            if abs(pct) >= 10:
                changes.append((abs(pct), f"- {label}　{prev_text} → {cur_text}（{change}）"))
        rows.append(f"| {label}（{method}） | {cur_text} | {prev_text} | {change} | {result['first'] or '未記録'} |")
    rows.extend(["", "## 増減率が大きい指標（絶対値10%以上・上位3件）", ""])
    rows.extend([line for _, line in sorted(changes, reverse=True)[:3]] or ["該当なし"])
    rows.extend(["", "## 期間中の注釈", ""])
    # 任意の入力を含むタイトル・本文・識別子をエージェントに渡さない
    counts = Counter((event["start"][:10], event["kind"]) for event in events)
    for (date, kind), count in sorted(counts.items()):
        rows.append(f"- {date}　{EVENTS[kind]}（{count}件）")
    if not counts:
        rows.append("該当なし")
    rows.extend(["", "## 集計上の注意", "",
                 "- 日数が不足する期間は実測日数のみ表示されます。補完値は実測日数に含まれません。",
                 "- 記録不足または比較期間の値が0の場合、増減率は算出されません。",
                 *[f"- {note}" for note in sorted(notes)]])
    return "\n".join(rows) + "\n"


async def report(categories: frozenset[str], start: datetime.date, end: datetime.date) -> str:
    keys = [key for key in KEYS if stats_registry.METRICS[key].category in categories]
    if start <= stats_registry.LOG_END and end >= stats_registry.LOG_START:
        keys.extend(k for k in ("log.requests", "log.pageviews", "log.errors")
                    if stats_registry.METRICS[k].category in categories)
    results = await stats_query.cached_series_batch(
        keys, start - (end - start) - DAY, end, grain="day", by=None, where=(), top=10,
    )
    allowed = {"release", "game_update", "outage", "notice"}
    if "community" in categories:
        allowed.update(("campaign", "tournament"))
    if "system" in categories:
        allowed.update(("deploy", "config"))
    async with acquire_shared_db() as db:
        events = await stats_query.annotations(db, start, end)
    return render(start, end, results, [ev for ev in events if ev["kind"] in allowed])
