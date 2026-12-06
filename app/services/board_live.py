"""掲示板の一覧のリアルタイム更新（B-118 段階2）。検討メモは docs/plans/board_ui_plan_2026-12-06.md の4章・10章。

配るのは投稿の ID・種類・数だけ。投稿の中身は、受け取った画面が今のフラグメント（ids=…）で取り直すので、
ブロック・絞り込み・参加条件の判定はサーバー側で効いたままになる（ここで配った ID が、そのまま一覧に出るとは限らない）。

チャネル（Redis の pub/sub。app/core/realtime.py がまとめて2秒ごとに送る）:
- board_live:{team|friend|club|general|theme} … その掲示板の一覧を見ている人
- board_live:u:{user_id} … 掲示板タブを見ているその人（通知のバッジ・通知の画面）

できごと（JSON）:
- {"e": "new", "id": 投稿ID}            投稿（なんでものリポストは "rp": 1。最新で一番上に来る）
- {"e": "del", "id": 投稿ID}            削除
- {"e": "upd", "id": 投稿ID}            チーム募集の終了・再開（カードを取り直す）
- {"e": "cnt", "id": 投稿ID, "k": "like" | "chat", "n": 数}
- {"e": "msg", "id": 投稿ID}            テーマ掲示板への発言（その掲示板が上へ移る）
- {"e": "noti"}                         自分あての通知が増えた
"""
from __future__ import annotations

import json

from app.core import cache as cache_module
from app.core.logger import logger

CHANNEL_PREFIX = "board_live:"
LIVE_BOARDS = frozenset({"team", "friend", "club", "general", "theme"})
# 投稿の種類 → 一覧の画面（テーマ掲示板は、キャラの掲示板・マップの掲示板・キャラの攻略をまとめて1つ）
_BOARD_OF_TYPE = {
    "team": "team",
    "friend": "friend",
    "club": "club",
    "general": "general",
    "theme": "theme",
    "brawler_guide": "theme",
}


def board_of(post_type: str | None) -> str | None:
    return _BOARD_OF_TYPE.get(post_type or "")


def channel(board: str) -> str:
    return f"{CHANNEL_PREFIX}{board}"


def user_channel(user_id: int) -> str:
    return f"{CHANNEL_PREFIX}u:{user_id}"


async def _publish(channel_name: str, event: dict) -> None:
    """配信する。失敗しても投稿などの操作は止めない（一覧は次の更新で追いつく）。"""
    redis = cache_module.redis_pool
    if redis is None:
        return
    try:
        await redis.publish(channel_name, json.dumps(event, separators=(",", ":")))
    except Exception as e:
        if cache_module.is_transient_redis_error(e):
            cache_module.log_transient_redis_warning(f"掲示板の一覧への配信に失敗しました ({channel_name}): {e}")
        else:
            logger.warning(f"掲示板の一覧への配信に失敗しました ({channel_name}): {e}")


async def _publish_post(post_type: str | None, event: dict) -> None:
    board = board_of(post_type)
    if board:
        await _publish(channel(board), event)


async def post_created(post_type: str | None, post_id: int) -> None:
    await _publish_post(post_type, {"e": "new", "id": int(post_id)})


async def post_reposted(post_id: int) -> None:
    await _publish(channel("general"), {"e": "new", "id": int(post_id), "rp": 1})


async def post_deleted(post_type: str | None, post_id: int) -> None:
    await _publish_post(post_type, {"e": "del", "id": int(post_id)})


async def post_updated(post_type: str | None, post_id: int) -> None:
    await _publish_post(post_type, {"e": "upd", "id": int(post_id)})


async def like_count_changed(post_type: str | None, post_id: int, count: int) -> None:
    await _publish_post(post_type, {"e": "cnt", "id": int(post_id), "k": "like", "n": int(count)})


async def chat_count_changed(post_type: str | None, post_id: int, count: int) -> None:
    await _publish_post(post_type, {"e": "cnt", "id": int(post_id), "k": "chat", "n": int(count)})


async def theme_message(post_type: str | None, post_id: int) -> None:
    if board_of(post_type) == "theme":
        await _publish(channel("theme"), {"e": "msg", "id": int(post_id)})


async def notification_added(user_id: int | None) -> None:
    if user_id:
        await _publish(user_channel(int(user_id)), {"e": "noti"})
