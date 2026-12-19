from types import SimpleNamespace as Row
from unittest.mock import AsyncMock

import pytest

from app.services import brawler_classes, bsinfoapi
from app.utils.utils import profile_brawler_groups


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["id", "brawler_id"])
async def test_class_rarity_and_id_order(monkeypatch, field):
    mapping = {"1": 90000001, "2": 90000000, "3": 90000000, "4": 90000000, "5": 90000000}
    monkeypatch.setattr(brawler_classes, "get_cache", AsyncMock(return_value=mapping))
    rows = [Row(**{field: bid}, rarity=r) for bid, r in [(1, 1), (4, 3), (2, 6), (3, 3), (6, 1), (5, None)]]
    await brawler_classes.sort_by_class(rows, None)
    assert [getattr(b, field) for b in rows] == [3, 4, 2, 5, 1, 6]
    groups = profile_brawler_groups(rows, "class", "ja")
    assert [g["title"] for g in groups] == ["タンク", "アサシン", "未設定"]
    assert groups[0]["icon"].endswith("90000000.png")
    assert groups[-1]["icon"] is None


def test_profile_headers():
    rows = [Row(trophies=t, mastery_rank=r) for t, r in [(500, 9), (499, 7), (250, 5), (0, 0)]]
    for sort in ("brawler_id", "win_streak_max", "win_streak_current"):
        groups = profile_brawler_groups(rows, sort, "ja")
        assert len(groups) == 1 and not groups[0]["title"] and groups[0]["brawlers"] == rows
    assert [len(g["brawlers"]) for g in profile_brawler_groups(rows, "trophies", "en")] == [1, 2, 1]
    assert [g["title"] for g in profile_brawler_groups(rows, "mastery", "en")] == ["Gold", "Silver", "Unranked"]


@pytest.mark.asyncio
async def test_class_sync_keeps_existing_on_missing_data(monkeypatch):
    db = AsyncMock()
    db.fetch.return_value = [dict(id=i, class_id=cid, is_temporary=False)
                             for i, cid in [(1, None), (2, 90000000), (3, 90000000)]]
    redis = AsyncMock()
    redis.mget.return_value = [b'{"class_id":90000001}', None, b'{"class_id":90000002}']
    monkeypatch.setattr(bsinfoapi, "get_redis", lambda: redis)
    monkeypatch.setattr(bsinfoapi, "delete_cache", AsyncMock())
    monkeypatch.setattr(bsinfoapi, "get_brawler_status", AsyncMock())
    assert await bsinfoapi.sync_brawler_classes(db) == 2
    assert db.executemany.await_args.args[1] == [(1, 90000001), (3, 90000002)]
    bsinfoapi.get_brawler_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_map_class_groups(monkeypatch):
    from app.routers import tools

    rows = [Row(brawler_id=i, rarity=r) for i, r in [(1, 1), (2, 4), (3, 2)]]
    monkeypatch.setattr(brawler_classes, "get_cache", AsyncMock(return_value={
        "1": 90000001, "2": 90000000, "3": 90000000,
    }))
    monkeypatch.setattr(tools, "ensure_catalog", AsyncMock())
    monkeypatch.setattr(tools, "get_map_by_id", lambda _: Row(mode_id=1, ja="テスト", en="Test"))
    monkeypatch.setattr(tools, "get_trophy_stats", AsyncMock(return_value=rows))
    monkeypatch.setattr(tools, "get_or_create_theme_map_post", AsyncMock(return_value=None))
    monkeypatch.setattr(tools.templates, "TemplateResponse", lambda name, context: context)
    request = Row(state=Row(current_user=Row(is_admin=True)))
    result = await tools.get_map(
        request, "ja", 1, tab=None, from_source=None, player=None, battles_tab=None,
        is_tools_tab=False, is_stats_tab=False, sort="class", use_table=False, use_cache=True, db=AsyncMock(),
    )
    assert [g["title"] for g in result["grouped_brawler_stats"]] == ["タンク", "アサシン"]
    assert [b.brawler_id for b in rows] == [3, 2, 1]


def test_profile_rank_and_power_labels():
    rows = [Row(acc_rank=i, power=11) for i in range(1, 8)]
    assert [g["title"] for g in profile_brawler_groups(rows, "rank", "ja")] == [
        "ウッド", "ブロンズ", "シルバー", "ゴールド", "トップランカー1", "トップランカー2", "トップランカー3+",
    ]
    assert profile_brawler_groups(rows, "rank", "en")[-1]["title"] == "Prestige 3+"
    assert profile_brawler_groups(rows, "power", "ja")[0]["title"] == "パワー11"
    assert profile_brawler_groups(rows, "power", "en")[0]["title"] == "Power 11"
