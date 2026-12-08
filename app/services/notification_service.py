import asyncpg
import datetime
import html
from typing import Any

from app.core.cache import delete_cache, get_cache, get_redis, is_transient_redis_error, log_transient_redis_warning, set_cache
from app.core.logger import logger
from app.core.templating import censor_filter
from app.exceptions.custom_exceptions import DataBaseError
from app.services import board_live, live_notify, push_rules, push_service
from app.services.board_service import get_message, get_post, get_player_icon_from_db, is_theme_post_type
from app.services.user_service import get_blocked_ids, get_user
from app.utils.utils import get_icon_path

NOTIFICATION_LIST_LIMIT = 1000
NOTIFICATION_PAGE_SIZE = 100
BRAWLER_GUIDE_PARTICIPATED_THREAD_NOTIFICATION_LIMIT = 3
# 同じ人が同じメッセージへのリアクションを付け外ししたとき、この間に作り直す通知は最初の時刻のままにする（新着として出し直さない）
REACTION_NOTIFICATION_COOLDOWN_SECONDS = 600

NOTIFICATION_TYPE_POST_LIKE = "post_like"
NOTIFICATION_TYPE_OWN_POST_MESSAGE = "own_post_message"
NOTIFICATION_TYPE_PARTICIPATED_THREAD_MESSAGE = "participated_thread_message"
NOTIFICATION_TYPE_SUBSCRIBED_THREAD_MESSAGE = "subscribed_thread_message"
NOTIFICATION_TYPE_MESSAGE_REPLY = "message_reply"
NOTIFICATION_TYPE_MESSAGE_MENTION = "message_mention"
NOTIFICATION_TYPE_MESSAGE_REACTION = "message_reaction"
NOTIFICATION_TYPE_TOKEN_GIFT = "token_gift"
NOTIFICATION_TYPE_ADMIN_WARNING = "admin_warning"
# フィードバックへの運営からの個別返信・公開の回答の掲載（feedback_service が作る。設定ではオフにできない）
NOTIFICATION_TYPE_FEEDBACK_REPLY = "feedback_reply"
NOTIFICATION_TYPE_FEEDBACK_ANSWER = "feedback_answer"
FEEDBACK_NOTIFICATION_TYPES = (NOTIFICATION_TYPE_FEEDBACK_REPLY, NOTIFICATION_TYPE_FEEDBACK_ANSWER)
# 掲示板企画の結果の発表（応募した全員に共通の文。当選は書かない。board_campaign_prizes.publish_due_results）
NOTIFICATION_TYPE_BOARD_CAMPAIGN_RESULT = "board_campaign_result"
# 運営から本人に届く通知（「Brawl Insights 運営」として出し、通知の設定に関わらず表示する）
STAFF_NOTIFICATION_TYPES = (*FEEDBACK_NOTIFICATION_TYPES, NOTIFICATION_TYPE_BOARD_CAMPAIGN_RESULT)

AGGREGATED_NOTIFICATION_TYPES = {
    NOTIFICATION_TYPE_POST_LIKE,
    NOTIFICATION_TYPE_MESSAGE_REACTION,
}

NOTIFICATION_GROUP_ID_SQL = f"""
    CASE
        WHEN notification_type = '{NOTIFICATION_TYPE_POST_LIKE}' THEN post_id
        WHEN notification_type = '{NOTIFICATION_TYPE_MESSAGE_REACTION}' THEN message_id
        ELSE id
    END
"""

NOTIFICATION_TYPE_SETTING_KEYS = {
    NOTIFICATION_TYPE_POST_LIKE: "notification_post_like_enabled",
    NOTIFICATION_TYPE_OWN_POST_MESSAGE: "notification_own_post_message_enabled",
    NOTIFICATION_TYPE_PARTICIPATED_THREAD_MESSAGE: "notification_participated_thread_message_enabled",
    NOTIFICATION_TYPE_MESSAGE_REPLY: "notification_message_reply_enabled",
    NOTIFICATION_TYPE_MESSAGE_MENTION: "notification_message_mention_enabled",
    NOTIFICATION_TYPE_MESSAGE_REACTION: "notification_message_reaction_enabled",
    NOTIFICATION_TYPE_TOKEN_GIFT: "notification_token_gift_enabled",
}

VALID_NOTIFICATION_FILTERS = frozenset({
    "all",
    *NOTIFICATION_TYPE_SETTING_KEYS,
    NOTIFICATION_TYPE_SUBSCRIBED_THREAD_MESSAGE,
    "admin_warning",
    NOTIFICATION_TYPE_FEEDBACK_REPLY,
    NOTIFICATION_TYPE_FEEDBACK_ANSWER,
    NOTIFICATION_TYPE_BOARD_CAMPAIGN_RESULT,
})

MESSAGE_NOTIFICATION_TYPE_PRIORITY = (
    NOTIFICATION_TYPE_MESSAGE_REPLY,
    NOTIFICATION_TYPE_MESSAGE_MENTION,
    NOTIFICATION_TYPE_OWN_POST_MESSAGE,
    NOTIFICATION_TYPE_PARTICIPATED_THREAD_MESSAGE,
    NOTIFICATION_TYPE_SUBSCRIBED_THREAD_MESSAGE,
)

# スレッド単位の通知オフで抑止する種別（リプライ・メンション・リアクションは抑止しない）
THREAD_MESSAGE_NOTIFICATION_TYPES = frozenset({
    NOTIFICATION_TYPE_OWN_POST_MESSAGE,
    NOTIFICATION_TYPE_PARTICIPATED_THREAD_MESSAGE,
})

# 対象のスレッドを開くと既読になる種別（スレッドを見ている間に届いたものは作らない。ギフトだけは既読で作る）
# いいねはリンク先が自分の投稿の一覧、警告は確認するまで消えないため対象外
THREAD_READ_NOTIFICATION_TYPES = (
    NOTIFICATION_TYPE_OWN_POST_MESSAGE,
    NOTIFICATION_TYPE_PARTICIPATED_THREAD_MESSAGE,
    NOTIFICATION_TYPE_SUBSCRIBED_THREAD_MESSAGE,
    NOTIFICATION_TYPE_MESSAGE_REPLY,
    NOTIFICATION_TYPE_MESSAGE_MENTION,
    NOTIFICATION_TYPE_MESSAGE_REACTION,
    NOTIFICATION_TYPE_TOKEN_GIFT,
)
# チャット画面が表示されている間、画面から45秒おきに延ばす（隠れたとき・切断したときは消す）
THREAD_VIEWING_TTL_SECONDS = 90

THREAD_NOTIFICATION_MODE_ON = "on"
THREAD_NOTIFICATION_MODE_OFF = "off"
THREAD_NOTIFICATION_MODE_DEFAULT = "default"
VALID_THREAD_NOTIFICATION_MODES = frozenset({
    THREAD_NOTIFICATION_MODE_ON,
    THREAD_NOTIFICATION_MODE_OFF,
    THREAD_NOTIFICATION_MODE_DEFAULT,
})

POST_TYPE_LABELS_JA = {
    "team": "チーム募集",
    "friend": "フレンド募集",
    "club": "クラブ募集",
    "general": "なんでも掲示板",
    "theme": "テーマ掲示板",
    "brawler_guide": "テーマ掲示板",
}

POST_TYPE_LABELS_EN = {
    "team": "team recruitment",
    "friend": "friend recruitment",
    "club": "club recruitment",
    "general": "general board",
    "theme": "theme board",
    "brawler_guide": "theme board",
}


def _badge_cache_key(user_id: int) -> str:
    return f"notification_badge_count:{user_id}"


def _settings_cache_key(user_id: int) -> str:
    return f"notification_settings:{user_id}"


def _thread_overrides_cache_key(thread_id: int) -> str:
    return f"thread_notification_overrides:{thread_id}"


def _thread_viewing_key(user_id: int, thread_id: int) -> str:
    return f"board_chat_viewing:{user_id}:{thread_id}"


async def invalidate_notification_cache(user_id: int) -> None:
    await delete_cache(_badge_cache_key(user_id))
    await delete_cache(_settings_cache_key(user_id))


