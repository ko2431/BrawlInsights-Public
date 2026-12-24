"""キャラクターごとの評価（同じキャラの所持者の中での上位%）と、各種データ分布ページのデータ。

日次の集計が保存した目標値（brawler_distribution_latest）と人数（brawler_distribution_daily）を読むだけで、集計はしない。
評価の決め方・画面の決定は docs/plans/brawler_distribution_plan_2026-12-21.md の4章・12章。
"""
from __future__ import annotations

import asyncio
import datetime
import math
import time
from array import array
from dataclasses import dataclass, field
from typing import Any

import asyncpg

from app.core.config import settings
from app.core.logger import logger
from app.services.rating_service import (
    RATING_GRADE_RANGES,
    _value_to_top_percent,
    build_percent_steps,
    format_percent_display,
    grade_class,
    grade_from_percent,
)

# 評価を付ける指標（表示順）。player_brawlers の列名と同じ
RATED_METRICS = ("highest_trophies", "trophies", "max_win_streak")
# 分布ページの指標（表示順）
DIST_METRICS = RATED_METRICS + ("power", "prestige_level")
DEFAULT_METRIC = "highest_trophies"
DEFAULT_BRAWLER_ID = 16000000

# 所持者がこれより少ないキャラは「集計中」とする
MIN_OWNERS = 1_000
# 表示する上位%の下限。10人に相当する割合より細かくは出さない
PERCENT_FLOORS = ((100_000, 0.01), (10_000, 0.1), (MIN_OWNERS, 1.0))
# 集計がこれより古いときは、プロフィールの評価を出さない（分布ページは集計日を添えて出す）
MAX_AGE = datetime.timedelta(hours=72)

CHECK_INTERVAL_SEC = 300  # 新しい集計があるかを確認する間隔
RETRY_INTERVAL_SEC = 60  # 読み込みに失敗したときの間隔

PERCENTS = build_percent_steps()
# 等級ごとの上位%の上限（SS から順）
GRADES = [(grade, max_percent) for grade, _, max_percent in RATING_GRADE_RANGES]
_GRADE_INDEX = [PERCENTS.index(max_percent) for _, max_percent in GRADES]


@dataclass
class BrawlerTargets:
    owners: int
    targets: dict[str, array]  # 指標 → PERCENTS の順の目標値

    @property
    def floor(self) -> float | None:
        """表示する上位%の下限。所持者が足りなければ None（集計中）。"""
        return next((percent for owners, percent in PERCENT_FLOORS if self.owners >= owners), None)


@dataclass
class Snapshot:
    """1回分の集計結果。プロセスごとに持ち、次の集計に変わるまで使い回す。"""
    collected_at: datetime.datetime
    date: datetime.date
    brawlers: dict[int, BrawlerTargets]
    details: dict[int, dict[str, Any]] = field(default_factory=dict)  # 分布ページのデータ（開かれたキャラだけ）


_snapshot: Snapshot | None = None
_next_check = 0.0
_lock = asyncio.Lock()


def rated_metrics() -> tuple[str, ...]:
    """評価を出す指標。シーズンリセットが復活したときなどは、現在トロフィーだけを外せる。"""
    if settings.BRAWLER_CURRENT_RATING_ENABLED:
        return RATED_METRICS
    return tuple(metric for metric in RATED_METRICS if metric != "trophies")


def dist_metrics() -> tuple[str, ...]:
    rated = rated_metrics()
    return tuple(metric for metric in DIST_METRICS if metric in rated or metric not in RATED_METRICS)


async def _load_snapshot(db: asyncpg.Connection) -> Snapshot | None:
    rows = await db.fetch(
        """
        SELECT brawler_id, date, collected_at, owners,
               highest_trophies_targets, trophies_targets, max_win_streak_targets
        FROM brawler_distribution_latest
        """
    )
    if not rows:
        return None
    return Snapshot(
        collected_at=rows[0]["collected_at"],
        date=rows[0]["date"],
        brawlers={
            row["brawler_id"]: BrawlerTargets(
                owners=row["owners"],
                targets={metric: array("i", row[f"{metric}_targets"]) for metric in RATED_METRICS},
            )
            for row in rows
        },
    )


