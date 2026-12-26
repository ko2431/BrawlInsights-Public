import asyncpg
import datetime
import json
from fastapi import APIRouter, Request, HTTPException, Depends, Query, WebSocket, WebSocketDisconnect, status
from fastapi.responses import JSONResponse, RedirectResponse, Response
from starlette.websockets import WebSocketState
from pydantic import BaseModel, Field

from app.core.templating import censor_filter
from app.db.db import get_shared_db, get_db_connection_for_bg_task
from app.db import db as db_module
from app.core.logger import logger
from app.core.text_search import GeneralBoardSearch, parse_general_board_search
from app.core.templating import templates
from app.core import cache as cache_module
from app.core.realtime import hub as realtime_hub
from app.services.brawl_service import Player, get_player, get_player_from_db, get_player_name, get_brawler
from app.services.user_service import User, get_user, get_blocked_ids, create_user_block, delete_user_block, try_progress_tutorial_board
from app.services.board_campaign_service import touch_user as touch_board_campaign_user
from app.services.board_service import get_post, get_posts, get_trending_general_posts, get_messages, get_reactions, check_post_permitted, check_invitation_link, create_post, get_last_post, create_report, create_message, get_message, add_reaction, Reaction, get_player_icon_from_db, get_general_post_vote_summary, toggle_general_post_up_vote, attach_reply_to_previews, TEAM_POST_CLOSE_COOLDOWN_SECONDS, get_theme_board_posts, is_theme_post_type, get_or_create_theme_map_post, get_theme_brawler_board_colors, resolve_theme_map_display, invalidate_theme_board_posts_cache, get_theme_brawler_index_json, get_or_create_theme_brawler_post, THEME_CATEGORY_MAP, resolve_board_mentions, get_cached_board_mention_candidates, GENERAL_TOURNAMENT_CATEGORY, Post, get_message_count
from app.services.tournament_service import board_link_for_post, board_link_targets
from app.services.board_repost_service import PostRepostError, get_general_post_repost_states, repost_general_post
from app.services.notification_service import (
    NOTIFICATION_PAGE_SIZE,
    VALID_NOTIFICATION_FILTERS,
    BRAWLER_GUIDE_PARTICIPATED_THREAD_NOTIFICATION_LIMIT,
    create_message_notifications,
    create_token_gift_notification,
    VALID_THREAD_NOTIFICATION_MODES,
    THREAD_NOTIFICATION_MODE_OFF,
    empty_board_notification_context,
    get_board_notification_context,
    get_notification_settings,
    get_notifications_for_display,
    get_thread_notification_state,
    handle_message_reaction_notification,
    handle_post_like_notification,
    keep_reaction_notification_on_remove,
    mark_all_notifications_as_read,
    mark_thread_notifications_as_read,
    set_thread_notification_mode,
    set_thread_viewing,
)
from app.services.token_gift_service import (
    TOKEN_GIFT_COMMENT_MAX_LENGTH,
    TOKEN_GIFT_MESSAGE_TYPE,
    TOKEN_GIFT_OPTIONS,
    TOKEN_GIFT_TIER_BY_AMOUNT,
    TokenGiftError,
    attach_token_gift_payloads,
    create_token_gift,
    delete_token_gift_comment,
    format_token_amount,
    get_remaining_give_count,
    validate_token_gift,
)
from app.utils.utils import get_icon_path, get_remote_ip
from app.services.all_maps_service import build_map_board_index_json
from app.services.map_mode_catalog import ensure_catalog
from app.services import board_live, feature_usage, live_notify, mission_service, reaction_rules
from app.exceptions.custom_exceptions import BrawlStarsAPIError, DataBaseError


# なんでも掲示板で、リンクを開くボタンを出すカテゴリー（general_post_cards.html の link_categories と同じ）
GENERAL_LINK_CATEGORIES = frozenset({"brawl_info", "x", "discord", "youtube", "tiktok"})

router = APIRouter(
    prefix="/{lang}/boards",
    tags=["Boards"]
)

CHAT_MESSAGES_INITIAL_LOAD = 100
CHAT_MESSAGES_OLDER_LOAD = 200


#* /---*---*---*---*---*---*---*---*/
#* ヘルパー関数
#* /---*---*---*---*---*---*---*---*/
async def _append_board_notification_context(
    context: dict,
    db: asyncpg.Connection,
    user: User | None,
) -> None:
    # ミドルウェアで注入済みなら再取得しない（全ページ共通のナビバッジ用）
    request = context.get("request")
    if request is not None:
        existing = getattr(request.state, "board_notification_context", None)
        if isinstance(existing, dict):
            context.update(existing)
            return

    if not user:
        context.update(empty_board_notification_context())
        return
    context.update(await get_board_notification_context(
        db,
        user.id,
        unacked_penalty_count=getattr(user, "unacked_penalty_count", 0),
    ))


async def _attach_fragment_notification_badge(
    context: dict,
    db: asyncpg.Connection,
    user: User | None,
    *,
    page: int,
) -> None:
    """投稿 fragment（page=1）に通知バッジ情報を載せる。

    ミドルウェアは /fragment をバッジ取得から除外しているため、既存の DB 接続を再利用する。
    コンテキストプロセッサが show_notification_badge を空で上書きするので、別キーを使う。
    """
    if page > 1:
        return

    badge = empty_board_notification_context()
    if user:
        try:
            badge = await get_board_notification_context(
                db,
                user.id,
                unacked_penalty_count=getattr(user, "unacked_penalty_count", 0),
            )
        except Exception as e:
            logger.error(
                f"掲示板フラグメントの通知バッジ取得中にエラーが発生しました (user={user.name}): {e}",
                exc_info=True,
            )

    context["fragment_show_notification_badge"] = bool(badge.get("show_notification_badge"))
    context["fragment_notification_badge_text"] = badge.get("notification_badge_text") or ""


async def _mark_thread_notifications_read(
    request: Request,
    db: asyncpg.Connection,
    user: User,
    thread_id: int,
) -> None:
    """スレッドを開いたときに、そのスレッドの通知を既読にしてバッジを減らす。

    ミドルウェアで数えた掲示板の未読（警告を除く）がなければ何もしない（ほとんどの閲覧はここで終わる）。
    バッジをオフにしている人も未読は数えていないので、ここで終わる。
    """
    badge = getattr(request.state, "board_notification_context", None) or {}
    penalty_count = max(0, int(getattr(user, "unacked_penalty_count", 0) or 0))
    if int(badge.get("unread_badge_count") or 0) <= penalty_count:
        return
    try:
        settings = await get_notification_settings(db, user.id)
        if await mark_thread_notifications_as_read(db, user.id, thread_id, settings.get("notifications_last_read_at")):
            request.state.board_notification_context = await get_board_notification_context(
                db,
                user.id,
                unacked_penalty_count=penalty_count,
            )
    except DataBaseError as e:
        logger.error(f"スレッド通知の既読処理中にDBエラーが発生しました (user_id={user.id}, thread_id={thread_id}): {e}", exc_info=True)


def get_ip(request: Request) -> str:
    return get_remote_ip(request)


async def _find_chat_focus_fallback(
    db: asyncpg.Connection,
    *,
    thread_id: int,
    deleted_message_id: int,
    blocked_user_ids: list[int],
) -> tuple[int | None, str]:
    """開こうとしたメッセージが削除済みのとき、代わりに示す直前（なければ直後）のメッセージと、その向き。

    表示されないメッセージ（削除済み・ブロックしたユーザーのもの）は選ばない（_should_omit_chat_message と同じ条件）。
    """
    visible = (
        "thread_id = $1 AND is_deleted = FALSE "
        "AND (user_id IS NULL OR NOT (user_id = ANY($3::int[])) OR message_type = $4)"
    )
    args = (thread_id, deleted_message_id, blocked_user_ids, TOKEN_GIFT_MESSAGE_TYPE)
    try:
        before_id = await db.fetchval(
            f"SELECT id FROM messages WHERE {visible} AND id < $2 ORDER BY id DESC LIMIT 1", *args,
        )
        if before_id:
            return before_id, "before"
        after_id = await db.fetchval(
            f"SELECT id FROM messages WHERE {visible} AND id > $2 ORDER BY id ASC LIMIT 1", *args,
        )
    except asyncpg.PostgresError as e:
        logger.warning(f"削除済みメッセージの代替フォーカス先取得に失敗しました (thread_id={thread_id}): {e}")
        return None, "none"
    if after_id:
        return after_id, "after"
    return None, "none"


def _should_omit_chat_message(message, blocked_user_ids: list[int]) -> bool:
    if message.is_deleted:
        return True
    if getattr(message, "message_type", None) == TOKEN_GIFT_MESSAGE_TYPE:
        return False
    return message.user_id in blocked_user_ids


async def _payload_item_for_chat_message(db: asyncpg.Connection, message) -> dict:
    reactions, _ = await get_reactions(db, per_page=1000, message_id=message.id)
    return {"data": _censor_message_dict(message.to_dict()), "reactions": reactions}


async def _fetch_chat_messages_payload(
    db: asyncpg.Connection,
    *,
    thread_id: int,
    blocked_user_ids: list[int],
    before_message_id: int | None = None,
    after_message_id: int | None = None,
    from_oldest: bool = False,
    per_page: int = CHAT_MESSAGES_OLDER_LOAD,
) -> tuple[list[dict], bool, bool]:
    """チャット表示用のメッセージとリアクションを取得する。

    Returns:
        payload, has_more_older, has_more_newer
    """
    fetch_kwargs: dict = {
        "db": db,
        "per_page": per_page,
        "thread_id": thread_id,
    }
    if before_message_id is not None:
        fetch_kwargs["before_message_id"] = before_message_id
    if after_message_id is not None:
        fetch_kwargs["after_message_id"] = after_message_id
    if from_oldest:
        fetch_kwargs["from_oldest"] = True

    messages_data, _ = await get_messages(**fetch_kwargs)
    # get_messages は常に新しい順で返すため、表示用に古い→新しいへ反転
    messages_data.reverse()

    await attach_reply_to_previews(db, messages_data)
    await attach_token_gift_payloads(db, messages_data)

    payload: list[dict] = []
    for message in messages_data:
        if _should_omit_chat_message(message, blocked_user_ids):
            continue
        payload.append(await _payload_item_for_chat_message(db, message))

    has_more_older = False
    has_more_newer = False
    if messages_data:
        oldest_id = messages_data[0].id
        newest_id = messages_data[-1].id
        older_exists = await db.fetchrow(
            "SELECT 1 FROM messages WHERE thread_id = $1 AND is_deleted = FALSE AND id < $2 LIMIT 1",
            thread_id,
            oldest_id,
        )
        newer_exists = await db.fetchrow(
            "SELECT 1 FROM messages WHERE thread_id = $1 AND is_deleted = FALSE AND id > $2 LIMIT 1",
            thread_id,
            newest_id,
        )
        has_more_older = older_exists is not None
        has_more_newer = newer_exists is not None

    return payload, has_more_older, has_more_newer


def _censor_message_dict(message_dict: dict) -> dict:
    message_dict["message"] = censor_filter(message_dict.get("message") or "")
    reply_to = message_dict.get("reply_to")
    if reply_to and not reply_to.get("is_deleted") and reply_to.get("message") is not None:
        reply_to = dict(reply_to)
        reply_to["message"] = censor_filter(reply_to["message"])
        message_dict["reply_to"] = reply_to
    if message_dict.get("message_type") == TOKEN_GIFT_MESSAGE_TYPE:
        message_dict.pop("user_ip", None)
    return message_dict


