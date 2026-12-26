"""デイリーミッションの割り当て・達成・受け取り（docs/plans/mission_plan_2026-12-26.md 5章・10章）。

- 公開するまでは settings.MISSION_RENEWAL_ENABLED が False で、どの入口も何もしない。
- その日に初めて来たときに、その人の使い方から2つを選んで user_daily_missions に固定する。DB を読むのは1人1日1回。
- 選び方の計算は services/mission_catalog.py（DB に触らない）。
- 日は UTC の日付（日本時間の朝9時で切り替わる）。
- 今日の状態は Redis に持ち、ページの表示では DB を読まない。達成・受け取りで変わったら消す（次に読むときに作り直す）。
- 達成の入口は2つ。サーバーに届くもの（投稿・発言・いいね・リアクション・ボックスの開封）は record を、ページの表示・操作は
  js/mission_watch.js が complete_from_page を呼ぶ。達成しても自動では付与せず、アカウントタブで claim を呼んで受け取る。
"""
from __future__ import annotations

import datetime
import random
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any

import asyncpg

from app.core.cache import delete_cache, get_cache, set_cache
from app.core.config import settings
from app.core.logger import logger
from app.services import feature_usage, main_account_reward_service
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
