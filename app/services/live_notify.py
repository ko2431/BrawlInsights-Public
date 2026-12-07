"""画面内の通知（B-122 フェーズ2。検討メモ docs/plans/notify_ui_plan_2026-12-08.md の14章）。

- つなぐ人: 最近掲示板を使った人（board:active_user:{id}。投稿・メッセージ・いいね・リアクション・トークンを贈ったら24時間）と、
  大会に関わっている人（tournament_notify の active_user）。全ページで1本の WebSocket（/{lang}/boards/ws/notify。routers/notify.py）に、
  自分のチャネル（notify_u:{id}）と、大会を見られる人は大会のチャネル（tn_user_{id}）をまとめて入れる。
- 配る中身: 掲示板・運営からの通知の見出し・本文・顔・絵・リンク（両方の言語）。受け取った画面（js/notify_live.js）が
  ナビのバッジを取り直し、共通の通知（js/toast.js）を出す。同じスレッドへの書き込みは group でまとめる。
  つないでいる人がいるとき（PUBSUB NUMSUB）だけ中身を作るので、つないでいない人への通知は Redis 1回で終わる。
- 見ている印: 画面が見えていて画面内の通知を出す端末は、WebSocket で「見ている」を送る（notify:visible:{id} の ZSET。
  接続ごとに期限つき）。worker（push_sender）は、見ている人には画面内に出す種類のプッシュを送らない（5章のイ）。
"""
from __future__ import annotations

import json
import time

import asyncpg

from app.core import cache as cache_module
from app.core.logger import logger
from app.core.templating import censor_filter
from app.services import push_rules

CHANNEL_PREFIX = "notify_u:"  # board_live: で始めない（realtime の2秒のまとめに入れない）
BOARD_ACTIVE_KEY = "board:active_user:{}"
BOARD_ACTIVE_TTL_SECONDS = 24 * 3600  # 「最近掲示板を使った人」（9.1。24時間で決定）
VISIBLE_KEY = "notify:visible:{}"
VISIBLE_TTL_SECONDS = 70  # 画面は見えている間25秒ごとに知らせる。止まった画面（裏で凍結など）はこれで切れる
BODY_MAX_CHARS = 120
STAFF_FACE = "/static/images/ui/logo.png"
LANGS = ("ja", "en")

# 種類ごとのゲームの絵と淡い角丸の色（通知画面の種類の絵とそろえる。顔があれば顔の右下の印）
_COMMENT = ("ui/comment.png", "#1f7ae0")
BOARD_ART = {
    "own_post_message": _COMMENT,
    "participated_thread_message": _COMMENT,
    "subscribed_thread_message": _COMMENT,
    "message_reply": _COMMENT,
    "message_mention": _COMMENT,
    "post_like": ("ui/thumbs_up.png", "#ff4f6d"),
    "token_gift": ("mode_icons/presentPlunder.png", "#ff2d55"),
    "feedback_reply": ("ui/info.png", "#1f7ae0"),
    "feedback_answer": ("ui/info.png", "#1f7ae0"),
    "board_campaign_result": ("mode_icons/presentPlunder.png", "#ff2d55"),
}

# スレッドの呼び方（同じスレッドへの書き込みの見出し。「〜にコメントしました」「〜に新しいメッセージがN件」）
_THREAD_NOUN = {
    "ja": {"team": "チーム募集", "friend": "フレンド募集", "club": "クラブ募集", "general": "なんでも掲示板の投稿",
           "theme": "テーマ掲示板", "brawler_guide": "テーマ掲示板"},
    "en": {"team": "team post", "friend": "friend post", "club": "club post", "general": "general board post",
           "theme": "theme board", "brawler_guide": "theme board"},
}


def channel(user_id: int) -> str:
    return f"{CHANNEL_PREFIX}{int(user_id)}"


def _clip(text: str | None) -> str:
    return push_rules.clip(text, BODY_MAX_CHARS)


# --- 文面（DB・Redis に触れない） --------------------------------------------------------------