async def _fetch_chat_messages_around(
    db: asyncpg.Connection,
    *,
    thread_id: int,
    blocked_user_ids: list[int],
    around_message_id: int,
    per_page: int = CHAT_MESSAGES_INITIAL_LOAD,
) -> tuple[list[dict], bool, bool]:
    """指定メッセージを中心にしたウィンドウを取得する。"""
    half = max(per_page // 2, 1)

    older_desc, _ = await get_messages(
        db,
        per_page=half,
        thread_id=thread_id,
        before_message_id=around_message_id,
    )
    older_asc = list(reversed(older_desc))

    focus = await get_message(db, around_message_id, include_deleted_message=True)
    focus_list = []
    if focus and focus.thread_id == thread_id and not focus.is_deleted and focus.user_id not in blocked_user_ids:
        focus_list = [focus]
    elif focus and focus.thread_id == thread_id and not focus.is_deleted:
        # ブロックユーザーのメッセージでも、周辺ウィンドウ自体は返す（フォーカス対象はスキップされうる）
        focus_list = [focus]

    newer_desc, _ = await get_messages(
        db,
        per_page=max(per_page - len(older_asc) - 1, 1),
        thread_id=thread_id,
        after_message_id=around_message_id,
    )
    newer_asc = list(reversed(newer_desc))

    messages_data = older_asc + focus_list + newer_asc
    # 重複除去（念のため）
    seen: set[int] = set()
    unique_messages = []
    for message in messages_data:
        if message.id in seen:
            continue
        seen.add(message.id)
        unique_messages.append(message)
    messages_data = unique_messages

    await attach_reply_to_previews(db, messages_data)
    await attach_token_gift_payloads(db, messages_data)

    payload: list[dict] = []
    for message in messages_data:
        if _should_omit_chat_message(message, blocked_user_ids):
            continue
        payload.append(await _payload_item_for_chat_message(db, message))

    has_more_older = False
    has_more_newer = False
    if messages_data:
        oldest_id = messages_data[0].id
        newest_id = messages_data[-1].id
        older_exists = await db.fetchrow(
            "SELECT 1 FROM messages WHERE thread_id = $1 AND is_deleted = FALSE AND id < $2 LIMIT 1",
            thread_id,
            oldest_id,
        )
        newer_exists = await db.fetchrow(
            "SELECT 1 FROM messages WHERE thread_id = $1 AND is_deleted = FALSE AND id > $2 LIMIT 1",
            thread_id,
            newest_id,
        )
        has_more_older = older_exists is not None
        has_more_newer = newer_exists is not None

    return payload, has_more_older, has_more_newer


BOARD_POST_LIMIT_QUERY = Query(60, ge=1, le=100, description="1回あたりの投稿表示数")
BOARD_PAGE_QUERY = Query(1, ge=1, description="取得ページ")
# 「さらに表示」で、表示しているいちばん古い投稿の ID。これより古いものだけを返す（話題・テーマ・通知はページ番号のまま）
BOARD_BEFORE_ID_QUERY = Query(None, ge=1, description="この投稿より古いものだけを取得する")
# 一覧のリアルタイム更新（board_live.js）。届いた投稿 ID だけ・画面に戻ったときは表示中のいちばん新しい投稿より新しいものだけを、
# 今の絞り込みのままカードにして返す（「さらに表示」と同じ形。ボタンは付けない）
BOARD_LIVE_IDS_QUERY = Query(None, max_length=400, description="この投稿IDのうち、条件に合うものだけを取得する（カンマ区切り）")
BOARD_AFTER_ID_QUERY = Query(None, ge=1, description="この投稿より新しいものだけを取得する")
# before_id / after_id の投稿を画面に出したときの並びの時刻（'2026-12-07 10:00:00Z'。基準の投稿がその後リポストされても区切りがずれない）
BOARD_BEFORE_AT_QUERY = Query(None, max_length=40, description="before_id の投稿を表示したときの並びの時刻")
BOARD_AFTER_AT_QUERY = Query(None, max_length=40, description="after_id の投稿を表示したときの並びの時刻")
BOARD_LIVE_MAX_IDS = 20
BOARD_LIVE_AFTER_LIMIT = 20


def _parse_board_cursor_at(value: str | None) -> datetime.datetime | None:
    """'2026-12-07 10:00:00Z' などを UTC の日時にする（読めなければ None。区切りは DB の今の時刻で決める）。"""
    if not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def _board_live_ids(ids: str | None) -> list[int] | None:
    """ids=1,2,3 を数の並びにする（重複・不正な値は除き、BOARD_LIVE_MAX_IDS まで）。指定がなければ None。"""
    if ids is None:
        return None
    result: list[int] = []
    for part in ids.split(","):
        part = part.strip()
        if part.isdigit() and 0 < int(part) < 2**31 and int(part) not in result:
            result.append(int(part))
        if len(result) >= BOARD_LIVE_MAX_IDS:
            break
    # 並びをそろえる（同時に届いた投稿で、人によって順番が違っても get_posts のキャッシュを分け合えるように）
    return sorted(result)


def _board_live_finish(response, *, after_id: int | None, total: int, fetched: int):
    """画面に戻ったときの取り直しで、新しいものが上限より多ければ知らせる（画面は一覧ごと取り直す）。"""
    if after_id and total > fetched:
        response.headers["X-Board-Live-More"] = "1"
    return response


def _board_has_more(page: int, limit: int, fetched_count: int, total: int, *, after_cursor: bool = False) -> bool:
    if fetched_count <= 0:
        return False
    # before_id で取ったときの total は、その投稿より後ろの件数
    if after_cursor:
        return fetched_count < total
    return (page - 1) * limit + fetched_count < total


def _board_pagination_context(page: int, limit: int, fetched_count: int, total: int, *, after_cursor: bool = False) -> dict:
    return {
        "page": page,
        "has_more": _board_has_more(page, limit, fetched_count, total, after_cursor=after_cursor),
        "total_posts": total,
        "append_mode": page > 1,
    }


async def _publish_board_live_chat(db: asyncpg.Connection, post_type: str | None, thread_id: int, *, new_message: bool) -> None:
    """チャットのメッセージが増減したとき、一覧を見ている人のコメントの数を合わせる（テーマ掲示板は発言のあった掲示板が上へ移る）。"""
    if not board_live.board_of(post_type):
        return
    try:
        count = await get_message_count(db, thread_id)
    except Exception as e:
        logger.debug(f"一覧のコメント数の配信を省きました (thread: {thread_id}): {e}")
        return
    await board_live.chat_count_changed(post_type, thread_id, count)
    if new_message:
        await board_live.theme_message(post_type, thread_id)


#* /---*---*---*---*---*---*---*---*/
#* WebSocket接続管理
#* /---*---*---*---*---*---*---*---*/
class ConnectionManager:
    """チャットスレッドの WebSocket。配信は Redis のチャネル chat_{thread_id}。

    購読はプロセスごとに1本にまとめている（app/core/realtime.py）。以前は接続ごとに Redis の購読を1本ずつ持っていた。
    """

    @staticmethod
    def channel(thread_id: int) -> str:
        return f"chat_{thread_id}"

    async def connect(self, websocket: WebSocket, thread_id: int):
        """クライアントを接続し、スレッドのチャネルの配信を受け取るようにする"""
        if websocket.client_state == WebSocketState.CONNECTING:
            await websocket.accept()
        await realtime_hub.join(websocket, self.channel(thread_id))

    async def disconnect(self, websocket: WebSocket, thread_id: int):
        """クライアントを切断し、配信の受け取りをやめる"""
        await realtime_hub.leave(websocket)

    async def broadcast(self, thread_id: int, message: dict):
        """メッセージをRedisチャネルに発行(Publish)する"""
        # cache_module.redis_pool を参照
        if cache_module.redis_pool is None:
            logger.error("Redis接続が利用できないためブロードキャストをスキップします")
            return
        try:
            await cache_module.redis_pool.publish(self.channel(thread_id), json.dumps(message))
        except Exception as e:
            if cache_module.is_transient_redis_error(e):
                cache_module.log_transient_redis_warning(f"チャットの配信に失敗しました (thread_id={thread_id}): {e}")
            else:
                logger.error(f"チャットの配信に失敗しました (thread_id={thread_id}): {e}", exc_info=True)

manager = ConnectionManager()


#* /---*---*---*---*---*---*---*---*/
#* Pydanticモデルの定義
#* /---*---*---*---*---*---*---*---*/
class LinkParseRequest(BaseModel):
    text: str
    type: str

class PostCreateRequest(BaseModel):
    type: str
    host_player_tag: str | None = None
    host_club_tag: str | None = None
    link: str | None = None
    comment: str | None = None
    region: str | None = None
    conditions_application_type: str = Field(default="and")
    chat_permission_level: int = Field(default=30)  # 受け取るがサーバー側で上書きするため未使用
    category: str | None = None
    mode: str | None = None
    hashtags: list[str] = Field(default_factory=list)
    custom_settings: dict = Field(default_factory=dict)
    permitted_ids: list[int] = Field(default_factory=list)
    prohibited_ids: list[int] = Field(default_factory=list)
    required_highest_trophies: int | None = None
    required_current_trophies: int | None = None
    required_ranked_highest_rank: int | None = None
    required_ranked_current_rank: int | None = None
    required_ranked_highest_score: int | None = None
    required_ranked_current_score: int | None = None
    required_solo_pl_rank: int | None = None
    required_max_power_brawlers: int | None = None
    required_prestige: int | None = None
    other_conditions: dict = Field(default_factory=dict)
    is_later_recruitment: bool = False
    
class ReportCreateRequest(BaseModel):
    category: str
    text: str | None = None

class MessageCreateRequest(BaseModel):
    message: str
    reply_to_message_id: int | None = None

class ThreadNotificationSettingRequest(BaseModel):
    mode: str

class TokenGiftCreateRequest(BaseModel):
    recipient_user_id: int
    amount: int
    comment: str | None = Field(default=None, max_length=TOKEN_GIFT_COMMENT_MAX_LENGTH)

class ReactionCreateRequest(BaseModel):
    emoji: str

class UserManageRequest(BaseModel):
    user_id: int


class GoodToggleResponse(BaseModel):
    success: bool
    up_vote_count: int
    is_up_voted_by_current_user: bool


#* /---*---*---*---*---*---*---*---*/
#* チーム募集タブ
#* /---*---*---*---*---*---*---*---*/
TEAM_BOARD_CATEGORIES = frozenset({"all", "trophy", "ranked", "friendly", "event"})


TEAM_BOARD_RECRUIT_KINDS = frozenset({"all", "instant", "later"})
TEAM_BOARD_SCOPE_FILTERS = frozenset({"all", "only_participated_threads", "only_own_posts"})


def _normalize_team_board_filter(filter: str, recruit: str, only_joinable: bool) -> tuple[str, str, bool]:
    """チーム募集のフィルターを、表示する投稿（filter）と募集の種類（recruit）に分ける（B-119 段階4）。

    旧: filter が「今すぐ募集のみ」「後から募集のみ」「参加可能のみ」の1つだけだった値を読み替える。
    Returns:
        (filter, recruit, only_joinable)
    """
    if filter == "only_can_participate":
        only_joinable = True
        filter = "all"
    elif filter == "only_instant_recruitment":
        recruit, filter = "instant", "all"
    elif filter == "only_later_recruitment":
        recruit, filter = "later", "all"
    if filter not in TEAM_BOARD_SCOPE_FILTERS:
        filter = "all"
    if recruit not in TEAM_BOARD_RECRUIT_KINDS:
        recruit = "all"
    return filter, recruit, only_joinable


async def _fetch_team_board_posts(
    db: asyncpg.Connection,
    request: Request,
    *,
    page: int,
    limit: int,
    category: str,
    mode: str,
    filter: str,
    region: str,
    eliminate_duplicates: bool,
    recruit: str = "all",
    only_joinable: bool = False,
    before_id: int | None = None,
    only_ids: list[int] | None = None,
    after_id: int | None = None,
    cursor_at: datetime.datetime | None = None,
) -> tuple[dict, dict, int]:
    """チーム募集掲示板の投稿一覧とブロックリストを取得する。"""
    user: User | None = getattr(request.state, "current_user", None)
    viewer_ip = get_ip(request)
    main_account: Player | None = None

    if user:
        try:
            main_account = await get_player_from_db(user.main_account, db)
        except BrawlStarsAPIError as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にAPIエラーが発生したためスキップします (user={user.name}): {e}", exc_info=True)
        except Exception as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にエラーが発生しました (user={user.name}): {e}", exc_info=True)

    blocker_user_id = user.id if user else None
    blocker_anonymous_id = request.cookies.get("brawlanonid") if not user else None

    if blocker_user_id or blocker_anonymous_id:
        blocked_ids = await get_blocked_ids(
            db,
            blocker_user_id=blocker_user_id,
            blocker_anonymous_id=blocker_anonymous_id,
        )
    else:
        blocked_ids = {"user_ids": [], "anonymous_ids": []}

    if category not in TEAM_BOARD_CATEGORIES:
        category = "all"

    # 旧フィルター値の互換（参加可能のみ・今すぐ／後から募集のみ）
    filter, recruit, only_joinable = _normalize_team_board_filter(filter, recruit, only_joinable)

    needs_target_user = only_joinable or filter in ("only_participated_threads",)
    needs_target_player = only_joinable

    try:
        posts_data, total_posts = await get_posts(
            db,
            page=page,
            per_page=limit,
            type="team",
            region=None if region.lower() == "all" else region,
            target_user=user if needs_target_user else None,
            target_player=main_account if needs_target_player and main_account else None,
            category=None if category.lower() == "all" else category,
            mode=None if mode.lower() == "all" or category != "trophy" else mode,
            eliminate_duplicates=eliminate_duplicates,
            author_user_id=user.id if filter == "only_own_posts" and user else None,
            author_ip=viewer_ip if filter == "only_own_posts" and not user else None,
            filter=filter,
            recruit_kind=None if recruit == "all" else recruit,
            only_joinable=only_joinable,
            viewer_ip=viewer_ip if only_joinable and not user else None,
            before_id=before_id,
            only_ids=only_ids,
            after_id=after_id,
            cursor_at=cursor_at,
        )
    except BrawlStarsAPIError:
        posts_data = []
        total_posts = 0
    except DataBaseError as e:
        logger.error(f"投稿取得中にデータベースエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from e

    posts = {
        post.id: {
            "data": post.to_dict(),
            "is_host": post.is_owned_by(user_id=user.id if user else None, ip=viewer_ip),
            "is_permitted_to_chat": await post.is_permitted_to_chat(db, user_id=user.id if user else None),
            "is_permitted_to_click_link": await post.is_permitted_to_click_link(db, user_id=user.id if user else None),
        }
        for post in posts_data
    }

    return posts, blocked_ids, total_posts


@router.get("/team/fragment", name="team_recruitment_board_fragment")
async def team_recruitment_board_fragment(
    request: Request,
    lang: str,
    limit: int = BOARD_POST_LIMIT_QUERY,
    page: int = BOARD_PAGE_QUERY,
    before_id: int | None = BOARD_BEFORE_ID_QUERY,
    category: str = Query("all", description="表示するカテゴリー"),
    mode: str = Query("all", description="表示するモード"),
    region: str = Query("all", description="表示する地域"),
    filter: str = Query("all", description="フィルター"),
    recruit: str = Query("all", description="募集の種類（all / instant / later）"),
    eliminate_duplicates: bool = Query(False, description="重複を排除するかどうか"),
    only_joinable: bool = Query(False, description="参加可能な募集のみ表示するかどうか"),
    ids: str | None = BOARD_LIVE_IDS_QUERY,
    after_id: int | None = BOARD_AFTER_ID_QUERY,
    before_at: str | None = BOARD_BEFORE_AT_QUERY,
    after_at: str | None = BOARD_AFTER_AT_QUERY,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    user: User | None = getattr(request.state, "current_user", None)
    main_account: Player | None = None

    if user:
        try:
            main_account = await get_player_from_db(user.main_account, db)
        except BrawlStarsAPIError as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にAPIエラーが発生したためスキップします (user={user.name}): {e}", exc_info=True)
        except Exception as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にエラーが発生しました (user={user.name}): {e}", exc_info=True)

    # 旧フィルター値の互換（参加可能のみ・今すぐ／後から募集のみ）
    filter, recruit, only_joinable = _normalize_team_board_filter(filter, recruit, only_joinable)

    # 「さらに表示」は、表示しているいちばん古い投稿より古いものを取る（ページ番号だと上に新着が入ったときに重複する）
    only_ids = _board_live_ids(ids)
    live = only_ids is not None or bool(after_id)
    cursor_id = before_id if page > 1 and not live else None
    posts, blocked_ids, total_posts = await _fetch_team_board_posts(
        db,
        request,
        page=1 if live else page,
        limit=(len(only_ids) if only_ids is not None else BOARD_LIVE_AFTER_LIMIT) if live else limit,
        category=category,
        mode=mode,
        filter=filter,
        recruit=recruit,
        region=region,
        eliminate_duplicates=eliminate_duplicates,
        only_joinable=only_joinable,
        before_id=cursor_id,
        only_ids=only_ids,
        after_id=after_id if live and only_ids is None else None,
        cursor_at=_parse_board_cursor_at(after_at if live else before_at) if (cursor_id or (live and only_ids is None)) else None,
    )

    fetched_count = len(posts)
    context = {
        "request": request,
        "lang": lang,
        "ip": get_ip(request),
        "limit": limit,
        "region": region,
        "category": category if category in TEAM_BOARD_CATEGORIES else "all",
        "mode": mode,
        "filter": filter,
        "eliminate_duplicates": eliminate_duplicates,
        "only_joinable": only_joinable,
        "main_account": main_account,
        "posts": posts,
        "blocked_ids": blocked_ids,
        "team_post_close_cooldown_seconds": TEAM_POST_CLOSE_COOLDOWN_SECONDS,
        **_board_pagination_context(page, limit, fetched_count, total_posts, after_cursor=bool(cursor_id)),
    }
    if live:
        context.update(has_more=False, append_mode=True, board_live=True)
    else:
        await _attach_fragment_notification_badge(context, db, user, page=page)

    template_name = (
        "recruitment_board/fragments/team_posts_append.html"
        if page > 1 or live
        else "recruitment_board/fragments/team_posts_fragment.html"
    )

    try:
        response = templates.TemplateResponse(template_name, context)
        return _board_live_finish(response, after_id=after_id if live else None, total=total_posts, fetched=fetched_count)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from render_err


@router.get("/team", name="team_recruitment_board")
async def team_recruitment_board(
    request: Request,
    lang: str,
    limit: int = Query(60, ge=1, le=100, description="1回あたりの投稿表示数"),
    category: str = Query("all", description="表示するカテゴリー"),
    mode: str = Query("all", description="表示するモード"),
    region: str = Query("all", description="表示する地域"),
    filter: str = Query("all", description="only_participated_threads / only_own_posts"),
    recruit: str = Query("all", description="募集の種類（all / instant / later）"),
    eliminate_duplicates: bool = Query(False, description="重複を排除するかどうか"),
    only_joinable: bool = Query(False, description="参加可能な募集のみ表示するかどうか"),
    db: asyncpg.Connection = Depends(get_shared_db)
):
    user: User | None = getattr(request.state, "current_user", None)
    main_account: Player | None = None

    if user:
        try:
            main_account = await get_player_from_db(user.main_account, db)
        except BrawlStarsAPIError as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にAPIエラーが発生したためスキップします (user={user.name}): {e}", exc_info=True)
        except Exception as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にエラーが発生しました (user={user.name}): {e}", exc_info=True)

    is_permitted_to_post, cooldown_seconds = await check_post_permitted(db, "team", ip=get_ip(request), user_id=user.id if user else None)

    if category not in TEAM_BOARD_CATEGORIES:
        category = "all"

    # 旧フィルター値の互換（参加可能のみ・今すぐ／後から募集のみ）
    filter, recruit, only_joinable = _normalize_team_board_filter(filter, recruit, only_joinable)

    context = {
        "request": request,
        "lang": lang,
        "ip": get_ip(request),
        "limit": limit,
        "region": region,
        "category": category,
        "mode": mode,
        "filter": filter,
        "recruit": recruit,
        "eliminate_duplicates": eliminate_duplicates,
        "only_joinable": only_joinable,
        "main_account": main_account,
        "is_permitted_to_post": is_permitted_to_post,
        "cooldown_seconds": int(cooldown_seconds),
        "hide_navigation_controls": True,
        "current_page": "board",
    }
    await _append_board_notification_context(context, db, user)
    await try_progress_tutorial_board(user, db, "team")

    try:
        return templates.TemplateResponse("recruitment_board/team.html", context)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from render_err


#* /---*---*---*---*---*---*---*---*/
#* フレンド募集タブ / クラブ募集タブ
#* /---*---*---*---*---*---*---*---*/


async def _fetch_recruitment_board_posts(
    db: asyncpg.Connection,
    request: Request,
    *,
    post_type: str,
    page: int,
    limit: int,
    filter: str,
    region: str,
    eliminate_duplicates: bool,
    only_joinable: bool = False,
    before_id: int | None = None,
    only_ids: list[int] | None = None,
    after_id: int | None = None,
    cursor_at: datetime.datetime | None = None,
) -> tuple[dict, dict, int]:
    """フレンド/クラブ募集掲示板の投稿一覧とブロックリストを取得する。"""
    user: User | None = getattr(request.state, "current_user", None)
    viewer_ip = get_ip(request)
    main_account: Player | None = None

    if user:
        try:
            main_account = await get_player_from_db(user.main_account, db)
        except BrawlStarsAPIError as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にAPIエラーが発生したためスキップします (user={user.name}): {e}", exc_info=True)
        except Exception as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にエラーが発生しました (user={user.name}): {e}", exc_info=True)

    blocker_user_id = user.id if user else None
    blocker_anonymous_id = request.cookies.get("brawlanonid") if not user else None

    if blocker_user_id or blocker_anonymous_id:
        blocked_ids = await get_blocked_ids(
            db,
            blocker_user_id=blocker_user_id,
            blocker_anonymous_id=blocker_anonymous_id,
        )
    else:
        blocked_ids = {"user_ids": [], "anonymous_ids": []}

    # 旧フィルター値の互換: only_can_participate → only_joinable
    if filter == "only_can_participate":
        only_joinable = True
        filter = "all"

    needs_target_user = only_joinable or filter in ("only_participated_threads",)
    needs_target_player = only_joinable

    try:
        posts_data, total_posts = await get_posts(
            db,
            page=page,
            per_page=limit,
            type=post_type,
            region=None if region.lower() == "all" else region,
            target_user=user if needs_target_user else None,
            target_player=main_account if needs_target_player and main_account else None,
            eliminate_duplicates=eliminate_duplicates,
            author_user_id=user.id if filter == "only_own_posts" and user else None,
            author_ip=viewer_ip if filter == "only_own_posts" and not user else None,
            filter=filter,
            only_joinable=only_joinable,
            viewer_ip=viewer_ip if only_joinable and not user else None,
            before_id=before_id,
            only_ids=only_ids,
            after_id=after_id,
            cursor_at=cursor_at,
        )
    except BrawlStarsAPIError:
        posts_data = []
        total_posts = 0
    except DataBaseError as e:
        logger.error(f"投稿取得中にデータベースエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from e

    posts = {
        post.id: {
            "data": post.to_dict(),
            "is_host": post.is_owned_by(user_id=user.id if user else None, ip=viewer_ip),
            "is_permitted_to_chat": await post.is_permitted_to_chat(db, user_id=user.id if user else None),
            "is_permitted_to_click_link": await post.is_permitted_to_click_link(db, user_id=user.id if user else None),
        }
        for post in posts_data
    }

    return posts, blocked_ids, total_posts


@router.get("/friend/fragment", name="friend_recruitment_board_fragment")
async def friend_recruitment_board_fragment(
    request: Request,
    lang: str,
    limit: int = BOARD_POST_LIMIT_QUERY,
    page: int = BOARD_PAGE_QUERY,
    before_id: int | None = BOARD_BEFORE_ID_QUERY,
    region: str = Query("all", description="表示する地域"),
    filter: str = Query("all", description="フィルター"),
    eliminate_duplicates: bool = Query(True, description="重複を排除するかどうか"),
    only_joinable: bool = Query(False, description="申請可能な募集のみ表示するかどうか"),
    ids: str | None = BOARD_LIVE_IDS_QUERY,
    after_id: int | None = BOARD_AFTER_ID_QUERY,
    before_at: str | None = BOARD_BEFORE_AT_QUERY,
    after_at: str | None = BOARD_AFTER_AT_QUERY,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    user: User | None = getattr(request.state, "current_user", None)
    main_account: Player | None = None

    if user:
        try:
            main_account = await get_player_from_db(user.main_account, db)
        except BrawlStarsAPIError as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にAPIエラーが発生したためスキップします (user={user.name}): {e}", exc_info=True)
        except Exception as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にエラーが発生しました (user={user.name}): {e}", exc_info=True)

    # 旧フィルター値の互換
    if filter == "only_can_participate":
        only_joinable = True
        filter = "all"

    # 「さらに表示」は、表示しているいちばん古い投稿より古いものを取る（ページ番号だと上に新着が入ったときに重複する）
    only_ids = _board_live_ids(ids)
    live = only_ids is not None or bool(after_id)
    cursor_id = before_id if page > 1 and not live else None
    posts, blocked_ids, total_posts = await _fetch_recruitment_board_posts(
        db,
        request,
        post_type="friend",
        page=1 if live else page,
        limit=(len(only_ids) if only_ids is not None else BOARD_LIVE_AFTER_LIMIT) if live else limit,
        filter=filter,
        region=region,
        eliminate_duplicates=eliminate_duplicates,
        only_joinable=only_joinable,
        before_id=cursor_id,
        only_ids=only_ids,
        after_id=after_id if live and only_ids is None else None,
        cursor_at=_parse_board_cursor_at(after_at if live else before_at) if (cursor_id or (live and only_ids is None)) else None,
    )

    fetched_count = len(posts)
    context = {
        "request": request,
        "lang": lang,
        "ip": get_ip(request),
        "limit": limit,
        "region": region,
        "filter": filter,
        "eliminate_duplicates": eliminate_duplicates,
        "only_joinable": only_joinable,
        "main_account": main_account,
        "posts": posts,
        "blocked_ids": blocked_ids,
        **_board_pagination_context(page, limit, fetched_count, total_posts, after_cursor=bool(cursor_id)),
    }
    if live:
        context.update(has_more=False, append_mode=True, board_live=True)
    else:
        await _attach_fragment_notification_badge(context, db, user, page=page)

    template_name = (
        "recruitment_board/fragments/friend_posts_append.html"
        if page > 1 or live
        else "recruitment_board/fragments/friend_posts_fragment.html"
    )

    try:
        response = templates.TemplateResponse(template_name, context)
        return _board_live_finish(response, after_id=after_id if live else None, total=total_posts, fetched=fetched_count)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from render_err


@router.get("/friend", name="friend_recruitment_board")
async def friend_recruitment_board(
    request: Request,
    lang: str,
    limit: int = Query(60, ge=1, le=100, description="1回あたりの投稿表示数"),
    region: str = Query("all", description="表示する地域"),
    filter: str = Query("all", description="only_participated_threads / only_own_posts"),
    eliminate_duplicates: bool = Query(True, description="重複を排除するかどうか"),
    only_joinable: bool = Query(False, description="申請可能な募集のみ表示するかどうか"),
    db: asyncpg.Connection = Depends(get_shared_db)
):
    user: User | None = getattr(request.state, "current_user", None)
    main_account: Player | None = None

    if user:
        try:
            main_account = await get_player_from_db(user.main_account, db)
        except BrawlStarsAPIError as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にAPIエラーが発生したためスキップします (user={user.name}): {e}", exc_info=True)
        except Exception as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にエラーが発生しました (user={user.name}): {e}", exc_info=True)

    # 旧フィルター値の互換
    if filter == "only_can_participate":
        only_joinable = True
        filter = "all"

    is_permitted_to_post, cooldown_seconds = await check_post_permitted(db, "friend", ip=get_ip(request), user_id=user.id if user else None)

    context = {
        "request": request,
        "lang": lang,
        "ip": get_ip(request),
        "limit": limit,
        "region": region,
        "filter": filter,
        "eliminate_duplicates": eliminate_duplicates,
        "only_joinable": only_joinable,
        "main_account": main_account,
        "is_permitted_to_post": is_permitted_to_post,
        "cooldown_seconds": int(cooldown_seconds),
        "current_page": "board",
        "hide_navigation_controls": True,
    }
    await _append_board_notification_context(context, db, user)
    await try_progress_tutorial_board(user, db, "friend")

    try:
        return templates.TemplateResponse("recruitment_board/friend.html", context)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from render_err


@router.get("/club/fragment", name="club_recruitment_board_fragment")
async def club_recruitment_board_fragment(
    request: Request,
    lang: str,
    limit: int = BOARD_POST_LIMIT_QUERY,
    page: int = BOARD_PAGE_QUERY,
    before_id: int | None = BOARD_BEFORE_ID_QUERY,
    region: str = Query("all", description="表示する地域"),
    filter: str = Query("all", description="フィルター"),
    eliminate_duplicates: bool = Query(True, description="重複を排除するかどうか"),
    only_joinable: bool = Query(False, description="参加可能な募集のみ表示するかどうか"),
    ids: str | None = BOARD_LIVE_IDS_QUERY,
    after_id: int | None = BOARD_AFTER_ID_QUERY,
    before_at: str | None = BOARD_BEFORE_AT_QUERY,
    after_at: str | None = BOARD_AFTER_AT_QUERY,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    user: User | None = getattr(request.state, "current_user", None)
    main_account: Player | None = None

    if user:
        try:
            main_account = await get_player_from_db(user.main_account, db)
        except BrawlStarsAPIError as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にAPIエラーが発生したためスキップします (user={user.name}): {e}", exc_info=True)
        except Exception as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にエラーが発生しました (user={user.name}): {e}", exc_info=True)

    # 旧フィルター値の互換
    if filter == "only_can_participate":
        only_joinable = True
        filter = "all"

    # 「さらに表示」は、表示しているいちばん古い投稿より古いものを取る（ページ番号だと上に新着が入ったときに重複する）
    only_ids = _board_live_ids(ids)
    live = only_ids is not None or bool(after_id)
    cursor_id = before_id if page > 1 and not live else None
    posts, blocked_ids, total_posts = await _fetch_recruitment_board_posts(
        db,
        request,
        post_type="club",
        page=1 if live else page,
        limit=(len(only_ids) if only_ids is not None else BOARD_LIVE_AFTER_LIMIT) if live else limit,
        filter=filter,
        region=region,
        eliminate_duplicates=eliminate_duplicates,
        only_joinable=only_joinable,
        before_id=cursor_id,
        only_ids=only_ids,
        after_id=after_id if live and only_ids is None else None,
        cursor_at=_parse_board_cursor_at(after_at if live else before_at) if (cursor_id or (live and only_ids is None)) else None,
    )

    fetched_count = len(posts)
    context = {
        "request": request,
        "lang": lang,
        "ip": get_ip(request),
        "limit": limit,
        "region": region,
        "filter": filter,
        "eliminate_duplicates": eliminate_duplicates,
        "only_joinable": only_joinable,
        "main_account": main_account,
        "posts": posts,
        "blocked_ids": blocked_ids,
        **_board_pagination_context(page, limit, fetched_count, total_posts, after_cursor=bool(cursor_id)),
    }
    if live:
        context.update(has_more=False, append_mode=True, board_live=True)
    else:
        await _attach_fragment_notification_badge(context, db, user, page=page)

    template_name = (
        "recruitment_board/fragments/club_posts_append.html"
        if page > 1 or live
        else "recruitment_board/fragments/club_posts_fragment.html"
    )

    try:
        response = templates.TemplateResponse(template_name, context)
        return _board_live_finish(response, after_id=after_id if live else None, total=total_posts, fetched=fetched_count)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from render_err


@router.get("/club", name="club_recruitment_board")
async def club_recruitment_board(
    request: Request,
    lang: str,
    limit: int = Query(60, ge=1, le=100, description="1回あたりの投稿表示数"),
    region: str = Query("all", description="表示する地域"),
    filter: str = Query("all", description="only_participated_threads / only_own_posts"),
    eliminate_duplicates: bool = Query(True, description="重複を排除するかどうか"),
    only_joinable: bool = Query(False, description="参加可能な募集のみ表示するかどうか"),
    db: asyncpg.Connection = Depends(get_shared_db)
):
    user: User | None = getattr(request.state, "current_user", None)
    main_account: Player | None = None

    if user:
        try:
            main_account = await get_player_from_db(user.main_account, db)
        except BrawlStarsAPIError as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にAPIエラーが発生したためスキップします (user={user.name}): {e}", exc_info=True)
        except Exception as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にエラーが発生しました (user={user.name}): {e}", exc_info=True)

    # 旧フィルター値の互換
    if filter == "only_can_participate":
        only_joinable = True
        filter = "all"

    is_permitted_to_post, cooldown_seconds = await check_post_permitted(db, "club", ip=get_ip(request), user_id=user.id if user else None)

    context = {
        "request": request,
        "lang": lang,
        "ip": get_ip(request),
        "limit": limit,
        "region": region,
        "filter": filter,
        "eliminate_duplicates": eliminate_duplicates,
        "only_joinable": only_joinable,
        "main_account": main_account,
        "is_permitted_to_post": is_permitted_to_post,
        "cooldown_seconds": int(cooldown_seconds),
        "current_page": "board",
        "hide_navigation_controls": True,
    }
    await _append_board_notification_context(context, db, user)
    await try_progress_tutorial_board(user, db, "club")

    try:
        return templates.TemplateResponse("recruitment_board/club.html", context)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from render_err


#* /---*---*---*---*---*---*---*---*/
#* なんでも掲示板タブ
#* /---*---*---*---*---*---*---*---*/
GENERAL_BOARD_CATEGORY_FILTERS = frozenset({
    "chat", "question", "tournament", "offtopic", "brawl_info", "x", "discord", "youtube", "tiktok",
})
# 「すべて表示」系のフィルターと、除外するカテゴリー
GENERAL_BOARD_ALL_FILTERS: dict[str, tuple[str, ...]] = {
    "all": (),
    "all_except_tournament": ("tournament",),
    "all_except_offtopic": ("offtopic",),
    "all_except_tournament_offtopic": ("tournament", "offtopic"),
}
GENERAL_BOARD_DEFAULT_FILTER = "all"
GENERAL_BOARD_TABS = frozenset({"latest", "trending", "own", "participated", "liked"})
LEGACY_GENERAL_TAB_FILTERS = {"trending": "trending", "only_own_posts": "own", "only_liked_posts": "liked"}
GENERAL_BOARD_SEARCH_QUERY = Query("", max_length=100, description="検索クエリ（本文。@から始まる場合は投稿者名の完全一致）")


def _general_board_search_context(search: GeneralBoardSearch | None) -> dict:
    """なんでも掲示板の検索状態をテンプレート用に返す。"""
    if not search:
        return {"q": "", "search_mode": None, "search_user_name": ""}
    return {
        "q": search.raw,
        "search_mode": search.mode,
        "search_user_name": search.user_name,
    }


# 画面のフィルターで選べるカテゴリー（並びは画面と同じ。ブロスタ情報は選べず、「すべて」「これ以外」のときだけ出る）
GENERAL_BOARD_PICKABLE_CATEGORIES: tuple[str, ...] = (
    "chat", "question", "tournament", "offtopic", "x", "discord", "youtube", "tiktok",
)
# 何も選んでいないとき（画面は投稿を取りに来ないが、URL で来たときは何も返さない）
GENERAL_BOARD_NONE_CATEGORY = "__none__"


def _normalize_general_board_query(
    filter: str,
    tab: str,
) -> tuple[str, str, str | None, tuple[str, ...], tuple[str, ...]]:
    """なんでも掲示板の tab / filter クエリを正規化する。

    filter の書き方（B-119 段階4。general_board.js の encodeFilter と同じ）:
    - "all"（すべて）／カテゴリー1つ（"chat" など）
    - "in-chat-question"（これらだけ）／"ex-tournament-offtopic"（これら以外）／"none"（何も選んでいない）
    - 旧: "all_except_tournament" など（"ex-..." に読み替える）

    Returns:
        (tab, filter, category_filter, exclude_categories, include_categories)。filter は正規化した書き方
    """
    if filter in LEGACY_GENERAL_TAB_FILTERS:
        tab = LEGACY_GENERAL_TAB_FILTERS[filter]
        filter = "all"
    if tab not in GENERAL_BOARD_TABS:
        tab = "latest"

    filter = filter or GENERAL_BOARD_DEFAULT_FILTER
    picked: tuple[str, ...] | None = None
    mode = ""
    if filter in GENERAL_BOARD_ALL_FILTERS:
        mode, picked = "ex", GENERAL_BOARD_ALL_FILTERS[filter]
    elif filter == "none":
        mode, picked = "in", ()
    elif filter.startswith(("in-", "ex-")):
        names = set(filter[3:].split("-"))
        if names <= set(GENERAL_BOARD_PICKABLE_CATEGORIES):
            mode = filter[:2]
            picked = tuple(c for c in GENERAL_BOARD_PICKABLE_CATEGORIES if c in names)

    if mode == "ex":
        if not picked:
            return tab, "all", None, (), ()
        if len(picked) == len(GENERAL_BOARD_PICKABLE_CATEGORIES):
            mode, picked = "in", ()
        else:
            return tab, "ex-" + "-".join(picked), None, picked, ()
    if mode == "in":
        if not picked:
            return tab, "none", None, (), (GENERAL_BOARD_NONE_CATEGORY,)
        if len(picked) == 1:
            return tab, picked[0], picked[0], (), ()
        return tab, "in-" + "-".join(picked), None, (), picked

    if filter in GENERAL_BOARD_CATEGORY_FILTERS:
        return tab, filter, filter, (), ()
    return tab, GENERAL_BOARD_DEFAULT_FILTER, None, (), ()


async def _fetch_general_board_posts(
    db: asyncpg.Connection,
    request: Request,
    *,
    page: int,
    limit: int,
    tab: str,
    filter: str,
    region: str,
    eliminate_duplicates: bool,
    search: GeneralBoardSearch | None = None,
    before_id: int | None = None,
    only_ids: list[int] | None = None,
    after_id: int | None = None,
    cursor_at: datetime.datetime | None = None,
) -> tuple[dict, dict, int]:
    """なんでも掲示板の投稿一覧とブロックリストを取得する。"""
    user: User | None = getattr(request.state, "current_user", None)
    viewer_ip = get_ip(request)

    blocker_user_id = user.id if user else None
    blocker_anonymous_id = request.cookies.get("brawlanonid") if not user else None

    if blocker_user_id or blocker_anonymous_id:
        blocked_ids = await get_blocked_ids(
            db,
            blocker_user_id=blocker_user_id,
            blocker_anonymous_id=blocker_anonymous_id,
        )
    else:
        blocked_ids = {"user_ids": [], "anonymous_ids": []}

    tab, filter, category_filter, exclude_categories, include_categories = _normalize_general_board_query(filter, tab)

    try:
        if include_categories == (GENERAL_BOARD_NONE_CATEGORY,):
            # 表示するカテゴリーを1つも選んでいない: 問い合わせずに空にする（フラグメントが専用の箱を出す）
            posts_data, total_posts = [], 0
        elif tab == "trending":
            posts_data, total_posts = await get_trending_general_posts(
                db,
                per_page=limit,
                page=page,
                region=None if region.lower() == "all" else region,
                category=category_filter,
                exclude_categories=exclude_categories,
                search=search,
                categories=include_categories,
            )
        else:
            posts_filter = None
            target_user_for_posts = None
            author_user_id = None
            author_ip = None

            if tab == "own":
                author_user_id = user.id if user else None
                author_ip = viewer_ip if not user else None
            elif tab == "participated":
                posts_filter = "only_participated_threads"
                target_user_for_posts = user
            elif tab == "liked":
                posts_filter = "only_liked_posts"
                target_user_for_posts = user

            posts_data, total_posts = await get_posts(
                db,
                page=page,
                per_page=limit,
                type="general",
                region=None if region.lower() == "all" else region,
                target_user=target_user_for_posts,
                target_player=None,
                category=category_filter,
                exclude_categories=exclude_categories,
                categories=include_categories,
                eliminate_duplicates=eliminate_duplicates,
                author_user_id=author_user_id,
                author_ip=author_ip,
                filter=posts_filter,
                search=search,
                before_id=before_id,
                only_ids=only_ids,
                after_id=after_id,
                cursor_at=cursor_at,
            )
    except BrawlStarsAPIError:
        posts_data = []
        total_posts = 0
    except DataBaseError as e:
        logger.error(f"投稿取得中にデータベースエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from e

    vote_summary = await get_general_post_vote_summary(
        db,
        [post.id for post in posts_data],
        user_id=user.id if user else None,
    )

    for post in posts_data:
        summary = vote_summary.get(post.id)
        if summary:
            post.up_vote_count = int(summary.get("up_vote_count", 0))
            post.down_vote_count = int(summary.get("down_vote_count", 0))
            post.is_up_voted_by_current_user = bool(summary.get("is_up_voted_by_current_user", False))

    # 「大会」カテゴリーの投稿に付いた大会は、ページ分をまとめて1回だけ引く（削除された大会のリンクは出さない）
    tournament_targets = await board_link_targets(db, [_general_post_tournament_id(post) for post in posts_data])
    # 自分の投稿のリポストボタンの状態（自分の投稿がページになければ問い合わせない）
    repost_states = await get_general_post_repost_states(db, user, posts_data)

    posts = {
        post.id: {
            "data": post.to_dict(),
            "is_host": post.is_owned_by(user_id=user.id if user else None, ip=viewer_ip),
            "is_permitted_to_chat": await post.is_permitted_to_chat(db, user_id=user.id if user else None),
            "is_permitted_to_click_link": await post.is_permitted_to_click_link(db, user_id=user.id if user else None),
            "tournament": board_link_for_post(tournament_targets.get(_general_post_tournament_id(post)), post.host_id),
            "repost": repost_states.get(post.id),
        }
        for post in posts_data
    }

    return posts, blocked_ids, total_posts


def _general_post_tournament_id(post: Post) -> int | None:
    """「大会」カテゴリーの投稿に付いた大会のID（付いていなければ None）。"""
    if post.type != "general" or post.category != GENERAL_TOURNAMENT_CATEGORY:
        return None
    tournament_id = (post.custom_settings or {}).get("tournament_id")
    return tournament_id if isinstance(tournament_id, int) else None


@router.get("/general/fragment", name="general_board_fragment")
async def general_board_fragment(
    request: Request,
    lang: str,
    limit: int = BOARD_POST_LIMIT_QUERY,
    page: int = BOARD_PAGE_QUERY,
    before_id: int | None = BOARD_BEFORE_ID_QUERY,
    tab: str = Query("latest", description="表示タブ(latest/trending/own/participated/liked)"),
    filter: str = Query(GENERAL_BOARD_DEFAULT_FILTER, description="投稿タイプのカテゴリーフィルター"),
    region: str = Query("all", description="表示する地域"),
    eliminate_duplicates: bool = Query(False, description="重複を排除するかどうか"),
    q: str = GENERAL_BOARD_SEARCH_QUERY,
    ids: str | None = BOARD_LIVE_IDS_QUERY,
    after_id: int | None = BOARD_AFTER_ID_QUERY,
    before_at: str | None = BOARD_BEFORE_AT_QUERY,
    after_at: str | None = BOARD_AFTER_AT_QUERY,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    user: User | None = getattr(request.state, "current_user", None)
    main_account: Player | None = None

    if user:
        try:
            main_account = await get_player_from_db(user.main_account, db)
        except BrawlStarsAPIError as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にAPIエラーが発生したためスキップします (user={user.name}): {e}", exc_info=True)
        except Exception as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にエラーが発生しました (user={user.name}): {e}", exc_info=True)

    tab, filter, _, _, _ = _normalize_general_board_query(filter, tab)
    search = parse_general_board_search(q)
    # 「さらに表示」は、表示しているいちばん古い投稿より古いものを取る（ページ番号だと上に新着が入ったときに重複する）。
    # 話題は並びがいいねの数で変わるので、ページ番号のまま（重複はブラウザで除く）
    # 一覧のリアルタイム更新（ids・after_id）は、新しい順に並ぶタブだけ（話題は並びがいいねの数で変わる）
    only_ids = _board_live_ids(ids) if tab != "trending" else None
    live = only_ids is not None or (bool(after_id) and tab != "trending")
    cursor_id = before_id if page > 1 and tab != "trending" and not live else None
    posts, blocked_ids, total_posts = await _fetch_general_board_posts(
        db,
        request,
        page=1 if live else page,
        limit=(len(only_ids) if only_ids is not None else BOARD_LIVE_AFTER_LIMIT) if live else limit,
        tab=tab,
        filter=filter,
        region=region,
        eliminate_duplicates=eliminate_duplicates,
        search=search,
        before_id=cursor_id,
        only_ids=only_ids,
        after_id=after_id if live and only_ids is None else None,
        cursor_at=_parse_board_cursor_at(after_at if live else before_at) if (cursor_id or (live and only_ids is None)) else None,
    )

    fetched_count = len(posts)
    context = {
        "request": request,
        "lang": lang,
        "ip": get_ip(request),
        "limit": limit,
        "region": region,
        "tab": tab,
        "filter": filter,
        "eliminate_duplicates": eliminate_duplicates,
        "main_account": main_account,
        "posts": posts,
        "blocked_ids": blocked_ids,
        **_general_board_search_context(search),
        **_board_pagination_context(page, limit, fetched_count, total_posts, after_cursor=bool(cursor_id)),
    }
    if live:
        context.update(has_more=False, append_mode=True, board_live=True)
    else:
        await _attach_fragment_notification_badge(context, db, user, page=page)

    template_name = (
        "recruitment_board/fragments/general_posts_append.html"
        if page > 1 or live
        else "recruitment_board/fragments/general_posts_fragment.html"
    )

    try:
        response = templates.TemplateResponse(template_name, context)
        return _board_live_finish(response, after_id=after_id if live else None, total=total_posts, fetched=fetched_count)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from render_err


@router.get("/general", name="general_board")
async def general_board(
    request: Request,
    lang: str,
    limit: int = Query(60, ge=1, le=100, description="1回あたりの投稿表示数"),
    tab: str = Query("latest", description="表示タブ(latest/trending/own/participated/liked)"),
    filter: str = Query(GENERAL_BOARD_DEFAULT_FILTER, description="投稿タイプのカテゴリーフィルター"),
    region: str = Query("all", description="表示する地域"),
    eliminate_duplicates: bool = Query(False, description="重複を排除するかどうか"),
    q: str = GENERAL_BOARD_SEARCH_QUERY,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    # ユーザー情報とメインアカウント情報を取得
    user: User | None = getattr(request.state, "current_user", None)
    main_account: Player | None = None

    if user:
        try:
            main_account = await get_player_from_db(user.main_account, db)
        except BrawlStarsAPIError as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にAPIエラーが発生したためスキップします (user={user.name}): {e}", exc_info=True)
        except Exception as e:
            logger.debug(f"メインアカウントのプレイヤーデータ取得中にエラーが発生しました (user={user.name}): {e}", exc_info=True)

    # 投稿が許可されているか確認
    is_permitted_to_post, cooldown_seconds = await check_post_permitted(db, "general", ip = get_ip(request), user_id = user.id if user else None)

    tab, filter, _, _, _ = _normalize_general_board_query(filter, tab)

    # テンプレートに渡すコンテキスト（投稿一覧はフラグメントで遅延読み込み）
    context = {
        "request": request,
        "lang": lang,
        "ip": get_ip(request),
        "limit": limit,
        "region": region,
        "tab": tab,
        "filter": filter,
        "eliminate_duplicates": eliminate_duplicates,
        **_general_board_search_context(parse_general_board_search(q)),
        "main_account": main_account,
        "is_permitted_to_post": is_permitted_to_post,
        "cooldown_seconds": int(cooldown_seconds),
        "current_page": "board",
        "hide_navigation_controls": True,
    }
    await _append_board_notification_context(context, db, user)
    await try_progress_tutorial_board(user, db, "general")

    try:
        return templates.TemplateResponse("recruitment_board/general.html", context)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page")


#* /---*---*---*---*---*---*---*---*/
#* テーマ掲示板タブ
#* /---*---*---*---*---*---*---*---*/
THEME_BOARD_TABS = frozenset({"latest", "brawlers", "maps", "participated", "liked"})
THEME_BOARD_DEFAULT_TAB = "latest"


def _normalize_theme_board_tab(tab: str) -> str:
    return tab if tab in THEME_BOARD_TABS else THEME_BOARD_DEFAULT_TAB


async def _fetch_theme_board_posts(
    db: asyncpg.Connection,
    request: Request,
    *,
    tab: str,
) -> list[dict]:
    """テーマ掲示板の投稿一覧を取得する。"""
    user: User | None = getattr(request.state, "current_user", None)
    blocker_user_id = user.id if user else None
    blocker_anonymous_id = request.cookies.get("brawlanonid") if not user else None

    if blocker_user_id or blocker_anonymous_id:
        blocked_ids = await get_blocked_ids(
            db,
            blocker_user_id=blocker_user_id,
            blocker_anonymous_id=blocker_anonymous_id,
        )
    else:
        blocked_ids = {"user_ids": [], "anonymous_ids": []}

    try:
        posts = await get_theme_board_posts(
            db,
            tab=tab,
            target_user_id=user.id if user else None,
            blocked_user_ids=blocked_ids["user_ids"],
        )
    except DataBaseError as e:
        logger.error(f"テーマ掲示板の投稿取得中にデータベースエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from e

    vote_summary = await get_general_post_vote_summary(
        db,
        [post["id"] for post in posts],
        user_id=user.id if user else None,
    )
    for post in posts:
        summary = vote_summary.get(post["id"])
        if summary:
            post["up_vote_count"] = int(summary.get("up_vote_count", 0))
            post["is_up_voted_by_current_user"] = bool(summary.get("is_up_voted_by_current_user", False))
    return posts


@router.get("/theme/fragment", name="theme_board_fragment")
async def theme_board_fragment(
    request: Request,
    lang: str,
    tab: str = Query(THEME_BOARD_DEFAULT_TAB, description="表示タブ(latest/brawlers/maps/participated/liked)"),
    db: asyncpg.Connection = Depends(get_shared_db),
):
    user: User | None = getattr(request.state, "current_user", None)
    tab = _normalize_theme_board_tab(tab)
    posts = await _fetch_theme_board_posts(db, request, tab=tab)

    context = {
        "request": request,
        "lang": lang,
        "tab": tab,
        "posts": posts,
    }
    await _attach_fragment_notification_badge(context, db, user, page=1)

    try:
        return templates.TemplateResponse("recruitment_board/fragments/theme_posts_fragment.html", context)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from render_err


@router.get("/theme", name="theme_board")
async def theme_board(
    request: Request,
    lang: str,
    tab: str = Query(THEME_BOARD_DEFAULT_TAB, description="表示タブ(latest/brawlers/maps/participated/liked)"),
    db: asyncpg.Connection = Depends(get_shared_db),
):
    user: User | None = getattr(request.state, "current_user", None)
    tab = _normalize_theme_board_tab(tab)

    context = {
        "request": request,
        "lang": lang,
        "tab": tab,
        "current_page": "board",
        "hide_navigation_controls": True,
    }
    await _append_board_notification_context(context, db, user)
    await try_progress_tutorial_board(user, db, "theme")

    try:
        return templates.TemplateResponse("recruitment_board/theme.html", context)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page")


@router.get("/theme/index", name="theme_board_index")
async def theme_board_index(
    lang: str,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    """テーマ掲示板の検索索引（全マップ・全キャラの名前など）。
    マップはメモリ上のカタログ、キャラはRedisキャッシュから作るためDB負荷はほぼない。"""
    await ensure_catalog(db)
    try:
        brawlers_json = await get_theme_brawler_index_json(db)
    except DataBaseError as e:
        logger.error(f"テーマ掲示板のキャラ索引取得中にデータベースエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error loading index") from e
    maps_json = build_map_board_index_json()
    # マップ索引（JSONオブジェクト）の末尾にキャラ索引を足す
    content = f'{maps_json[:-1]},"brawlers":{brawlers_json}}}'
    return Response(
        content=content,
        media_type="application/json",
        headers={"Cache-Control": "public, max-age=600"},
    )


@router.get("/theme/brawler/{brawler_id}", name="theme_brawler_board")
async def theme_brawler_board(
    request: Request,
    lang: str,
    brawler_id: int,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    """キャラ掲示板を開く（まだ無ければ作成する）。テーマ掲示板の検索結果から使う。"""
    try:
        post = await get_or_create_theme_brawler_post(db, brawler_id)
    except DataBaseError as e:
        logger.error(f"キャラ掲示板の取得/作成中にデータベースエラーが発生しました (brawler_id={brawler_id}): {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error opening board") from e
    if not post:
        return templates.TemplateResponse(
            "error/generic_404.html",
            {"request": request, "lang": lang, "current_page": "board"},
            status_code=404,
        )
    return RedirectResponse(
        url=f"{request.url_for('chat_thread', lang=lang, thread_id=post.id).path}?from=theme",
        status_code=302,
    )


@router.get("/theme/map/{map_id}", name="theme_map_board")
async def theme_map_board(
    request: Request,
    lang: str,
    map_id: int,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    """マップ掲示板を開く（まだ無ければ作成する）。テーマ掲示板の検索結果から使う。"""
    try:
        post = await get_or_create_theme_map_post(db, map_id)
    except DataBaseError as e:
        logger.error(f"マップ掲示板の取得/作成中にデータベースエラーが発生しました (map_id={map_id}): {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error opening board") from e
    if not post:
        return templates.TemplateResponse(
            "error/generic_404.html",
            {"request": request, "lang": lang, "current_page": "board"},
            status_code=404,
        )
    return RedirectResponse(
        url=f"{request.url_for('chat_thread', lang=lang, thread_id=post.id).path}?from=theme",
        status_code=302,
    )


#* /---*---*---*---*---*---*---*---*/
#* チャット画面
#* /---*---*---*---*---*---*---*---*/
@router.get("/chat/{thread_id}", name="chat_thread")
async def chat_thread(
    request: Request,
    lang: str,
    thread_id: int,
    message_id: int | None = Query(None, ge=1, description="フォーカスするメッセージID"),
    from_source: str | None = Query(None, alias="from", description="遷移元(theme / notifications なら掲示板タブ所属)"),
    db: asyncpg.Connection = Depends(get_shared_db)
):
    # 投稿情報を取得
    post = await get_post(db, id=thread_id, include_deleted_post=True)
    if not post: # 存在しないスレッドIDが指定された場合
        return templates.TemplateResponse(
            "error/generic_404.html", # 汎用404エラーページ
            {"request": request, "lang": lang, "current_page": "board"},
            status_code=404
        )
    
    # [この部分は公開用リポジトリでは非公開にされています]

    # このスレッドについて、現在のユーザーがメッセージを送信する権限があるか確認する
    user: User | None = getattr(request.state, "current_user", None)
    is_permitted_to_chat = await post.is_permitted_to_chat(db, user.id if user else None)

    # 通知から開いたときでなくても、このスレッドの通知は見たことにする
    if user:
        await _mark_thread_notifications_read(request, db, user, thread_id)
        # [この部分は公開用リポジトリでは非公開にされています]

    # ブロックリストを取得
    blocker_user_id = user.id if user else None
    blocker_anonymous_id = request.cookies.get('brawlanonid') if not user else None
    
    if blocker_user_id or blocker_anonymous_id:
        # ユーザーIDか匿名IDが存在する場合のみ、DBからブロックリストを取得
        blocked_ids = await get_blocked_ids(
            db,
            blocker_user_id=blocker_user_id,
            blocker_anonymous_id=blocker_anonymous_id
        )
    else:
        # どちらのIDも存在しない場合は、空の辞書を生成
        blocked_ids = {"user_ids": [], "anonymous_ids": []}
    
    blocked_user_ids = blocked_ids["user_ids"]
    focus_message_id: int | None = None
    # 開こうとしたメッセージが削除済みのとき、代わりに示したメッセージの向き（"before" / "after" / "none"）
    focus_deleted_side: str | None = None
    has_more_older_messages = False
    has_more_newer_messages = False
    total_messages = 0
    messages: dict[int, dict] = {}

    # フォーカス対象が有効か確認
    if message_id is not None:
        focus_candidate = await get_message(db, message_id, include_deleted_message=True)
        if focus_candidate and focus_candidate.thread_id == thread_id:
            if not focus_candidate.is_deleted:
                focus_message_id = message_id
            else:
                # 削除済み（通報後にペナルティで削除された場合など）は、直前のメッセージを示して前後の流れを見られるようにする
                focus_message_id, focus_deleted_side = await _find_chat_focus_fallback(
                    db,
                    thread_id=thread_id,
                    deleted_message_id=message_id,
                    blocked_user_ids=blocked_user_ids,
                )

    try:
        if focus_message_id is not None:
            # 最新ウィンドウに含まれるか確認
            latest_messages, total_messages = await get_messages(
                db, per_page=CHAT_MESSAGES_INITIAL_LOAD, thread_id=thread_id
            )
            latest_ids = {m.id for m in latest_messages}
            if focus_message_id in latest_ids:
                messages_data = list(reversed(latest_messages))
                await attach_reply_to_previews(db, messages_data)
                await attach_token_gift_payloads(db, messages_data)
                for message in messages_data:
                    if _should_omit_chat_message(message, blocked_user_ids):
                        continue
                    messages[message.id] = await _payload_item_for_chat_message(db, message)
                has_more_older_messages = total_messages > len(messages_data)
                has_more_newer_messages = False
            else:
                payload, has_more_older_messages, has_more_newer_messages = await _fetch_chat_messages_around(
                    db,
                    thread_id=thread_id,
                    blocked_user_ids=blocked_user_ids,
                    around_message_id=focus_message_id,
                    per_page=CHAT_MESSAGES_INITIAL_LOAD,
                )
                for item in payload:
                    messages[item["data"]["id"]] = item
                total_messages = len(payload)
        else:
            messages_data, total_messages = await get_messages(
                db, per_page=CHAT_MESSAGES_INITIAL_LOAD, thread_id=thread_id
            )
            messages_data.reverse()
            await attach_reply_to_previews(db, messages_data)
            await attach_token_gift_payloads(db, messages_data)
            for message in messages_data:
                if _should_omit_chat_message(message, blocked_user_ids):
                    continue
                messages[message.id] = await _payload_item_for_chat_message(db, message)
            has_more_older_messages = total_messages > len(messages_data)
            has_more_newer_messages = False
    except DataBaseError as e:
        logger.error(f"メッセージ取得中にデータベースエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page")
    
    # テンプレートに渡すコンテキスト
    # テーマ掲示板（旧キャラクター図鑑スレッド含む）は、テーマ掲示板・通知画面からの遷移時のみ掲示板タブ所属
    brawler_for_chat = None
    theme_map_for_chat = None
    theme_board_colors: tuple[str, str] | None = None
    chat_current_page = "board"
    from_theme_board = from_source == "theme"
    from_notifications = from_source == "notifications"
    if is_theme_post_type(post.type):
        chat_current_page = "board" if from_theme_board or from_notifications else "tools"
        custom_settings = post.custom_settings or {}
        if post.category == THEME_CATEGORY_MAP:
            map_id_for_chat = custom_settings.get("map_id")
            if map_id_for_chat:
                try:
                    await ensure_catalog(db)
                    theme_map_for_chat = resolve_theme_map_display(int(map_id_for_chat))
                except Exception as e:
                    logger.warning(f"chat_thread: マップ情報の取得に失敗しました (map_id={map_id_for_chat}): {e}")
            if theme_map_for_chat:
                theme_board_colors = (theme_map_for_chat["board_c1"], theme_map_for_chat["board_c2"])
        else:
            brawler_id_for_chat = custom_settings.get("brawler_id")
            if brawler_id_for_chat:
                try:
                    brawler_obj = await get_brawler(int(brawler_id_for_chat), db)
                    brawler_for_chat = brawler_obj.to_dict() if brawler_obj else None
                except Exception as e:
                    logger.warning(f"chat_thread: キャラ情報の取得に失敗しました (brawler_id={brawler_id_for_chat}): {e}")
            theme_board_colors = get_theme_brawler_board_colors(brawler_for_chat.get("rarity") if brawler_for_chat else None)
        if theme_board_colors is None:
            theme_board_colors = get_theme_brawler_board_colors(None)

    host_main_account_tag: str | None = None
    host_main_account_name: str | None = None
    if post.host_id:
        try:
            host_user = await get_user(db, post.host_id)
            if host_user and host_user.main_account:
                host_main_account_tag = host_user.main_account
                host_main_account_name = await get_player_name(host_user.main_account, db)
        except Exception as e:
            logger.warning(
                f"chat_thread: 投稿者のメインアカウント取得に失敗: post_id={post.id}, error={e}"
            )
            host_main_account_tag = None
            host_main_account_name = None

    # なんでも掲示板の「大会」カテゴリー: 投稿の欄に付いた大会のリンクを出す
    general_tournament = None
    tournament_id_for_chat = _general_post_tournament_id(post)
    if tournament_id_for_chat:
        targets = await board_link_targets(db, [tournament_id_for_chat])
        general_tournament = board_link_for_post(targets.get(tournament_id_for_chat), post.host_id)

    token_gift_remaining_give_count = 0
    if user:
        token_gift_remaining_give_count = await get_remaining_give_count(db, user)

    # なんでも掲示板の自分の投稿: メニューの「この投稿をリポスト」の状態
    repost_state = (await get_general_post_repost_states(db, user, [post])).get(post.id)

    # チャットの上の箱（B-119 段階3）。開いたときの状態だけを描き、リアルタイムには更新しない
    # - なんでも・テーマ掲示板: 右上にいいね（数と、自分が押したか。掲示板の一覧と同じ集計のキャッシュ）
    # - チーム募集の自分の投稿: 右上に募集の終了・再開（掲示板のカードと同じく、投稿直後は終了できない）
    # - なんでもの外部リンク: 本文の下にリンクのボタン（条件付きの投稿は、条件を満たした人と投稿者だけが開ける）
    viewer_user_id = user.id if user else None
    is_post_host = post.is_owned_by(user_id=viewer_user_id, ip=get_ip(request))
    head_like = None
    if not post.is_deleted and (post.type == "general" or is_theme_post_type(post.type)):
        vote = (await get_general_post_vote_summary(db, [post.id], user_id=viewer_user_id)).get(post.id) or {}
        head_like = {
            "count": int(vote.get("up_vote_count", 0)),
            "mine": bool(vote.get("is_up_voted_by_current_user", False)),
        }
    head_recruit = None
    if post.type == "team" and not post.is_deleted and is_post_host:
        head_recruit = {
            "closed": post.is_effectively_closed,
            "created_at": post.created_at.astimezone(datetime.timezone.utc).isoformat() if post.created_at else "",
            "cooldown": TEAM_POST_CLOSE_COOLDOWN_SECONDS,
        }
    head_link = None
    if post.type == "general" and not post.is_deleted and post.link and post.category in GENERAL_LINK_CATEGORIES:
        head_link = {
            "url": post.link,
            "permitted": is_post_host or await post.is_permitted_to_click_link(db, user_id=viewer_user_id),
        }
    # チーム（今すぐ募集）・フレンド・クラブのほかの人の投稿: 本文の下に参加（フレンド申請）のボタン。
    # 押せないとき（募集の終了・条件を満たしていない・ログインしていない）も、グレーにして押すと理由を出す（カードと同じ）。自分の投稿には何も出さない
    head_join = None
    if (
        post.type in ("team", "friend", "club") and not post.is_deleted and post.link and not is_post_host
        and not (post.type == "team" and post.is_later_recruitment)
    ):
        join_closed = post.type == "team" and post.is_effectively_closed
        join_permitted = not join_closed and await post.is_permitted_to_click_link(db, user_id=viewer_user_id)
        main_account_name = None
        if not join_closed and not join_permitted and user and user.main_account:
            main_account_name = await get_player_name(user.main_account, db)
        head_join = {
            "url": post.link,
            "closed": join_closed,
            "permitted": join_permitted,
            "main_account_name": main_account_name,
        }
    activity_at = post.activity_at
    head_time = activity_at.astimezone(datetime.timezone.utc).isoformat() if activity_at else ""

    context = {
        "request": request,
        "lang": lang,
        "post": post,
        "messages": messages,
        "total_messages": total_messages,
        "has_more_older_messages": has_more_older_messages,
        "has_more_newer_messages": has_more_newer_messages,
        "focus_message_id": focus_message_id,
        "focus_deleted_side": focus_deleted_side,
        "is_permitted_to_chat": is_permitted_to_chat,
        "is_prohibit_posting": bool(user.is_prohibit_posting) if user else False,
        "current_user_tokens": user.tokens if user else 0,
        "token_gift_options": TOKEN_GIFT_OPTIONS,
        "token_gift_tiers": TOKEN_GIFT_TIER_BY_AMOUNT,
        "token_gift_comment_max_length": TOKEN_GIFT_COMMENT_MAX_LENGTH,
        "token_gift_remaining_give_count": token_gift_remaining_give_count,
        "blocked_ids": blocked_ids,
        "current_page": chat_current_page,
        # チャットは下部入力欄があるため、AdMobバナーはヘッダー直下(上部)に出す
        "admob_banner_position": "top",
        "hide_navigation_controls": True,
        "brawler": brawler_for_chat,
        "theme_map": theme_map_for_chat,
        "theme_board_colors": theme_board_colors,
        "from_theme_board": from_theme_board,
        "from_notifications": from_notifications,
        "host_main_account_tag": host_main_account_tag,
        "host_main_account_name": host_main_account_name,
        "general_tournament": general_tournament,
        "repost_state": repost_state,
        "head_like": head_like,
        "head_recruit": head_recruit,
        "head_link": head_link,
        "head_join": head_join,
        "head_time": head_time,
    }

    try:
        return templates.TemplateResponse("recruitment_board/chat.html", context)
    except Exception as render_err: # テンプレートレンダリングエラーも捕捉
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page")


@router.get("/chat/{thread_id}/messages", name="get_chat_messages")
async def get_chat_messages(
    request: Request,
    lang: str,
    thread_id: int,
    before_message_id: int | None = Query(None, ge=1, description="このIDより古いメッセージを取得する"),
    after_message_id: int | None = Query(None, ge=1, description="このIDより新しいメッセージを取得する"),
    around_message_id: int | None = Query(None, ge=1, description="このID周辺のメッセージを取得する"),
    edge: str | None = Query(None, pattern="^(oldest|newest)$", description="スレッドの最古/最新端のウィンドウを取得する"),
    per_page: int = Query(CHAT_MESSAGES_OLDER_LOAD, ge=1, le=CHAT_MESSAGES_OLDER_LOAD),
    db: asyncpg.Connection = Depends(get_shared_db),
):
    """チャットスレッドのメッセージを追加取得する（過去 / 未来 / 周辺 / 端）。"""
    post = await get_post(db, id=thread_id, include_deleted_post=True)
    if not post:
        raise HTTPException(status_code=404, detail="Chat thread not found")
    # [この部分は公開用リポジトリでは非公開にされています]

    mode_count = sum(
        1 for value in (before_message_id, after_message_id, around_message_id, edge) if value is not None
    )
    if mode_count != 1:
        raise HTTPException(
            status_code=400,
            detail="Specify exactly one of before_message_id, after_message_id, around_message_id, edge",
        )

    anchor_message = None
    if edge is None:
        anchor_id = before_message_id or after_message_id or around_message_id
        anchor_message = await get_message(db, anchor_id, include_deleted_message=True)
        if not anchor_message or anchor_message.thread_id != thread_id:
            raise HTTPException(status_code=400, detail="Invalid message anchor")

    user: User | None = getattr(request.state, "current_user", None)
    blocker_user_id = user.id if user else None
    blocker_anonymous_id = request.cookies.get("brawlanonid") if not user else None

    if blocker_user_id or blocker_anonymous_id:
        blocked_ids = await get_blocked_ids(
            db,
            blocker_user_id=blocker_user_id,
            blocker_anonymous_id=blocker_anonymous_id,
        )
    else:
        blocked_ids = {"user_ids": [], "anonymous_ids": []}

    try:
        if edge is not None:
            messages_payload, has_more_older, has_more_newer = await _fetch_chat_messages_payload(
                db,
                thread_id=thread_id,
                blocked_user_ids=blocked_ids["user_ids"],
                from_oldest=(edge == "oldest"),
                per_page=min(per_page, CHAT_MESSAGES_INITIAL_LOAD),
            )
        elif around_message_id is not None:
            if not anchor_message or anchor_message.is_deleted:
                raise HTTPException(status_code=400, detail="Invalid around_message_id")
            messages_payload, has_more_older, has_more_newer = await _fetch_chat_messages_around(
                db,
                thread_id=thread_id,
                blocked_user_ids=blocked_ids["user_ids"],
                around_message_id=around_message_id,
                per_page=min(per_page, CHAT_MESSAGES_INITIAL_LOAD),
            )
        elif before_message_id is not None:
            messages_payload, has_more_older, has_more_newer = await _fetch_chat_messages_payload(
                db,
                thread_id=thread_id,
                blocked_user_ids=blocked_ids["user_ids"],
                before_message_id=before_message_id,
                per_page=per_page,
            )
        else:
            messages_payload, has_more_older, has_more_newer = await _fetch_chat_messages_payload(
                db,
                thread_id=thread_id,
                blocked_user_ids=blocked_ids["user_ids"],
                after_message_id=after_message_id,
                per_page=per_page,
            )
    except DataBaseError as e:
        logger.error(f"メッセージ取得中にデータベースエラー (thread: {thread_id}): {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")

    return {
        "messages": messages_payload,
        "has_more": has_more_older,
        "has_more_older": has_more_older,
        "has_more_newer": has_more_newer,
    }


#* /---*---*---*---*---*---*---*---*/
#* 通知タブ
#* /---*---*---*---*---*---*---*---*/
def _normalize_notification_filter(notification_filter: str) -> str:
    if notification_filter not in VALID_NOTIFICATION_FILTERS:
        return "all"
    return notification_filter


@router.get("/notifications", name="notifications")
async def notifications(
    request: Request,
    lang: str,
    filter: str = Query("all", description="通知フィルター"),
    db: asyncpg.Connection = Depends(get_shared_db),
):
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        return RedirectResponse(
            url=str(request.url_for("team_recruitment_board", lang=lang)),
            status_code=status.HTTP_302_FOUND,
        )

    filter = _normalize_notification_filter(filter)
    try:
        # 開く前に読んだ時刻。これより新しい通知に「まだ見ていない」の印を付ける（既読にする前に取る）
        unread_since = (await get_notification_settings(db, user.id)).get("notifications_last_read_at")
        await mark_all_notifications_as_read(db, user.id)
        # 既読処理後はナビ／inbox バッジを即時非表示にする（ミドルウェア取得分を上書き）
        request.state.board_notification_context = empty_board_notification_context()
    except DataBaseError as e:
        logger.error(f"通知既読処理中にDBエラー (User ID: {user.id}): {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")

    context = {
        "request": request,
        "lang": lang,
        "current_page": "board",
        "filter": filter,
        "brawler_guide_notification_message_limit": BRAWLER_GUIDE_PARTICIPATED_THREAD_NOTIFICATION_LIMIT,
        # 一度も開いていない人は、すべての通知が「まだ見ていない」
        "unread_since_iso": unread_since.isoformat() if isinstance(unread_since, datetime.datetime) else "",
    }
    await _append_board_notification_context(context, db, user)
    return templates.TemplateResponse("recruitment_board/notifications.html", context)


@router.get("/notifications/badge", name="notifications_badge")
async def notifications_badge(
    request: Request,
    lang: str,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    """通知のバッジの数（board_live.js。通知が増えたと届いたときに、掲示板タブのほかの画面で取り直す）。"""
    user: User | None = getattr(request.state, "current_user", None)
    badge = empty_board_notification_context()
    if user:
        try:
            badge = await get_board_notification_context(
                db,
                user.id,
                unacked_penalty_count=getattr(user, "unacked_penalty_count", 0),
            )
        except Exception as e:
            logger.warning(f"通知のバッジの取得に失敗しました (User ID: {user.id}): {e}")
    return JSONResponse(
        {"show": bool(badge.get("show_notification_badge")), "text": badge.get("notification_badge_text") or ""},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/notifications/fragment", name="notifications_fragment")
async def notifications_fragment(
    request: Request,
    lang: str,
    filter: str = Query("all", description="通知フィルター"),
    page: int = BOARD_PAGE_QUERY,
    peek: bool = Query(False, description="新着の数を数えるだけ（既読にしない。board_live.js）"),
    db: asyncpg.Connection = Depends(get_shared_db),
):
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Login required")

    filter = _normalize_notification_filter(filter)
    try:
        # 画面の裏で新着を数えるとき（新着のボタンを出す前）は既読にしない。押して取り直したときに既読になる
        if page <= 1 and not peek:
            await mark_all_notifications_as_read(db, user.id)
            request.state.board_notification_context = empty_board_notification_context()
        notification_items, has_more = await get_notifications_for_display(
            db,
            user.id,
            notification_filter=filter,
            lang=lang,
            page=page,
            limit=NOTIFICATION_PAGE_SIZE,
        )
    except DataBaseError as e:
        logger.error(f"通知取得中にDBエラー (User ID: {user.id}): {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")

    context = {
        "request": request,
        "lang": lang,
        "filter": filter,
        "page": page,
        "has_more": has_more,
        "notifications": notification_items,
        "brawler_guide_notification_message_limit": BRAWLER_GUIDE_PARTICIPATED_THREAD_NOTIFICATION_LIMIT,
        "fragment_show_notification_badge": False,
        "fragment_notification_badge_text": "",
    }
    template_name = (
        "recruitment_board/fragments/notifications_append.html"
        if page > 1
        else "recruitment_board/fragments/notifications_fragment.html"
    )
    try:
        return templates.TemplateResponse(template_name, context)
    except Exception as render_err:
        logger.error(f"テンプレートのレンダリング中にエラーが発生しました: {render_err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error rendering page") from render_err


# [この部分は公開用リポジトリでは非公開にされています]


#* /---*---*---*---*---*---*---*---*/
#* 投稿作成関連のエンドポイント
#* /---*---*---*---*---*---*---*---*/
@router.get("/check-permission/{post_type}", name="check_post_permission")
async def check_post_permission(
    request: Request,
    post_type: str,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """投稿が認められているかどうかと、残りクールタイムを取得します。
    """
    user: User | None = getattr(request.state, "current_user", None)
    if post_type not in ["team", "friend", "club", "general"]:
        raise HTTPException(status_code=400, detail="Invalid post type")

    is_permitted, cooldown = await check_post_permitted(
        db,
        type=post_type,
        ip=get_ip(request),
        user_id=user.id if user else None
    )
    return {"is_permitted": is_permitted, "cooldown": int(cooldown)}

@router.get("/last-post/{post_type}", name="get_last_post_by_user")
async def get_last_post_by_user(
    request: Request,
    post_type: str,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """ユーザーが最後に行った投稿を取得します。
    """
    user: User | None = getattr(request.state, "current_user", None)
    
    try:
        post = await get_last_post(
            db,
            ip=get_ip(request),
            type=post_type,
            user_id=user.id if user else None
        )
    except DataBaseError as e:
        logger.error(f"最終投稿の取得中にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")

    if not post:
        raise HTTPException(status_code=404, detail="No recent post found")
    
    return post.to_dict()

@router.post("/parse-link", name="parse_invitation_link")
async def parse_invitation_link(
    request: LinkParseRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """ユーザーが入力した、ブロスタの招待リンクを含む可能性のあるテキストを解析し、抽出した情報を返します。
    """
    try:
        is_valid, link, region, tag, name = await check_invitation_link(
            db, text=request.text, type=request.type
        )
        return {
            "is_valid": is_valid,
            "link": link,
            "region": region,
            "tag": tag,
            "name": name
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (BrawlStarsAPIError, DataBaseError) as e:
        return {
            "is_valid": False,
            "error_message": "Failed to retrieve player/club data.",
            "detail": str(e)
        }

@router.post("/posts", name="create_new_post")
async def create_new_post(
    request: Request,
    post_data: PostCreateRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """投稿を作成します。
    """
    user: User | None = getattr(request.state, "current_user", None)
    try:
        post_id = await create_post(
            db=db,
            type=post_data.type,
            ip=get_ip(request),
            user_id=user.id if user else None,
            anonymous_id=request.cookies.get('brawlanonid'),
            region=post_data.region,
            host_player_tag=post_data.host_player_tag,
            host_club_tag=post_data.host_club_tag,
            link=post_data.link,
            comment=post_data.comment,
            conditions_application_type=post_data.conditions_application_type,
            category=post_data.category,
            mode=post_data.mode,
            hashtags=post_data.hashtags,
            custom_settings=post_data.custom_settings,
            permitted_ids=post_data.permitted_ids,
            prohibited_ids=post_data.prohibited_ids,
            required_highest_trophies=post_data.required_highest_trophies,
            required_current_trophies=post_data.required_current_trophies,
            required_ranked_highest_rank=post_data.required_ranked_highest_rank,
            required_ranked_current_rank=post_data.required_ranked_current_rank,
            required_ranked_highest_score=post_data.required_ranked_highest_score,
            required_ranked_current_score=post_data.required_ranked_current_score,
            required_solo_pl_rank=post_data.required_solo_pl_rank,
            required_max_power_brawlers=post_data.required_max_power_brawlers,
            required_prestige=post_data.required_prestige,
            other_conditions=post_data.other_conditions,
            is_later_recruitment=post_data.is_later_recruitment,
        )
        await touch_board_campaign_user(user.id if user else None)
        # 最近掲示板を使った人として、次に開くページから画面内の通知につなぐ（返信が届きやすいので）
        await live_notify.mark_board_active(user.id if user else None)
        # 一覧を見ている人に新着として届く（中身はそれぞれの画面が ids= で取り直す）
        await board_live.post_created(post_data.type, post_id)
        # [この部分は公開用リポジトリでは非公開にされています]
        return {"success": True, "post_id": post_id}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except DataBaseError as e:
        logger.error(f"投稿作成中にデータベースエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error while creating post.")
    
    
#* /---*---*---*---*---*---*---*---*/
#* 投稿操作関連のエンドポイント
#* /---*---*---*---*---*---*---*---*/
@router.delete("/posts/{post_id}", name="delete_post")
async def delete_post(
    request: Request,
    post_id: int,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """投稿を削除する。
    """
    user: User | None = getattr(request.state, "current_user", None)
    
    post = await get_post(db, id=post_id, include_deleted_post=True)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
        
    # 権限チェック ---
    is_staff_delete = bool(user and user.has_perm("board.delete_posts"))
    is_host = post.is_owned_by(user_id=user.id if user else None, ip=get_ip(request))

    if not is_staff_delete and not is_host:
        raise HTTPException(status_code=403, detail="You do not have permission to delete this post")
        
    was_deleted = bool(post.is_deleted)
    try:
        await post.delete(db)
        await touch_board_campaign_user(post.host_id)
        if not was_deleted:
            await board_live.post_deleted(post.type, post_id)
            await mission_service.undo_deleted(db, post.host_id, post_id=post_id)
        return {"success": True, "message": "Post deleted successfully"}
    except DataBaseError as e:
        logger.error(f"投稿(ID: {post_id})の削除中にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")


@router.post("/posts/{post_id}/close", name="close_post")
async def close_post(
    request: Request,
    post_id: int,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    """チーム募集投稿をクローズする（ホストのみ。投稿直後は不可）。"""
    user: User | None = getattr(request.state, "current_user", None)

    post = await get_post(db, id=post_id, include_deleted_post=True)
    if not post or post.is_deleted:
        raise HTTPException(status_code=404, detail="Post not found")
    if post.type != "team":
        raise HTTPException(status_code=400, detail="Only team posts can be closed")

    is_host = post.is_owned_by(user_id=user.id if user else None, ip=get_ip(request))
    if not is_host:
        raise HTTPException(status_code=403, detail="You do not have permission to close this post")

    remaining = post.seconds_until_close_allowed()
    if remaining > 0:
        raise HTTPException(
            status_code=400,
            detail="You can't close a post right after posting. Please wait.",
        )

    if post.is_effectively_closed:
        return {"success": True, "message": "Post already closed"}

    try:
        await post.close(db)
        await board_live.post_updated(post.type, post_id)
        return {"success": True, "message": "Post closed successfully"}
    except DataBaseError as e:
        logger.error(f"投稿(ID: {post_id})のクローズ中にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")


@router.post("/posts/{post_id}/reopen", name="reopen_post")
async def reopen_post(
    request: Request,
    post_id: int,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    """チーム募集投稿を再開する（ホストのみ）。"""
    user: User | None = getattr(request.state, "current_user", None)

    post = await get_post(db, id=post_id, include_deleted_post=True)
    if not post or post.is_deleted:
        raise HTTPException(status_code=404, detail="Post not found")
    if post.type != "team":
        raise HTTPException(status_code=400, detail="Only team posts can be reopened")

    is_host = post.is_owned_by(user_id=user.id if user else None, ip=get_ip(request))
    if not is_host:
        raise HTTPException(status_code=403, detail="You do not have permission to reopen this post")

    if not post.is_effectively_closed:
        return {"success": True, "message": "Post already open"}

    try:
        await post.reopen(db)
        await board_live.post_updated(post.type, post_id)
        return {"success": True, "message": "Post reopened successfully"}
    except DataBaseError as e:
        logger.error(f"投稿(ID: {post_id})の再開中にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")

@router.post("/posts/{post_id}/report", name="report_post")
async def report_post(
    request: Request,
    post_id: int,
    report_data: ReportCreateRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """投稿を通報する。
    """
    user: User | None = getattr(request.state, "current_user", None)

    # 投稿の存在確認
    post = await get_post(db, id=post_id)
    if not post:
        return JSONResponse(status_code=404, content={"detail": "Post to report not found"}) # 例外をJSONResponseで返すように変更
        
    try:
        await create_report(
            db=db,
            user_ip=get_ip(request),
            target_type="post",
            target_id=post_id,
            category=report_data.category,
            user_id=user.id if user else None,
            text=report_data.text
        )
        return {"success": True, "message": "Report submitted successfully"}
    except ValueError as e: # クールダウン中などのエラー
        return JSONResponse(status_code=429, content={"detail": str(e)})
    except DataBaseError as e:
        logger.error(f"投稿(ID: {post_id})の通報中にDBエラーが発生しました: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"detail": "Database error"})


@router.post("/posts/{post_id}/repost", name="repost_post")
async def repost_post(
    request: Request,
    post_id: int,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    """なんでも掲示板の自分の投稿をリポストする（トークンを使う。新規投稿とはみなさない）。"""
    lang = request.path_params.get("lang", "ja")
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        result = await repost_general_post(db, post_id=post_id, user=user)
    except PostRepostError as e:
        status_code = {"not_found": 404, "forbidden": 403, "prohibit_posting": 403}.get(e.code, 400)
        return JSONResponse(
            status_code=status_code,
            content={"success": False, "code": e.code, "detail": e.client_message(lang)},
        )
    except DataBaseError as e:
        logger.error(f"投稿(ID: {post_id})のリポスト中にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")

    # 「最新」の一番上に移るので、新着として届く
    await board_live.post_reposted(post_id)
    await live_notify.mark_board_active(user.id)
    return {
        "success": True,
        "message": "投稿をリポストしました" if lang == "ja" else "Post reposted",
        "tokens": result["tokens_after"],
        "reposted_at": result["reposted_at"],
        "post_available_at": result["post_available_at"],
        "user_available_at": result["user_available_at"],
    }


@router.post("/posts/{post_id}/good", name="toggle_post_good", response_model=GoodToggleResponse)
async def toggle_post_good(
    request: Request,
    post_id: int,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """なんでも掲示板投稿への👍をトグルする。"""
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        result = await toggle_general_post_up_vote(db, post_id=post_id, user_id=user.id)
        await handle_post_like_notification(
            db,
            post_id=post_id,
            actor_user_id=user.id,
            is_liked=bool(result["is_up_voted_by_current_user"]),
        )
        await touch_board_campaign_user(user.id)
        await live_notify.mark_board_active(user.id)
        # 一覧を見ている人のいいねの数が変わる
        await board_live.like_count_changed(result.get("post_type"), post_id, result["up_vote_count"])
        # [この部分は公開用リポジトリでは非公開にされています]
        return {
            "success": True,
            "up_vote_count": result["up_vote_count"],
            "is_up_voted_by_current_user": result["is_up_voted_by_current_user"]
        }
    except ValueError as e:
        # 削除済み投稿へのいいねなど想定内。ERRORログも例外ハンドラも経由させない
        detail = str(e)
        status_code = 404 if detail == "投稿が見つかりません" else 400
        logger.info(f"投稿(ID:{post_id})へのグッド操作を拒否: {detail}")
        return JSONResponse(status_code=status_code, content={"detail": detail})
    except DataBaseError as e:
        logger.error(f"投稿(ID: {post_id})へのいいね操作中にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")
    

#* /---*---*---*---*---*---*---*---*/
#* メッセージ関連のエンドポイント
#* /---*---*---*---*---*---*---*---*/
@router.websocket("/ws/chat/{thread_id}")
async def websocket_endpoint(
    websocket: WebSocket,
    thread_id: int
):
    """チャットスレッドのWebSocket接続を処理し、双方向通信を行う"""
    # 1. まず接続を許可 (プロキシ等のタイムアウトを防止)
    await websocket.accept()

    user_info = {"id": None, "name": "Guest", "icon_path": None}
    denied = False  # 見られないチャットへの接続（閉じて、後始末の配信もしない）

    try:
        # 接続初期化処理 ---
        # 2. 短時間だけDB接続を取得してユーザー情報を取得
        try:
            async with get_db_connection_for_bg_task() as db_conn:
                session = websocket.scope.get("session")
                user_id_str = session.get("user_id") if session else None
                user: User | None = None
                if user_id_str:
                    user = await get_user(db_conn, int(user_id_str))

                if user and not user.is_invalid:
                    user_info["id"] = user.id
                    user_info["name"] = user.name
                    if user.main_account:
                        icon_id = await get_player_icon_from_db(user.main_account, db_conn)
                        user_info["icon_path"] = "/" + get_icon_path(icon_id)
                # [この部分は公開用リポジトリでは非公開にされています]
        except Exception as e:
            logger.error(f"WebSocket初期化中にエラー (スレッド: {thread_id}): {e}", exc_info=True)
            # エラー時もGuestとして扱うためにreturnはしない

        # [この部分は公開用リポジトリでは非公開にされています]

        # 3. 接続処理とリスナー開始
        await manager.connect(websocket, thread_id)
        logger.debug(f"WebSocket接続確立 (スレッド: {thread_id}, ユーザー: {user_info['name']})")

        # 4. メッセージ受信ループ (ここではDB接続を保持しない)
        while True:
            try:
                payload = await websocket.receive_json()
                event_type = payload.get("type")
                logger.debug(f"受信データ (スレッド: {thread_id}): {payload}")

                # メッセージ処理後、manager.broadcastでRedisに発行する
                if event_type == "typing_start":
                    await manager.broadcast(
                        thread_id,
                        {"type": "user_typing", "data": user_info}
                    )
                elif event_type == "typing_stop":
                    await manager.broadcast(
                        thread_id,
                        {"type": "user_stopped_typing", "data": {"id": user_info["id"]}}
                    )
                # 画面を表示している間（viewing は45秒おきに届く）は、このスレッドの通知を作らない
                elif event_type in ("viewing", "away"):
                    if user_info["id"]:
                        await set_thread_viewing(user_info["id"], thread_id, event_type == "viewing")
                else:
                    logger.warning(f"未定義のイベントタイプを受信: {event_type}")

            except WebSocketDisconnect:
                break # ループを抜けてfinallyへ
            except json.JSONDecodeError:
                logger.warning("不正なJSONデータを受信しました")
                continue
            except RuntimeError as e:
                if "WebSocket is not connected" in str(e):
                    logger.debug(f"WebSocket接続が既に閉じられています (スレッド: {thread_id})")
                    break
                logger.error(
                    f"WebSocketメッセージ処理中に予期せぬエラー (スレッド: {thread_id}): {e}",
                    exc_info=True
                )
                continue
            except Exception as e:
                logger.error(
                    f"WebSocketメッセージ処理中に予期せぬエラー (スレッド: {thread_id}): {e}",
                    exc_info=True
                )
                continue

    finally:
        # 終了処理 ---
        logger.debug(f"WebSocket接続終了 (スレッド: {thread_id}, ユーザー: {user_info['name']})")
        if not denied:
            # タイピング終了を通知
            await manager.broadcast(
                thread_id,
                {"type": "user_stopped_typing", "data": {"id": user_info["id"]}}
            )
            if user_info["id"]:
                await set_thread_viewing(user_info["id"], thread_id, False)
            await manager.disconnect(websocket, thread_id)

@router.websocket("/ws/live")
async def board_live_websocket(websocket: WebSocket):
    """掲示板の一覧のリアルタイム更新（board_live.js）。?board= の一覧のできごとと、ログインしていれば自分あての通知が届く。

    配るのは ID・数だけ（app/services/board_live.py）。クライアントからは何も送らない。画面が隠れたらクライアントが切る。
    """
    await websocket.accept()
    channels: list[str] = []
    board = websocket.query_params.get("board", "")
    if board in board_live.LIVE_BOARDS:
        channels.append(board_live.channel(board))
    # 通知は「増えた」ことだけを届け、数はクライアントが自分の権限で取り直す（セッションは署名つき）。
    # 画面内の通知（/{lang}/boards/ws/notify）につないでいるページ（noti=0）は、そちらから届くので入れない
    session = websocket.scope.get("session")
    user_id = str(session.get("user_id") or "") if session else ""
    if user_id.isdigit() and websocket.query_params.get("noti") != "0":
        channels.append(board_live.user_channel(int(user_id)))
    if not channels:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    try:
        for channel_name in channels:
            await realtime_hub.join(websocket, channel_name)
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    except RuntimeError as e:
        logger.debug(f"掲示板一覧のWebSocketが閉じられました: {e}")
    except Exception as e:
        # 文字でないフレーム（KeyError）など。クライアントからは何も送らない決まりなので、閉じるだけ
        logger.debug(f"掲示板一覧のWebSocketを閉じました ({type(e).__name__}): {e}")
    finally:
        await realtime_hub.leave(websocket)


@router.post("/chat/{thread_id}/messages", name="create_chat_message")
async def create_chat_message(
    request: Request,
    thread_id: int,
    message_data: MessageCreateRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """チャットスレッドに新しいメッセージを送信する。
    """
    user: User | None = getattr(request.state, "current_user", None)
    
    # 投稿(スレッド)の存在確認
    post = await get_post(db, id=thread_id)
    if not post:
        raise HTTPException(status_code=404, detail="Chat thread not found")

    # 権限チェック ---
    # フロントエンドの制御だけでなく、バックエンドでも必ず検証します。
    is_permitted = await post.is_permitted_to_chat(db, user.id if user else None)
    if not is_permitted:
        raise HTTPException(status_code=403, detail="You do not have permission to post in this chat")

    try:
        # 本文の「@名前」から、メンションした人を読み取る（範囲はスレッド主と最近書いた人。ゲストは数えない）
        mentions = await resolve_board_mentions(db, post, user.id if user else None, message_data.message)
        message_id = await create_message(
            db=db,
            thread_id=thread_id,
            ip=get_ip(request),
            message=message_data.message,
            user_id=user.id if user else None,
            reply_to_message_id=message_data.reply_to_message_id,
            mentions=mentions,
        )
        
        # トークンとアドバンスミッション
        if user:
            if post.type == "general":
                await user.check_and_claim_advance_mission(db, "chat_general")
            elif is_theme_post_type(post.type):
                await user.check_and_claim_advance_mission(db, "chat_brawler")
        if is_theme_post_type(post.type):
            await invalidate_theme_board_posts_cache()
        
        # WebSocketで新しいメッセージをブロードキャスト
        new_message = await get_message(db, message_id)
        if new_message:
            await attach_reply_to_previews(db, [new_message])
            # まず、ブロードキャスト用のデータを辞書として準備
            broadcast_message_data = _censor_message_dict(new_message.to_dict())

            # フィルタリング済みのデータをブロードキャストする
            await manager.broadcast(
                thread_id,
                {
                    "type": "new_message",
                    "data": {
                        "message": broadcast_message_data, # フィルタリング済みの辞書を使用
                        "reactions": []
                    }
                }
            )
        # キャッシュを更新: message_count をインクリメントし、post キャッシュを削除
        try:
            cache_key = f"message_count:{thread_id}"
            await cache_module.adjust_cache_counter_if_exists(cache_key, delta=1, ttl=15)
            await cache_module.delete_cache(f"post:{thread_id}")
        except Exception as e:
            logger.debug(f"キャッシュ更新に失敗しました (thread: {thread_id}): {e}")
        await _publish_board_live_chat(db, post.type, thread_id, new_message=True)

        if user:
            await create_message_notifications(
                db,
                thread_id=thread_id,
                message_id=message_id,
                sender_user_id=user.id,
                reply_to_message_id=message_data.reply_to_message_id,
                mention_user_ids=[mention["id"] for mention in mentions],
            )
            await touch_board_campaign_user(user.id)
            await live_notify.mark_board_active(user.id)
            # [この部分は公開用リポジトリでは非公開にされています]

        return {"success": True, "message_id": message_id}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except DataBaseError as e:
        logger.error(f"メッセージ作成中 (thread_id={thread_id}) にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")


@router.get("/chat/{thread_id}/mention-candidates", name="get_chat_mention_candidates")
async def get_chat_mention_candidates(
    request: Request,
    thread_id: int,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """入力欄で「@」を打ったときの候補（スレッド主と、最近書いた人）。画面ごとに最初の1回だけ呼ばれる。
    """
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Login required")

    post = await get_post(db, id=thread_id)
    if not post:
        raise HTTPException(status_code=404, detail="Chat thread not found")
    if not await post.is_permitted_to_chat(db, user.id):
        raise HTTPException(status_code=403, detail="You do not have permission to post in this chat")

    try:
        return {"ok": True, "items": await get_cached_board_mention_candidates(db, post)}
    except DataBaseError as e:
        logger.error(f"メンション候補の取得中 (thread_id={thread_id}, user_id={user.id}) にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")


@router.get("/chat/{thread_id}/notification-setting", name="get_thread_notification_setting")
async def get_thread_notification_setting(
    request: Request,
    thread_id: int,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """チャット画面のメニュー用に、このスレッドの通知状態を返す（メニューを開いた時のみ呼ばれる）。
    """
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Login required")

    post = await get_post(db, id=thread_id)
    if not post:
        raise HTTPException(status_code=404, detail="Chat thread not found")

    try:
        return await get_thread_notification_state(db, user.id, post)
    except DataBaseError as e:
        logger.error(f"スレッド通知設定の取得中 (thread_id={thread_id}, user_id={user.id}) にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")


@router.post("/chat/{thread_id}/notification-setting", name="update_thread_notification_setting")
async def update_thread_notification_setting(
    request: Request,
    thread_id: int,
    setting_data: ThreadNotificationSettingRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """このスレッドの通知オン/オフ（テーマ掲示板では直近のみに戻すも可）を設定する。
    """
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Login required")
    if setting_data.mode not in VALID_THREAD_NOTIFICATION_MODES:
        raise HTTPException(status_code=400, detail="Invalid mode")

    post = await get_post(db, id=thread_id)
    if not post or post.is_deleted:
        raise HTTPException(status_code=404, detail="Chat thread not found")

    try:
        state = await set_thread_notification_mode(db, user.id, post, setting_data.mode)
    except DataBaseError as e:
        logger.error(f"スレッド通知設定の更新中 (thread_id={thread_id}, user_id={user.id}) にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")
    # 通知をオンにしたスレッドの書き込みが、画面内にも届くように（コメントせずに通知だけオンにしたとき）
    if setting_data.mode != THREAD_NOTIFICATION_MODE_OFF:
        await live_notify.mark_board_active(user.id)
    return state


def _token_gift_error_response(exc: TokenGiftError, lang: str) -> JSONResponse:
    status_code = 400
    if exc.code in {"prohibit_posting", "permission", "forbidden"}:
        status_code = 403
    elif exc.code == "not_found":
        status_code = 404
    return JSONResponse(
        status_code=status_code,
        content={"success": False, "code": exc.code, "detail": exc.client_message(lang)},
    )


@router.post("/chat/{thread_id}/token-gifts/validate", name="validate_chat_token_gift")
async def validate_chat_token_gift(
    request: Request,
    thread_id: int,
    gift_data: TokenGiftCreateRequest,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    lang = request.path_params.get("lang", "ja")
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    post = await get_post(db, thread_id, include_deleted_post=True)
    if not post or post.is_deleted:
        raise HTTPException(status_code=404, detail="Thread not found")

    try:
        preview = await validate_token_gift(
            db,
            post=post,
            giver=user,
            recipient_user_id=gift_data.recipient_user_id,
            amount=gift_data.amount,
            comment=gift_data.comment,
            giver_ip=get_ip(request),
            lang=lang,
        )
    except TokenGiftError as e:
        return _token_gift_error_response(e, lang)
    except DataBaseError as e:
        logger.error(f"トークン進呈判定中 (thread_id={thread_id}) にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")

    recipient_name = preview["recipient_name"]
    amount_text = format_token_amount(preview["amount"])
    confirm_message = (
        f"{recipient_name}さんに{amount_text}トークンを贈りますか？"
        if lang == "ja"
        else f"Gift {amount_text} tokens to {recipient_name}?"
    )
    return {
        "success": True,
        "confirm_message": confirm_message,
        "amount": preview["amount"],
        "fee": preview["fee"],
        "recipient_name": recipient_name,
        "giver_tokens_before": preview["giver_tokens_before"],
        "giver_tokens_after": preview["giver_tokens_after"],
    }


@router.post("/chat/{thread_id}/token-gifts", name="create_chat_token_gift")
async def create_chat_token_gift(
    request: Request,
    thread_id: int,
    gift_data: TokenGiftCreateRequest,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    lang = request.path_params.get("lang", "ja")
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    post = await get_post(db, thread_id, include_deleted_post=True)
    if not post or post.is_deleted:
        raise HTTPException(status_code=404, detail="Thread not found")

    try:
        result = await create_token_gift(
            db,
            post=post,
            giver=user,
            recipient_user_id=gift_data.recipient_user_id,
            amount=gift_data.amount,
            comment=gift_data.comment,
            giver_ip=get_ip(request),
            lang=lang,
        )
        new_message = await get_message(db, result["message_id"])
        if new_message:
            await attach_token_gift_payloads(db, [new_message])
            broadcast_message_data = _censor_message_dict(new_message.to_dict())
            await manager.broadcast(
                thread_id,
                {
                    "type": "new_message",
                    "data": {
                        "message": broadcast_message_data,
                        "reactions": [],
                    },
                },
            )
        try:
            cache_key = f"message_count:{thread_id}"
            await cache_module.adjust_cache_counter_if_exists(cache_key, delta=1, ttl=15)
            await cache_module.delete_cache(f"post:{thread_id}")
        except Exception as e:
            logger.debug(f"キャッシュ更新に失敗しました (thread: {thread_id}): {e}")
        if is_theme_post_type(post.type):
            await invalidate_theme_board_posts_cache()
        await _publish_board_live_chat(db, post.type, thread_id, new_message=True)

        await create_token_gift_notification(
            db,
            thread_id=thread_id,
            message_id=result["message_id"],
            giver_user_id=user.id,
            recipient_user_id=result["recipient_user_id"],
        )

        amount_text = format_token_amount(result["amount"])
        before_text = format_token_amount(result["giver_tokens_before"])
        after_text = format_token_amount(result["giver_tokens_after"])
        success_message = (
            f"{result['recipient_name']}さんに{amount_text}トークンを贈りました\n"
            f"（自分のトークン数: {before_text} → {after_text}）"
            if lang == "ja"
            else (
                f"Gifted {amount_text} tokens to {result['recipient_name']}\n"
                f"(Your tokens: {before_text} → {after_text})"
            )
        )
        await touch_board_campaign_user(user.id)
        await live_notify.mark_board_active(user.id)
        return {
            "success": True,
            "message": success_message,
            "message_id": result["message_id"],
            "tokens": result["giver_tokens_after"],
        }
    except TokenGiftError as e:
        return _token_gift_error_response(e, lang)
    except DataBaseError as e:
        logger.error(f"トークン進呈中 (thread_id={thread_id}) にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")


@router.delete("/messages/{message_id}/token-gift-comment", name="delete_token_gift_comment")
async def delete_token_gift_comment_endpoint(
    request: Request,
    message_id: int,
    db: asyncpg.Connection = Depends(get_shared_db),
):
    lang = request.path_params.get("lang", "ja")
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        thread_id = await delete_token_gift_comment(
            db,
            message_id=message_id,
            actor=user,
            lang=lang,
        )
        await manager.broadcast(
            thread_id,
            {"type": "token_gift_comment_deleted", "data": {"message_id": message_id}},
        )
        return {"success": True}
    except TokenGiftError as e:
        return _token_gift_error_response(e, lang)
    except DataBaseError as e:
        logger.error(f"トークン進呈コメント削除中 (message_id={message_id}) にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")


@router.delete("/messages/{message_id}", name="delete_message")
async def delete_message(
    request: Request,
    message_id: int,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """メッセージを削除する。
    """
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    message = await get_message(db, id=message_id, include_deleted_message=True)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")
    if message.message_type == TOKEN_GIFT_MESSAGE_TYPE:
        raise HTTPException(status_code=400, detail="Token gift comments must be deleted via the gift comment endpoint")

    # 権限チェック ---
    if not user.has_perm("chat.delete_messages") and message.user_id != user.id:
        raise HTTPException(status_code=403, detail="You do not have permission to delete this message")
        
    try:
        thread_id = message.thread_id # 削除前にスレッドIDを保持
        await message.delete(db)
        await touch_board_campaign_user(message.user_id)
        await mission_service.undo_deleted(db, message.user_id, message_id=message_id)

        # メッセージが削除されたことをブロードキャスト
        await manager.broadcast(
            thread_id,
            {"type": "delete_message", "data": {"message_id": message_id}}
        )
        # キャッシュを更新: message_count をデクリメントし、post キャッシュを削除
        try:
            cache_key = f"message_count:{thread_id}"
            await cache_module.adjust_cache_counter_if_exists(cache_key, delta=-1, ttl=15)
            await cache_module.delete_cache(f"post:{thread_id}")
        except Exception as e:
            logger.debug(f"キャッシュ更新に失敗しました (thread: {thread_id}): {e}")
        thread_post_type = await db.fetchval("SELECT type FROM posts WHERE id = $1", thread_id)
        await _publish_board_live_chat(db, thread_post_type, thread_id, new_message=False)

        return {"success": True}
    except DataBaseError as e:
        logger.error(f"メッセージ(ID: {message_id})の削除中にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")

@router.post("/messages/{message_id}/report", name="report_message")
async def report_message(
    request: Request,
    message_id: int,
    report_data: ReportCreateRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """メッセージを通報する。
    """
    user: User | None = getattr(request.state, "current_user", None)

    # メッセージの存在確認
    message = await get_message(db, id=message_id)
    if not message:
        return JSONResponse(status_code=404, content={"detail": "Message to report not found"}) # 例外をJSONResponseで返すように変更
    if message.message_type == "warning":
        return JSONResponse(status_code=400, content={"detail": "This message cannot be reported"})
    if message.message_type == TOKEN_GIFT_MESSAGE_TYPE:
        try:
            gift_row = await db.fetchrow(
                "SELECT comment, is_comment_deleted FROM token_gifts WHERE message_id = $1",
                message_id,
            )
        except asyncpg.PostgresError as e:
            logger.error(f"トークン進呈の通報前確認中にDBエラー (メッセージ:{message_id}): {e}", exc_info=True)
            return JSONResponse(status_code=500, content={"detail": "Database error"})
        if not gift_row or gift_row["is_comment_deleted"] or not (gift_row["comment"] or "").strip():
            return JSONResponse(status_code=400, content={"detail": "This gift cannot be reported"})
        
    try:
        await create_report(
            db=db,
            user_ip=get_ip(request),
            target_type="message",
            target_id=message_id,
            category=report_data.category,
            user_id=user.id if user else None,
            text=report_data.text
        )
        return {"success": True, "message": "Report submitted successfully"}
    except ValueError as e: # クールダウン中などのエラー
        return JSONResponse(status_code=429, content={"detail": str(e)})
    except DataBaseError as e:
        logger.error(f"メッセージ(ID: {message_id})の通報中にDBエラーが発生しました: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"detail": "Database error"})

def _reaction_error(status_code: int, code: str, detail: str) -> JSONResponse:
    """リアクションのエラー。画面は code で文言を出し分ける。"""
    return JSONResponse(status_code=status_code, content={"detail": detail, "code": code})


@router.post("/messages/{message_id}/reactions", name="add_message_reaction")
async def add_message_reaction(
    request: Request,
    message_id: int,
    reaction_data: ReactionCreateRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """メッセージにリアクションを追加する（複数の種類を付けられる。1メッセージの種類数には上限がある）。
    """
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    emoji = reaction_rules.normalize_emoji(reaction_data.emoji)
    if not emoji:
        return _reaction_error(400, "invalid_emoji", "This reaction is not available")
    if not await reaction_rules.consume_rate_limit(user.id):
        return _reaction_error(429, "rate_limited", "Too many reactions")

    # メッセージの存在確認
    message = await get_message(db, id=message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")
    if message.message_type not in ("message", TOKEN_GIFT_MESSAGE_TYPE, "warning"):
        raise HTTPException(status_code=400, detail="Reactions are not allowed on this message")

    try:
        if not await reaction_rules.has_room_for(db, message_id, emoji):
            return _reaction_error(400, "too_many_kinds", "This message has too many kinds of reactions")
        reaction_id = await add_reaction(db, message_id, user.id, emoji)

        # 新しいリアクションをブロードキャスト
        # リアクション情報をDBから取得
        row = await db.fetchrow("SELECT * FROM reactions WHERE id = $1", reaction_id)
        reaction_dict = None
        if row:
            new_reaction = await Reaction.from_db(row, db)
            reaction_dict = new_reaction.to_dict()
            await manager.broadcast(
                message.thread_id,
                {"type": "new_reaction", "data": reaction_dict}
            )
            await handle_message_reaction_notification(
                db,
                message_id=message_id,
                actor_user_id=user.id,
                reaction_id=reaction_id,
                is_added=True,
            )
        await touch_board_campaign_user(user.id)
        await live_notify.mark_board_active(user.id)
        # [この部分は公開用リポジトリでは非公開にされています]

        return {"success": True, "reaction_id": reaction_id, "reaction": reaction_dict}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except asyncpg.UniqueViolationError:
        # 連打・競合による想定内の重複。ERRORログも例外ハンドラも経由させない
        return JSONResponse(
            status_code=409,
            content={"detail": "You have already reacted with this emoji"},
        )
    except (DataBaseError, asyncpg.PostgresError) as e:
        logger.error(f"リアクション追加中 (message_id={message_id}) にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")


async def _delete_reaction_and_broadcast(db: asyncpg.Connection, reaction: Reaction) -> None:
    """リアクションを削除して配信する。同じ人がほかの絵文字も付けている間は、相手への通知を残す。"""
    await keep_reaction_notification_on_remove(db, reaction_id=reaction.id, message_id=reaction.message_id, actor_user_id=reaction.user_id)
    await reaction.delete(db)
    await touch_board_campaign_user(reaction.user_id)
    thread_row = await db.fetchrow("SELECT thread_id FROM messages WHERE id = $1", reaction.message_id)
    if thread_row:
        await manager.broadcast(
            thread_row['thread_id'],
            {
                "type": "delete_reaction",
                "data": {
                    "reaction_id": reaction.id,
                    "message_id": reaction.message_id
                }
            }
        )


@router.delete("/messages/{message_id}/reactions", name="delete_my_message_reaction")
async def delete_my_message_reaction(
    request: Request,
    message_id: int,
    emoji: str = Query(..., max_length=32),
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """自分が付けたリアクションを絵文字で指定して外す（付いていなければ何もしない）。
    """
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    normalized = reaction_rules.normalize_emoji(emoji) or emoji
    if not await reaction_rules.consume_rate_limit(user.id):
        return _reaction_error(429, "rate_limited", "Too many reactions")
    try:
        row = await db.fetchrow(
            "SELECT * FROM reactions WHERE message_id = $1 AND user_id = $2 AND emoji = $3",
            message_id, user.id, normalized,
        )
        if not row:
            return {"success": True, "deleted": False}
        await _delete_reaction_and_broadcast(db, await Reaction.from_db(row, db))
        return {"success": True, "deleted": True}
    except (DataBaseError, asyncpg.PostgresError) as e:
        logger.error(f"リアクション削除中 (message_id={message_id}) にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")


@router.delete("/reactions/{reaction_id}", name="delete_reaction")
async def delete_reaction(
    request: Request,
    reaction_id: int,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """リアクションを削除する。
    """
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    
    # リアクション情報をDBから直接取得
    try:
        row = await db.fetchrow("SELECT * FROM reactions WHERE id = $1", reaction_id)
    except asyncpg.PostgresError as e:
        raise HTTPException(status_code=500, detail="Database error")
    if not row:
        raise HTTPException(status_code=404, detail="Reaction not found")
        
    reaction = await Reaction.from_db(row, db)

    # 権限チェック ---
    if not user.has_perm("chat.delete_messages") and reaction.user_id != user.id:
        raise HTTPException(status_code=403, detail="You do not have permission to delete this reaction")
    if reaction.user_id == user.id and not await reaction_rules.consume_rate_limit(user.id):
        return _reaction_error(429, "rate_limited", "Too many reactions")

    try:
        await _delete_reaction_and_broadcast(db, reaction)
        return {"success": True}
    except (DataBaseError, asyncpg.PostgresError) as e:
        logger.error(f"リアクション(ID: {reaction_id})の削除中にDBエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Database error")


#* /---*---*---*---*---*---*---*---*/
#* 許可ID/禁止ID関連のエンドポイント
#* /---*---*---*---*---*---*---*---*/
@router.post("/posts/{post_id}/permitted-users", name="add_permitted_user")
async def add_permitted_user(
    request: Request,
    post_id: int,
    manage_data: UserManageRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """投稿の許可IDリストにユーザーを追加する"""
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    post = await get_post(db, id=post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    # 権限チェック: 投稿主のみが操作可能 ---
    if post.host_id != user.id:
        raise HTTPException(status_code=403, detail="Only the post host can perform this action")

    await post.add_permitted_id(db, manage_data.user_id)
    return {"success": True}

@router.delete("/posts/{post_id}/permitted-users/{user_to_manage_id}", name="remove_permitted_user")
async def remove_permitted_user(
    request: Request,
    post_id: int,
    user_to_manage_id: int,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """投稿の許可IDリストからユーザーを削除する"""
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    post = await get_post(db, id=post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    if post.host_id != user.id:
        raise HTTPException(status_code=403, detail="Only the post host can perform this action")

    await post.remove_permitted_id(db, user_to_manage_id)
    return {"success": True}

@router.post("/posts/{post_id}/prohibited-users", name="add_prohibited_user")
async def add_prohibited_user(
    request: Request,
    post_id: int,
    manage_data: UserManageRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """投稿の禁止IDリストにユーザーを追加する"""
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    post = await get_post(db, id=post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    if post.host_id != user.id:
        raise HTTPException(status_code=403, detail="Only the post host can perform this action")

    await post.add_prohibited_id(db, manage_data.user_id)
    return {"success": True}

@router.delete("/posts/{post_id}/prohibited-users/{user_to_manage_id}", name="remove_prohibited_user")
async def remove_prohibited_user(
    request: Request,
    post_id: int,
    user_to_manage_id: int,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """投稿の禁止IDリストからユーザーを削除する"""
    user: User | None = getattr(request.state, "current_user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")

    post = await get_post(db, id=post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    if post.host_id != user.id:
        raise HTTPException(status_code=403, detail="Only the post host can perform this action")

    await post.remove_prohibited_id(db, user_to_manage_id)
    return {"success": True}


#* /---*---*---*---*---*---*---*---*/
#* ブロック関連のエンドポイント
#* /---*---*---*---*---*---*---*---*/
class BlockUserRequest(BaseModel):
    blocked_user_id: int | None = None
    blocked_anonymous_id: str | None = None
    # ブロックのきっかけになった投稿 (ゲストをブロックした場合に、ブロック一覧での表示に使う)
    source_post_id: int | None = None

@router.post("/users/block", name="block_user")
async def block_user(
    request: Request,
    block_data: BlockUserRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """指定したユーザーをブロックする"""
    user: User | None = getattr(request.state, "current_user", None)
    
    try:
        success = await create_user_block(
            db,
            blocker_user_id=user.id if user else None,
            blocker_anonymous_id=request.cookies.get('brawlanonid') if not user else None,
            blocked_user_id=block_data.blocked_user_id,
            blocked_anonymous_id=block_data.blocked_anonymous_id,
            source_post_id=block_data.source_post_id,
        )
        return {"success": success}
    except (ValueError, DataBaseError) as e:
        logger.error(f"ブロック処理中にエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/users/unblock", name="unblock_user")
async def unblock_user(
    request: Request,
    block_data: BlockUserRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """指定したユーザーのブロックを解除する"""
    user: User | None = getattr(request.state, "current_user", None)
    
    try:
        success = await delete_user_block(
            db,
            blocker_user_id=user.id if user else None,
            blocker_anonymous_id=request.cookies.get('brawlanonid') if not user else None,
            blocked_user_id=block_data.blocked_user_id,
            blocked_anonymous_id=block_data.blocked_anonymous_id
        )
        return {"success": success}
    except (ValueError, DataBaseError) as e:
        logger.error(f"ブロック解除処理中にエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail=str(e))
