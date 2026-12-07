"""画面内の通知の WebSocket（B-122 フェーズ2。検討メモ docs/plans/notify_ui_plan_2026-12-08.md の14章）。

全ページで1本（js/notify_live.js）。パスは /{lang}/boards/ws/notify（本番の Nginx が WebSocket として通すのは
/(ja|en)/(boards|tournaments)/ws/ だけなので、その中に置く）。つなぐのは、最近掲示板を使った人・大会に関わっている人のページだけ（base.html の #bi-notify）。
- 届くもの: 掲示板・運営からの通知（live_notify のチャネル）と、大会を見られる人には大会の通知（tournament_notify のチャネル）。
- クライアントから届くもの: "v"（画面が見えていて、画面内の通知を出す）・"h"（見えなくなった・出さない設定にした）だけ。
  見えている間は25秒ごとに "v" が届く。worker は「見ている」人には、画面内にも出る通知のプッシュを送らない。
"""
import json
import secrets
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from app.core.logger import logger
from app.core.realtime import hub as realtime_hub
from app.db.db import get_db_connection_for_bg_task
from app.services import live_notify
from app.services.user_service import get_user

router = APIRouter(
    prefix="/{lang}/boards",
    tags=["notify"],
)

VISIBLE_REFRESH_SECONDS = 20  # 「見ている」を書き直す間隔（クライアントは25秒ごとに送る。続けて届いても書かない）


@router.websocket("/ws/notify")
async def notify_websocket(websocket: WebSocket, lang: str):
    await websocket.accept()
    user = None
    channels: list[str] = []
    tn_unread: int | None = None
    failed = False
    try:
        async with get_db_connection_for_bg_task() as db:
            session = websocket.scope.get("session")
            user_id = str(session.get("user_id") or "") if session else ""
            user = await get_user(db, int(user_id)) if user_id.isdigit() else None
            if user and not user.is_invalid:
                channels.append(live_notify.channel(user.id))
                # [この部分は公開用リポジトリでは非公開にされています]
    except Exception as e:
        failed = True
        logger.warning(f"画面内の通知のWebSocketの初期化に失敗しました: {e}")
    if failed or not channels:
        # DB の混雑などの一時的な失敗は 1011（クライアントは間をあけてつなぎ直す）。1008 はログインしていないときだけ（つなぎ直さない）
        await websocket.close(code=status.WS_1011_INTERNAL_ERROR if failed else status.WS_1008_POLICY_VIOLATION)
        return
    conn_id = secrets.token_hex(6)
    visible = False
    written_at = 0.0
    try:
        for channel_name in channels:
            await realtime_hub.join(websocket, channel_name)
        if tn_unread is not None:
            realtime_hub.send(websocket, json.dumps({"type": "tn_unread", "count": tn_unread}))
        while True:
            text = await websocket.receive_text()
            if text == "v":
                now = time.time()
                if not visible or now - written_at >= VISIBLE_REFRESH_SECONDS:
                    await live_notify.set_visible(user.id, conn_id, True)
                    visible, written_at = True, now
            elif text == "h" and visible:
                await live_notify.set_visible(user.id, conn_id, False)
                visible = False
    except WebSocketDisconnect:
        pass
    except RuntimeError as e:
        logger.debug(f"画面内の通知のWebSocketが閉じられました: {e}")
    except Exception as e:
        # 文字でないフレーム（KeyError）など。閉じるだけ
        logger.debug(f"画面内の通知のWebSocketを閉じました: {type(e).__name__}: {e}")
    finally:
        await realtime_hub.leave(websocket)
        if visible:
            await live_notify.set_visible(user.id, conn_id, False)
