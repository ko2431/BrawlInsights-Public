import re
import time
import datetime
import asyncpg
import uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI, status, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse, Response, PlainTextResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.requests import Request
from starlette.middleware.base import BaseHTTPMiddleware
from typing import Callable, Awaitable
from starlette.requests import Request as StarletteRequest
from starlette.responses import Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from pathlib import Path
from starlette.middleware.sessions import SessionMiddleware
from urllib.parse import quote_plus, urlparse
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from user_agents import parse

from app.core.config import settings
from app.core.logging_config import setup_logger, get_log_extra_info
from app.core.logger import logger
from app.core.cache import connect_redis, close_redis, set_cache, get_cache, is_transient_redis_error, log_transient_redis_warning
from app.db.db import connect_to_db, close_db_connection, get_shared_db, get_shared_db_if_logged_in, get_db_connection_for_bg_task, is_transient_pg_error, log_transient_pg_warning, PoolAcquireTimeoutError
#-from app.background_tasks.scheduler import start_scheduler, shutdown_scheduler
#-from app.background_tasks.tasks import player_update_task_loop
from app.routers import player, club, auth, account, stats, tools, boards, help, billing, special_reward_links, push, media, notify
# [この部分は公開用リポジトリでは非公開にされています]
# [この部分は公開用リポジトリでは非公開にされています]
from app.core.page_integrity import integrity_router, IntegrityGateMiddleware
from app.core.stats_middleware import StatsMiddleware
from app.core.templating import templates
from app.services.user_service import User, get_user
from app.services import announcement_service
from app.services import home_lists
from app.services.special_reward_link_service import get_public_home_banners
from app.services import main_account_reward_service
from app.services import live_notify, login_streak, mission_service, reaction_rules, push_service, token_spend_service
from app.services import stats_collector
from app.services.brawl_service import get_player_name, get_player_icon_from_db, get_player_summaries_from_db, get_club_name, get_club_badge_id_from_db, get_released_brawler_ids
from app.services.notification_service import empty_board_notification_context, get_board_notification_context
# [この部分は公開用リポジトリでは非公開にされています]
from app.exceptions.custom_exceptions import DataBaseError
from app.services.meowapi import _api_client as _meow_api_client
from app.services.bsinfoapi import _api_client as _bsinfo_api_client
from app.services.official_api import _api_client as _official_api_client
from app.utils.utils import get_normalized_ip, get_remote_ip


# プロジェクトのルートディレクトリを取得
BASE_DIR = Path(__file__).resolve().parent.parent
APP_DIR = Path(__file__).resolve().parent
GENERATED_DIR = BASE_DIR / "generated"


#* /---*---*---*---*---*---*---*---*/
#* Lifespan イベントハンドラ
#* /---*---*---*---*---*---*---*---*/
@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logger()
    logger.info("Brawl Insights 起動処理を開始します (lifespan)")
    
    # 共有データベース接続
    try:
        await connect_to_db() # DBコネクションプールを作成
    except Exception as e:
        logger.error(f"データベース接続の初期化に失敗しました: {e}", exc_info=True)
        raise RuntimeError("データベース接続エラー。PostgreSQLのコネクションプール作成に失敗しました。") from e
    
    # Redis接続処理
    try:
        await connect_redis() # Redis接続プールを初期化
    except Exception as e:
        logger.error(f"Redis接続の初期化に失敗しました: {e}", exc_info=True)
        raise RuntimeError("Redis接続の初期化に失敗しました") from e

    # [この部分は公開用リポジトリでは非公開にされています]

    #* バックグラウンドタスクは、専用の別プログラム(worker.py)に移行
    # バックグラウンドタスクループを開始
    #-loop = asyncio.get_running_loop()
    #-update_task = loop.create_task(player_update_task_loop())
    #-app.state.update_task = update_task
    #-logger.info("プレイヤーデータのバックグラウンド更新タスクを開始しました。")

    # バックグラウンドスケジューラーを開始
    #-try:
    #-    await start_scheduler()
    #-    logger.info("バックグラウンドタスクスケジューラーを開始しました。")
    #-except Exception as e:
    #-    logger.error(f"バックグラウンドタスクスケジューラーの開始に失敗しました: {e}", exc_info=True)
    #-    raise RuntimeError("バックグラウンドタスクスケジューラーの開始に失敗しました") from e

    # 管理者向け統計のカウンターを60秒ごとに Redis へ送る（docs/plans/admin_stats_plan_2026-12-06.md 10.2）
    await stats_collector.start_stats_flusher()

    logger.info("Brawl Insights が起動しました (lifespan)")
    #* ---
    yield
    #* ---
    logger.info("Brawl Insights 終了処理を開始します (lifespan)")
    
    #-await shutdown_scheduler() # スケジューラーをシャットダウンする
    
    # バックグラウンドタスクループをキャンセルする
    #-task = app.state.update_task
    #-if task and not task.done():
    #-    logger.info("バックグラウンド更新タスクをキャンセルします。")
    #-    task.cancel()
    #-    try:
    #-        # 5秒のタイムアウトを設けてタスクの終了を待つ
    #-        await asyncio.wait_for(task, timeout=5.0)
    #-    except asyncio.CancelledError:
    #-        # タスクが正常にキャンセルされた場合（これが理想的なパス）
    #-        logger.info("バックグラウンド更新タスクは正常にキャンセルされました。")
    #-    except asyncio.TimeoutError:
    #-        # タスクが5秒以内に終了しなかった場合
    #-        logger.warning("バックグラウンドタスクのシャットダウンがタイムアウトしました。応答がありません。")
    #-    except Exception as e:
    #-        # その他の予期せぬエラー
    #-        logger.error(f"バックグラウンドタスクのシャットダウン中に予期せぬエラーが発生しました: {e}", exc_info=True)

    # [この部分は公開用リポジトリでは非公開にされています]
    await stats_collector.stop_stats_flusher() # 残っている統計のカウンターを送る（Redis を閉じる前に）
    await close_redis() # Redis接続プールを閉じる
    await close_db_connection() # DBコネクションプールを閉じる
    try:
        await _meow_api_client.aclose() # アプリケーション終了時にAPIクライアントを閉じる
        logger.info("MeowAPI クライアント接続を閉じました")
    except Exception as e:
        logger.error(f"MeowAPI クライアントのクローズ中にエラーが発生しました: {e}", exc_info=True)
    try:
        await _bsinfo_api_client.aclose() # アプリケーション終了時にAPIクライアントを閉じる
        logger.info("BSInfo API クライアント接続を閉じました")
    except Exception as e:
        logger.error(f"BSInfo API クライアントのクローズ中にエラーが発生しました: {e}", exc_info=True)
    try:
        await _official_api_client.aclose() # アプリケーション終了時にAPIクライアントを閉じる
        logger.info("公式API クライアント接続を閉じました")
    except Exception as e:
        logger.error(f"公式API クライアントのクローズ中にエラーが発生しました: {e}", exc_info=True)
    logger.info("Brawl Insights が終了しました (lifespan)")


#* /---*---*---*---*---*---*---*---*/
#* FastAPI アプリケーション設定
#* /---*---*---*---*---*---*---*---*/
# lifespanパラメータに上で定義したコンテキストマネージャ関数を指定
app = FastAPI(
    title="Brawl Insights",
    description="ブロスタの戦績Webアプリ",
    version="15.5.11",
    lifespan=lifespan, # lifespan を指定
    docs_url=None,    # Swagger UI を無効化
    redoc_url=None    # ReDoc を無効化
)
# テンプレート内でアプリのバージョンを使えるようにグローバル変数へ登録
templates.env.globals['app_version'] = app.version
# リアクションの絵文字ピッカーのデータの版（データを作り直したときだけ取り直させる）
templates.env.globals['reaction_emoji_data_version'] = reaction_rules.data_version()
# プッシュ通知（Web Push の公開鍵・アプリ版のプッシュがストアに出たか）。push.js に渡す
templates.env.globals['push_web_key'] = push_service.web_push_public_key()
templates.env.globals['push_app_released'] = push_service.APP_PUSH_RELEASED