async def get_snapshot(db: asyncpg.Connection) -> Snapshot | None:
    """最新の集計結果。5分に1回だけ集計時刻を確認し、変わっていれば読み直す。失敗したときは前回の分を使う。"""
    global _snapshot, _next_check
    if time.monotonic() < _next_check:
        return _snapshot
    if _lock.locked() and _snapshot is not None:
        return _snapshot  # ほかのリクエストが確認中
    async with _lock:
        if time.monotonic() < _next_check:
            return _snapshot
        try:
            collected_at = await db.fetchval("SELECT max(collected_at) FROM brawler_distribution_latest")
            if collected_at is None:
                _snapshot = None
            elif _snapshot is None or _snapshot.collected_at != collected_at:
                _snapshot = await _load_snapshot(db)
            _next_check = time.monotonic() + CHECK_INTERVAL_SEC
        except Exception as e:
            logger.warning(f"キャラクター分布の読み込みに失敗しました: {e}", exc_info=True)
            _next_check = time.monotonic() + RETRY_INTERVAL_SEC
        return _snapshot


# ---------- 評価 ----------
def _percent(targets: array, value: int, floor: float) -> float | None:
    """値 → 上位%。0 以下は評価しない。"""
    if value <= 0:
        return None
    return max(_value_to_top_percent(value, targets, PERCENTS), floor)


def _next_grade(targets: array, value: int, percent: float | None, floor: float) -> tuple[str, int] | None:
    """次の等級と、そこまでの差。同じ値で上の等級まで届くときは、実際に付く等級を返す。"""
    current = len(GRADES) if percent is None else next(i for i, (_, limit) in enumerate(GRADES) if percent <= limit)
    for i in range(current - 1, -1, -1):
        if GRADES[i][1] < floor:
            return None
        target = targets[_GRADE_INDEX[i]]
        if target > value:
            return grade_from_percent(_percent(targets, target, floor)), target - value
    return None


def rate_value(brawler: BrawlerTargets, metric: str, value: int | None) -> dict[str, Any]:
    value = value or 0
    targets, floor = brawler.targets[metric], brawler.floor
    percent = _percent(targets, value, floor)
    grade = grade_from_percent(percent)
    upcoming = _next_grade(targets, value, percent, floor)
    return {
        "value": value,
        "grade": grade,
        "grade_class": grade_class(grade),
        "percent": percent,
        "percent_display": format_percent_display(percent) if percent is not None else "-",
        "next_grade": upcoming[0] if upcoming else None,
        "next_diff": upcoming[1] if upcoming else None,
        # 評価順の並び（小さいほど上）。評価なし・集計中は最後
        "order": round(percent * 100) if percent is not None else 10_001,
    }


async def build_profile_ratings(brawlers: list[Any], db: asyncpg.Connection) -> dict[str, Any] | None:
    """プロフィールのキャラ一覧に出す評価。使える集計がなければ None（評価の欄ごと出さない）。

    brawlers: {キャラID: {指標: rate_value()}}。集計中のキャラは None。
    """
    snapshot = await get_snapshot(db)
    if snapshot is None:
        return None
    if datetime.datetime.now(datetime.timezone.utc) - snapshot.collected_at > MAX_AGE:
        return None
    metrics = rated_metrics()
    ratings: dict[int, dict[str, Any] | None] = {}
    for brawler in brawlers:
        found = snapshot.brawlers.get(brawler.id)
        ratings[brawler.id] = (
            {metric: rate_value(found, metric, getattr(brawler, metric)) for metric in metrics}
            if found and found.floor is not None else None
        )
    return {"metrics": metrics, "brawlers": ratings}


