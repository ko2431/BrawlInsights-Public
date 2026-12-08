from fastapi import APIRouter, Request, Depends, Form, status, Query
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from pydantic import BaseModel, field_validator, Field
import asyncpg
from urllib.parse import urlparse, urlencode

from app.core.config import settings
from app.core.templating import templates
from app.services.user_service import (
    verify_password, get_user_id_by_name, get_user,
    create_user, is_user_name_used, get_all_secret_questions, get_secret_question
)
from app.services.brawl_service import (
    get_player_name, get_player_icon_from_db, get_player, get_player_from_db, check_verify
)
from app.utils.utils import format_tag, confirm_tag
from app.core.username_rules import USERNAME_INPUT_MAX_LENGTH, check_username, clean_username, username_error_message
from app.services import player_verification_service, stats_collector
from app.db.db import get_shared_db
from app.core.logger import logger
from app.exceptions.custom_exceptions import DataBaseError, BrawlStarsAPIError


router = APIRouter(
    tags=["Authentication"] # APIドキュメント用タグ
)


# /---*---*---*---*---*---*---*---*/
# ヘルパー関数
# /---*---*---*---*---*---*---*---*/
def is_safe_redirect_url(target_url: str | None, request: Request) -> bool:
    """リダイレクト先URLが安全かどうかを判定する"""
    if not target_url:
        return False
    try:
        parsed_target = urlparse(target_url)
        # スキームがHTTP/HTTPSであるか、またはスキームがない(相対パス)
        if parsed_target.scheme and parsed_target.scheme not in ['http', 'https']:
            return False
        # netloc (ドメイン) がある場合、現在のリクエストのドメインと一致するか
        if parsed_target.netloc and parsed_target.netloc != request.url.netloc:
            return False
        # / で始まらない相対パスや、// で始まるスキーマ相対URLは安全でないとみなす
        if not parsed_target.scheme and not parsed_target.netloc and not target_url.startswith('/'):
            return False
        if target_url.startswith('//'): # スキーマ相対URLは禁止
             return False
        # フラグメントAPIなど、ページとして表示できないパスへのリダイレクトを禁止
        redirect_path = parsed_target.path or ''
        if redirect_path.startswith('/api/'):
            return False
        return True
    except Exception:
        return False


# ログインまわりの5画面のタブ（B-123）: 戻り先（next）のタブ。なければアカウント。
# 表は js/smart_back.js の TAB_PATH_SEGMENT と同じ（そろえて直すこと）
_TAB_BY_PATH_SEGMENT = {
    "stats": "stats",
    "tools": "tools",
    "tournaments": "tools",
    "boards": "board",
    "account": "account",
    "admin": "account",
    "player": "home",
    "club": "home",
    "help": "home",
}

# 移った先のページで出す通知（toast.js が読んで消す）。値は toast.js の FLASH の名前
TOAST_COOKIE = "bi_toast"


def _safe_next(next: str | None, request: Request) -> str | None:
    return next if is_safe_redirect_url(next, request) else None


def _auth_tab(next: str | None) -> str:
    if not next:
        return "account"
    parts = [p for p in urlparse(next).path.split("/") if p]
    if len(parts) <= 1:
        return "home"
    return _TAB_BY_PATH_SEGMENT.get(parts[1], "home")


def _with_query(path: str, **params: str | None) -> str:
    query = urlencode({k: v for k, v in params.items() if v})
    return f"{path}?{query}" if query else path


def _auth_context(request: Request, lang: str, next: str | None, **extra) -> dict:
    """ログインまわりの5画面の共通のコンテキスト。next は安全なときだけ引き継ぎ、タブも next から決める"""
    nxt = _safe_next(next, request)
    context = {
        "request": request,
        "lang": lang,
        "next": nxt,
        "current_page": _auth_tab(nxt),
        "no_tab_memory": True,  # タブバーの「前に見ていたページ」に残さない（base.html）
        "auth_urls": {
            "login": _with_query(f"/{lang}/login", next=nxt),
            "register": _with_query(f"/{lang}/register", next=nxt),
            "forgot_username": _with_query(f"/{lang}/forgot-username", next=nxt),
            "forgot_password": _with_query(f"/{lang}/forgot-password", next=nxt),
        },
    }
    context.update(extra)
    return context