#* /---*---*---*---*---*---*---*---*/
#* 作成したルーターをアプリに登録
#* /---*---*---*---*---*---*---*---*/
app.include_router(player.router)
app.include_router(player.api_router)
app.include_router(club.router)
app.include_router(club.api_router)
app.include_router(auth.router)
app.include_router(account.router)
app.include_router(billing.router)
app.include_router(billing.lang_router)
app.include_router(stats.router)
app.include_router(tools.router)
app.include_router(boards.router)
app.include_router(help.router)
# [この部分は公開用リポジトリでは非公開にされています]
app.include_router(special_reward_links.router)
app.include_router(push.router)
app.include_router(media.router)
app.include_router(notify.router)
# [この部分は公開用リポジトリでは非公開にされています]
app.include_router(integrity_router)


#* /---*---*---*---*---*---*---*---*/
#* 静的ファイルとテンプレート設定
#* /---*---*---*---*---*---*---*---*/
GENERATED_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.mount("/generated", StaticFiles(directory=str(GENERATED_DIR)), name="generated")
# アップロードした画像。本番では Nginx が親のディスクから先に返すので、ここに来るのは開発環境だけ
settings.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=str(settings.MEDIA_DIR)), name="media")
app.mount("/videos", StaticFiles(directory="videos"), name="videos")


#* /---*---*---*---*---*---*---*---*/
#* robots.txt エンドポイント
#* /---*---*---*---*---*---*---*---*/
@app.get("/robots.txt", include_in_schema=False, name="robots_txt")
async def robots_txt():
    """
    robots.txt を返すエンドポイント
    app/static/robots.txt をプレーンテキストとして返します。
    """
    # app/static/robots.txt のパスを解決
    robots_path = Path(__file__).parent / "static" / "robots.txt"

    if not robots_path.is_file():
        # ファイルが存在しない場合は404エラーを返す
        logger.error(f"robots.txtファイルが見つかりません (path={robots_path})")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="robots.txt not found")

    # ファイルの内容を読み込んでプレーンテキストとして返す
    content = robots_path.read_text(encoding="utf-8")
    return PlainTextResponse(content=content)


#* /---*---*---*---*---*---*---*---*/
#* Service Worker（プッシュ通知。ルートのスコープで動かすため /sw.js で配る）
#* /---*---*---*---*---*---*---*---*/
@app.get("/sw.js", include_in_schema=False, name="service_worker")
async def service_worker():
    """プッシュ通知を受け取る Service Worker。更新がすぐ届くよう、ブラウザ・Cloudflare にキャッシュさせない。"""
    sw_path = Path(__file__).parent / "static" / "js" / "sw.js"
    if not sw_path.is_file():
        logger.error(f"sw.jsファイルが見つかりません (path={sw_path})")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="sw.js not found")
    return Response(
        content=sw_path.read_text(encoding="utf-8"),
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Service-Worker-Allowed": "/"},
    )


#* /---*---*---*---*---*---*---*---*/
#* ads.txt エンドポイント
#* /---*---*---*---*---*---*---*---*/
@app.get("/ads.txt", include_in_schema=False, name="ads_txt")
async def ads_txt():
    """
    ads.txt を返すエンドポイント
    app/static/ads.txt をプレーンテキストとして返します。
    """
    # app/static/ads.txt のパスを解決
    ads_path = Path(__file__).parent / "static" / "ads.txt"

    if not ads_path.is_file():
        # ファイルが存在しない場合は404エラーを返す
        logger.error(f"ads.txtファイルが見つかりません (path={ads_path})")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ads.txt not found")

    # ファイルの内容を読み込んでプレーンテキストとして返す
    content = ads_path.read_text(encoding="utf-8")
    return PlainTextResponse(content=content)

@app.get("/app-ads.txt", include_in_schema=False, name="app_ads_txt")
async def app_ads_txt():
    """
    app-ads.txt を返すエンドポイント
    app/static/app-ads.txt をプレーンテキストとして返します。
    """
    # app/static/app-ads.txt のパスを解決
    ads_path = Path(__file__).parent / "static" / "app-ads.txt"

    if not ads_path.is_file():
        # ファイルが存在しない場合は404エラーを返す
        logger.error(f"app-ads.txtファイルが見つかりません (path={ads_path})")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="app-ads.txt not found")

    # ファイルの内容を読み込んでプレーンテキストとして返す
    content = ads_path.read_text(encoding="utf-8")
    return PlainTextResponse(content=content)


#* /---*---*---*---*---*---*---*---*/
#* サイトマップエンドポイント
#* /---*---*---*---*---*---*---*---*/
@app.get("/sitemap.xml", include_in_schema=False)
@app.get("/sitemap.xml/", include_in_schema=False)
async def sitemap(request: Request, db: asyncpg.Connection = Depends(get_shared_db)):
    """
    サイトマップをXML形式で生成するエンドポイント
    """
    # サイトのベースURLを取得 (例: "https://brawlinsights.com")
    base_url = str(request.base_url)
    if base_url.endswith('/'):
        base_url = base_url[:-1]

    # 静的なページのパスをリストアップ
    static_paths = [
        "/ja/", "/en/",
        "/ja/terms", "/en/terms",
        "/ja/privacy_policy", "/en/privacy_policy",
        "/ja/help/search_specification", "/en/help/search_specification",
        "/ja/help/about_the_technology", "/en/help/about_the_technology",
        "/ja/help/version_history", "/en/help/version_history",
        "/ja/help/announcements", "/en/help/announcements",
        "/ja/stats", "/en/stats",
        "/ja/stats/prestige", "/en/stats/prestige",
        "/ja/stats/ranked_tier_list", "/en/stats/ranked_tier_list",
        "/ja/stats/multiplayer_tier_list", "/en/stats/multiplayer_tier_list",
        "/ja/stats/ranked_rank_distribution", "/en/stats/ranked_rank_distribution",
        "/ja/stats/player_stats_distribution", "/en/stats/player_stats_distribution",
        "/ja/stats/brawler_stats_distribution", "/en/stats/brawler_stats_distribution",
        "/ja/stats/skin_ranking", "/en/stats/skin_ranking",
        "/ja/stats/pins_ranking", "/en/stats/pins_ranking",
        "/ja/stats/player_icon_ranking", "/en/stats/player_icon_ranking",
        "/ja/stats/title_ranking", "/en/stats/title_ranking",
        "/ja/stats/battle_card_ranking", "/en/stats/battle_card_ranking",
        "/ja/stats/ranking/player", "/en/stats/ranking/player",
        "/ja/stats/ranking/brawler", "/en/stats/ranking/brawler",
        "/ja/stats/ranking/club", "/en/stats/ranking/club",
        "/ja/stats/ranking/ranked", "/en/stats/ranking/ranked",
        "/ja/stats/ranking/custom", "/en/stats/ranking/custom",
        "/ja/tools", "/en/tools",
        "/ja/tools/ranked_maps", "/en/tools/ranked_maps",
        "/ja/tools/all_maps", "/en/tools/all_maps",
        "/ja/tools/cost_calc", "/en/tools/cost_calc",
        "/ja/tools/reward_calc", "/en/tools/reward_calc",
        "/ja/tools/trophy_reward_calc", "/en/tools/trophy_reward_calc",
        "/ja/tools/starrdrop_calc", "/en/tools/starrdrop_calc",
        "/ja/tools/trophy_table", "/en/tools/trophy_table",
        "/ja/tools/starrdrop_chances", "/en/tools/starrdrop_chances",
        "/ja/tools/box_simulator", "/en/tools/box_simulator",
        "/ja/tools/pick_tool", "/en/tools/pick_tool",
        "/ja/tools/brawler_guide/menu", "/en/tools/brawler_guide/menu",
        "/ja/tools/map_rotation", "/en/tools/map_rotation",
        "/ja/tools/random_brawler", "/en/tools/random_brawler",
        "/ja/tools/app_faq", "/en/tools/app_faq",
        "/ja/tools/profile_image", "/en/tools/profile_image",
        "/ja/tools/brawl_videos", "/en/tools/brawl_videos",
        "/ja/boards/team", "/en/boards/team",
        "/ja/boards/friend", "/en/boards/friend",
        "/ja/boards/club", "/en/boards/club",
        "/ja/boards/general", "/en/boards/general",
        "/ja/boards/theme", "/en/boards/theme",
        #> 静的ページを実装したら、ここに追加する
    ]

    # [この部分は公開用リポジトリでは非公開にされています]

    # キャラクター図鑑の個別ページを動的に追加(未リリースのキャラのページは載せない)
    try:
        brawler_rows = await db.fetch("SELECT id FROM brawlers ORDER BY id")
        released_brawler_ids = await get_released_brawler_ids(db)
        for row in brawler_rows:
            bid = row["id"]
            if released_brawler_ids is not None and bid not in released_brawler_ids:
                continue
            static_paths.append(f"/ja/tools/brawler_guide/stats/{bid}")
            static_paths.append(f"/en/tools/brawler_guide/stats/{bid}")
    except Exception as e:
        logger.warning(f"サイトマップ生成時のキャラクターID取得に失敗しました: {e}")

    # XMLコンテンツを生成
    urlset_content = ""
    for path in static_paths:
        url = f"{base_url}{path}"
        # 現在の日付を取得し、YYYY-MM-DD形式に
        lastmod = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")

        urlset_content += f"""
        <url>
            <loc>{url}</loc>
            <lastmod>{lastmod}</lastmod>
            <changefreq>weekly</changefreq>
            <priority>0.8</priority>
        </url>
        """

    # 完全なXMLドキュメントを作成
    xml_content = f"""<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
        {urlset_content}
    </urlset>
    """
    # XMLレスポンスを返す
    return Response(content=xml_content, media_type="application/xml")


