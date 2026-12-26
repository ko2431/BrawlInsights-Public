"""キャラクターのトロフィーの目安（図鑑の「トロフィー」とキャラクターランキングの帯）。

世界ランキングの主な順位（毎日のトップランカーボーダーの記録）と、所持者の中での上位%に必要な値（日次のキャラ分布）を読むだけで、集計はしない。
画面の決定は docs/plans/brawler_distribution_plan_2026-12-21.md の14章。
"""
from __future__ import annotations

import asyncio
import datetime
import time
from dataclasses import dataclass
from typing import Any

import asyncpg

from app.core.logger import logger
from app.services import brawler_rating_service as ratings
from app.services.rating_service import grade_class, grade_from_percent
from app.utils.utils import format_tag

METRIC = "trophies"  # 世界ランキングに合わせて現在トロフィー
GOAL_RANKS = (1, 10, 100, 200)
GOAL_PERCENTS = (0.1, 1.0, 10.0, 25.0, 50.0)

# 直近の記録に失敗したキャラは、この日数まで前の記録を使う
RANK_MAX_AGE_DAYS = 3
CHECK_INTERVAL_SEC = 600  # 順位は1日1回しか変わらない
RETRY_INTERVAL_SEC = 60

_JST = datetime.timezone(datetime.timedelta(hours=9))


@dataclass
class LeaderRanks:
    recorded_at: datetime.datetime
    ranks: dict[int, int]  # 順位 → トロフィー（記録のない順位は含まない）


_ranks: dict[int, LeaderRanks] = {}
_next_check = 0.0
_lock = asyncio.Lock()


async def _load_ranks(db: asyncpg.Connection) -> dict[int, LeaderRanks]:
    rows = await db.fetch(
        """
        SELECT DISTINCT ON (brawler_id) brawler_id, rank_1, rank_10, rank_100, rank_200, recorded_at
        FROM prestige_borders
        WHERE date >= $1 AND recorded_at IS NOT NULL AND rank_1 IS NOT NULL
        ORDER BY brawler_id, date DESC
        """,
        datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=RANK_MAX_AGE_DAYS),
    )
    return {
        row["brawler_id"]: LeaderRanks(
            recorded_at=row["recorded_at"],
            ranks={rank: row[f"rank_{rank}"] for rank in GOAL_RANKS if row[f"rank_{rank}"] is not None},
        )
        for row in rows
    }


async def get_leader_ranks(db: asyncpg.Connection) -> dict[int, LeaderRanks]:
    """全キャラの世界ランキングの主な順位。プロセスごとに持ち、10分に1回だけ読み直す。失敗したときは前回の分を使う。"""
    global _ranks, _next_check
    if time.monotonic() < _next_check:
        return _ranks
    if _lock.locked() and _ranks:
        return _ranks  # ほかのリクエストが確認中
    async with _lock:
        if time.monotonic() < _next_check:
            return _ranks
        try:
            _ranks = await _load_ranks(db)
            _next_check = time.monotonic() + CHECK_INTERVAL_SEC
        except Exception as e:
            logger.warning(f"世界ランキングの主な順位の読み込みに失敗しました: {e}", exc_info=True)
            _next_check = time.monotonic() + RETRY_INTERVAL_SEC
        return _ranks


async def _load_mine(user: Any, brawler_id: int, db: asyncpg.Connection) -> dict[str, Any] | None:
    """メインアカウントの値。未ログイン・未登録と、所持キャラがまだ保存されていないアカウントは None。"""
    tag = getattr(user, "main_account", None)
    if not tag:
        return None
    try:
        row = await db.fetchrow(
            """
            SELECT (SELECT trophies FROM player_brawlers WHERE tag = $1 AND brawler_id = $2) AS trophies,
                   EXISTS(SELECT 1 FROM player_brawlers WHERE tag = $1) AS synced
            """,
            format_tag(tag),
            brawler_id,
        )
    except Exception as e:
        logger.warning(f"メインアカウントのトロフィーの取得に失敗しました (brawler_id={brawler_id}): {e}")
        return None
    if row is None or not row["synced"]:
        return None
    return {"owned": row["trophies"] is not None, "value": row["trophies"]}


async def build_trophy_goal(brawler_id: int, user: Any, db: asyncpg.Connection, *, with_ranks: bool = True) -> dict[str, Any] | None:
    """画面に出す目安。順位も上位%も出せないときは None。

    tops_state: ok ／ collecting（所持者が少ない・まだ集計にない）／ unavailable（集計がない・古い）
    """
    snapshot = await ratings.get_snapshot(db)
    now = datetime.datetime.now(datetime.timezone.utc)
    usable = snapshot is not None and now - snapshot.collected_at <= ratings.MAX_AGE and METRIC in ratings.rated_metrics()
    brawler = snapshot.brawlers.get(brawler_id) if usable else None
    floor = brawler.floor if brawler else None
    leaders = (await get_leader_ranks(db)).get(brawler_id) if with_ranks else None
    if not usable and leaders is None:
        return None

    mine = await _load_mine(user, brawler_id, db)
    if mine and mine["owned"] and floor is not None:
        mine["rating"] = ratings.rate_value(brawler, METRIC, mine["value"])

    tops = []
    if floor is not None:
        for percent in GOAL_PERCENTS:
            if percent < floor:
                continue
            target, grade = brawler.targets[METRIC][ratings.PERCENTS.index(percent)], grade_from_percent(percent)
            tops.append({
                "percent": f"{percent:g}%", "value": target, "grade": grade, "grade_class": grade_class(grade),
                "reached": bool(mine and mine["owned"] and mine["value"] >= target),
            })
    return {
        "brawler_id": brawler_id,
        "tops_state": "ok" if tops else "collecting" if usable else "unavailable",
        "tops": tops,
        "owners": brawler.owners if brawler else 0,
        "date": snapshot.date if usable else None,
        "ranks": [{"rank": rank, "value": value} for rank, value in leaders.ranks.items()] if leaders else [],
        "recorded_at": leaders.recorded_at.astimezone(_JST) if leaders else None,
        "mine": mine,
    }
