"""キャラのトロフィーの目安（図鑑・キャラクターランキング。docs/plans/brawler_distribution_plan_2026-12-21.md の14章）のテスト。"""
import datetime as dt
import re
from array import array
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.core.templating import templates
from app.services import brawl_service
from app.services import brawler_rating_service as brs
from app.services import trophy_goal_service as tgs

SHELLY = 16000000
NOW = dt.datetime(2026, 12, 25, 7, 59, tzinfo=dt.timezone.utc)  # 16:59 JST


class FakeDB:
    """自分の値の1クエリだけに答える。"""
    def __init__(self, row=None, error=None):
        self.row, self.error, self.args = row, error, None

    async def fetchrow(self, _query, *args):
        self.args = args
        if self.error:
            raise self.error
        return self.row


def use(monkeypatch, owners=200_000, ranks=None, age_hours=1, brawlers=None):
    targets = array("i", [round((100 - p) * 10) for p in brs.PERCENTS])  # 上位10% は 900
    collected = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=age_hours)
    if brawlers is None:
        brawlers = {SHELLY: brs.BrawlerTargets(owners=owners, targets={m: targets for m in brs.RATED_METRICS})}
    monkeypatch.setattr(brs, "_snapshot", brs.Snapshot(collected_at=collected, date=dt.date(2026, 12, 26), brawlers=brawlers))
    monkeypatch.setattr(brs, "_next_check", float("inf"))
    monkeypatch.setattr(tgs, "_ranks", {SHELLY: tgs.LeaderRanks(NOW, ranks)} if ranks else {})
    monkeypatch.setattr(tgs, "_next_check", float("inf"))


USER = SimpleNamespace(main_account="abc")
RANKS = {1: 11000, 10: 5153, 100: 4001, 200: 3604}


# ---------- データ ----------
@pytest.mark.asyncio
async def test_goal_has_ranks_targets_and_own_rating(monkeypatch):
    use(monkeypatch, ranks=RANKS)
    db = FakeDB({"trophies": 900, "synced": True})
    goal = await tgs.build_trophy_goal(SHELLY, USER, db)
    assert db.args == ("#ABC", SHELLY)
    assert [(t["percent"], t["value"], t["grade"]) for t in goal["tops"]] == [
        ("0.1%", 999, "SS"), ("1%", 990, "S"), ("10%", 900, "A+"), ("25%", 750, "B+"), ("50%", 500, "C+")]
    assert [t["reached"] for t in goal["tops"]] == [False, False, True, True, True]
    assert (goal["mine"]["rating"]["grade"], goal["mine"]["rating"]["next_grade"]) == ("A+", "S-")
    assert [r["rank"] for r in goal["ranks"]] == [1, 10, 100, 200]
    assert goal["recorded_at"].strftime("%-m/%-d %-H:%M") == "12/25 16:59"


@pytest.mark.asyncio
@pytest.mark.parametrize("owners,percents,state", [
    (999, [], "collecting"), (5_000, ["1%", "10%", "25%", "50%"], "ok"), (10_000, ["0.1%", "1%", "10%", "25%", "50%"], "ok"),
])
async def test_rows_follow_the_owner_floor(monkeypatch, owners, percents, state):
    use(monkeypatch, owners=owners)
    goal = await tgs.build_trophy_goal(SHELLY, None, FakeDB())
    assert ([t["percent"] for t in goal["tops"]], goal["tops_state"], goal["mine"]) == (percents, state, None)


@pytest.mark.asyncio
async def test_new_brawler_is_collecting(monkeypatch):
    use(monkeypatch, brawlers={})
    goal = await tgs.build_trophy_goal(SHELLY, USER, FakeDB({"trophies": 30, "synced": True}))
    assert (goal["tops_state"], goal["mine"]) == ("collecting", {"owned": True, "value": 30})


@pytest.mark.asyncio
async def test_one_side_missing_keeps_the_other(monkeypatch):
    use(monkeypatch, ranks=RANKS, age_hours=80)  # 集計が古い
    goal = await tgs.build_trophy_goal(SHELLY, None, FakeDB())
    assert (goal["tops_state"], goal["tops"], len(goal["ranks"])) == ("unavailable", [], 4)
    assert await tgs.build_trophy_goal(SHELLY, None, FakeDB(), with_ranks=False) is None
    use(monkeypatch)  # 順位の記録がない
    goal = await tgs.build_trophy_goal(SHELLY, None, FakeDB())
    assert (goal["ranks"], goal["recorded_at"], len(goal["tops"])) == ([], None, 5)


