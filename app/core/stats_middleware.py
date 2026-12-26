"""リクエストを数える ASGI ミドルウェア（docs/plans/admin_stats_plan_2026-12-06.md 10.3 の A1・A5・A6・S1・S2）。

- `/ja`・`/en`・`/api/ja`・`/api/en` の全リクエストを、ルート名・プラットフォーム・言語・ログインの有無・ボットかで数える。
- 応答時間はルートごとの幅（バケット）で数え、あとで p50・p95 を出す。
- ルートに届く前にミドルウェアが止めたリクエスト（403）は、止めた側が scope["state"]["stats_block"] に理由を置くので、
  理由ごとに req.blocked で数える（不正な IP ヘッダー・ボットのプレイヤー等のページ・計測スクリプトの確認のゲート）。
- やることはプロセスのメモリの数に足すだけ（stats_collector.incr_raw）。BaseHTTPMiddleware にしないのは、
  ストリームの包み直しをせず、1リクエストあたりの負担を小さくするため。
- いちばん外側のミドルウェアとして置く（main.py）。応答時間にほかのミドルウェアの処理（ログインユーザーの取得など）も含めるため。
  platform・current_user（PlatformDetection・UserToState が scope["state"] に入れる）とルート名（FastAPI のルーターが
  scope["route"] に入れる）は、どれも同じ scope の辞書に入るので、アプリの処理が終わった後に読む。
"""
from __future__ import annotations

import re
import time

from app.core.config import settings
from app.services import feature_usage, stats_collector

_BOT_RE = re.compile(
    rb"bot|crawl|spider|slurp|bingpreview|facebookexternalhit|embedly|preview|python-|httpx|aiohttp|curl/|wget/"
    rb"|go-http-client|headless|scrapy|okhttp|java/|node-fetch|axios|libwww|lighthouse|phantomjs|httpclient",
    re.IGNORECASE,
)
_VERSION_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){0,3}$")
_COUNTRY_RE = re.compile(rb"^[A-Z0-9]{2}$")

_SERVER = stats_collector.clean_value(settings.SERVER_NAME or "Main")


latency_bucket = stats_collector.latency_bucket  # 応答時間の幅（ミリ秒の上端。最後は inf）


def status_label(status: int) -> str | None:
    """数えるエラーの種類（2xx・3xx は None）。"""
    if status < 400:
        return None
    if status in (403, 404, 429):
        return str(status)
    return "4xx" if status < 500 else "5xx"


def _lang_of(path: str) -> str | None:
    if path.startswith("/api/"):
        path = path[4:]
    if path == "/ja" or path.startswith("/ja/"):
        return "ja"
    if path == "/en" or path.startswith("/en/"):
        return "en"
    return None


class StatsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        lang = _lang_of(scope.get("path") or "")
        if lang is None:
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status_holder = [500]  # 例外で応答が始まらなかったときは 500 として数える

        async def send_wrapper(message):
            if message.get("type") == "http.response.start":
                status_holder[0] = int(message.get("status") or 500)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            try:
                _record(scope, lang, status_holder[0], time.perf_counter() - started)
            except Exception:
                pass
            try:
                feature_usage.note_request(scope, status_holder[0])  # ログイン中の人が使った機能（ミッションの出し分け用）
            except Exception:
                pass


def _record(scope, lang: str, status: int, seconds: float) -> None:
    state = scope.get("state") or {}
    route = scope.get("route")
    route_name = stats_collector.clean_value(getattr(route, "name", None)) if route is not None else stats_collector.NONE
    platform = stats_collector.clean_value(state.get("platform") or "web")
    auth = "in" if state.get("current_user") else "out"

    user_agent = b""
    country = b""
    for name, value in scope.get("headers") or ():
        if name == b"user-agent":
            user_agent = value
        elif name == b"cf-ipcountry":
            country = value
    is_bot = "1" if (not user_agent or _BOT_RE.search(user_agent)) else "0"

    # dims は dims_key と同じく、キーの名前順に並べる
    incr = stats_collector.incr_raw
    incr("req.count", f"auth={auth};bot={is_bot};lang={lang};platform={platform};route={route_name}")
    bucket = latency_bucket(seconds)
    incr("req.latency", f"bucket={bucket};route={route_name}")
    incr("req.server", f"bucket={bucket};server={_SERVER}")
    error = status_label(status)
    if error:
        incr("req.error", f"route={route_name};status={error}")
    block = state.get("stats_block")
    if block:
        incr("req.blocked", f"bot={is_bot};reason={stats_collector.clean_value(block)}")
    country_code = country.decode("ascii", "replace").upper() if country and _COUNTRY_RE.match(country.upper()) else "XX"
    incr("req.country", f"bot={is_bot};country={country_code}")
    if platform != "web":
        version = state.get("app_client_version")
        version = version if isinstance(version, str) and _VERSION_RE.match(version) else stats_collector.NONE
        incr("req.app_version", f"platform={platform};version={version}")