def thread_label(kind: str, post_type: str | None, lang: str) -> str:
    """同じスレッドへの書き込み（自分の投稿・参加したスレッド・通知オンのスレッド）のスレッドの呼び方。"""
    ja = lang == "ja"
    if kind == "subscribed_thread_message":
        return "通知オンのスレッド" if ja else "a thread you follow"
    noun = _THREAD_NOUN["ja" if ja else "en"].get(post_type or "") or ("スレッド" if ja else "thread")
    if kind == "own_post_message":
        return f"あなたの{noun}" if ja else f"your {noun}"
    return f"参加した{noun}" if ja else f"a {noun} you joined"


def grouped_head(kind: str, post_type: str | None, lang: str) -> str:
    """同じスレッドの通知をまとめたときの見出し（{n} に件数が入る。js/notify_live.js）。"""
    label = thread_label(kind, post_type, lang)
    return f"{label}に新しいメッセージが{{n}}件" if lang == "ja" else f"{{n}} new messages in {label}"


def board_parts(kind: str, lang: str, *, actor: str = "", post_type: str | None = None, text: str = "",
                amount: int | None = None, warning_on: str | None = None, emoji: str = "") -> tuple[str, str]:
    """掲示板の通知の見出しと本文（モックで決めた言い回し。プッシュの文面 push_rules.board_title より短い）。"""
    ja = lang == "ja"
    if kind in push_rules.THREAD_MESSAGE_TYPES:
        label = thread_label(kind, post_type, lang)
        return (f"{actor}さんが{label}にコメントしました" if ja else f"{actor} commented on {label}"), _clip(text)
    if kind == "message_reply":
        return (f"{actor}さんがリプライしました" if ja else f"{actor} replied to you"), _clip(text)
    if kind == "message_mention":
        return (f"{actor}さんがメンションしました" if ja else f"{actor} mentioned you"), _clip(text)
    if kind == "post_like":
        return (f"{actor}さんが投稿をいいねしました" if ja else f"{actor} liked your post"), _clip(text)
    if kind == "message_reaction":
        body = f"{emoji} {text}".strip() if emoji else text
        return (f"{actor}さんがリアクションしました" if ja else f"{actor} reacted to your message"), _clip(body)
    if kind == "token_gift":
        amount_text = f"{int(amount or 0):,}"
        return ((f"{actor}さんが{amount_text}トークンを贈りました" if ja else f"{actor} gifted you {amount_text} tokens"),
                _clip(text))
    if kind == push_rules.BOARD_WARNING:
        if warning_on == "message":
            head = "メッセージに警告が届いています" if ja else "Your message received a warning"
        elif warning_on == "post":
            head = "投稿に警告が届いています" if ja else "Your post received a warning"
        else:
            head = "警告が届いています" if ja else "You received a warning"
        return head, ("内容を確認してください。" if ja else "Please review it.")
    return "", ""


def board_message(kind: str, *, actor: str = "", face: str = "", post_type: str | None = None,
                  post_id: int | None = None, message_id: int | None = None, text: str = "",
                  amount: int | None = None, warning_on: str | None = None, emoji: str = "") -> dict:
    """配る中身（両方の言語）。js/notify_live.js が BIToast に渡す形にする。"""
    heads, bodies, hrefs = {}, {}, {}
    for lang in LANGS:
        heads[lang], bodies[lang] = board_parts(kind, lang, actor=actor, post_type=post_type, text=text,
                                                amount=amount, warning_on=warning_on, emoji=emoji)
        hrefs[lang] = push_rules.board_url(lang, kind, post_id, message_id)
    message: dict = {"src": "board", "kind": kind, "head": heads, "body": bodies, "href": hrefs}
    if kind == push_rules.BOARD_WARNING:
        message |= {"icon": "warn", "urgent": True, "danger": True}
    else:
        if face:
            message["face"] = face
        if kind == "message_reaction":
            message["icon"] = "heart"
        else:
            message["art"], message["color"] = BOARD_ART.get(kind, _COMMENT)
    if kind in push_rules.THREAD_MESSAGE_TYPES and post_id:
        # 同じスレッドへの書き込みは1つにまとめる（出ている通知を書き換え、消えた後10分はバッジだけ）
        message["group"] = f"t{int(post_id)}"
        message["ghead"] = {lang: grouped_head(kind, post_type, lang) for lang in LANGS}
        message["from"] = actor
    return message


