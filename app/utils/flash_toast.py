"""次に開いたページで出す小さなお知らせ（B-123）。

リダイレクトや JSON の応答に短い間だけの cookie（bi_toast）を付け、次のページの js/toast.js が読んで消す。
値は toast.js の FLASH の名前（login・logout・register・reset・password・deleted）。
"""
from app.core.config import settings

TOAST_COOKIE = "bi_toast"


def set_toast_cookie(response, toast: str):
    response.set_cookie(TOAST_COOKIE, toast, max_age=60, path="/", samesite="lax", secure=settings.SESSION_HTTPS_ONLY)
    return response
