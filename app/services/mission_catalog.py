"""デイリーミッションの一覧と、その日に出す2つの選び方（docs/plans/mission_plan_2026-12-26.md 10章）。

- ミッションはこのファイルの MISSIONS だけで決まる。文言・行き先・達成の条件・出す条件・選出するか（enabled）をまとめて持つ。
- key は DB（user_daily_missions.mission）に残るので、公開した後は変えない・使い回さない。やめるときは消さずに enabled を False にする
  （その日すでに割り当てた人の達成・受け取りを続けられるようにするため）。
- このファイルは DB・Redis に触らない。割り当て・達成・受け取りは services/mission_service.py。
"""
from __future__ import annotations

import datetime
import random
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.services import feature_usage, hub_catalog

VIEW_SLOT = 1  # 見る
ACTION_SLOT = 2  # 使う・参加する
SLOTS = (VIEW_SLOT, ACTION_SLOT)
REWARD = 10


@dataclass(frozen=True)
class Mission:
    key: str
    slot: int
    group: str
    ja: str
    en: str
    route: str  # 押したときに開くページ（url_for の名前）。本垢・所属クラブのページは target で決める
    judge: str  # 達成の種類。view: ページを3秒表示 / operate: ページの中で操作 / result: 結果が出る・サーバーに届く
    feature: str | None = None  # 使った日の記録（feature_usage）の名前。どれくらい使っているかで出やすさを変える
    query: str = ""  # 行き先の URL に付けるクエリ
    target: str = "route"  # route / main_player / main_club / giveaway / home_search
    sub: tuple[str, str] | None = None  # サブ説明（日・英）
    goal: int = 1  # 達成に要る回数（いいね5件など）。2以上なら進み具合を出す
    hub_item: str | None = None  # 統計データ・ツールタブのカード。NEW・リニューアルのバッジの間は優先して出す
    weight: float = 1.0
    needs: frozenset[str] = field(default_factory=frozenset)  # 出す条件（Context.flags に全部あるときだけ）
    enabled: bool = True


# [この部分は公開用リポジトリでは非公開にされています]