@pytest.mark.asyncio
async def test_current_trophy_rating_switch_hides_targets(monkeypatch):
    use(monkeypatch, ranks=RANKS)
    monkeypatch.setattr(settings, "BRAWLER_CURRENT_RATING_ENABLED", False)
    assert (await tgs.build_trophy_goal(SHELLY, None, FakeDB()))["tops_state"] == "unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize("user,db,expected", [
    (None, FakeDB(), None),
    (SimpleNamespace(main_account=None), FakeDB(), None),
    (USER, FakeDB({"trophies": None, "synced": False}), None),  # 所持キャラが未保存。「未所持」とは言えない
    (USER, FakeDB(error=RuntimeError("x")), None),
    (USER, FakeDB({"trophies": None, "synced": True}), {"owned": False, "value": None}),
])
async def test_own_value_states(monkeypatch, user, db, expected):
    use(monkeypatch)
    assert (await tgs.build_trophy_goal(SHELLY, user, db))["mine"] == expected


@pytest.mark.asyncio
async def test_rank_load_failure_keeps_previous(monkeypatch):
    use(monkeypatch, ranks=RANKS)
    monkeypatch.setattr(tgs, "_next_check", 0.0)

    class Broken:
        async def fetch(self, *_):
            raise RuntimeError("column does not exist")
    assert (await tgs.get_leader_ranks(Broken()))[SHELLY].ranks == RANKS
    assert tgs._next_check > 0


# ---------- 記録と読み出し ----------
@pytest.mark.asyncio(loop_scope="session")
async def test_record_uses_actual_ranks_and_reads_latest(test_db_pool, monkeypatch):
    boards = {}

    class Client:
        def get_rankings(self, ranking, brawler):
            if boards[brawler] is None:
                raise RuntimeError("API")
            return boards[brawler]

    async def no_wait(_):
        return None

    async def no_cache(_):
        return None
    monkeypatch.setattr(brawl_service, "get_brawlstats_client", lambda: Client())
    monkeypatch.setattr(brawl_service.asyncio, "sleep", no_wait)
    monkeypatch.setattr(brawl_service, "delete_cache", no_cache)
    monkeypatch.setattr(tgs, "_ranks", {})
    shelly = SimpleNamespace(id=SHELLY, name_en="SHELLY")

    def row(rank, trophies):
        return SimpleNamespace(rank=rank, trophies=trophies)

    async with test_db_pool.acquire() as db:
        tx = db.transaction()
        await tx.start()
        try:
            await db.execute("DELETE FROM prestige_borders")
            today = dt.datetime.now(dt.timezone.utc).date()
            # 10位が欠けた50人だけの順位表。末尾はボーダーのまま、200位・100位・10位は空
            boards[SHELLY] = [row(r, 5000 - r) for r in range(1, 51) if r != 10]
            await brawl_service.record_prestige_borders([shelly], db)
            saved = await db.fetchrow("SELECT * FROM prestige_borders WHERE brawler_id = $1", SHELLY)
            assert (saved["border"], saved["rank_1"], saved["rank_10"], saved["rank_100"], saved["rank_200"]) == (4950, 4999, None, None, None)
            assert (await tgs._load_ranks(db))[SHELLY].ranks == {1: 4999}
            # 同じ日の再実行は上書き
            boards[SHELLY] = [row(r, 9000 - r) for r in range(1, 201)]
            await brawl_service.record_prestige_borders([shelly], db)
            assert (await tgs._load_ranks(db))[SHELLY].ranks == {1: 8999, 10: 8990, 100: 8900, 200: 8800}
            # 取得に失敗した日は前の記録を使い、古すぎる記録・列を足す前の行は使わない
            await db.execute("UPDATE prestige_borders SET date = $1", today - dt.timedelta(days=2))
            boards[SHELLY] = None
            await brawl_service.record_prestige_borders([shelly], db)
            assert SHELLY in await tgs._load_ranks(db)
            await db.execute("UPDATE prestige_borders SET date = $1", today - dt.timedelta(days=4))
            await db.execute("INSERT INTO prestige_borders (date, brawler_id, border) VALUES ($1, $2, 100)", today, SHELLY)
            assert await tgs._load_ranks(db) == {}
            # 空の順位表
            boards[SHELLY] = []
            await brawl_service.record_prestige_borders([shelly], db)
            assert await db.fetchval("SELECT border FROM prestige_borders WHERE date = $1", today) == -1
            assert await tgs._load_ranks(db) == {}
        finally:
            await tx.rollback()