async def set_thread_viewing(user_id: int, thread_id: int, viewing: bool) -> None:
    """チャット画面を表示しているか（WebSocket から）。表示している間に届く通知は作らない。"""
    redis_client = get_redis()
    if redis_client is None:
        return
    key = _thread_viewing_key(user_id, thread_id)
    try:
        if viewing:
            await redis_client.set(key, 1, ex=THREAD_VIEWING_TTL_SECONDS)
        else:
            await redis_client.delete(key)
    except Exception as e:
        if is_transient_redis_error(e):
            log_transient_redis_warning(f"チャットの表示状態のRedis操作中に一時的なエラー (key: {key}): {e}")
        else:
            logger.warning(f"チャットの表示状態のRedis操作中にエラー (key: {key}): {e}")


async def get_thread_viewing_user_ids(thread_id: int, user_ids) -> set[int]:
    """user_ids のうち、いまそのスレッドのチャット画面を表示している人（MGET 1回）。"""
    ids = list(dict.fromkeys(int(u) for u in user_ids if u))
    redis_client = get_redis()
    if redis_client is None or not ids:
        return set()
    try:
        values = await redis_client.mget([_thread_viewing_key(u, thread_id) for u in ids])
    except Exception as e:
        if is_transient_redis_error(e):
            log_transient_redis_warning(f"チャットの表示状態の取得中に一時的なエラー (スレッド: {thread_id}): {e}")
        else:
            logger.warning(f"チャットの表示状態の取得中にエラー (スレッド: {thread_id}): {e}")
        return set()
    return {u for u, value in zip(ids, values) if value}


