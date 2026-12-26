"""デイリーミッションの割り当て（docs/plans/mission_plan_2026-12-26.md 5章・10.4）。

- その日に初めて来たときに、その人の使い方から2つを選んで user_daily_missions に固定する。DB を読むのは1人1日1回。
- 選び方の計算は services/mission_catalog.py（DB に触らない）。
- 日は UTC の日付（日本時間の朝9時で切り替わる）。
"""
from __future__ import annotations

import datetime
import random
import time
from dataclasses import dataclass
from typing import Any

import asyncpg

from app.core.logger import logger
from app.services import mission_catalog as catalog

HISTORY_DAYS = 30  # user_daily_missions を残す日数
_LOOKBACK = datetime.timedelta(days=30)
_BOARD_TYPES = ["team", "friend", "club", "general", "theme"]
_RECRUIT_TYPES = ["team", "friend", "club", "general"]
_THEME_TYPES = ["theme", "brawler_guide"]
_BOARD_FEATURES = ("board_team", "board_friend", "board_club", "board_general", "board_theme", "theme_thread")
THEME_LIKES_MARGIN = 10  # いいねしていないテーマ掲示板がこれより少ない人には、テーマ掲示板のいいねを出さない
_THEME_COUNT_SECONDS = 3600


def mission_day(now: datetime.datetime | None = None) -> datetime.date:
    """デイリーミッションの日（UTC の日付）。"""
    return (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc).date()


@dataclass(frozen=True)
class Assigned:
    """その人に割り当てたミッション1つ。"""
    date: datetime.date
    slot: int
    key: str
    done_at: datetime.datetime | None = None
    claimed_at: datetime.datetime | None = None
    ref_id: int | None = None

    @property
    def mission(self) -> catalog.Mission | None:
        """一覧から消えた key なら None（表示も判定もしない）。"""
        return catalog.MISSIONS.get(self.key)


# [この部分は公開用リポジトリでは非公開にされています]
