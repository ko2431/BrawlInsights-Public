"""キャラクターごとの評価の読み出しと、分布ページ（docs/plans/brawler_distribution_plan_2026-12-21.md の4章・12章）のテスト。"""
import datetime as dt
import json
import re
from array import array
from types import SimpleNamespace

import pytest
import pytest_asyncio

from app.core.config import settings
from app.core.templating import templates
from app.services import brawler_rating_service as brs
from app.services import hub_catalog
from app.utils.utils import profile_brawler_groups

SHELLY = 16000000


def make_targets(scale: int) -> array:
    """上位100%=0 から、上位の割合が小さいほど大きくなる目標値。"""
    return array("i", [round((100 - p) * scale) for p in brs.PERCENTS])


def make_brawler(owners: int = 200_000, scale: int = 10) -> brs.BrawlerTargets:
    return brs.BrawlerTargets(owners=owners, targets={m: make_targets(scale) for m in brs.RATED_METRICS})


def player_brawler(brawler_id: int, highest: int, current: int | None = None, streak: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        id=brawler_id, highest_trophies=highest, trophies=highest if current is None else current, max_win_streak=streak,
        power=11, prestige_level=1,
    )


@pytest.fixture(autouse=True)
def fresh_snapshot(monkeypatch):
    monkeypatch.setattr(brs, "_snapshot", None)
    monkeypatch.setattr(brs, "_next_check", 0.0)


def use_snapshot(monkeypatch, brawlers, collected_at=None):
    now = collected_at or dt.datetime.now(dt.timezone.utc)
    snapshot = brs.Snapshot(collected_at=now, date=now.date(), brawlers=brawlers)
    monkeypatch.setattr(brs, "_snapshot", snapshot)
    monkeypatch.setattr(brs, "_next_check", float("inf"))
    return snapshot


# ---------- 評価 ----------
def test_rating_and_next_grade():
    rating = brs.rate_value(make_brawler(), "trophies", 900)  # 上位10% ちょうど
    assert (rating["grade"], rating["percent"], rating["percent_display"]) == ("A+", 10.0, "10%")
    assert (rating["next_grade"], rating["next_diff"]) == ("S-", 50)  # 上位5% は 950


def test_zero_has_no_grade_but_shows_the_first_goal():
    rating = brs.rate_value(make_brawler(), "trophies", 0)
    assert (rating["grade"], rating["percent"], rating["order"]) == ("-", None, 10_001)
    assert (rating["next_grade"], rating["next_diff"]) == ("D", 100)
    assert brs.rate_value(make_brawler(), "trophies", None)["value"] == 0


@pytest.mark.parametrize("owners,floor,grade", [
    (999, None, None), (1_000, 1.0, "S"), (9_999, 1.0, "S"), (10_000, 0.1, "SS"), (99_999, 0.1, "SS"), (100_000, 0.01, "SS"),
])
def test_percent_floor_depends_on_owners(owners, floor, grade):
    brawler = make_brawler(owners)
    assert brawler.floor == floor
    if floor is not None:
        best = brs.rate_value(brawler, "trophies", 99_999)
        assert (best["percent"], best["grade"], best["next_grade"]) == (floor, grade, None)


def test_same_target_reports_the_grade_actually_reached():
    # 同点が多く、上位50%〜1% の目標がすべて 21 のとき、20 の次は C+ ではなく S になる
    targets = array("i", [500 if p < 1 else 21 if p <= 50 else 0 for p in brs.PERCENTS])
    brawler = brs.BrawlerTargets(owners=200_000, targets={m: targets for m in brs.RATED_METRICS})
    rating = brs.rate_value(brawler, "max_win_streak", 20)
    assert (rating["next_grade"], rating["next_diff"]) == ("S", 1)


async def test_profile_ratings_order_and_groups(monkeypatch):
    use_snapshot(monkeypatch, {1: make_brawler(), 2: make_brawler(), 3: make_brawler(), 4: make_brawler(500), 5: make_brawler()})
    brawlers = [player_brawler(1, 0), player_brawler(2, 900), player_brawler(4, 3000), player_brawler(3, 999), player_brawler(5, 905)]
    ratings = await brs.build_profile_ratings(brawlers, None)
    assert ratings["brawlers"][4] is None
    brawlers.sort(key=brs.rating_order(ratings, "highest_trophies"))
    assert [b.id for b in brawlers] == [3, 5, 2, 1, 4]
    groups = profile_brawler_groups(brawlers, "rating", "ja", ratings, "highest_trophies")
    assert [(g["label"], [b.id for b in g["brawlers"]]) for g in groups] == [
        ("SS", [3]), ("A+", [5, 2]), ("評価なし", [1]), ("集計中", [4]),
    ]