async def get_notification_settings(db: asyncpg.Connection, user_id: int) -> dict[str, bool | datetime.datetime | None]:
    cache_key = _settings_cache_key(user_id)
    cached = await get_cache(cache_key)
    if cached:
        if cached.get("notifications_last_read_at"):
            cached["notifications_last_read_at"] = datetime.datetime.fromisoformat(cached["notifications_last_read_at"])
        return cached

    try:
        row = await db.fetchrow(
            """
            SELECT notification_badge_enabled,
                   notification_post_like_enabled,
                   notification_own_post_message_enabled,
                   notification_participated_thread_message_enabled,
                   notification_message_reply_enabled,
                   notification_message_mention_enabled,
                   notification_message_reaction_enabled,
                   notification_token_gift_enabled,
                   notifications_last_read_at
            FROM users
            WHERE id = $1
            """,
            user_id,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e

    if not row:
        raise ValueError("User not found")

    settings = {
        "notification_badge_enabled": bool(row["notification_badge_enabled"]),
        "notification_post_like_enabled": bool(row["notification_post_like_enabled"]),
        "notification_own_post_message_enabled": bool(row["notification_own_post_message_enabled"]),
        "notification_participated_thread_message_enabled": bool(row["notification_participated_thread_message_enabled"]),
        "notification_message_reply_enabled": bool(row["notification_message_reply_enabled"]),
        "notification_message_mention_enabled": bool(row["notification_message_mention_enabled"]),
        "notification_message_reaction_enabled": bool(row["notification_message_reaction_enabled"]),
        "notification_token_gift_enabled": bool(row["notification_token_gift_enabled"]),
        "notifications_last_read_at": row["notifications_last_read_at"],
    }
    cache_value = settings.copy()
    if cache_value["notifications_last_read_at"]:
        cache_value["notifications_last_read_at"] = cache_value["notifications_last_read_at"].isoformat()
    await set_cache(cache_key, cache_value, ttl=600)
    return settings


async def update_notification_setting(
    db: asyncpg.Connection,
    user_id: int,
    setting_key: str,
    enabled: bool,
) -> None:
    allowed_keys = {
        "notification_badge_enabled",
        "notification_post_like_enabled",
        "notification_own_post_message_enabled",
        "notification_participated_thread_message_enabled",
        "notification_message_reply_enabled",
        "notification_message_mention_enabled",
        "notification_message_reaction_enabled",
        "notification_token_gift_enabled",
    }
    if setting_key not in allowed_keys:
        raise ValueError("Invalid notification setting key")

    try:
        await db.execute(
            f"UPDATE users SET {setting_key} = $1 WHERE id = $2",
            enabled,
            user_id,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e

    await invalidate_notification_cache(user_id)


async def mark_all_notifications_as_read(db: asyncpg.Connection, user_id: int) -> None:
    try:
        await db.execute(
            "UPDATE users SET notifications_last_read_at = NOW() WHERE id = $1",
            user_id,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e
    await invalidate_notification_cache(user_id)


async def mark_thread_notifications_as_read(
    db: asyncpg.Connection,
    user_id: int,
    thread_id: int,
    last_read_at: datetime.datetime | None,
) -> int:
    """スレッドを開いたときに、そのスレッドの未読の通知を既読にする。既読にした件数を返す。"""
    try:
        status = await db.execute(
            """
            UPDATE board_notifications SET read_at = NOW()
            WHERE recipient_user_id = $1
              AND notification_type = ANY($2::text[])
              AND post_id = $3
              AND read_at IS NULL
              AND ($4::timestamptz IS NULL OR created_at > $4::timestamptz)
            """,
            user_id,
            list(THREAD_READ_NOTIFICATION_TYPES),
            thread_id,
            last_read_at,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e
    count = int(status.split()[-1])
    if count:
        await delete_cache(_badge_cache_key(user_id))
    # このスレッドの一般メッセージのプッシュ通知は、次の新着でまた1回送る
    await push_service.reset_thread(user_id, thread_id)
    return count


def _is_type_enabled(settings: dict[str, bool | datetime.datetime | None], notification_type: str) -> bool:
    setting_key = NOTIFICATION_TYPE_SETTING_KEYS.get(notification_type)
    if not setting_key:
        return True
    return bool(settings.get(setting_key, True))


async def _is_actor_blocked(
    db: asyncpg.Connection,
    recipient_user_id: int,
    actor_user_id: int,
) -> bool:
    blocked_ids = await get_blocked_ids(db, blocker_user_id=recipient_user_id, blocker_anonymous_id=None)
    return actor_user_id in blocked_ids["user_ids"]


async def _create_notification(
    db: asyncpg.Connection,
    *,
    recipient_user_id: int,
    notification_type: str,
    actor_user_id: int,
    post_id: int | None = None,
    message_id: int | None = None,
    post_vote_id: int | None = None,
    reaction_id: int | None = None,
    created_at: datetime.datetime | None = None,
    viewing: bool | None = None,
) -> None:
    """viewing: 受け取る人がそのスレッドを見ているか（呼び出し側でまとめて調べたとき。None ならここで調べる）。"""
    if recipient_user_id == actor_user_id:
        return

    settings = await get_notification_settings(db, recipient_user_id)
    if not _is_type_enabled(settings, notification_type):
        return

    # スレッドを見ている間に届いたものは作らない（ギフトは記録に残すため、既読で作る）
    is_read = False
    if post_id and notification_type in THREAD_READ_NOTIFICATION_TYPES:
        if viewing is None:
            viewing = recipient_user_id in await get_thread_viewing_user_ids(post_id, [recipient_user_id])
        if viewing:
            if notification_type != NOTIFICATION_TYPE_TOKEN_GIFT:
                return
            is_read = True

    if await _is_actor_blocked(db, recipient_user_id, actor_user_id):
        return

    try:
        notification_id = await db.fetchval(
            """
            INSERT INTO board_notifications (
                recipient_user_id, notification_type, actor_user_id,
                post_id, message_id, post_vote_id, reaction_id, created_at, read_at
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, COALESCE($8::timestamptz, NOW()), CASE WHEN $9 THEN NOW() END)
            RETURNING id
            """,
            recipient_user_id,
            notification_type,
            actor_user_id,
            post_id,
            message_id,
            post_vote_id,
            reaction_id,
            created_at,
            is_read,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e

    if not is_read:
        await invalidate_notification_cache(recipient_user_id)
        # 掲示板タブを見ていれば、通知のバッジ・通知の画面の新着ボタンに届く（board_live.js）
        await board_live.notification_added(recipient_user_id)
        # プッシュ通知（送るかどうか・まとめるかは worker が決める）
        await push_service.enqueue_board(
            notification_id=notification_id,
            recipient_user_id=recipient_user_id,
            notification_type=notification_type,
            actor_user_id=actor_user_id,
            post_id=post_id,
            message_id=message_id,
        )
        # 画面内の通知（つないでいる人だけ。js/notify_live.js）
        await live_notify.publish_board(
            db,
            recipient_user_id=recipient_user_id,
            notification_type=notification_type,
            actor_user_id=actor_user_id,
            post_id=post_id,
            message_id=message_id,
            reaction_id=reaction_id,
        )


async def create_admin_warning_notification(
    db: asyncpg.Connection,
    *,
    recipient_user_id: int,
    actor_user_id: int,
    post_id: int | None = None,
    message_id: int | None = None,
) -> int | None:
    """警告対象者への専用通知。ブロック設定や通知オフでは抑制しない。作った通知の id を返す。

    ペナルティのトランザクションの中で呼ばれるので、プッシュ通知はコミットの後で呼び出し側が積む（push_service.enqueue_board）。
    """
    if not recipient_user_id or recipient_user_id == actor_user_id:
        return None
    try:
        notification_id = await db.fetchval(
            """
            INSERT INTO board_notifications (
                recipient_user_id, notification_type, actor_user_id,
                post_id, message_id
            ) VALUES ($1, $2, $3, $4, $5)
            RETURNING id
            """,
            recipient_user_id,
            NOTIFICATION_TYPE_ADMIN_WARNING,
            actor_user_id,
            post_id,
            message_id,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e
    await invalidate_notification_cache(recipient_user_id)
    return notification_id


async def handle_post_like_notification(
    db: asyncpg.Connection,
    *,
    post_id: int,
    actor_user_id: int,
    is_liked: bool,
    post_vote_id: int | None = None,
) -> None:
    if is_liked:
        try:
            post_row = await db.fetchrow(
                "SELECT host_id, type, is_deleted FROM posts WHERE id = $1",
                post_id,
            )
        except asyncpg.PostgresError as e:
            raise DataBaseError(e) from e

        if not post_row or post_row["is_deleted"] or post_row["type"] != "general":
            return

        host_id = post_row["host_id"]
        if not host_id:
            return

        if post_vote_id is None:
            vote_row = await db.fetchrow(
                "SELECT id FROM post_votes WHERE post_id = $1 AND user_id = $2 AND vote_type = 1",
                post_id,
                actor_user_id,
            )
            post_vote_id = vote_row["id"] if vote_row else None

        await _create_notification(
            db,
            recipient_user_id=host_id,
            notification_type=NOTIFICATION_TYPE_POST_LIKE,
            actor_user_id=actor_user_id,
            post_id=post_id,
            post_vote_id=post_vote_id,
        )
        return

    try:
        rows = await db.fetch(
            """
            DELETE FROM board_notifications
            WHERE notification_type = $1
              AND actor_user_id = $2
              AND post_id = $3
            RETURNING recipient_user_id
            """,
            NOTIFICATION_TYPE_POST_LIKE,
            actor_user_id,
            post_id,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e

    for row in rows:
        await invalidate_notification_cache(row["recipient_user_id"])


async def _get_thread_notification_overrides(db: asyncpg.Connection, thread_id: int) -> dict[int, str]:
    """スレッドに対してユーザーが明示的に設定した通知モードを {user_id: mode} で返す。"""
    cache_key = _thread_overrides_cache_key(thread_id)
    cached = await get_cache(cache_key)
    if cached is not None:
        return {int(user_id): mode for user_id, mode in cached}

    try:
        rows = await db.fetch(
            "SELECT user_id, mode FROM thread_notification_settings WHERE thread_id = $1",
            thread_id,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e

    # JSONのキーは文字列化されるため、ペアのリストでキャッシュする（空でもキャッシュする）
    await set_cache(cache_key, [[row["user_id"], row["mode"]] for row in rows], ttl=600)
    return {row["user_id"]: row["mode"] for row in rows}


async def _get_thread_notification_default(
    db: asyncpg.Connection,
    *,
    user_id: int,
    post: Any,
    settings: dict[str, bool | datetime.datetime | None],
) -> bool:
    """スレッド個別設定が無い場合に、そのスレッドの新着メッセージが通知されるかを返す。"""
    is_theme = is_theme_post_type(post.type)
    if not is_theme and post.host_id == user_id and _is_type_enabled(settings, NOTIFICATION_TYPE_OWN_POST_MESSAGE):
        return True
    if not _is_type_enabled(settings, NOTIFICATION_TYPE_PARTICIPATED_THREAD_MESSAGE):
        return False
    try:
        return bool(await db.fetchval(
            """
            SELECT EXISTS (
                SELECT 1
                FROM messages
                WHERE thread_id = $1
                  AND user_id = $2
                  AND is_deleted = FALSE
                  AND COALESCE(message_type, 'message') = 'message'
            )
            """,
            post.id,
            user_id,
        ))
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e


def _build_thread_notification_state(
    *,
    mode: str | None,
    default_on: bool,
    post: Any,
    settings: dict[str, bool | datetime.datetime | None],
) -> dict[str, Any]:
    return {
        "mode": mode,
        "default_on": default_on,
        "is_theme": is_theme_post_type(post.type),
        "recent_limit": BRAWLER_GUIDE_PARTICIPATED_THREAD_NOTIFICATION_LIMIT,
        "reply_enabled": _is_type_enabled(settings, NOTIFICATION_TYPE_MESSAGE_REPLY),
        "mention_enabled": _is_type_enabled(settings, NOTIFICATION_TYPE_MESSAGE_MENTION),
        "reaction_enabled": _is_type_enabled(settings, NOTIFICATION_TYPE_MESSAGE_REACTION),
    }


async def get_thread_notification_state(db: asyncpg.Connection, user_id: int, post: Any) -> dict[str, Any]:
    """チャット画面のメニュー表示用に、スレッドの通知状態を返す。"""
    settings = await get_notification_settings(db, user_id)
    overrides = await _get_thread_notification_overrides(db, post.id)
    return _build_thread_notification_state(
        mode=overrides.get(user_id),
        default_on=await _get_thread_notification_default(db, user_id=user_id, post=post, settings=settings),
        post=post,
        settings=settings,
    )


async def set_thread_notification_mode(db: asyncpg.Connection, user_id: int, post: Any, mode: str) -> dict[str, Any]:
    """スレッドの通知モードを保存し、更新後の状態を返す。

    指定モードがデフォルト動作と同じ場合は行を削除し、テーブルを最小限に保つ。
    テーマ掲示板のデフォルト(直近のみ通知)は 'on'(全件通知) とは別扱い。
    """
    if mode not in VALID_THREAD_NOTIFICATION_MODES:
        raise ValueError("Invalid thread notification mode")

    settings = await get_notification_settings(db, user_id)
    default_on = await _get_thread_notification_default(db, user_id=user_id, post=post, settings=settings)
    is_theme = is_theme_post_type(post.type)
    use_default = (
        mode == THREAD_NOTIFICATION_MODE_DEFAULT
        or (mode == THREAD_NOTIFICATION_MODE_OFF and not default_on)
        or (mode == THREAD_NOTIFICATION_MODE_ON and default_on and not is_theme)
    )

    try:
        if use_default:
            await db.execute(
                "DELETE FROM thread_notification_settings WHERE user_id = $1 AND thread_id = $2",
                user_id,
                post.id,
            )
        else:
            await db.execute(
                """
                INSERT INTO thread_notification_settings (user_id, thread_id, mode)
                VALUES ($1, $2, $3)
                ON CONFLICT (user_id, thread_id)
                DO UPDATE SET mode = EXCLUDED.mode, updated_at = NOW()
                """,
                user_id,
                post.id,
                mode,
            )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e

    await delete_cache(_thread_overrides_cache_key(post.id))
    logger.info(
        f"スレッド通知設定を変更しました (User ID: {user_id}, Thread ID: {post.id}, "
        f"mode: {mode}, stored: {'default' if use_default else mode})"
    )
    return _build_thread_notification_state(
        mode=None if use_default else mode,
        default_on=default_on,
        post=post,
        settings=settings,
    )


async def _create_brawler_guide_participated_recipient_ids(
    db: asyncpg.Connection,
    *,
    thread_id: int,
    message_id: int,
    sender_user_id: int,
) -> list[int]:
    """キャラクター図鑑スレッドで、参加通知対象のユーザーID一覧を返す。"""
    try:
        recipient_rows = await db.fetch(
            """
            WITH latest_user_messages AS (
                SELECT DISTINCT ON (user_id) user_id, id AS last_user_msg_id
                FROM messages
                WHERE thread_id = $1
                  AND user_id IS NOT NULL
                  AND is_deleted = FALSE
                  AND id < $2
                  AND COALESCE(message_type, 'message') = 'message'
                ORDER BY user_id, id DESC
            )
            SELECT lum.user_id
            FROM latest_user_messages lum
            WHERE lum.user_id != $3
              AND (
                  SELECT COUNT(*)
                  FROM messages m
                  WHERE m.thread_id = $1
                    AND m.is_deleted = FALSE
                    AND m.user_id IS NOT NULL
                    AND m.user_id != lum.user_id
                    AND m.id > lum.last_user_msg_id
                    AND m.id <= $2
                    AND COALESCE(m.message_type, 'message') = 'message'
              ) <= $4
            """,
            thread_id,
            message_id,
            sender_user_id,
            BRAWLER_GUIDE_PARTICIPATED_THREAD_NOTIFICATION_LIMIT,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e

    return [row["user_id"] for row in recipient_rows]


async def _create_notification_with_message_priority(
    db: asyncpg.Connection,
    *,
    recipient_user_id: int,
    candidate_types: set[str],
    actor_user_id: int,
    post_id: int,
    message_id: int,
    viewing: bool,
) -> None:
    """候補種別のうち、優先度が高く設定がオンのもの1件だけ通知する。"""
    settings = await get_notification_settings(db, recipient_user_id)
    for notification_type in MESSAGE_NOTIFICATION_TYPE_PRIORITY:
        if notification_type not in candidate_types:
            continue
        if not _is_type_enabled(settings, notification_type):
            continue
        await _create_notification(
            db,
            recipient_user_id=recipient_user_id,
            notification_type=notification_type,
            actor_user_id=actor_user_id,
            post_id=post_id,
            message_id=message_id,
            viewing=viewing,
        )
        return


async def create_message_notifications(
    db: asyncpg.Connection,
    *,
    thread_id: int,
    message_id: int,
    sender_user_id: int,
    reply_to_message_id: int | None = None,
    mention_user_ids: list[int] | None = None,
) -> None:
    """mention_user_ids: 本文でメンションした人（呼び出し側で範囲を確かめたもの）。"""
    if not sender_user_id:
        return

    source_message = await get_message(db, message_id, include_deleted_message=True)
    if not source_message or source_message.message_type != "message":
        return

    post = await get_post(db, thread_id)
    if not post or post.is_deleted:
        return

    candidates: dict[int, set[str]] = {}

    def add_candidate(user_id: int | None, notification_type: str) -> None:
        if not user_id or user_id == sender_user_id:
            return
        candidates.setdefault(user_id, set()).add(notification_type)

    if reply_to_message_id is not None:
        reply_target = await get_message(db, reply_to_message_id, include_deleted_message=True)
        if (
            reply_target
            and not reply_target.is_deleted
            and reply_target.thread_id == thread_id
            and reply_target.user_id
            and reply_target.user_id != sender_user_id
        ):
            add_candidate(reply_target.user_id, NOTIFICATION_TYPE_MESSAGE_REPLY)

    for mentioned_user_id in mention_user_ids or []:
        add_candidate(mentioned_user_id, NOTIFICATION_TYPE_MESSAGE_MENTION)

    if is_theme_post_type(post.type):
        for participant_id in await _create_brawler_guide_participated_recipient_ids(
            db,
            thread_id=thread_id,
            message_id=message_id,
            sender_user_id=sender_user_id,
        ):
            add_candidate(participant_id, NOTIFICATION_TYPE_PARTICIPATED_THREAD_MESSAGE)
    else:
        if post.host_id:
            add_candidate(post.host_id, NOTIFICATION_TYPE_OWN_POST_MESSAGE)

        try:
            participant_rows = await db.fetch(
                """
                SELECT DISTINCT user_id
                FROM messages
                WHERE thread_id = $1
                  AND user_id IS NOT NULL
                  AND user_id != $2
                  AND is_deleted = FALSE
                  AND id < $3
                  AND COALESCE(message_type, 'message') = 'message'
                """,
                thread_id,
                sender_user_id,
                message_id,
            )
        except asyncpg.PostgresError as e:
            raise DataBaseError(e) from e

        for row in participant_rows:
            add_candidate(row["user_id"], NOTIFICATION_TYPE_PARTICIPATED_THREAD_MESSAGE)

    # スレッドごとの通知オン/オフを反映（キャッシュ済みのため通常はDBアクセスなし）
    overrides = await _get_thread_notification_overrides(db, thread_id)
    for override_user_id, mode in overrides.items():
        if override_user_id == sender_user_id:
            continue
        if mode == THREAD_NOTIFICATION_MODE_OFF:
            candidate_types = candidates.get(override_user_id)
            if candidate_types:
                candidate_types -= THREAD_MESSAGE_NOTIFICATION_TYPES
                if not candidate_types:
                    del candidates[override_user_id]
        elif mode == THREAD_NOTIFICATION_MODE_ON:
            candidate_types = candidates.setdefault(override_user_id, set())
            settings = await get_notification_settings(db, override_user_id)
            # 既存の候補種別がどれも通知される設定なら、そのまま通常の種別で通知する
            if not any(_is_type_enabled(settings, ntype) for ntype in candidate_types):
                candidate_types.add(NOTIFICATION_TYPE_SUBSCRIBED_THREAD_MESSAGE)

    # いまこのスレッドを見ている人には作らない（受け取る人全員の分を MGET 1回で調べる）
    viewing_user_ids = await get_thread_viewing_user_ids(post.id, candidates.keys())
    for recipient_user_id, candidate_types in candidates.items():
        await _create_notification_with_message_priority(
            db,
            recipient_user_id=recipient_user_id,
            candidate_types=candidate_types,
            actor_user_id=sender_user_id,
            post_id=post.id,
            message_id=message_id,
            viewing=recipient_user_id in viewing_user_ids,
        )


async def handle_message_reaction_notification(
    db: asyncpg.Connection,
    *,
    message_id: int,
    actor_user_id: int,
    reaction_id: int | None = None,
    is_added: bool = True,
) -> None:
    message = await get_message(db, message_id)
    if not message or message.is_deleted or not message.user_id:
        return
    if message.message_type not in ("message", "token_gift", "warning"):
        return

    if is_added:
        # 同じ人が同じメッセージに別の絵文字も付けたときは、通知を増やさない（一覧では人ごとにまとめて出る）
        try:
            exists = await db.fetchval(
                """
                SELECT 1 FROM board_notifications
                WHERE recipient_user_id = $1 AND notification_type = $2 AND message_id = $3 AND actor_user_id = $4
                LIMIT 1
                """,
                message.user_id,
                NOTIFICATION_TYPE_MESSAGE_REACTION,
                message_id,
                actor_user_id,
            )
        except asyncpg.PostgresError as e:
            raise DataBaseError(e) from e
        if exists:
            return
        await _create_notification(
            db,
            recipient_user_id=message.user_id,
            notification_type=NOTIFICATION_TYPE_MESSAGE_REACTION,
            actor_user_id=actor_user_id,
            post_id=message.thread_id,
            message_id=message_id,
            reaction_id=reaction_id,
            created_at=await _reaction_notification_first_time(actor_user_id, message_id),
        )
        return

    try:
        if reaction_id is not None:
            rows = await db.fetch(
                """
                DELETE FROM board_notifications
                WHERE notification_type = $1
                  AND reaction_id = $2
                RETURNING recipient_user_id
                """,
                NOTIFICATION_TYPE_MESSAGE_REACTION,
                reaction_id,
            )
        else:
            rows = await db.fetch(
                """
                DELETE FROM board_notifications
                WHERE notification_type = $1
                  AND actor_user_id = $2
                  AND message_id = $3
                RETURNING recipient_user_id
                """,
                NOTIFICATION_TYPE_MESSAGE_REACTION,
                actor_user_id,
                message_id,
            )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e

    for row in rows:
        await invalidate_notification_cache(row["recipient_user_id"])


async def _reaction_notification_first_time(actor_user_id: int, message_id: int) -> datetime.datetime | None:
    """付け外しを繰り返したときに、通知を最初の時刻で作り直すための時刻。初めて（または時間が経った）なら None。"""
    redis_client = get_redis()
    if redis_client is None:
        return None
    key = f"reaction_notification_first:{actor_user_id}:{message_id}"
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        if await redis_client.set(key, now.isoformat(), ex=REACTION_NOTIFICATION_COOLDOWN_SECONDS, nx=True):
            return None
        value = await redis_client.get(key)
    except Exception as e:
        if is_transient_redis_error(e):
            log_transient_redis_warning(f"リアクション通知の時刻のRedis操作中に一時的なエラー (key: {key}): {e}")
        else:
            logger.error(f"リアクション通知の時刻のRedis操作中にエラー (key: {key}): {e}", exc_info=True)
        return None
    if isinstance(value, bytes):
        value = value.decode()
    try:
        return datetime.datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


async def keep_reaction_notification_on_remove(
    db: asyncpg.Connection,
    *,
    reaction_id: int,
    message_id: int,
    actor_user_id: int | None,
) -> None:
    """リアクションを外す前に呼ぶ。同じ人がほかの絵文字も付けていれば、通知をそちらに付け替えて残す。

    通知は付けたリアクションと一緒に消える（外部キーの CASCADE）ため、付け替えなければ残りのリアクションの通知まで消える。
    """
    if not actor_user_id:
        return
    try:
        recipient_user_id = await db.fetchval("SELECT user_id FROM messages WHERE id = $1", message_id)
        if not recipient_user_id:
            return
        await db.execute(
            """
            UPDATE board_notifications
            SET reaction_id = (
                SELECT id FROM reactions
                WHERE message_id = $3 AND user_id = $4 AND id <> $5
                ORDER BY id
                LIMIT 1
            )
            WHERE recipient_user_id = $1 AND notification_type = $2 AND message_id = $3 AND reaction_id = $5
              AND EXISTS (SELECT 1 FROM reactions WHERE message_id = $3 AND user_id = $4 AND id <> $5)
            """,
            recipient_user_id,
            NOTIFICATION_TYPE_MESSAGE_REACTION,
            message_id,
            actor_user_id,
            reaction_id,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e


async def create_token_gift_notification(
    db: asyncpg.Connection,
    *,
    thread_id: int,
    message_id: int,
    giver_user_id: int,
    recipient_user_id: int,
) -> None:
    await _create_notification(
        db,
        recipient_user_id=recipient_user_id,
        notification_type=NOTIFICATION_TYPE_TOKEN_GIFT,
        actor_user_id=giver_user_id,
        post_id=thread_id,
        message_id=message_id,
    )


def format_notification_ago(created_at: datetime.datetime, lang: str) -> str:
    now = datetime.datetime.now(datetime.timezone.utc)
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=datetime.timezone.utc)
    delta = now - created_at
    total_seconds = int(delta.total_seconds())
    if total_seconds < 60:
        return "たった今" if lang == "ja" else "Just Now"
    minutes = total_seconds // 60
    if minutes < 60:
        return f"{minutes}分" if lang == "ja" else f"{minutes}m"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}時間" if lang == "ja" else f"{hours}h"
    days = hours // 24
    return f"{days}日" if lang == "ja" else f"{days}d"


async def load_actor_card(db: asyncpg.Connection, actor_user_id: int) -> tuple[str, str] | None:
    """画面内の通知（live_notify）の、送った人の名前と顔。"""
    user = await get_user(db, actor_user_id)
    if not user:
        return None
    icon_path = "/static/images/player_icon/0.png"
    if user.main_account:
        try:
            icon_path = "/" + get_icon_path(await get_player_icon_from_db(user.main_account, db))
        except Exception as e:
            logger.debug(f"画面内通知のアイコン取得に失敗しました (user_id={actor_user_id}): {e}")
    return user.name, icon_path


async def _load_actor_profiles(
    db: asyncpg.Connection,
    actor_user_ids: list[int],
) -> dict[int, dict[str, Any]]:
    profiles: dict[int, dict[str, Any]] = {}
    for actor_id in actor_user_ids:
        user = await get_user(db, actor_id)
        if not user:
            continue
        icon_path = "/static/images/player_icon/0.png"
        main_account_tag = user.main_account
        main_account_name = None
        if main_account_tag:
            try:
                icon_id = await get_player_icon_from_db(main_account_tag, db)
                icon_path = "/" + get_icon_path(icon_id)
                from app.services.brawl_service import get_player_name
                main_account_name = await get_player_name(main_account_tag, db)
            except Exception as e:
                logger.debug(f"通知用アクター情報の取得に失敗しました (user_id={actor_id}): {e}")
        profiles[actor_id] = {
            "user_id": actor_id,
            "user_name": user.name,
            "main_account_tag": main_account_tag,
            "main_account_name": main_account_name,
            "icon_path": icon_path,
        }
    return profiles


def _build_like_title(actors: list[dict[str, Any]], lang: str) -> str:
    names = [actor["user_name"] for actor in actors[:2]]
    if len(actors) == 1:
        if lang == "ja":
            return f"<b>{names[0]}</b>さんがあなたの投稿をいいねしました"
        return f"<b>{names[0]}</b> liked your post"
    if len(actors) == 2:
        if lang == "ja":
            return f"<b>{names[0]}</b>さんと<b>{names[1]}</b>さんがあなたの投稿をいいねしました"
        return f"<b>{names[0]}</b> and <b>{names[1]}</b> liked your post"
    others = len(actors) - 1
    if lang == "ja":
        return f"<b>{names[0]}</b>さんと他{others}人があなたの投稿をいいねしました"
    return f"<b>{names[0]}</b> and {others} others liked your post"


def _build_reaction_title(actors: list[dict[str, Any]], lang: str) -> str:
    names = [actor["user_name"] for actor in actors[:2]]
    if len(actors) == 1:
        if lang == "ja":
            return f"<b>{names[0]}</b>さんがあなたのメッセージにリアクションしました"
        return f"<b>{names[0]}</b> reacted to your message"
    if len(actors) == 2:
        if lang == "ja":
            return f"<b>{names[0]}</b>さんと<b>{names[1]}</b>さんがあなたのメッセージにリアクションしました"
        return f"<b>{names[0]}</b> and <b>{names[1]}</b> reacted to your message"
    others = len(actors) - 1
    if lang == "ja":
        return f"<b>{names[0]}</b>さんと他{others}人があなたのメッセージにリアクションしました"
    return f"<b>{names[0]}</b> and {others} others reacted to your message"


def _build_reply_title(actor_name: str, lang: str) -> str:
    if lang == "ja":
        return f"<b>{actor_name}</b>さんがあなたのメッセージにリプライしました"
    return f"<b>{actor_name}</b> replied to your message"


def _build_mention_title(actor_name: str, post_type: str, lang: str) -> str:
    if lang == "ja":
        return f"<b>{actor_name}</b>さんが{POST_TYPE_LABELS_JA.get(post_type, post_type)}のスレッドであなたをメンションしました"
    return f"<b>{actor_name}</b> mentioned you in a {POST_TYPE_LABELS_EN.get(post_type, post_type)} thread"


def _build_message_title(
    actor_name: str,
    post_type: str,
    notification_type: str,
    lang: str,
) -> str:
    post_label_ja = POST_TYPE_LABELS_JA.get(post_type, post_type)
    post_label_en = POST_TYPE_LABELS_EN.get(post_type, post_type)
    if notification_type == NOTIFICATION_TYPE_SUBSCRIBED_THREAD_MESSAGE:
        if lang == "ja":
            return f"<b>{actor_name}</b>さんが通知オンにした{post_label_ja}のスレッドにメッセージを送りました"
        return f"<b>{actor_name}</b> messaged in a {post_label_en} thread you turned notifications on for"
    if notification_type == NOTIFICATION_TYPE_OWN_POST_MESSAGE:
        if lang == "ja":
            return f"<b>{actor_name}</b>さんがあなたの{post_label_ja}の投稿に返信しました"
        return f"<b>{actor_name}</b> replied to your {post_label_en} post"
    if is_theme_post_type(post_type):
        if lang == "ja":
            return f"<b>{actor_name}</b>さんがあなたがメッセージを送ったテーマ掲示板に返信しました"
        return f"<b>{actor_name}</b> replied to the theme board you messaged in"
    if lang == "ja":
        return f"<b>{actor_name}</b>さんがあなたがメッセージを送った{post_label_ja}の投稿に返信しました"
    return f"<b>{actor_name}</b> replied to a {post_label_en} post you messaged in"


def empty_board_notification_context() -> dict[str, Any]:
    return {
        "unread_badge_count": 0,
        "show_notification_badge": False,
        "notification_badge_text": "",
    }


async def _build_notification_where(
    db: asyncpg.Connection,
    user_id: int,
    *,
    notification_filter: str,
    unread_only: bool,
    last_read_at: datetime.datetime | None,
    settings: dict[str, bool | datetime.datetime | None] | None = None,
) -> tuple[list[str], list[Any]] | None:
    """通知取得用の WHERE 句を組み立てる。有効な通知種別がなければ None。"""
    where_clauses = ["recipient_user_id = $1"]
    params: list[Any] = [user_id]

    if notification_filter != "all":
        params.append(notification_filter)
        where_clauses.append(f"notification_type = ${len(params)}")

    if unread_only:
        # スレッドを開いて既読にしたもの・見ている間に届いたギフトを除く
        where_clauses.append("read_at IS NULL")
        if last_read_at is not None:
            params.append(last_read_at)
            where_clauses.append(f"created_at > ${len(params)}")

    if settings is None:
        settings = await get_notification_settings(db, user_id)
    enabled_types = [
        ntype for ntype in NOTIFICATION_TYPE_SETTING_KEYS
        if _is_type_enabled(settings, ntype)
    ]
    # スレッドごとに通知オンにしたものは、アカウント全体の通知設定に関わらず表示する
    enabled_types.append(NOTIFICATION_TYPE_SUBSCRIBED_THREAD_MESSAGE)
    # 自分のフィードバックへの返信・回答、掲示板企画の結果も設定に関わらず表示する（actor は本人なので、ブロックの対象にもならない）
    enabled_types.extend(STAFF_NOTIFICATION_TYPES)
    # 警告は通知設定オフでも一覧に出す。未読バッジは last_read_at ではなく
    # unacked_penalty_count で数える（一覧を開いただけでは消えない）。
    if unread_only:
        where_clauses.append(f"notification_type <> '{NOTIFICATION_TYPE_ADMIN_WARNING}'")
    elif notification_filter in ("all", NOTIFICATION_TYPE_ADMIN_WARNING):
        enabled_types.append(NOTIFICATION_TYPE_ADMIN_WARNING)
    if not enabled_types:
        return None

    params.append(enabled_types)
    where_clauses.append(f"notification_type = ANY(${len(params)}::text[])")

    blocked_ids = await get_blocked_ids(db, blocker_user_id=user_id, blocker_anonymous_id=None)
    if blocked_ids["user_ids"]:
        params.append(blocked_ids["user_ids"])
        where_clauses.append(
            f"(notification_type = '{NOTIFICATION_TYPE_ADMIN_WARNING}' "
            f"OR NOT (actor_user_id = ANY(${len(params)}::int[])))"
        )

    return where_clauses, params


async def _fetch_notification_group_page(
    db: asyncpg.Connection,
    user_id: int,
    *,
    notification_filter: str,
    page: int,
    page_size: int,
) -> tuple[list[asyncpg.Record], bool]:
    """集約後の通知グループをページ単位で取得する。has_more も返す。"""
    if page < 1 or page_size < 1:
        return [], False

    offset = (page - 1) * page_size
    if offset >= NOTIFICATION_LIST_LIMIT:
        return [], False

    built = await _build_notification_where(
        db,
        user_id,
        notification_filter=notification_filter,
        unread_only=False,
        last_read_at=None,
    )
    if built is None:
        return [], False

    where_clauses, params = built
    fetch_limit = min(page_size, NOTIFICATION_LIST_LIMIT - offset)
    need_plus_one = offset + fetch_limit < NOTIFICATION_LIST_LIMIT
    params.append(fetch_limit + (1 if need_plus_one else 0))
    limit_placeholder = f"${len(params)}"
    params.append(offset)
    offset_placeholder = f"${len(params)}"

    query = f"""
        SELECT notification_type, group_id, MAX(created_at) AS latest_at
        FROM (
            SELECT
                notification_type,
                {NOTIFICATION_GROUP_ID_SQL} AS group_id,
                created_at
            FROM board_notifications
            WHERE {' AND '.join(where_clauses)}
        ) AS grouped_src
        GROUP BY notification_type, group_id
        ORDER BY MAX(created_at) DESC
        LIMIT {limit_placeholder} OFFSET {offset_placeholder}
    """
    try:
        group_rows = await db.fetch(query, *params)
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e

    has_more = need_plus_one and len(group_rows) > fetch_limit
    return list(group_rows[:fetch_limit]), has_more


async def _fetch_notification_rows_for_groups(
    db: asyncpg.Connection,
    user_id: int,
    group_rows: list[asyncpg.Record],
) -> list[asyncpg.Record]:
    if not group_rows:
        return []

    post_like_ids: list[int] = []
    reaction_ids: list[int] = []
    other_ids: list[int] = []
    for row in group_rows:
        group_id = row["group_id"]
        if group_id is None:
            continue
        ntype = row["notification_type"]
        if ntype == NOTIFICATION_TYPE_POST_LIKE:
            post_like_ids.append(group_id)
        elif ntype == NOTIFICATION_TYPE_MESSAGE_REACTION:
            reaction_ids.append(group_id)
        else:
            other_ids.append(group_id)

    query = """
        SELECT *
        FROM board_notifications
        WHERE recipient_user_id = $1
          AND (
            (notification_type = $2 AND post_id = ANY($3::int[]))
            OR (notification_type = $4 AND message_id = ANY($5::int[]))
            OR id = ANY($6::int[])
          )
        ORDER BY created_at DESC
    """
    try:
        return await db.fetch(
            query,
            user_id,
            NOTIFICATION_TYPE_POST_LIKE,
            post_like_ids,
            NOTIFICATION_TYPE_MESSAGE_REACTION,
            reaction_ids,
            other_ids,
        )
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e


async def _aggregate_notification_rows(
    db: asyncpg.Connection,
    rows: list[asyncpg.Record],
    lang: str,
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, int | None, int | None], list[asyncpg.Record]] = {}
    ordered_keys: list[tuple[str, int | None, int | None]] = []

    for row in rows:
        ntype = row["notification_type"]
        if ntype in AGGREGATED_NOTIFICATION_TYPES:
            group_key = (ntype, row["post_id"] if ntype == NOTIFICATION_TYPE_POST_LIKE else None, row["message_id"])
        else:
            group_key = (ntype, row["id"], None)

        if group_key not in grouped:
            grouped[group_key] = []
            ordered_keys.append(group_key)
        grouped[group_key].append(row)

    actor_ids: set[int] = set()
    post_ids: set[int] = set()
    message_ids: set[int] = set()
    feedback_ids: set[int] = set()
    campaign_ids: set[int] = set()
    for key in ordered_keys:
        for row in grouped[key]:
            if row["notification_type"] in STAFF_NOTIFICATION_TYPES:
                if row["notification_type"] in FEEDBACK_NOTIFICATION_TYPES and row["feedback_id"]:
                    feedback_ids.add(row["feedback_id"])
                if row["notification_type"] == NOTIFICATION_TYPE_BOARD_CAMPAIGN_RESULT and row["board_campaign_id"]:
                    campaign_ids.add(row["board_campaign_id"])
                continue  # 送った管理者は出さない（「Brawl Insights 運営」として出す）
            actor_ids.add(row["actor_user_id"])
            if row["post_id"]:
                post_ids.add(row["post_id"])
            if row["message_id"]:
                message_ids.add(row["message_id"])

    actor_profiles = await _load_actor_profiles(db, list(actor_ids))

    post_comments: dict[int, str | None] = {}
    # 警告を受けた投稿の本文（警告文がないときに出す。本人の投稿なので、削除されていても出す）
    warned_post_comments: dict[int, str] = {}
    if post_ids:
        post_rows = await db.fetch(
            "SELECT id, comment, type, is_deleted FROM posts WHERE id = ANY($1::int[])",
            list(post_ids),
        )
        for post_row in post_rows:
            if not post_row["is_deleted"]:
                post_comments[post_row["id"]] = post_row["comment"]
            warned_post_comments[post_row["id"]] = censor_filter(post_row["comment"] or "")

    message_texts: dict[int, str | None] = {}
    post_types: dict[int, str] = {}
    warning_on: dict[int, str] = {}  # 警告文のメッセージ → 警告の対象（"message" | "post"）
    if message_ids:
        message_rows = await db.fetch(
            """
            SELECT m.id, m.message, m.is_deleted, m.reply_to_message_id, p.type AS post_type, p.is_deleted AS post_deleted
            FROM messages m
            JOIN posts p ON p.id = m.thread_id
            WHERE m.id = ANY($1::int[])
            """,
            list(message_ids),
        )
        for message_row in message_rows:
            warning_on[message_row["id"]] = push_rules.warning_on_of(message_row["reply_to_message_id"])
            if not message_row["is_deleted"] and not message_row["post_deleted"]:
                message_texts[message_row["id"]] = censor_filter(message_row["message"] or "")
                post_types[message_row["id"]] = message_row["post_type"]

    reaction_summaries: dict[int, str] = {}
    if message_ids:
        reaction_rows = await db.fetch(
            """
            SELECT message_id, emoji, COUNT(*)::int AS count, MIN(id) AS first_id
            FROM reactions
            WHERE message_id = ANY($1::int[])
            GROUP BY message_id, emoji
            ORDER BY message_id, first_id
            """,
            list(message_ids),
        )
        # 絵文字は、その絵文字が最初に付いた順（チャットのリアクションの並びと同じ）
        reactions_by_message: dict[int, list[tuple[str, int]]] = {}
        for reaction_row in reaction_rows:
            reactions_by_message.setdefault(reaction_row["message_id"], []).append(
                (reaction_row["emoji"], reaction_row["count"])
            )
        for message_id, emoji_counts in reactions_by_message.items():
            reaction_summaries[message_id] = "・".join(f"{emoji}{count}" for emoji, count in emoji_counts)

    feedback_metas: dict[int, asyncpg.Record] = {}
    if feedback_ids:
        try:
            feedback_rows = await db.fetch(
                """
                SELECT f.id, f.comment, f.announcement_id, f.answer_state, p.show_ja, p.show_en
                FROM feedbacks f LEFT JOIN announcement_posts p ON p.id = f.announcement_id
                WHERE f.id = ANY($1::int[])
                """,
                list(feedback_ids),
            )
        except asyncpg.PostgresError as e:
            raise DataBaseError(e) from e
        feedback_metas = {row["id"]: row for row in feedback_rows}

    campaign_metas: dict[int, asyncpg.Record] = {}
    if campaign_ids:
        try:
            campaign_rows = await db.fetch(
                "SELECT id, name_ja, name_en, claim_deadline_at FROM board_campaigns WHERE id = ANY($1::int[])",
                list(campaign_ids),
            )
        except asyncpg.PostgresError as e:
            raise DataBaseError(e) from e
        campaign_metas = {row["id"]: row for row in campaign_rows}

    gift_metas: dict[int, dict[str, Any]] = {}
    if message_ids:
        try:
            gift_rows = await db.fetch(
                """
                SELECT message_id, amount, comment, is_comment_deleted
                FROM token_gifts
                WHERE message_id = ANY($1::int[])
                """,
                list(message_ids),
            )
        except asyncpg.PostgresError as e:
            raise DataBaseError(e) from e
        from app.services.token_gift_service import TOKEN_GIFT_TIER_BY_AMOUNT, format_token_gift_preview_label
        for gift_row in gift_rows:
            gift_metas[gift_row["message_id"]] = {
                "amount": gift_row["amount"],
                "comment": gift_row["comment"],
                "is_comment_deleted": bool(gift_row["is_comment_deleted"]),
                "tier": TOKEN_GIFT_TIER_BY_AMOUNT.get(int(gift_row["amount"])),
            }

    notifications: list[dict[str, Any]] = []
    for key in ordered_keys:
        group_rows = sorted(grouped[key], key=lambda row: row["created_at"], reverse=True)
        latest_row = group_rows[0]
        ntype = latest_row["notification_type"]

        seen_actor_ids: list[int] = []
        for row in group_rows:
            if row["actor_user_id"] not in seen_actor_ids:
                seen_actor_ids.append(row["actor_user_id"])

        actors = [actor_profiles[actor_id] for actor_id in seen_actor_ids if actor_id in actor_profiles]
        if ntype in STAFF_NOTIFICATION_TYPES:
            actors = [{
                "user_id": 0,
                "user_name": "Brawl Insights 運営" if lang == "ja" else "Brawl Insights Team",
                "main_account_tag": None,
                "main_account_name": None,
                "icon_path": "/static/images/ui/logo.png",
            }]
        if not actors:
            if ntype != NOTIFICATION_TYPE_ADMIN_WARNING:
                continue
            actors = [{
                "user_id": 0,
                "user_name": "Admin" if lang == "en" else "管理者",
                "main_account_tag": None,
                "main_account_name": None,
                "icon_path": "/static/images/player_icon/0.png",
            }]

        created_at = latest_row["created_at"]
        if isinstance(created_at, datetime.datetime) and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=datetime.timezone.utc)

        # まだ読んでいない（スレッドを開いて既読にしていない）通知のうち、いちばん新しい時刻。
        # 通知の画面は、開く前の notifications_last_read_at より新しければ「まだ見ていない」の印を付ける（board_shell.js）
        unread_at = max(
            (row["created_at"] for row in group_rows if row.get("read_at") is None),
            default=None,
        )
        if isinstance(unread_at, datetime.datetime) and unread_at.tzinfo is None:
            unread_at = unread_at.replace(tzinfo=datetime.timezone.utc)

        item: dict[str, Any] = {
            "notification_type": ntype,
            # 「さらに表示」で同じ通知が2回並ばないよう、ブラウザで除くためのキー（まとめた通知は新しい行が来ても同じ）
            "dedupe_key": ":".join(str(part) for part in key),
            "unread_at_iso": unread_at.isoformat() if isinstance(unread_at, datetime.datetime) else "",
            "created_at": created_at,
            "created_at_iso": created_at.isoformat() if isinstance(created_at, datetime.datetime) else str(created_at),
            "ago_text": format_notification_ago(created_at, lang),
            "actors": actors[:10],
            "title_html": "",
            "target_text": "",
            "target_kind": "",
            "thread_id": None,
            "message_id": None,
            "reaction_summary": "",
            "target_is_empty": False,
            "gift_tier": None,
            "feedback_id": None,
            "announcement_id": None,
            "announcement_lang": lang,
        }

        if ntype == NOTIFICATION_TYPE_POST_LIKE:
            post_id = latest_row["post_id"]
            if not post_id or post_id not in post_comments:
                continue
            item["title_html"] = _build_like_title(actors, lang)
            item["target_text"] = post_comments[post_id] or ""
            item["target_kind"] = "general_own_posts"
        elif ntype in (
            NOTIFICATION_TYPE_OWN_POST_MESSAGE,
            NOTIFICATION_TYPE_PARTICIPATED_THREAD_MESSAGE,
            NOTIFICATION_TYPE_SUBSCRIBED_THREAD_MESSAGE,
            NOTIFICATION_TYPE_MESSAGE_REPLY,
            NOTIFICATION_TYPE_MESSAGE_MENTION,
        ):
            message_id = latest_row["message_id"]
            if not message_id or message_id not in message_texts:
                continue
            actor = actors[0]
            post_type = post_types.get(message_id, "team")
            if ntype == NOTIFICATION_TYPE_MESSAGE_REPLY:
                item["title_html"] = _build_reply_title(actor["user_name"], lang)
            elif ntype == NOTIFICATION_TYPE_MESSAGE_MENTION:
                item["title_html"] = _build_mention_title(actor["user_name"], post_type, lang)
            else:
                item["title_html"] = _build_message_title(
                    actor["user_name"],
                    post_type,
                    ntype,
                    lang,
                )
            item["target_text"] = message_texts[message_id] or ""
            item["target_kind"] = "chat"
            item["thread_id"] = latest_row["post_id"]
            item["message_id"] = message_id
        elif ntype == NOTIFICATION_TYPE_MESSAGE_REACTION:
            message_id = latest_row["message_id"]
            if not message_id or message_id not in message_texts:
                continue
            item["title_html"] = _build_reaction_title(actors, lang)
            gift_meta = gift_metas.get(message_id)
            if gift_meta:
                if gift_meta["comment"] and not gift_meta["is_comment_deleted"]:
                    item["target_text"] = censor_filter(gift_meta["comment"])
                else:
                    item["target_text"] = format_token_gift_preview_label(gift_meta["amount"], lang)
                item["gift_tier"] = gift_meta["tier"]
            else:
                item["target_text"] = message_texts[message_id] or ""
            item["target_kind"] = "chat"
            item["thread_id"] = latest_row["post_id"]
            item["message_id"] = message_id
            item["reaction_summary"] = reaction_summaries.get(message_id, "")
        elif ntype == NOTIFICATION_TYPE_TOKEN_GIFT:
            message_id = latest_row["message_id"]
            gift_meta = gift_metas.get(message_id)
            if not message_id or not gift_meta:
                continue
            actor = actors[0]
            amount_text = f"{int(gift_meta['amount']):,}"
            if lang == "ja":
                item["title_html"] = (
                    f"<b>{actor['user_name']}</b>さんがあなたに<b>{amount_text}トークン</b>を贈りました"
                )
            else:
                item["title_html"] = (
                    f"<b>{actor['user_name']}</b> gifted you <b>{amount_text} tokens</b>"
                )
            if gift_meta["is_comment_deleted"]:
                item["target_text"] = ""
                item["target_is_empty"] = True
            elif gift_meta["comment"]:
                item["target_text"] = censor_filter(gift_meta["comment"])
                item["target_is_empty"] = False
            else:
                item["target_text"] = ""
                item["target_is_empty"] = True
            item["target_kind"] = "chat"
            item["thread_id"] = latest_row["post_id"]
            item["message_id"] = message_id
            item["gift_tier"] = gift_meta["tier"]
        elif ntype in FEEDBACK_NOTIFICATION_TYPES:
            feedback = feedback_metas.get(latest_row["feedback_id"])
            if feedback is None:
                continue
            if ntype == NOTIFICATION_TYPE_FEEDBACK_REPLY:
                item["title_html"] = (
                    "運営からフィードバックへの<b>返信</b>が届きました" if lang == "ja"
                    else "You got a <b>reply</b> to your feedback from the Brawl Insights team"
                )
                item["target_kind"] = "feedback"
            else:
                # 回答のお知らせを消したなどで外れたものは、フィードバックの履歴を開く
                if not feedback["announcement_id"]:
                    item["target_kind"] = "feedback"
                else:
                    item["target_kind"] = "announcement"
                    item["announcement_id"] = feedback["announcement_id"]
                    # 英語に載っていないお知らせ（英語の回答がないもの）は日本語のページを開く
                    shown = feedback["show_en"] if lang == "en" else feedback["show_ja"]
                    item["announcement_lang"] = lang if shown else ("ja" if lang == "en" else "en")
                item["title_html"] = (
                    "フィードバックへの<b>回答</b>がお知らせに掲載されました" if lang == "ja"
                    else "A <b>response</b> to your feedback was posted in News"
                )
            item["feedback_id"] = feedback["id"]
            item["target_text"] = feedback["comment"] or ""
            item["target_is_empty"] = not item["target_text"]
        elif ntype == NOTIFICATION_TYPE_BOARD_CAMPAIGN_RESULT:
            campaign = campaign_metas.get(latest_row["board_campaign_id"])
            if campaign is None:
                continue
            name = campaign["name_ja"] if lang == "ja" else campaign["name_en"]
            item["title_html"] = (
                f"{html.escape(name)}の<b>結果が発表されました</b>。結果の確認と参加賞の受け取りができます" if lang == "ja"
                else f"The <b>results</b> of the {html.escape(name)} <b>are out</b>. Check your results and claim your participation prize"
            )
            item["target_kind"] = "board_campaign"
            deadline = campaign["claim_deadline_at"]
            if deadline is not None:
                from app.services.board_campaign_service import fmt_jst, fmt_utc_day, utc_day
                item["target_text"] = (
                    f"アカウントタブの「掲示板企画」から、{fmt_jst(deadline, relative=False)}まで" if lang == "ja"
                    else f"Account tab → Board Giveaway, until {fmt_utc_day(utc_day(deadline))} (UTC)"
                )
            else:
                item["target_text"] = "アカウントタブの「掲示板企画」" if lang == "ja" else "Account tab → Board Giveaway"
        elif ntype == NOTIFICATION_TYPE_ADMIN_WARNING:
            # 見出しは警告の対象で出し分ける（「警告」を太字に）。下の箱は警告文、警告文がなく投稿への警告なら投稿の本文
            message_id = latest_row["message_id"]
            target = warning_on.get(message_id) if message_id else None
            item["title_html"] = html.escape(push_rules.warning_title(lang, target)).replace(
                "警告", "<b>警告</b>", 1).replace("warning", "<b>warning</b>", 1)
            item["target_text"] = (message_texts.get(message_id) or "") if message_id else ""
            if not item["target_text"] and target != "message" and latest_row["post_id"]:
                item["target_text"] = warned_post_comments.get(latest_row["post_id"]) or ""
            item["target_kind"] = "chat" if latest_row["post_id"] else ""
            item["thread_id"] = latest_row["post_id"]
            item["message_id"] = message_id
            item["target_is_empty"] = not item["target_text"]
        else:
            continue

        notifications.append(item)

    notifications.sort(key=lambda item: item["created_at"], reverse=True)
    return notifications


async def get_notifications_for_display(
    db: asyncpg.Connection,
    user_id: int,
    *,
    notification_filter: str = "all",
    lang: str = "ja",
    page: int = 1,
    limit: int = NOTIFICATION_PAGE_SIZE,
) -> tuple[list[dict[str, Any]], bool]:
    group_rows, has_more = await _fetch_notification_group_page(
        db,
        user_id,
        notification_filter=notification_filter,
        page=page,
        page_size=limit,
    )
    rows = await _fetch_notification_rows_for_groups(db, user_id, group_rows)
    return await _aggregate_notification_rows(db, rows, lang), has_more


async def get_unread_badge_count(db: asyncpg.Connection, user_id: int) -> int:
    cache_key = _badge_cache_key(user_id)
    cached = await get_cache(cache_key)
    if cached is not None:
        return int(cached)

    settings = await get_notification_settings(db, user_id)
    built = await _build_notification_where(
        db,
        user_id,
        notification_filter="all",
        unread_only=True,
        last_read_at=settings.get("notifications_last_read_at"),
        settings=settings,
    )
    if built is None:
        await set_cache(cache_key, 0, ttl=60)
        return 0

    where_clauses, params = built
    # post_like / message_reaction は表示時と同じキーで集約して件数化（行を全件取得しない）
    query = f"""
        SELECT COUNT(*)::int AS count
        FROM (
            SELECT DISTINCT
                notification_type,
                {NOTIFICATION_GROUP_ID_SQL} AS group_id
            FROM board_notifications
            WHERE {' AND '.join(where_clauses)}
        ) AS grouped
    """
    try:
        count = int(await db.fetchval(query, *params) or 0)
    except asyncpg.PostgresError as e:
        raise DataBaseError(e) from e

    await set_cache(cache_key, count, ttl=60)
    return count


async def get_board_notification_context(
    db: asyncpg.Connection,
    user_id: int | None,
    *,
    unacked_penalty_count: int = 0,
) -> dict[str, Any]:
    if not user_id:
        return empty_board_notification_context()

    settings = await get_notification_settings(db, user_id)
    unread_count = 0
    if settings.get("notification_badge_enabled"):
        unread_count = await get_unread_badge_count(db, user_id)
    total_count = unread_count + max(0, int(unacked_penalty_count or 0))
    show_badge = total_count > 0
    badge_text = f"{total_count}" if total_count < 100 else "99+"
    return {
        "unread_badge_count": total_count,
        "show_notification_badge": show_badge,
        "notification_badge_text": badge_text if show_badge else "",
    }
