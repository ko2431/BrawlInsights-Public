"""マスターデータのメモリキャッシュが空でも、アクセサリー・スキンを使う画面が欠けないことを検証する。"""

import re
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app.background_tasks import image_generation_tasks as image_tasks
from app.core import page_integrity
from app.routers import player as player_router
from app.services import brawl_service
from app.services.brawl_service import Player, get_player_from_db

TAG = "#PCJJPRQ"
SHELLY = 16000000
OWNED_SP, LOCKED_SP = 23000076, 23000135


@pytest.fixture(autouse=True)
def cold_caches():
    """プロセスの起動直後と同じく、メモリのキャッシュを空にする。"""
    def clear():
        for cache in (brawl_service.accessory_cache, brawl_service.skin_cache, brawl_service.brawler_cache):
            cache.clear()
    clear()
    yield
    clear()


@pytest_asyncio.fixture(loop_scope="session")
async def saved_player(test_db_pool):
    async with test_db_pool.acquire() as db:
        await db.execute(
            """INSERT INTO players (tag, name, icon_id, current_trophies, highest_trophies, unlocked_brawlers,
                   gadgets, star_powers, gears, hyper_charges, buffies, team_victories, solo_victories, duo_victories,
                   season_trophies, average_highest_trophies, average_power, max_power_brawlers, max_tier_brawlers, level,
                   previous_names, previous_clubs)
               VALUES ($1, 'テスト', 28000000, 500, 600, 1, 0, 1, 0, 0, 0, 10, 10, 10, 500, 600, 11, 1, 0, 50, $2, $3)""", TAG, [], {})
        await db.execute(
            """INSERT INTO player_brawlers (tag, brawler_id, power, rank, trophies, highest_trophies, star_power_ids,
                   gadget_ids, gear_ids, hyper_charge_ids, owned_skin_ids)
               VALUES ($1, $2, 11, 1, 500, 600, $3, $4, $4, $4, $4)""", TAG, SHELLY, [OWNED_SP], [])
    yield
    async with test_db_pool.acquire() as db:
        await db.execute("DELETE FROM player_brawlers WHERE tag = $1", TAG)
        await db.execute("DELETE FROM players WHERE tag = $1", TAG)


@pytest.mark.asyncio(loop_scope="session")
async def test_profile_fragment_shows_accessories_with_cold_cache(client, saved_player, monkeypatch):
    async def restore_player(tag, db):
        # Redis のキャッシュから復元したときと同じ形にする
        restored = await Player.from_dict((await get_player_from_db(tag, db)).to_dict(), db)
        brawl_service.accessory_cache.clear()
        return restored
    monkeypatch.setattr(player_router, "get_player", restore_player)
    monkeypatch.setattr(page_integrity.settings, "ADBLOCK_GATE_ENABLED", False)

    response = await client.get(f"/api/ja/player/{TAG[1:]}/profile")
    assert response.status_code == 200
    box = re.search(r'<div class="acc-box acc-box--sp">(.*?)</div>\s*</div>', response.text, re.S)
    assert box, "スターパワーの欄が表示されていない"
    assert f"/{OWNED_SP}.png" in response.text and f"/{LOCKED_SP}.png" not in response.text
    assert "シェルショック" in response.text and "ばんそうこう" in response.text


@pytest.mark.asyncio(loop_scope="session")
async def test_accessories_are_queried_once_while_cached(test_db_pool):
    class CountingDB:
        def __init__(self, db):
            self.db, self.count = db, 0

        async def fetch(self, *args):
            self.count += 1
            return await self.db.fetch(*args)

    async with test_db_pool.acquire() as conn:
        db = CountingDB(conn)
        first = await brawl_service.get_all_accessories(db)
        assert first and await brawl_service.get_all_accessories(db) is first
        assert db.count == 1


@pytest.mark.asyncio(loop_scope="session")
async def test_image_job_loads_skins_after_player_update(test_db_pool, monkeypatch):
    """get_player の中で新しいスキンが登録されてキャッシュが消えても、描画の時点ではスキンが読めること。"""
    seen = {}

    async def fake_claim(db):
        return SimpleNamespace(id=1, player_tag=TAG)

    async def fake_get_player(tag, db, is_bg_task=False):
        brawl_service.skin_cache.clear()
        return SimpleNamespace(tag=tag)

    async def fake_value(*args, **kwargs):
        return None

    def fake_render(*args):
        seen["skins"] = dict(brawl_service.skin_cache.get("all", {}))
        return "test.png", "/test.png"

    @asynccontextmanager
    async def fake_connection():
        async with test_db_pool.acquire() as db:
            yield db

    monkeypatch.setattr(image_tasks, "get_db_connection_for_bg_task", fake_connection)
    monkeypatch.setattr(image_tasks, "claim_next_queued_image_generation_job", fake_claim)
    monkeypatch.setattr(image_tasks, "get_player", fake_get_player)
    for name in ("get_released_brawlers", "calc_num_of_available_brawlers", "get_max_accessory_counts",
                 "mark_image_generation_job_completed", "mark_image_generation_job_failed"):
        monkeypatch.setattr(image_tasks, name, fake_value)
    monkeypatch.setattr(image_tasks, "render_profile_image", fake_render)

    assert await image_tasks.process_image_generation_job_once() is True
    assert 29000000 in seen["skins"]
