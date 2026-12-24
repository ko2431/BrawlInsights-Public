"""プレイヤー・クラブ・大会のルーターが、対応外の言語コードを404にすることを検証する。"""

import re

import pytest
from fastapi.routing import APIRoute
from httpx import AsyncClient

from app.core import page_integrity
from app.routers import club as club_router
from app.routers import player as player_router
# [この部分は公開用リポジトリでは非公開にされています]

ROUTERS = [
    player_router.router, player_router.api_router,
    club_router.router, club_router.api_router,
    # [この部分は公開用リポジトリでは非公開にされています]
]
ROUTES = [
    (method, re.sub(r"\{[^}]+\}", "1", route.path.replace("{lang}", "ko").replace("{tag}", "PCJJPRP")))
    for router in ROUTERS
    for route in router.routes if isinstance(route, APIRoute)
    for method in sorted(route.methods)
]


@pytest.mark.asyncio
@pytest.mark.parametrize("method, path", ROUTES)
async def test_unsupported_lang_is_404_on_all_routes(client: AsyncClient, monkeypatch, method, path):
    async def fail(*args, **kwargs):
        raise AssertionError("対応外の言語ではデータを取得しない")
    monkeypatch.setattr(player_router, "get_player", fail)
    monkeypatch.setattr(club_router, "get_club", fail)
    # ログインが必要なルートも、ログインの確認(401)より先に404になる
    response = await client.request(method, path)
    assert response.status_code == 404


@pytest.mark.asyncio(loop_scope="session")  # DB接続のプールと同じイベントループで動かす
@pytest.mark.parametrize("lang", ["ja", "en"])
async def test_supported_lang_passes(client: AsyncClient, monkeypatch, lang):
    monkeypatch.setattr(page_integrity.settings, "ADBLOCK_GATE_ENABLED", False)

    async def no_skins(db):
        return {}
    monkeypatch.setattr(player_router, "get_all_skins", no_skins)
    response = await client.get(f"/api/{lang}/player/skin_catalog")
    assert response.status_code == 200
    assert response.json() == {"skins": {}}

    # 検索語なしは、ルートの処理まで届いて400になる
    response = await client.get(f"/api/{lang}/club/search")
    assert response.status_code == 400
