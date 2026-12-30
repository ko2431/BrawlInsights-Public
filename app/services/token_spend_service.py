"""期間限定の「トークンを使って獲得」（docs/plans/mission_plan_2026-12-26.md 6章・13章）。

- 管理画面（/admin/token-spend）で決めた期間に、対象の消費の累計が段階に届くと、段階ごとに報酬を受け取れる。
- 累計は、トークンを減らすのと同じトランザクションで足す（User.spend_tokens と、ミニゲームの参加）。期間外は何も書かない。
- 期間は重ならない（次の開始は、前の受け取りの期限の後）。画面に出すのは1つだけ。
- 受け取りの期限は、終了の翌日の終わりまで（日は UTC の日付。日本時間の朝9時で切り替わる）。
- 報酬は各段階につき、同じタグを登録しているアカウントで1回だけ。消費の累計はアカウントごと。
"""
from __future__ import annotations

import datetime
import time
from dataclasses import dataclass
from typing import Any

import asyncpg

from app.core.logger import logger
from app.services import main_account_reward_service, mission_service, stats_collector

REWARD = 10
STEPS = (30, 100, 200)  # 段階ごとの、累計の消費トークン
DEFAULT_DAYS = 3
# 数える消費（MS23）。token.out の理由（stats_registry.TOKEN_REASONS）で決める。エリクサー・チケットで払った分は入らない
COUNTED = frozenset({
    "giveaway_entry", "minigame_play", "auto_track", "battle_log_retention",
    "bookmark_slot", "history_slot", "club_bookmark_slot", "club_history_slot",
})
TODO, DONE, CLAIMED, BLOCKED = mission_service.TODO, mission_service.DONE, mission_service.CLAIMED, mission_service.BLOCKED
_UTC = datetime.timezone.utc
_DAY = datetime.timedelta(days=1)


def _now() -> datetime.datetime:
    return datetime.datetime.now(_UTC)


def deadline_of(ends_at: datetime.datetime) -> datetime.datetime:
    """受け取りの期限。最後の日（UTC の日付）の翌日の終わり。"""
    last = (ends_at.astimezone(_UTC) - datetime.timedelta(microseconds=1)).date()
    return datetime.datetime.combine(last + 2 * _DAY, datetime.time(), _UTC)


@dataclass(frozen=True)
class Event:
    id: int
    starts_at: datetime.datetime
    ends_at: datetime.datetime

    @property
    def deadline(self) -> datetime.datetime:
        return deadline_of(self.ends_at)

    def is_live(self, now: datetime.datetime | None = None) -> bool:
        return self.starts_at <= (now or _now()) < self.ends_at


@dataclass(frozen=True)
class Step:
    no: int  # 1〜3
    need: int
    status: str


@dataclass(frozen=True)
class Progress:
    event: Event
    spent: int
    steps: tuple[Step, ...]

    @property
    def claimable(self) -> int:
        return sum(s.status == DONE for s in self.steps)


# [この部分は公開用リポジトリでは非公開にされています]