#* /---*---*---*---*---*---*---*---*/
#* 言語判定関数
#* /---*---*---*---*---*---*---*---*/
def detect_language(request: Request) -> str:
    """Accept-Language の優先度に従い、日本語なら ja、それ以外は en。"""
    return preferred_ui_language(request.headers.get("accept-language"))


def preferred_ui_language(accept_language: str | None) -> str:
    """q 値が最も高い ja / en を返す。どちらも無ければ en。

    Android / iOS の言語リストは先頭が UI 言語で、以前の言語が後段に残る。
    どこかに ja があれば日本語、だと English (UK) + 日本語 が日本語になってしまう。
    """
    if not accept_language:
        return "en"

    best_lang: str | None = None
    best_q = -1.0
    for token in accept_language.lower().split(","):
        token = token.strip()
        if not token:
            continue
        parts = [part.strip() for part in token.split(";")]
        lang_tag = parts[0]
        if not lang_tag or lang_tag == "*":
            continue
        q = 1.0
        for param in parts[1:]:
            if param.startswith("q="):
                try:
                    q = float(param[2:])
                except ValueError:
                    q = 0.0
                break
        if q <= 0:
            continue
        if lang_tag == "ja" or lang_tag.startswith("ja-"):
            candidate = "ja"
        elif lang_tag == "en" or lang_tag.startswith("en-"):
            candidate = "en"
        else:
            continue
        # 同点ならヘッダー前方（通常は端末の先頭言語）を優先する
        if q > best_q:
            best_q = q
            best_lang = candidate

    return best_lang or "en"


#* /---*---*---*---*---*---*---*---*/
#* ミドルウェアの定義
#* /---*---*---*---*---*---*---*---*/
class PlatformDetectionMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable[[StarletteRequest], Awaitable[Response]]):
        """
        User-Agentを元にプラットフォームとアプリのクライアントバージョンを判定し、
        request.state に格納するミドルウェア。
        """
        user_agent = request.headers.get("user-agent", "")

        # デフォルト値を設定
        request.state.platform = "web"
        request.state.app_client_version = None

        if "BrawlInsightsApp" in user_agent:
            # プラットフォーム判定
            if "iPhone" in user_agent or "iPad" in user_agent:
                request.state.platform = "ios"
            elif "Android" in user_agent:
                request.state.platform = "android"
            else:
                request.state.platform = "app"
            
            # バージョン番号の解析
            # "BrawlInsightsApp/12.0" のような形式から "12.0" を抽出
            match = re.search(r"BrawlInsightsApp/([\d.]+)", user_agent)
            if match:
                request.state.app_client_version = match.group(1)

        response = await call_next(request)
        # Android アプリの WebView は、戻る操作のときに手元に残った HTML を期限を問わずそのまま使う
        # （WebView は bfcache が既定で無効のため、毎回この HTTP キャッシュから復元される）。
        # 刷新前の古い HTML に新しい CSS が当たって崩れることがあったため、HTML は保存させない。
        # Web 版の Chrome・iOS の WKWebView は bfcache が効かなくなるため付けない。
        if (
            request.state.platform == "android"
            and "cache-control" not in response.headers
            and response.headers.get("content-type", "").startswith("text/html")
        ):
            response.headers["Cache-Control"] = "no-store"
        return response

class IPSecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable[[StarletteRequest], Awaitable[Response]]):
        # チェック対象のヘッダー
        # NOTE: これらのヘッダーにIPアドレス以外の文字列が含まれる場合は遮断する
        check_headers = ["X-Forwarded-For", "CF-Connecting-IP"]
        for header in check_headers:
            value = request.headers.get(header)
            if value:
                # X-Forwarded-For はカンマ区切りの可能性があるので分割してチェック
                ips = [ip.strip() for ip in value.split(",")]
                for ip in ips:
                    if get_normalized_ip(ip) is None:
                        # IPアドレスとして不正な文字列が含まれている場合は攻撃（インジェクション等）とみなして遮断
                        logger.warning(f"不正なIPヘッダー値を検出したため遮断しました: {header}={value}")
                        request.state.stats_block = "ip_header"  # 管理者向け統計（StatsMiddleware の req.blocked）
                        return Response(content="Forbidden: Invalid IP format in headers", status_code=403)

        # NUL(0x00)はPostgreSQLのtextで扱えず、DBに渡ると500になるため、URLに含まれる時点で400を返す
        # 正規の画面操作では発生せず、脆弱性スキャナーのみが送ってくるためinfoレベルで記録する
        if "%00" in request.url.query or "\x00" in request.url.path:
            logger.info(f"NUL文字を含むリクエストを遮断しました: IP: {get_remote_ip(request)}, Path: {request.url.path}")
            return Response(content="Bad Request", status_code=400)

        return await call_next(request)

class LanguageRedirectMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: Callable[[StarletteRequest], Awaitable[Response]]
    ) -> Response:
        path = request.url.path

        #< Botの場合は、プレイヤーおよびクラブおよびチャットページをブロック
        user_agent_string = request.headers.get("User-Agent", "Unknown")
        user_agent = parse(user_agent_string)
        if (user_agent.is_bot or "bot" in user_agent_string.lower()) and ("/player/" in path or "/club/" in path or "/chat/" in path):
            logger.info(f'Bot "{user_agent.browser.family}" のプレイヤー/クラブページ "{request.url.path}" へのアクセスをブロックしました')
            request.state.stats_block = "bot_page"  # 管理者向け統計（StatsMiddleware の req.blocked）
            return Response(
                content="Access to this page is restricted for bots.",
                status_code=403
            )

        # 1. 常にリダイレクト処理から除外するパス (静的ファイル、APIドキュメントなど)
        excluded_exact_paths = [
            "/openapi.json",
            "/favicon.ico",
            "/sitemap.xml",
            "/robots.txt"
        ]
        excluded_prefixes = [
            "/static/",
            "/media/",
            "/docs",
            "/.well-known/",
        ]
        if path in excluded_exact_paths or any(path.startswith(prefix) for prefix in excluded_prefixes):
            logger.debug(f"言語リダイレクト対象外パスです (static/docs): path={path}")
            return await call_next(request)

        # 2. 既に有効な言語コードで始まっているパスはそのまま処理
        lang_match = re.match(r"^/(ja|en)($|/.*)", path)
        if lang_match:
            logger.debug(f"有効な言語コード付きパスのため通過します: path={path}")
            return await call_next(request)
        
        # 2b. (オプション) 無効な言語コードで始まっているパスはデフォルト言語にリダイレクト
        # invalid_lang_match = re.match(r"^/([a-zA-Z]{2,3})($|/.*)", path) # ja, en 以外の2-3文字コード
        # if invalid_lang_match and invalid_lang_match.group(1) not in ['ja', 'en']:
        #     lang_code = invalid_lang_match.group(1)
        #     preferred_lang = "ja" # デフォルト言語
        #     new_path = f"/{preferred_lang}{invalid_lang_match.group(2) or ''}"
        #     redirect_url = request.url.replace(path=new_path)
        #     logger.warning(f"Redirecting invalid language code path '{path}' to '{redirect_url}'")
        #     return RedirectResponse(url=str(redirect_url), status_code=status.HTTP_307_TEMPORARY_REDIRECT)


        # 3. リダイレクト処理の対象となるパスパターンを定義
        #    ルートパス /
        #    /player... (ただし /player/ や /player のみは含めない方が良いかも。具体的なエンドポイントがあるパス)
        #    /club...  (同様)
        #   正規表現で具体的に指定する方が良い
        
        # 対象とするプレフィックスのリスト (言語コードなしの状態)
        # これらにマッチする場合のみ言語プレフィックス付与リダイレクトを検討する
        target_prefixes_for_lang_redirect = ["/player/", "/club/"] 
        is_target_path = False
        if path == "/": # ルートパスは常にリダイレクト対象
            is_target_path = True
        else:
            for prefix in target_prefixes_for_lang_redirect:
                if path.startswith(prefix):
                    is_target_path = True
                    break
        
        if is_target_path:
            # 4. 言語を判定
            preferred_lang = detect_language(request) # ja or en

            # 5. 新しいパスを構築
            # ルートパス / の場合は /{lang} に、それ以外は /{lang}{元のパス} に
            new_path = f"/{preferred_lang}{path if path != '/' else ''}"

            redirect_url = request.url.replace(path=new_path)
            logger.debug(f"言語リダイレクトを実行します: path={path} -> {redirect_url}")
            return RedirectResponse(url=str(redirect_url), status_code=status.HTTP_307_TEMPORARY_REDIRECT)
        else:
            # 6. 上記のいずれにも該当しないパスは、そのまま次の処理へ (または404)
            #    例えば、/api/v1/... や他のプレフィックスを持たないページなど
            logger.debug(f"言語リダイレクト対象外パスのため通過します: path={path}")
            return await call_next(request)

class AccessLogMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable[[StarletteRequest], Awaitable[Response]]):
        path = request.url.path
        # /ja または /en で始まるパス以外は、このミドルウェアの処理をスキップ
        if not (path.startswith('/ja') or path.startswith('/en')):
            return await call_next(request)
        
        #^ ログから除外するAPIパスの断片を定義
        EXCLUDED_LOG_PATHS = [
            "/tools/api/ban_suggestions",
            "/tools/api/pick_suggestions",
            "/tools/api/predict_win_rate",
            "/tools/api/profile_image/"
        ]

        # 現在のリクエストパスが除外リストのいずれかを含むかチェック
        if any(excluded_path in path for excluded_path in EXCLUDED_LOG_PATHS):
            return await call_next(request) #> 含まれていたらログを出力せずに次の処理へ
        
        start_time = time.time()
        # クライアントのIPアドレスを取得
        client_ip = get_remote_ip(request)
        response = await call_next(request)
        
        user_agent_string = request.headers.get("User-Agent", "Unknown") # ブラウザやデバイス情報
        
        referer_header = request.headers.get("Referer", "Direct") # どのページからアクセスしてきたか
        referer = referer_header

        # Refererが "Direct" ではなく、かつ有効なURL形式の場合
        if referer_header != "Direct":
            try:
                parsed_referer = urlparse(referer_header)
                # リファラのホスト名とリクエストのホスト名が一致する場合（自サイト内からの遷移）
                if parsed_referer.hostname == request.url.hostname:
                    # パスとクエリパラメータだけを記録する
                    referer = parsed_referer.path
                    if parsed_referer.query:
                        referer += f"?{parsed_referer.query}"
                    # ルートパスからの遷移の場合、空文字ではなく "/" を設定
                    if not referer:
                        referer = "/"
            except (ValueError, AttributeError):
                # 不正なURL形式などでパースに失敗した場合は、元のヘッダー値をそのまま使用
                pass
        
        # 処理時間を計算
        process_time = time.time() - start_time
        # アクセスログを記録
        extra_info = get_log_extra_info(request)
        extra_log = f" | [追加情報] {extra_info}" if extra_info else ""
        
        # ログインしているユーザーの情報を取得してログに追加
        current_user = getattr(request.state, 'current_user', None)
        user_info = f" | ユーザー: {current_user.name} ({current_user.id})" if current_user else ""
        
        platform = getattr(request.state, "platform", "unknown")
        
        user_agent = parse(user_agent_string)
        device_type = "Unknown"
        if user_agent.is_pc:
            device_type = "PC"
        elif user_agent.is_mobile:
            device_type = "Mobile"
        elif user_agent.is_tablet:
            device_type = "Tablet"
        elif user_agent.is_bot:
            device_type = "Bot"
        short_ua = (
            f"{device_type}, "
            f"{user_agent.os.family}, "
            f"{user_agent.browser.family}"
        )
        
        logger.info(
            f"IP: {client_ip} | "
            f"Platform: {platform} | "
            f"UA: {short_ua} | "
            f"Referer: {referer} | "
            f"Method: {request.method} | "
            f"Path: {request.url.path} | "
            f"Status: {response.status_code} | "
            f"処理時間: {process_time:.4f}秒"
            f"{user_info}"
            f"{extra_log}"
        )
        return response


def _log_middleware_exception(prefix: str, e: Exception) -> bool:
    """一時的な DB/Redis 障害なら WARNING に間引いて True。それ以外は ERROR。"""
    if is_transient_pg_error(e):
        log_transient_pg_warning(f"{prefix}: {e}")
        return True
    if is_transient_redis_error(e):
        log_transient_redis_warning(f"{prefix}: {e}")
        return True
    logger.error(f"{prefix}: {e}", exc_info=True)
    return False