def staff_message(kind: str, *, heads: dict, bodies: dict, hrefs: dict) -> dict:
    """運営からの通知（フィードバックへの返信・回答の掲載、掲示板企画の結果）。顔の代わりに運営の印。"""
    art, color = BOARD_ART.get(kind, ("ui/info.png", "#1f7ae0"))
    return {"src": "staff", "kind": kind, "head": heads, "body": {k: _clip(v) for k, v in bodies.items()},
            "href": hrefs, "face": STAFF_FACE, "plain": True, "art": art, "color": color}


def feedback_reply_message(feedback_id: int, text: str) -> dict:
    return staff_message(
        "feedback_reply",
        heads={"ja": "運営からフィードバックへの返信が届きました", "en": "You got a reply to your feedback"},
        bodies={"ja": text, "en": text},
        hrefs={lang: f"/{lang}/account?feedback={int(feedback_id)}#feedback-history" for lang in LANGS},
    )


def feedback_answer_message(titles: dict, hrefs: dict) -> dict:
    return staff_message(
        "feedback_answer",
        heads={"ja": "フィードバックへの回答がお知らせに掲載されました", "en": "A response to your feedback was posted in News"},
        bodies=titles,
        hrefs=hrefs,
    )


def campaign_result_message(name_ja: str, name_en: str) -> dict:
    return staff_message(
        "board_campaign_result",
        heads={"ja": f"{name_ja}の結果が発表されました", "en": f"The results of the {name_en} are out"},
        bodies={"ja": "結果の確認と参加賞の受け取りができます", "en": "Check your results and claim your participation prize"},
        hrefs={lang: f"/{lang}/account#board-campaign" for lang in LANGS},
    )


# --- 最近掲示板を使った人 ---------------------------------------------------------------------

def _warn(message: str, e: Exception) -> None:
    if cache_module.is_transient_redis_error(e):
        cache_module.log_transient_redis_warning(f"{message}: {e}")
    else:
        logger.warning(f"{message}: {e}")


async def mark_board_active(user_id: int | None) -> None:
    """投稿・メッセージ・いいね・リアクション・トークンを贈ったとき。次に開くページから画面内の通知につなぐ。"""
    redis = cache_module.redis_pool
    if redis is None or not user_id:
        return
    try:
        await redis.set(BOARD_ACTIVE_KEY.format(int(user_id)), 1, ex=BOARD_ACTIVE_TTL_SECONDS)
    except Exception as e:
        _warn("画面内の通知の接続フラグを付けられませんでした", e)


async def is_board_active(user_id: int) -> bool:
    """全ページの描画用（ミドルウェアから）。Redis の GET 1回だけ。"""
    redis = cache_module.redis_pool
    if redis is None:
        return False
    try:
        return bool(await redis.get(BOARD_ACTIVE_KEY.format(int(user_id))))
    except Exception as e:
        logger.debug(f"画面内の通知の接続フラグを読めませんでした: {e}")
        return False


# --- 見ている印 -------------------------------------------------------------------------------

async def set_visible(user_id: int, conn_id: str, visible: bool) -> None:
    """接続ごとの「見ている」（期限つき）。見えなくなったら・切れたら消す。"""
    redis = cache_module.redis_pool
    if redis is None:
        return
    key = VISIBLE_KEY.format(int(user_id))
    try:
        if visible:
            now = time.time()
            async with redis.pipeline(transaction=False) as pipe:
                pipe.zremrangebyscore(key, "-inf", now)  # 異常な切断で消せなかった接続を掃除する
                pipe.zadd(key, {conn_id: now + VISIBLE_TTL_SECONDS})
                pipe.expire(key, VISIBLE_TTL_SECONDS)
                await pipe.execute()
        else:
            await redis.zrem(key, conn_id)
    except Exception as e:
        logger.debug(f"画面内の通知の「見ている」を更新できませんでした: {e}")


async def visible_user_ids(user_ids) -> set[int]:
    """いま画面を見ていて、画面内の通知を出す端末のある人（worker がプッシュを送る前に）。"""
    redis = cache_module.redis_pool
    ids = sorted({int(u) for u in user_ids if u})
    if redis is None or not ids:
        return set()
    now = time.time()
    try:
        async with redis.pipeline(transaction=False) as pipe:
            for uid in ids:
                pipe.zcount(VISIBLE_KEY.format(uid), now, "+inf")
            counts = await pipe.execute()
    except Exception as e:
        # 分からなければ送る（今までどおり）
        _warn("画面内の通知の「見ている」を読めませんでした", e)
        return set()
    return {uid for uid, count in zip(ids, counts) if int(count or 0) > 0}