def _redirect_with_toast(url: str, toast: str) -> RedirectResponse:
    """移った先のページで通知を出すリダイレクト（ログイン・作成・再設定・ログアウト）"""
    response = RedirectResponse(url=url, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(TOAST_COOKIE, toast, max_age=60, path="/", samesite="lax", secure=settings.SESSION_HTTPS_ONLY)
    return response


# /---*---*---*---*---*---*---*---*/
# ログインページ
# /---*---*---*---*---*---*---*---*/
@router.get("/{lang}/login", response_class=HTMLResponse, name="login_page")
async def login_page(request: Request, lang: str, next: str | None = Query(None), username: str | None = Query(None)):
    # 既にログイン済みなら、戻り先（なければホーム）へ
    if request.session.get("user_id"):
        return RedirectResponse(url=_safe_next(next, request) or str(request.url_for("home", lang=lang)), status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse("auth/login.html", _auth_context(request, lang, next, username=username))


# /---*---*---*---*---*---*---*---*/
# ログイン処理
# /---*---*---*---*---*---*---*---*/
class LoginForm(BaseModel):
    username: str
    password: str

@router.post("/{lang}/login", name="login_process")
async def login_process(
    request: Request,
    lang: str,
    username: str = Form(...),
    password: str = Form(...),
    next: str | None = Form(None),
    db: asyncpg.Connection = Depends(get_shared_db)
):
    # [この部分は公開用リポジトリでは非公開にされています]
    return _redirect_with_toast(str(redirect_url_str), "login")


# /---*---*---*---*---*---*---*---*/
# ログアウト処理
# /---*---*---*---*---*---*---*---*/
# [この部分は公開用リポジトリでは非公開にされています]

# /---*---*---*---*---*---*---*---*/
# アカウント作成ページ表示
# /---*---*---*---*---*---*---*---*/
# [この部分は公開用リポジトリでは非公開にされています]

# /---*---*---*---*---*---*---*---*/
# ユーザー名バリデーションエンドポイント (HTMX/Fetch用)
# /---*---*---*---*---*---*---*---*/
class UsernameValidateRequest(BaseModel):
    username: str

@router.post("/{lang}/validate/username", name="validate_username")
async def validate_username_endpoint(
    request: Request,
    lang: str,
    payload: UsernameValidateRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    """登録・アカウント設定の名前の変更の入力中の判定。ログイン中なら自分を除いて比べ、管理者は運営などを名乗る名前も通す。"""
    current_user = getattr(request.state, "current_user", None)
    username = clean_username(payload.username[:USERNAME_INPUT_MAX_LENGTH])
    is_valid = False

    if not payload.username.strip():  # 空白に見える文字だけ（ㅤㅤ など）は下で「2文字以上」になる
        message = "日本語も利用できます。ほかのユーザーと重複できません。" if lang == "ja" else "Emojis are also available. Cannot duplicate other user names."
        return JSONResponse({"is_valid": False, "message": message})

    error = check_username(username, allow_reserved=bool(current_user and current_user.is_admin))
    if error is None and await is_user_name_used(db, username, exclude_user_id=current_user.id if current_user else None):
        error = "taken"
    # message: 今までの形（絵文字と色の span。アカウント設定）、text: 文だけ（ログインまわりの判定。B-123）
    if error:
        text = username_error_message(error, lang)
        message = f'<span class="text-red-500">❌ {text}</span>'
    else:
        text = "使用できます" if lang == "ja" else "Available"
        message = f'<span class="text-green-500">✅ {"このユーザー名は使用できます" if lang == "ja" else "This username is available"}</span>'
        is_valid = True
    return JSONResponse({"is_valid": is_valid, "message": message, "text": text})


# /---*---*---*---*---*---*---*---*/
# プレイヤータグバリデーションエンドポイント (HTMX/Fetch用)
# /---*---*---*---*---*---*---*---*/
class PlayerTagValidateRequest(BaseModel):
    player_tag: str

@router.post("/{lang}/validate/player-tag", name="validate_player_tag")
async def validate_player_tag_endpoint(
    lang: str,
    payload: PlayerTagValidateRequest,
    db: asyncpg.Connection = Depends(get_shared_db)
):
    raw_tag = payload.player_tag.strip()
    formatted_tag_only = format_tag(raw_tag).replace("#", "") # #なしの形式に

    if not confirm_tag(f"#{formatted_tag_only}"): # confirm_tagは#付きを期待
        message = "プレイヤータグの形式が正しくありません" if lang == "ja" else "This player tag is not valid"
        return JSONResponse({"is_valid": False, "message": message})

    try:
        full_tag = f"#{formatted_tag_only}"
        # [この部分は公開用リポジトリでは非公開にされています]
        name: str = await get_player_name(full_tag, db) # get_playerは#付きタグを期待
        if name: # プレイヤーが存在し、無効でない
            icon_id: int = await get_player_icon_from_db(full_tag, db) or 0
            icon_ext = "webp" if icon_id else "png"
            icon_url = f"/static/images/player_icon/{icon_id}.{icon_ext}"
            return JSONResponse({
                "is_valid": True,
                "message": f"{name} (#{formatted_tag_only})",
                "player_name": name,
                "formatted_tag": full_tag,
                "icon_id": icon_id,
                "icon_url": icon_url,
            })
        else: # is_invalid の場合など
            message = "プレイヤーが見つかりません" if lang == "ja" else "Player not found"
            return JSONResponse({"is_valid": False, "message": message})

    except Exception as e: # BrawlStarsAPIError や DataBaseError を含む
        logger.debug(f"プレイヤータグ '{raw_tag}' の検証中にエラー: {e}")
        message = "プレイヤーが見つかりません" if lang == "ja" else "Player not found"
        return JSONResponse({"is_valid": False, "message": message})


# /---*---*---*---*---*---*---*---*/
# アカウント作成処理
# /---*---*---*---*---*---*---*---*/
# [この部分は公開用リポジトリでは非公開にされています]

# /---*---*---*---*---*---*---*---*/
# パスワードリセット
# /---*---*---*---*---*---*---*---*/
# [この部分は公開用リポジトリでは非公開にされています]