#* ユーザー情報を request.state に格納するミドルウェア
class UserToStateMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable[[StarletteRequest], Awaitable[Response]]):
        path = request.url.path
        # /ja, /en に加えて、フラグメントAPI (/api/ja, /api/en) でも実行する
        if not (
            path.startswith('/ja')
            or path.startswith('/en')
            or path.startswith('/api/ja')
            or path.startswith('/api/en')
        ):
            return await call_next(request)
        
        current_user_for_state: User | None = None # 変数名を変更して明確化
        user_id_str = request.session.get("user_id")

        if user_id_str:
            try:
                user_id = int(user_id_str)
                # ミドルウェア内ではDependsは使えないため、バックグラウンドタスク用のコンテキストマネージャを使用
                async with get_db_connection_for_bg_task() as db_conn:
                    user_obj_from_db = await get_user(db=db_conn, id=user_id)

                    if user_obj_from_db and user_obj_from_db.is_invalid:
                        current_user_for_state = None
                        request.session.clear()
                    elif user_obj_from_db:
                        current_user_for_state = user_obj_from_db
                    else:
                        request.session.clear()

            except ValueError: # user_id_str が整数に変換できない
                logger.warning(f"UserToStateMiddleware: セッションのuser_id '{user_id_str}' が不正です")
                request.session.pop("user_id", None)
                if "username" in request.session: request.session.pop("username", None)
            except Exception as e:
                # PostgreSQL/Redis 再起動中はログイン状態を消さない。消すと障害のたびに全ユーザーがログアウトする。
                if not _log_middleware_exception("UserToStateMiddleware でユーザー情報取得中にエラー", e):
                    request.session.pop("user_id", None)
                    if "username" in request.session: request.session.pop("username", None)
        
        request.state.current_user = current_user_for_state
        #- logger.debug(f"UserToStateMiddleware: request.state.current_user is set to type: {type(current_user_for_state)}")

        # PVカウントから除外するAPIパスの断片を定義
        API_PATH_SEGMENTS_TO_EXCLUDE = [
            "/check-permission/",
            "/last-post/",
            "/api/",
            "/boards/notifications/badge",  # 掲示板の一覧のリアルタイム更新で取り直すバッジ（board_live.js）
            #= その他、PVカウントから除外したいgetメソッドのパスを実装したらここに追加する
        ]
        # 現在のリクエストパスが除外リストのいずれかを含むかチェック
        is_api_call = any(segment in path for segment in API_PATH_SEGMENTS_TO_EXCLUDE)
        is_fragment_request = "/fragment" in path
        is_websocket_upgrade = request.headers.get("upgrade", "").lower() == "websocket"
        should_load_page_extras = (
            bool(current_user_for_state)
            and request.method == "GET"
            and not is_api_call
            and not is_fragment_request
            and not is_websocket_upgrade
        )

        # 募集掲示板タブの通知バッジ（HTMLページのみ。キャッシュヒット時はほぼ Redis のみ）
        request.state.board_notification_context = empty_board_notification_context()
        # [この部分は公開用リポジトリでは非公開にされています]
        request.state.tournament_notification_context = {}
        request.state.live_notify_connect = False
        request.state.streak_bonus = None  # このページで連続ログインのボーナスを付与したとき、その記録（services/login_streak.py）
        request.state.mission_state = None  # デイリーミッションの今日の状態（HTMLページのみ。services/mission_service.py）
        if should_load_page_extras:
            try:
                async with get_db_connection_for_bg_task() as db_conn:
                    request.state.board_notification_context = await get_board_notification_context(
                        db_conn,
                        current_user_for_state.id,
                        unacked_penalty_count=getattr(current_user_for_state, "unacked_penalty_count", 0),
                    )
                    # [この部分は公開用リポジトリでは非公開にされています]
                    # 画面内の通知の WebSocket（js/notify_live.js）。最近掲示板を使った人か、大会に関わっている人だけ
                    request.state.live_notify_connect = (
                        bool(request.state.tournament_notification_context.get("connect"))
                        or await live_notify.is_board_active(current_user_for_state.id)
                    )
                    # [この部分は公開用リポジトリでは非公開にされています]
            except Exception as e:
                _log_middleware_exception(
                    f"ミドルウェアでの通知バッジ取得中にエラー (User: {current_user_for_state.name})",
                    e,
                )

        if should_load_page_extras:
            # デイリー初回アクセスのトークン付与処理 ---
            try:
                # Redisを使い、本日すでにトークン付与チェックを行ったかを確認
                # 日付(UTC)をキーに入れ、付与も同じ日付で行う。処理中に日付が変わっても、翌日の分を済みにしない
                # 切り替えの日に旧方式で受け取り済みの人も、連続日数は数えるので、キーを分ける
                now_utc = datetime.datetime.now(datetime.timezone.utc)
                is_renewed = mission_service.enabled(now_utc)
                cache_key = (f"{'daily_login_counted' if is_renewed else 'daily_token_claimed'}"
                             f":{current_user_for_state.id}:{now_utc:%Y%m%d}")
                already_checked_today = await get_cache(cache_key)
                check_result: bool | str = True
                if already_checked_today == login_streak.LIMIT and login_streak.can_retry(current_user_for_state):
                    already_checked_today = None  # 所持上限で付与できなかった人が、上限を下回った

                # Redisにキーがなければ、DBを確認してトークンを付与する
                if not already_checked_today and is_renewed:
                    # 連続ログインの日数を数え、その日の額（節目の日はボーナス）を付与する。節目は、このページで知らせる
                    async with get_db_connection_for_bg_task() as db_conn:
                        streak, is_bonus = await login_streak.visit(db_conn, current_user_for_state, now_utc)
                    if streak.reward_status == login_streak.LIMIT:
                        check_result = login_streak.LIMIT
                    if is_bonus:
                        request.state.streak_bonus = streak
                elif not already_checked_today:
                    async with get_db_connection_for_bg_task() as db_conn:
                        # 同じタグ(メイン・サブ)を登録している別アカウントで受け取り済みの場合は付与しない
                        claim_status = await main_account_reward_service.claim_with_main_account_limit(
                            db_conn,
                            player_tags=current_user_for_state.player_tags,
                            reward_key=main_account_reward_service.REWARD_DAILY_LOGIN,
                            limit=1,
                            daily=True,
                            user_id=current_user_for_state.id,
                            grant=lambda: current_user_for_state.claim_tokens(db=db_conn, claimed=5, reason="daily_login"),
                            period=now_utc.date().isoformat(),
                        )
                        if claim_status == main_account_reward_service.CLAIM_SUCCESS:
                            logger.debug(f"ユーザー '{current_user_for_state.name}' にデイリー初回アクセストークンを5付与しました")
                        elif claim_status == main_account_reward_service.CLAIM_MAIN_ACCOUNT_LIMIT:
                            logger.debug(f"ユーザー '{current_user_for_state.name}' は同じタグ(メイン・サブ)の別アカウントで受け取り済みのため、デイリー初回アクセストークンを付与できません")
                        else:
                            logger.debug(f"ユーザー '{current_user_for_state.name}' はトークン所持数が上限に達しているため、デイリー初回アクセストークンを付与できません")

                if not already_checked_today:
                    # チェック済みフラグをRedisにセット。UTCの深夜0時の1分後に失効させる(期限が0になると無期限で残るため、余裕を足す)
                    tomorrow_utc = now_utc + datetime.timedelta(days=1)
                    midnight_utc = tomorrow_utc.replace(hour=0, minute=0, second=0, microsecond=0)
                    seconds_until_midnight = int((midnight_utc - now_utc).total_seconds())
                    await set_cache(cache_key, check_result, seconds_until_midnight + 60)

            except Exception as e:
                _log_middleware_exception(
                    f"ミドルウェアでのトークン付与処理中にエラー (User: {current_user_for_state.name})",
                    e,
                )

            # PVカウントと最終閲覧日時更新 ---
            try:
                await current_user_for_state.record_view_in_redis(platform=getattr(request.state, "platform", "web"))
            except Exception as e:
                _log_middleware_exception(
                    f"ミドルウェアでのPVカウント記録中にエラー (User: {current_user_for_state.name})",
                    e,
                )
        
        response = await call_next(request)
        mission_count = getattr(request.state, "mission_done", None)
        # [この部分は公開用リポジトリでは非公開にされています]
        if mission_count is not None:
            # この操作でデイリーミッションを達成した。画面側（js/mission_watch.js）がお知らせとバッジに使う
            response.headers["X-BI-Mission"] = str(mission_count)
        return response