async def test_old_or_missing_result_hides_profile_ratings(monkeypatch):
    old = dt.datetime.now(dt.timezone.utc) - brs.MAX_AGE - dt.timedelta(minutes=1)
    use_snapshot(monkeypatch, {1: make_brawler()}, old)
    assert await brs.build_profile_ratings([player_brawler(1, 900)], None) is None
    monkeypatch.setattr(brs, "_snapshot", None)
    assert await brs.build_profile_ratings([player_brawler(1, 900)], None) is None


async def test_current_trophy_rating_can_be_hidden(monkeypatch):
    use_snapshot(monkeypatch, {1: make_brawler()})
    monkeypatch.setattr(settings, "BRAWLER_CURRENT_RATING_ENABLED", False)
    ratings = await brs.build_profile_ratings([player_brawler(1, 900)], None)
    assert ratings["metrics"] == ("highest_trophies", "max_win_streak")
    assert set(ratings["brawlers"][1]) == {"highest_trophies", "max_win_streak"}
    assert "trophies" not in brs.dist_metrics() and "power" in brs.dist_metrics()


# ---------- 分布ページのデータ ----------
def test_detail_has_shares_and_no_headcounts():
    row = {
        "trophies_counts": [150_000, *[0] * 499, 50_000], "highest_trophies_counts": [200_000], "max_win_streak_counts": [100_000, 100_000],
        "power_counts": [0, 50_000, *[0] * 9, 150_000], "prestige_level_counts": [100_000, 60_000, 30_000, 8_000, 2_000],
    }
    detail = brs.build_detail(SHELLY, make_brawler(), row, dt.date(2026, 12, 25))
    assert detail["power"] == [25.0, *[0.0] * 9, 75.0]
    assert detail["prestige_level"] == [50.0, 30.0, 15.0, 5.0]  # 3以上はまとめる
    trophies = detail["metrics"]["trophies"]
    assert trophies["end"] % 250 == 0 and len(trophies["bins"]) == trophies["end"] // trophies["step"]
    assert max(trophies["bins"]) == trophies["bins"][0] == 1000
    assert trophies["bins"][10] == round((50_000 / 150_000) ** 0.5 * 1000)
    # 人数は所持者数だけを渡す
    assert "150000" not in json.dumps(detail) and detail["owners"] == 200_000


def test_detail_while_collecting():
    detail = brs.build_detail(SHELLY, make_brawler(842), {}, dt.date(2026, 12, 25))
    assert detail == {"id": SHELLY, "owners": 842, "date": "2026-12-25", "floor": None}


# ---------- DB・画面 ----------
@pytest_asyncio.fixture(loop_scope="session")
async def seeded(test_db_pool):
    now = dt.datetime.now(dt.timezone.utc)
    async with test_db_pool.acquire() as db:
        async def insert(collected_at, owners):
            targets = [list(make_targets(10))] * 3
            await db.execute("DELETE FROM brawler_distribution_latest")
            await db.execute("DELETE FROM brawler_distribution_daily")
            await db.execute(
                """INSERT INTO brawler_distribution_latest (brawler_id, date, collected_at, method_version, owners,
                       highest_trophies_targets, trophies_targets, max_win_streak_targets)
                   VALUES ($1, $2, $3, 1, $4, $5, $6, $7)""", SHELLY, now.date(), collected_at, owners, *targets)
            await db.execute(
                """INSERT INTO brawler_distribution_daily (brawler_id, date, collected_at, method_version, owners, trophies_counts,
                       highest_trophies_counts, power_counts, prestige_level_counts, max_win_streak_counts)
                   VALUES ($1, $2, $3, 1, $4, $5, $5, $6, $5, $5)""", SHELLY, now.date(), collected_at, owners, [owners], [0, owners])
        await insert(now, 200_000)
        try:
            yield SimpleNamespace(db=db, insert=insert, now=now)
        finally:
            await db.execute("DELETE FROM brawler_distribution_latest")
            await db.execute("DELETE FROM brawler_distribution_daily")


