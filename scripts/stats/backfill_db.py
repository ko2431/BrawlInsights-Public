"""管理者向け統計の DB からの遡り（docs/plans/admin_stats_plan_2026-12-06.md 13章・AS17）。

1. その日に起きた件数（stats_flow の表ごとの定義）を、表の最初の行の日から「毎日の記録（live）が始まった日の前日」まで、
   31日ずつ数えて stats_daily に書く（出どころ db）。
2. usage_stats の全期間を stats_daily に写す（出どころ db）。
3. 計測を始める前の日の DAU などの「0」を消し、WAU・MAU を記録がそろった日だけにする（AS15）。

本番では親サーバーで nice を付けて流す。先に --dry-run で範囲・行数・時間を確かめる（書かない。読む量は本番と同じ）。
  nice -n 10 venv/bin/python scripts/stats/backfill_db.py --dry-run
  nice -n 10 venv/bin/python scripts/stats/backfill_db.py
何度流しても同じ結果になる（日・表ごとに消してから書く）。
"""
from __future__ import annotations

import argparse
import asyncio
import datetime
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import asyncpg  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.services import stats_flow, stats_jobs  # noqa: E402

STATEMENT_TIMEOUT = "60s"


def _date(text: str | None) -> datetime.date | None:
    return datetime.date.fromisoformat(text) if text else None


async def _live_from(db: asyncpg.Connection, src: stats_flow.Source) -> datetime.date | None:
    """この表の指標を毎日の記録（live）が書き始めた日。"""
    return await db.fetchval(
        "SELECT min(date) FROM stats_daily WHERE metric = ANY($1::text[]) AND source = 'live'", src.metrics
    )


async def backfill_flow(db: asyncpg.Connection, args: argparse.Namespace) -> int:
    yesterday = stats_jobs.jst_yesterday()
    only = set(args.only.split(",")) if args.only else None
    total = 0
    for src in stats_flow.sources():
        if only and src.name not in only:
            continue
        begin = await stats_flow.first_day(db, src)
        if begin is None:
            print(f"  {src.name:24s} 行なし")
            continue
        live_from = await _live_from(db, src)
        end = (live_from - datetime.timedelta(days=1)) if live_from else yesterday
        if args.to:
            end = min(end, args.to)
        start = max(begin, args.since) if args.since else begin
        if start > end:
            print(f"  {src.name:24s} 遡る日なし（最初の行 {begin}・live {live_from}）")
            continue
        started = time.perf_counter()
        rows = 0
        chunk_start = start
        while chunk_start <= end:
            chunk_end = min(chunk_start + datetime.timedelta(days=args.chunk_days - 1), end)
            rows += await stats_flow.run_source(db, src, chunk_start, chunk_end, source="db", dry_run=args.dry_run)
            chunk_start = chunk_end + datetime.timedelta(days=1)
            if args.pause:
                await asyncio.sleep(args.pause)
        total += rows
        print(f"  {src.name:24s} {start} 〜 {end}（{(end - start).days + 1}日）{rows:7d}行 {time.perf_counter() - started:6.1f}秒")
    return total


async def fix_activity(db: asyncpg.Connection, args: argparse.Namespace) -> int:
    """毎日の記録が DAU などを書いた日（12-05〜）を、AS15 の決まりで書き直す。"""
    first = await db.fetchval(
        "SELECT min(date) FROM stats_daily WHERE metric = ANY($1::text[]) AND source='live'",
        list(stats_jobs.ACTIVITY_METRICS),
    )
    if first is None:
        return 0
    yesterday = stats_jobs.jst_yesterday()
    day = first
    written = 0
    while day <= yesterday:
        if args.dry_run:
            if await stats_jobs.activity_protected(db, day):
                day += datetime.timedelta(days=1)
                continue
            rows = await stats_jobs._activity_rows(db, day)
            old = await db.fetchval(
                "SELECT count(*) FROM stats_daily WHERE date = $1 AND metric = ANY($2::text[])", day, list(stats_jobs.ACTIVITY_METRICS)
            )
            print(f"  {day}: 今 {old}行 → {len(rows)}行")
            written += len(rows)
        else:
            written += await stats_jobs.write_activity(db, day)
        day += datetime.timedelta(days=1)
    return written


async def _main(args: argparse.Namespace) -> int:
    db = await asyncpg.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        database=settings.DB_NAME,
        timeout=30.0,
        command_timeout=120.0,
    )
    try:
        await db.execute(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'")
        mode = "（集計のみ。書き込みなし）" if args.dry_run else ""
        started = time.perf_counter()
        if not args.skip_flow:
            print(f"1. その日に起きた件数{mode}")
            rows = await backfill_flow(db, args)
            print(f"   計 {rows}行")
        if not args.skip_usage:
            print(f"2. usage_stats のコピー{mode}")
            print(f"   計 {await stats_flow.copy_usage_stats(db, args.since, args.to, dry_run=args.dry_run)}行")
        if not args.skip_activity:
            print(f"3. DAU などの再集計{mode}")
            print(f"   計 {await fix_activity(db, args)}行")
        print(f"終わり（{time.perf_counter() - started:.1f}秒）")
    finally:
        await db.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="管理者向け統計の DB からの遡り")
    parser.add_argument("--dry-run", action="store_true", help="書かずに数えるだけ（範囲・行数・時間を出す）")
    parser.add_argument("--only", help="表の名前（stats_flow の Source.name）をカンマ区切りで")
    parser.add_argument("--since", type=_date, help="この日から（JST の日。省くと表の最初の行の日から）")
    parser.add_argument("--to", type=_date, help="この日まで（省くと live の行がある日の前日か、昨日まで）")
    parser.add_argument("--chunk-days", type=int, default=31, help="1回に数える日数")
    parser.add_argument("--pause", type=float, default=0.5, help="1回ごとに休む秒数")
    parser.add_argument("--skip-flow", action="store_true")
    parser.add_argument("--skip-usage", action="store_true")
    parser.add_argument("--skip-activity", action="store_true")
    return asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