#* 匿名IDを生成する
class AnonymousIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable[[StarletteRequest], Awaitable[Response]]):
        # 匿名ID用のCookie名
        ANONYMOUS_ID_COOKIE_KEY = "brawlanonid"

        # リクエストからCookieを取得
        anonymous_id = request.cookies.get(ANONYMOUS_ID_COOKIE_KEY)
        
        # 次の処理（エンドポイントなど）を呼び出す
        response = await call_next(request)

        # Cookieが存在しなかった場合のみ、レスポンスに新しいCookieを設定する
        if not anonymous_id:
            new_id = str(uuid.uuid4())
            # 1年間有効なCookieを設定
            response.set_cookie(
                key=ANONYMOUS_ID_COOKIE_KEY,
                value=new_id,
                max_age=365 * 24 * 60 * 60, # 1年間 (秒)
                httponly=True, # JavaScriptからのアクセスを禁止
                samesite='lax',
                secure=settings.SESSION_HTTPS_ONLY # 本番環境(HTTPS)ではTrueに
            )
        
        return response


#* /---*---*---*---*---*---*---*---*/
#* ミドルウェアをアプリケーションに追加 (下から上に実行される)
#* /---*---*---*---*---*---*---*---*/
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")
app.add_middleware(AccessLogMiddleware)
app.add_middleware(IPSecurityMiddleware)
app.add_middleware(AnonymousIdMiddleware)
# 後から add したものが先に実行される。Gate は Platform / User の内側（よりアプリ側）に置く。
app.add_middleware(IntegrityGateMiddleware)
app.add_middleware(UserToStateMiddleware)
app.add_middleware(PlatformDetectionMiddleware)
app.add_middleware(LanguageRedirectMiddleware)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.SESSION_SECRET_KEY,
    session_cookie="brawlsession",  # クッキー名を変更する場合 (オプション)
    max_age= 365 * 24 * 60 * 60,  # セッションの有効期限 (秒単位。開発環境ではセッション切れ確認のため短めに設定することもある)
    https_only=settings.SESSION_HTTPS_ONLY
)
# 管理者向け統計のリクエストの計測。いちばん外側に置き、ログインユーザーの取得・通知・デイリー報酬などの待ち時間も応答時間に含める。
# platform・current_user・ルート名は、内側のミドルウェアとルーターが同じ scope に入れたものを、処理の後に読む
app.add_middleware(StatsMiddleware)