def rating_order(ratings: dict[str, Any], metric: str):
    """評価順の sorted() のキー。上位%が同じなら値の大きい順、さらに同じならキャラIDの順。"""
    def key(brawler: Any) -> tuple[int, int, int]:
        rating = ratings["brawlers"].get(brawler.id)
        return (rating[metric]["order"] if rating else 10_002, -(getattr(brawler, metric) or 0), brawler.id)
    return key


# ---------- 分布ページ ----------
def _bins(counts: list[int], step: int, end: int) -> list[int]:
    """グラフの棒の高さ（0〜1000）。0 や区切りの値の山で他がつぶれないよう平方根にする。人数そのものは渡さない。"""
    sums = [math.sqrt(sum(counts[start:start + step])) for start in range(0, end, step)]
    peak = max(sums, default=0) or 1
    return [round(value / peak * 1000) for value in sums]


def _target(brawler: BrawlerTargets, metric: str, percent: float) -> int:
    return brawler.targets[metric][PERCENTS.index(max(percent, brawler.floor))]


def build_detail(brawler_id: int, brawler: BrawlerTargets, row: Any, date: datetime.date) -> dict[str, Any]:
    """分布ページで1キャラを表示するためのデータ。"""
    detail: dict[str, Any] = {"id": brawler_id, "owners": brawler.owners, "date": date.isoformat(), "floor": brawler.floor}
    if brawler.floor is None:
        return detail
    metrics: dict[str, Any] = {}
    for metric in rated_metrics():
        if metric == "max_win_streak":
            step, end = 1, max(30, _target(brawler, metric, 0.4))
        else:
            step, end = 50, max(1_000, math.ceil(_target(brawler, metric, 0.05) / 250) * 250)
        metrics[metric] = {
            "targets": list(brawler.targets[metric]),
            "step": step,
            "end": end,
            "bins": _bins(row[f"{metric}_counts"], step, end),
        }
    detail["metrics"] = metrics

    # パワーは 1〜11（上限が上がれば増える）、トップランカーは 0・1・2・3以上 の割合（%）
    power = list(row["power_counts"][1:])
    power += [0] * (11 - len(power))
    prestige = list(row["prestige_level_counts"][:3])
    prestige += [0] * (3 - len(prestige))
    prestige.append(brawler.owners - sum(prestige))
    detail["power"] = [round(n / brawler.owners * 100, 3) for n in power]
    detail["prestige_level"] = [round(n / brawler.owners * 100, 3) for n in prestige]
    return detail


async def get_brawler_detail(brawler_id: int, db: asyncpg.Connection) -> dict[str, Any] | None:
    """分布ページのデータ。まだ集計にないキャラは所持者0人の「集計中」、集計自体がなければ None。"""
    snapshot = await get_snapshot(db)
    if snapshot is None:
        return None
    if brawler_id in snapshot.details:
        return snapshot.details[brawler_id]
    brawler = snapshot.brawlers.get(brawler_id)
    if brawler is None:
        return {"id": brawler_id, "owners": 0, "date": snapshot.date.isoformat(), "floor": None}
    row = await db.fetchrow(
        """
        SELECT trophies_counts, highest_trophies_counts, max_win_streak_counts, power_counts, prestige_level_counts
        FROM brawler_distribution_daily
        WHERE brawler_id = $1 AND date = $2
        """,
        brawler_id,
        snapshot.date,
    )
    if row is None:
        return None
    detail = build_detail(brawler_id, brawler, row, snapshot.date)
    snapshot.details[brawler_id] = detail
    return detail


def player_values(player: Any) -> dict[int, list[int]]:
    """分布ページの「自分の値」。キャラID → DIST_METRICS の順の値。"""
    return {
        brawler.id: [getattr(brawler, metric) or 0 for metric in DIST_METRICS]
        for brawler in (getattr(player, "brawlers", None) or [])
    }
