"""管理者向け統計の注釈（いつ何があったか）を足す（docs/plans/admin_stats_plan_2026-12-06.md 6.4・10.5）。

デプロイの台本（scripts/deploy/deploy.py apply）が最後に親で呼ぶほか、画面ができるまで（段階3）は手で足すのにも使う。

例:
  venv/bin/python scripts/stats/annotate.py --kind outage --title "KAGOYA の全面障害" \\
      --start "2026-11-28 15:15" --end "2026-11-29 00:40"
  venv/bin/python scripts/stats/annotate.py --kind deploy --ref deploy:abc123 --title "デプロイ abc123" --detail "…"

時刻は JST（「YYYY-MM-DD HH:MM」）。--start を省くと今。--ref が同じ注釈があれば上書きする。
kind: deploy, release, campaign, tournament, game_update, outage, config, notice, other
"""
from __future__ import annotations

import argparse
import asyncio
import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import asyncpg  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.services.stats_collector import JST  # noqa: E402
from app.services.stats_jobs import add_annotation  # noqa: E402

KINDS = ("deploy", "release", "campaign", "tournament", "game_update", "outage", "config", "notice", "other")


def _parse_jst(text: str | None) -> datetime.datetime | None:
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(text, fmt).replace(tzinfo=JST)
        except ValueError:
            continue
    raise SystemExit(f"時刻の形が違います（YYYY-MM-DD HH:MM）: {text}")


async def _main(args: argparse.Namespace) -> int:
    db = await asyncpg.connect(
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        database=settings.DB_NAME,
        timeout=30.0,
        command_timeout=30.0,
    )
    try:
        start = _parse_jst(args.start) or datetime.datetime.now(JST)
        await add_annotation(
            db,
            start_at=start,
            end_at=_parse_jst(args.end),
            kind=args.kind,
            title=args.title,
            detail=args.detail,
            source="auto" if args.auto else "manual",
            ref=args.ref,
        )
    finally:
        await db.close()
    print(f"注釈を足しました: [{args.kind}] {args.title}（{start:%Y-%m-%d %H:%M} JST）")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="管理者向け統計の注釈を足す")
    parser.add_argument("--kind", choices=KINDS, required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--detail")
    parser.add_argument("--start", help="JST の「YYYY-MM-DD HH:MM」。省くと今")
    parser.add_argument("--end", help="JST の「YYYY-MM-DD HH:MM」。期間のあるものだけ")
    parser.add_argument("--ref", help="重複を防ぐキー（同じ ref があれば上書き）")
    parser.add_argument("--auto", action="store_true", help="台本から足すとき（source = auto）")
    return asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