#* /---*---*---*---*---*---*---*---*/
#* ホームページエンドポイント
#* /---*---*---*---*---*---*---*---*/
@app.get("/{lang}", name="home") # name="home" を確認 (url_for用)
async def home(request: Request, lang: str, db: asyncpg.Connection | None = Depends(get_shared_db_if_logged_in)):
    # 未ログイン時は db が None。お知らせ・バナーはキャッシュから返し、DB接続を確保しない
    if lang not in ["ja", "en"]:
        # サポート外言語はデフォルト(例: ja)へリダイレクト
        return RedirectResponse(url=request.url_for('home', lang='ja'), status_code=status.HTTP_307_TEMPORARY_REDIRECT)
    
    # お知らせ(最新3件)を取得。端末・言語ごとの掲載先はお知らせ側で絞る（キャッシュから返す）
    platform = getattr(request.state, "platform", "unknown")
    try:
        announcements = await announcement_service.get_home_items(platform, lang)
    except DataBaseError as e:
        logger.error(f"お知らせ一覧の取得中にデータベースエラーが発生しました: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="データベースエラー")
    
    current_login_user: User | None = getattr(request.state, "current_user", None)
    
    bookmarked_players_for_display = []
    sub_account_players_for_display = []
    can_extend_bookmark_slots = False # 将来の拡張用フラグ (今は常にFalse)
    viewed_players_for_display = []
    available_bookmark_slots = 0
    bookmarked_clubs_for_display = []
    can_extend_club_bookmark_slots = False
    viewed_clubs_for_display = []
    available_club_bookmark_slots = 0
    
    # 表示するブックマークの上限数 (最大25件とする)
    bookmark_display_limit = home_lists.BOOKMARK_DISPLAY_LIMIT
    # 表示する閲覧履歴の上限数 (最大25件とする)
    viewed_display_limit = home_lists.VIEWED_DISPLAY_LIMIT
    # クラブのブックマーク表示上限 (最大25件)
    club_bookmark_display_limit = home_lists.CLUB_BOOKMARK_DISPLAY_LIMIT
    # クラブの閲覧履歴表示上限 (最大25件)
    club_viewed_display_limit = home_lists.CLUB_VIEWED_DISPLAY_LIMIT
    
    if current_login_user:
        # --- メインアカウントの情報を取得 ---
        main_account_tag = current_login_user.main_account
        main_account_name = main_account_tag # デフォルトはタグ
        main_account_icon = 0 # デフォルトアイコン
        try:
            name_result = await get_player_name(main_account_tag, db)
            if name_result:
                main_account_name = name_result
            icon_result = await get_player_icon_from_db(main_account_tag, db)
            if icon_result is not None:
                main_account_icon = icon_result
        except Exception as e:
            logger.warning(f"メインアカウントの情報取得中にエラー (タグ: {main_account_tag}): {e}")
        
        bookmarked_players_for_display.append({
            "tag": main_account_tag,
            "name": main_account_name,
            "icon_id": main_account_icon,
            "is_main": True # メインアカウントであることを示すフラグ
        })

        # --- サブアカウントの情報を取得 (DBから1回のクエリでまとめて取得) ---
        if current_login_user.sub_accounts:
            sub_summaries = await get_player_summaries_from_db(current_login_user.sub_accounts, db)
            for tag in current_login_user.sub_accounts:
                summary = sub_summaries.get(tag, {})
                sub_account_players_for_display.append({
                    "tag": tag,
                    "name": summary.get("name") or tag,
                    "icon_id": summary.get("icon_id") or 0,
                })
        
        # ブックマーク表示用データの準備 ---
        # Userオブジェクトの saved_accounts_limit を参照する(limitが0になっている場合はUser側のlimitを無視)
        tags_to_fetch_names_bookmarked = current_login_user.saved_accounts[:(min(bookmark_display_limit - 1, current_login_user.saved_accounts_limit if current_login_user.saved_accounts_limit else (bookmark_display_limit - 1)))]
        for tag in tags_to_fetch_names_bookmarked:
            if current_login_user.is_own_player_tag(tag): # メイン・サブアカウントはブックマーク欄に重複表示しない
                continue
            name = tag # デフォルトはタグ
            icon_id = 0
            try:
                name_result = await get_player_name(tag, db)
                if name_result:
                    name = name_result
                icon_result = await get_player_icon_from_db(tag, db)
                if icon_result is not None:
                    icon_id = icon_result
            except Exception as e:
                logger.warning(f"ブックマークのプレイヤー情報取得中にエラー (タグ: {tag}): {e}")
            bookmarked_players_for_display.append({
                "tag": tag,
                "name": name,
                "icon_id": icon_id,
                "is_main": False
            })
            
        # 空きスロット数の計算 (ユーザー設定上限 - 現在のブックマーク数)
        # ただし、表示上の空きは (effective_bookmark_limit_for_user - 表示中のブックマーク数)
        # ここでは「実際にあといくつ追加できるか」を表示するため、ユーザー設定の上限を基準とする
        available_bookmark_slots = home_lists.available_bookmark_slots(current_login_user)

        # 拡張可能性の判定 (現在は未実装なので常にFalse)
        # 将来的に、例えば current_user.saved_accounts_limit がシステム上限(24)未満の場合に True にするなど
        if current_login_user.saved_accounts_limit < bookmark_display_limit - 1: # システム上の上限を24と仮定
            can_extend_bookmark_slots = True # 例：あとで広告視聴などの条件を追加する

        # 閲覧履歴表示用データの準備 ---
        # メイン・サブアカウントとブックマークを除外し、表示する件数に絞る（保存のAPIと共通。services/home_lists.py）
        tags_to_fetch_names_viewed = home_lists.visible_viewed_player_tags(current_login_user)
        
        for tag in tags_to_fetch_names_viewed:
            name = tag
            icon_id = 0
            try:
                name_result = await get_player_name(tag, db)
                if name_result:
                    name = name_result
                icon_result = await get_player_icon_from_db(tag, db)
                if icon_result is not None:
                    icon_id = icon_result
                viewed_players_for_display.append({"tag": tag, "name": name, "icon_id": icon_id})
            except Exception as e:
                logger.warning(f"閲覧履歴のプレイヤー情報取得中にエラー (タグ: {tag}): {e}")
                viewed_players_for_display.append({"tag": tag, "name": tag, "icon_id": 0})

        # クラブブックマーク表示用データの準備 ---
        tags_to_fetch_names_bookmarked_clubs = current_login_user.saved_clubs[:(min(club_bookmark_display_limit, current_login_user.saved_clubs_limit if current_login_user.saved_clubs_limit else club_bookmark_display_limit))]
        for tag in tags_to_fetch_names_bookmarked_clubs:
            name = tag
            badge_id = None
            try:
                name_result = await get_club_name(tag, db)
                if name_result:
                    name = name_result
                badge_result = await get_club_badge_id_from_db(tag, db)
                if badge_result is not None:
                    badge_id = badge_result
            except Exception as e:
                logger.warning(f"ブックマークのクラブ情報取得中にエラー (タグ: {tag}): {e}")
            bookmarked_clubs_for_display.append({"tag": tag, "name": name, "badge_id": badge_id})

        available_club_bookmark_slots = home_lists.available_club_bookmark_slots(current_login_user)

        if current_login_user.saved_clubs_limit < club_bookmark_display_limit:
            can_extend_club_bookmark_slots = True

        # クラブ閲覧履歴表示用データの準備 ---
        tags_to_fetch_names_viewed_clubs = home_lists.visible_viewed_club_tags(current_login_user)

        for tag in tags_to_fetch_names_viewed_clubs:
            name = tag
            badge_id = None
            try:
                name_result = await get_club_name(tag, db)
                if name_result:
                    name = name_result
                badge_result = await get_club_badge_id_from_db(tag, db)
                if badge_result is not None:
                    badge_id = badge_result
                viewed_clubs_for_display.append({"tag": tag, "name": name, "badge_id": badge_id})
            except Exception as e:
                logger.warning(f"閲覧履歴のクラブ情報取得中にエラー (タグ: {tag}): {e}")
                viewed_clubs_for_display.append({"tag": tag, "name": tag, "badge_id": badge_id})

    special_reward_banners = []
    try:
        special_reward_banners = await get_public_home_banners(
            db, user_id=current_login_user.id if current_login_user else None
        )
    except Exception as e:
        if is_transient_pg_error(e):
            log_transient_pg_warning(f"ホーム特別報酬バナーの取得中にエラー: {e}")
        else:
            logger.warning(f"ホーム特別報酬バナーの取得中にエラーが発生しました: {e}", exc_info=True)

    # 大会開催ツールの告知バナー（大会管理画面の「公開設定」で切り替える）。関わっている大会の状態か、公開の大会の件数
    tournament_home_banner = None
    # [この部分は公開用リポジトリでは非公開にされています]

    context = {
        "request": request,
        "lang": lang,
        "current_page": "home", # 下部タブバーのハイライト用
        "announcements": announcements,
        "special_reward_banners": special_reward_banners,
        "tournament_home_banner": tournament_home_banner,
        "bookmarked_players": bookmarked_players_for_display, # テンプレートでの変数名変更
        "sub_account_players": sub_account_players_for_display,
        "available_bookmark_slots": available_bookmark_slots,
        "can_extend_bookmark_slots": can_extend_bookmark_slots,
        "viewed_players": viewed_players_for_display,       # テンプレートでの変数名変更
        "bookmark_display_limit": bookmark_display_limit, # ブックマークの表示上限
        "viewed_display_limit": viewed_display_limit,      # 閲覧履歴の表示上限
        "bookmarked_clubs": bookmarked_clubs_for_display,
        "available_club_bookmark_slots": available_club_bookmark_slots,
        "can_extend_club_bookmark_slots": can_extend_club_bookmark_slots,
        "viewed_clubs": viewed_clubs_for_display,
        "club_bookmark_display_limit": club_bookmark_display_limit,
        "club_viewed_display_limit": club_viewed_display_limit
    }
    return templates.TemplateResponse("index.html", context)


#* /---*---*---*---*---*---*---*---*/
#* 利用規約エンドポイント
#* /---*---*---*---*---*---*---*---*/
@app.get("/{lang}/terms", name="terms")
async def terms(request: Request, lang: str):
    # テンプレートに渡すコンテキスト
    context = {
        "request": request,
        "lang": lang
    }
    return templates.TemplateResponse("terms.html", context)


#* /---*---*---*---*---*---*---*---*/
#* プライバシーポリシーエンドポイント
#* /---*---*---*---*---*---*---*---*/
@app.get("/{lang}/privacy_policy", name="privacy_policy")
async def privacy_policy(request: Request, lang: str):
    # テンプレートに渡すコンテキスト
    context = {
        "request": request,
        "lang": lang
    }
    return templates.TemplateResponse("privacy_policy.html", context)

#-@app.get("/test_db")
#-async def test_db_connection(db: asyncpg.Connection = Depends(get_shared_db)):
#-    """共有DB接続テスト用エンドポイント"""
#-    try:
#-        async with db.execute("SELECT sqlite_version()") as cur:
#-            version = await cur.fetchone()
#-            return {"sqlite_version": version[0] if version else "N/A"}
#-    except Exception as e:
#-        logger.error(f"共有DB接続テスト中にエラー: {e}")
#-        return {"error": str(e)}


#* /---*---*---*---*---*---*---*---*/
#* StarletteHTTPException を捕捉する例外ハンドラ
#* /---*---*---*---*---*---*---*---*/
@app.exception_handler(StarletteHTTPException)
async def custom_http_exception_handler(request: Request, exc: StarletteHTTPException):
    lang = request.path_params.get("lang", request.headers.get("accept-language", "ja").split(',')[0].split('-')[0]) # lang取得を改善
    if lang not in ['ja', 'en']: lang = 'ja' # サポート外言語はデフォルトへ

    if exc.status_code == status.HTTP_401_UNAUTHORIZED:
        original_url = str(request.url)
        try:
            login_url_path = request.app.url_path_for("login_page", lang=lang)
            next_param_encoded = quote_plus(original_url)
            final_redirect_url = f"{login_url_path}?next={next_param_encoded}"
            logger.debug(f"401エラー: ログインページへリダイレクト ({final_redirect_url})")
            return RedirectResponse(url=final_redirect_url, status_code=status.HTTP_303_SEE_OTHER)
        except Exception as e_url:
            logger.error(f"ログインページへのリダイレクトURL生成に失敗しました: {e_url}")
            try:
                fallback_login_url = request.app.url_path_for("login_page", lang=lang)
                return RedirectResponse(url=fallback_login_url, status_code=status.HTTP_303_SEE_OTHER)
            except Exception:
                return RedirectResponse(url=f"/{lang}", status_code=status.HTTP_303_SEE_OTHER)

    if exc.status_code == status.HTTP_403_FORBIDDEN:
        path = request.url.path
        is_admin_path = "/admin" in path
        wants_json = (
            request.method != "GET"
            or "/api/" in path
            or "application/json" in (request.headers.get("accept") or "")
        )
        logger.info(f"HTTPクライアントエラー: Code: 403, Path: {path}, Detail: {exc.detail}")
        if is_admin_path and wants_json:
            return JSONResponse(
                {"success": False, "detail": exc.detail, "message": exc.detail},
                status_code=403,
            )
        if is_admin_path:
            return templates.TemplateResponse(
                "admin/forbidden.html",
                {
                    "request": request,
                    "lang": lang,
                    "current_page": "account",
                    "error_detail": exc.detail,
                    "is_error_page": True,
                },
                status_code=403,
            )
        return templates.TemplateResponse(
            "error/server_error.html",
            {"request": request, "lang": lang, "error_code": 403, "error_detail": exc.detail, "is_error_page": True},
            status_code=403,
        )

    elif exc.status_code == 404:
        logger.debug(f"404エラーが発生しました: Path: {request.url.path}, Detail: {exc.detail}")
        return templates.TemplateResponse(
            "error/generic_404.html", # 汎用404エラーページ
            {"request": request, "lang": lang, "is_error_page": True},
            status_code=404
        )
    elif exc.status_code == 405:
        logger.info(f"許可されていないメソッドでのアクセス: Code: {exc.status_code}, Path: {request.url.path}, Detail: {exc.detail}")
        return templates.TemplateResponse(
            "error/server_error.html", # サーバーエラーページ
            {"request": request, "lang": lang, "error_code": exc.status_code, "error_detail": exc.detail, "is_error_page": True},
            status_code=exc.status_code
        )
    # バリデーションエラー（タグ形式不正）の場合はWARNINGレベルで1行だけ出力
    if exc.status_code == 400 and exc.detail in ["Invalid player tag format.", "Invalid club tag format."]:
        tag_type = "プレイヤー" if "player" in exc.detail.lower() else "クラブ"
        # URLパスからタグ部分を推測してログに含める（便宜上、パスの最後をタグと見なす）
        path_segments = [s for s in request.url.path.split("/") if s]
        target_tag = path_segments[-1] if path_segments else "unknown"
        logger.warning(f"不正なタグ \"{target_tag}\" の{tag_type}ページへのアクセスをブロックしました")
        return templates.TemplateResponse(
            "error/server_error.html",
            {"request": request, "lang": lang, "error_code": 400, "error_detail": exc.detail, "is_error_page": True},
            status_code=400
        )

    # 4xxはクライアント起因の想定内エラー。トレースバック付きERRORは過剰なので短く記録する
    if 400 <= exc.status_code < 500:
        logger.info(f"HTTPクライアントエラー: Code: {exc.status_code}, Path: {request.url.path}, Detail: {exc.detail}")
        return templates.TemplateResponse(
            "error/server_error.html",
            {"request": request, "lang": lang, "error_code": exc.status_code, "error_detail": exc.detail, "is_error_page": True},
            status_code=exc.status_code
        )

    # 500系やその他のHTTPエラー
    logger.error(f"HTTPエラーが発生しました: Code: {exc.status_code}, Path: {request.url.path}, Detail: {exc.detail}", exc_info=True)
    return templates.TemplateResponse(
        "error/server_error.html", # サーバーエラーページ
        {"request": request, "lang": lang, "error_code": exc.status_code, "error_detail": exc.detail, "is_error_page": True},
        status_code=exc.status_code
    )

# FastAPI の HTTPException も上記ハンドラで処理するように
@app.exception_handler(HTTPException)
async def fastapi_http_exception_handler(request: Request, exc: HTTPException):
    return await custom_http_exception_handler(request, StarletteHTTPException(status_code=exc.status_code, detail=exc.detail, headers=exc.headers))

# FastAPI標準の422ハンドラは、UTF-8として不正なリクエストボディ(bytes)をそのままデコードしようとして500になるため、置換文字でデコードする
@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": jsonable_encoder(exc.errors(), custom_encoder={bytes: lambda b: b.decode("utf-8", errors="replace")})},
    )