# --- 配る ------------------------------------------------------------------------------------

async def listening_user_ids(user_ids) -> set[int]:
    """画面内の通知につないでいる人（どこかのプロセスがチャネルを購読している）。"""
    redis = cache_module.redis_pool
    ids = sorted({int(u) for u in user_ids if u})
    if redis is None or not ids:
        return set()
    listening: set[int] = set()
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        rows = await redis.pubsub_numsub(*[channel(uid) for uid in chunk])
        listening |= {uid for uid, (_, count) in zip(chunk, rows) if int(count or 0) > 0}
    return listening


async def publish(user_ids, message: dict) -> None:
    """つないでいる人にだけ配る（運営からの通知など、中身が全員同じもの）。"""
    redis = cache_module.redis_pool
    if redis is None:
        return
    try:
        targets = await listening_user_ids(user_ids)
        if not targets:
            return
        data = json.dumps({"type": "bn", "data": message}, ensure_ascii=False)
        async with redis.pipeline(transaction=False) as pipe:
            for uid in targets:
                pipe.publish(channel(uid), data)
            await pipe.execute()
    except Exception as e:
        _warn("画面内の通知を配れませんでした", e)


async def publish_board(db: asyncpg.Connection, *, recipient_user_id: int, notification_type: str,
                        actor_user_id: int | None = None, post_id: int | None = None, message_id: int | None = None,
                        reaction_id: int | None = None) -> None:
    """掲示板の通知を作った後で。つないでいなければ NUMSUB の1回で終わる。失敗しても通知の作成は止めない。"""
    redis = cache_module.redis_pool
    if redis is None or not recipient_user_id:
        return
    try:
        if not await listening_user_ids([recipient_user_id]):
            return
        message = await _load_board_message(db, notification_type, actor_user_id=actor_user_id, post_id=post_id,
                                            message_id=message_id, reaction_id=reaction_id)
        if message is None:
            return
        await redis.publish(channel(recipient_user_id), json.dumps({"type": "bn", "data": message}, ensure_ascii=False))
    except Exception as e:
        _warn(f"画面内の通知を配れませんでした (user={recipient_user_id}, type={notification_type})", e)


async def _load_board_message(db: asyncpg.Connection, kind: str, *, actor_user_id: int | None, post_id: int | None,
                              message_id: int | None, reaction_id: int | None) -> dict | None:
    from app.services.notification_service import load_actor_card  # 循環 import を避ける

    actor, face = "", ""
    if actor_user_id and kind != push_rules.BOARD_WARNING:
        card = await load_actor_card(db, actor_user_id)
        if card is None:
            return None
        actor, face = card
    post_type, text, amount, warning_on, emoji = None, "", None, None, ""
    if post_id:
        row = await db.fetchrow("SELECT type, comment FROM posts WHERE id = $1", post_id)
        if row:
            post_type = row["type"]
            if kind == "post_like":
                text = censor_filter(row["comment"] or "")
    if message_id:
        row = await db.fetchrow(
            "SELECT message, is_deleted, message_type, reply_to_message_id FROM messages WHERE id = $1", message_id,
        )
        if row:
            if kind == push_rules.BOARD_WARNING:
                warning_on = push_rules.warning_on_of(row["reply_to_message_id"])
            elif not row["is_deleted"] and (row["message_type"] or "message") == "message":
                text = censor_filter(row["message"] or "")
        if kind == "token_gift":
            gift = await db.fetchrow(
                "SELECT amount, comment, is_comment_deleted FROM token_gifts WHERE message_id = $1", message_id,
            )
            if gift:
                amount = int(gift["amount"])
                text = "" if gift["is_comment_deleted"] else censor_filter(gift["comment"] or "")
    if kind == "message_reaction" and reaction_id:
        emoji = await db.fetchval("SELECT emoji FROM reactions WHERE id = $1", reaction_id) or ""
    return board_message(kind, actor=actor, face=face, post_type=post_type, post_id=post_id, message_id=message_id,
                         text=text, amount=amount, warning_on=warning_on, emoji=emoji)