@pytest.mark.asyncio(loop_scope="session")
async def test_snapshot_reloads_only_when_collected_again(seeded, monkeypatch):
    first = await brs.get_snapshot(seeded.db)
    assert first.brawlers[SHELLY].owners == 200_000
    assert await brs.get_brawler_detail(SHELLY, seeded.db) is await brs.get_brawler_detail(SHELLY, seeded.db)

    await seeded.insert(seeded.now + dt.timedelta(days=1), 300_000)
    assert await brs.get_snapshot(seeded.db) is first  # 確認の間隔の間は読まない
    monkeypatch.setattr(brs, "_next_check", 0.0)
    second = await brs.get_snapshot(seeded.db)
    assert second.brawlers[SHELLY].owners == 300_000 and not second.details
    monkeypatch.setattr(brs, "_next_check", 0.0)
    assert await brs.get_snapshot(seeded.db) is second  # 集計時刻が同じなら読み直さない


async def test_snapshot_failure_keeps_previous(monkeypatch):
    previous = use_snapshot(monkeypatch, {1: make_brawler()})
    monkeypatch.setattr(brs, "_next_check", 0.0)

    class BrokenDb:
        async def fetchval(self, *_):
            raise OSError("接続エラー")

    assert await brs.get_snapshot(BrokenDb()) is previous


@pytest.mark.asyncio(loop_scope="session")
async def test_distribution_page_and_data(client, seeded, monkeypatch):
    shelly = SimpleNamespace(id=SHELLY, name_ja="シェリー", name_en="SHELLY", rarity=1)

    async def released(_db):
        return [shelly]

    monkeypatch.setattr("app.routers.stats.get_released_brawlers", released)
    for lang, title in (("ja", "キャラクター各種データ分布"), ("en", "Brawler Stats Distribution")):
        response = await client.get(f"/{lang}/stats/brawler_stats_distribution?brawler_id=5&metric=unknown")
        assert response.status_code == 200 and title in response.text
        config = json.loads(re.search(r'id="brawler-dist-config">(.*?)</script>', response.text, re.S).group(1))
        assert (config["brawlerId"], config["metric"]) == (SHELLY, "highest_trophies")  # 無効な指定は既定に戻す
        assert config["detail"]["owners"] == 200_000 and config["hasMainAccount"] is False

    data = await client.get(f"/ja/stats/brawler_stats_distribution/data?brawler_id={SHELLY}")
    assert data.json()["detail"]["floor"] == 0.01 and "max-age=600" in data.headers["cache-control"]
    unknown = await client.get("/ja/stats/brawler_stats_distribution/data?brawler_id=16999999")
    assert unknown.json()["detail"] == {"id": 16999999, "owners": 0, "date": seeded.now.date().isoformat(), "floor": None}
    mine = await client.get("/ja/stats/brawler_stats_distribution/mine")
    assert mine.json() == {"ok": True, "available": False, "values": {}} and mine.headers["cache-control"] == "no-store"


def test_player_values_follow_metric_order():
    player = SimpleNamespace(brawlers=[player_brawler(SHELLY, 1200, 1000, 15)])
    assert brs.player_values(player) == {SHELLY: [1200, 1000, 15, 11, 1]}
    assert brs.player_values(None) == {}


@pytest.mark.asyncio(loop_scope="session")
async def test_profile_shell_carries_only_valid_rate(client):
    page = await client.get("/ja/player/profile/PCJJPRP?sort=rating&rate=max_win_streak")
    assert "sort=rating&rate=max_win_streak" in page.text.replace("&amp;", "&")
    page = await client.get("/ja/player/profile/PCJJPRP?rate=x');alert(1)//")
    fragment_urls = re.findall(r"/api/ja/player/PCJJPRP/profile[^'\"]*", page.text)
    assert fragment_urls and all("rate" not in url for url in fragment_urls)


def test_hub_entries_and_notice():
    stats, tools = hub_catalog.HUBS["stats"], hub_catalog.HUBS["tools"]
    order = hub_catalog.default_order("stats", "brawlers")
    assert order.index("brawler_stats_distribution") == order.index("player_stats_distribution") + 1
    assert {n["id"]: n["subtabs"] for n in stats["notices"]} == {"brawler-dist-2026-12": ("all", "brawlers"), "ranked-dist-graph-2026-12": ("ranked",)}
    suggest = next(s for s in tools["subtabs"] if s["id"] == "brawlers")["suggest"]
    assert suggest[:2] == ("skin_ranking", "brawler_stats_distribution")


def test_templates_compile():
    for name in ("stats/brawler_stats_distribution.html", "player/fragments/profile_fragment.html"):
        templates.env.get_template(name)