#* /---*---*---*---*---*---*---*---*/
#* 一般的な Exception を捕捉するハンドラ (予期せぬエラー)
#* /---*---*---*---*---*---*---*---*/
def _transient_error_response(request: Request, exc: Exception) -> Response:
    """DB接続枯渇などの一時障害。ミドルウェアが重なってトレースバックが1件数百行になるため、間引いて1行で記録する。"""
    lang = request.path_params.get("lang", "ja")
    message = f"一時的なDB/Redis障害のためリクエストを処理できませんでした (503): Path: {request.url.path}, Error: {exc}"
    if is_transient_pg_error(exc):
        log_transient_pg_warning(message)
    else:
        log_transient_redis_warning(message)
    return templates.TemplateResponse(
        "error/server_error.html",
        {"request": request, "lang": lang, "error_code": 503, "error_detail": "一時的にアクセスが集中しています。", "is_error_page": True},
        status_code=503,
        headers={"Retry-After": "30"},
    )


# Exception 用ハンドラの後は ServerErrorMiddleware が例外を再送出し、uvicorn も同じトレースバックを出力する。
# 接続枯渇はクラスを指定して内側の ExceptionMiddleware で処理を終え、再送出させない。
async def transient_db_exception_handler(request: Request, exc: Exception):
    return _transient_error_response(request, exc)

for _transient_exc_class in (PoolAcquireTimeoutError, asyncpg.TooManyConnectionsError, asyncpg.CannotConnectNowError):
    app.add_exception_handler(_transient_exc_class, transient_db_exception_handler)


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    lang = request.path_params.get("lang", "ja") # URLから言語コードを取得、なければデフォルト
    root_exc: BaseException = exc
    while isinstance(root_exc, BaseExceptionGroup) and len(root_exc.exceptions) == 1:
        root_exc = root_exc.exceptions[0]
    if isinstance(root_exc, Exception) and (is_transient_pg_error(root_exc) or is_transient_redis_error(root_exc)):
        return _transient_error_response(request, root_exc)
    logger.warning(f"予期せぬエラーが発生しました: Path: {request.url.path}, Error: {exc}", exc_info=True)
    return templates.TemplateResponse(
        "error/server_error.html", # サーバーエラーページ
        {"request": request, "lang": lang, "error_code": 500, "error_detail": "予期せぬサーバーエラーが発生しました。", "is_error_page": True},
        status_code=500
    )