# ---------- 画面 ----------
def render(name, **context):
    context = {"lang": "ja", "request": None, "brawler": SimpleNamespace(id=SHELLY), "type": "current", "region": "global",
               "url_for": lambda name, **kw: f"/{name}{kw.get('path', '')}", **context}
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html := templates.env.get_template(name).render(context))), html


GUIDE, BAND = "tools/includes/brawler_guide_trophies.html", "stats/includes/brawler_trophy_goal.html"


@pytest.mark.asyncio
async def test_guide_section(monkeypatch):
    use(monkeypatch, ranks=RANKS)
    goal = await tgs.build_trophy_goal(SHELLY, USER, FakeDB({"trophies": 900, "synced": True}))
    text, html = render(GUIDE, trophy_goal=goal)
    assert "あなた 900 A+ 上位 10% S-まであと 50" in text
    assert "200 位 3,604" in text and "12/25 16:59時点" in text and "所持者200,000人・ 12/26集計" in text
    assert "brawler_id=16000000&amp;metric=trophies" in html
    text, _ = render(GUIDE, trophy_goal=goal, lang="en")
    assert "50 to S-" in text and "As of 12/25 16:59 JST" in text
    text, _ = render(GUIDE, trophy_goal=await tgs.build_trophy_goal(SHELLY, USER, FakeDB({"trophies": None, "synced": True})))
    assert "あなた 未所持" in text


@pytest.mark.asyncio
async def test_guide_section_without_data(monkeypatch):
    use(monkeypatch, brawlers={})
    text, _ = render(GUIDE, trophy_goal=await tgs.build_trophy_goal(SHELLY, None, FakeDB()))
    assert "順位のデータがありません" in text and "データを集計中です" in text and "あなた" not in text
    use(monkeypatch, ranks=RANKS, age_hours=80)
    text, html = render(GUIDE, trophy_goal=await tgs.build_trophy_goal(SHELLY, None, FakeDB()))
    assert "11,000" in text and "所持者の中での目安" not in text and "goal-cards--single" in html
    for context in ({}, {"trophy_goal": None}):  # 入れ替え中の古いプロセス・データなし
        assert render(GUIDE, **context)[0].strip() == ""


@pytest.mark.asyncio
async def test_ranking_band(monkeypatch):
    use(monkeypatch)
    text, html = render(BAND, trophy_goal=await tgs.build_trophy_goal(SHELLY, USER, FakeDB({"trophies": 900, "synced": True}), with_ranks=False))
    assert "あなた 900" in text and html.count("is-reached") == 3
    text, _ = render(BAND, trophy_goal=await tgs.build_trophy_goal(SHELLY, None, FakeDB(), with_ranks=False))
    assert "所持者の中での目安" in text and "あなた" not in text
    assert "metric=highest_trophies" in render(BAND, trophy_goal=None, type="alltime")[1]
    assert "（全地域）" in render(BAND, trophy_goal=None, region="jp")[0]
    assert render(BAND, trophy_goal=None)[0].strip() == render(BAND)[0].strip() == ""
    use(monkeypatch, brawlers={})
    assert "（集計中）" in render(BAND, trophy_goal=await tgs.build_trophy_goal(SHELLY, None, FakeDB(), with_ranks=False))[0]


@pytest.mark.asyncio(loop_scope="session")
async def test_unknown_brawler_id_uses_the_displayed_brawler(client, monkeypatch):
    from app.routers import stats
    asked = []

    async def ranking(brawler_id, _region):
        asked.append(brawler_id)
        return []
    monkeypatch.setattr(stats, "get_brawler_ranking", ranking)
    res = await client.get("/ja/stats/ranking/brawler/fragment?brawler_id=99999999")
    assert res.status_code == 200 and res.headers["cache-control"] == "private, no-store"
    assert asked and asked[0] != 99999999 and f'name="brawler_id" value="{asked[0]}"' in res.text
