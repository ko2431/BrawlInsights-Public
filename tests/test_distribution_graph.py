"""分布2ページのグラフのデータ（docs/plans/distribution_graph_plan_2026-12-25.md）。"""
import datetime as dt
import json
import re
import types

import pytest
import pytest_asyncio

from app.core.templating import templates
from app.services import distribution_graph as dg
from app.services import hub_catalog
from app.services.rating_service import (
    PLAYER_STATS_DIST_METRIC_KEYS, RATING_METRIC_KEYS, _value_to_top_percent, build_percent_steps, format_percent_key)

PERCENTS = build_percent_steps()
RANK_COUNTS = {"none": 5, "cuts": [1, 250, 500], "splits": 2, "counts": [10, 10, 20, 5, 0, 50]}


def thresholds(value_of):
    return {format_percent_key(p): value_of(p) for p in PERCENTS}


def test_rank_graph_gives_the_share_of_each_rank():
    graph = dg.build_graph("ranked_current_score", RANK_COUNTS, thresholds(lambda p: 700 - 7 * p))
    assert graph["shares"] == [5.0, 20.0, 25.0, 50.0] and sum(graph["shares"]) == 100
    assert graph["cuts"] == [1, 250, 500] and not graph["discrete"]
    assert dg.build_graph("solo_pl_rank", {**RANK_COUNTS, "splits": 1, "counts": [1, 2, 3]}, thresholds(lambda p: 1))["discrete"]


@pytest.mark.parametrize("raw", [1234.4, 1234.0, 1233.6])
def test_rounded_targets_do_not_change_the_grade(raw):
    data = thresholds(lambda p: raw if p <= 50 else 10.2)
    original, targets = [data[format_percent_key(p)] for p in PERCENTS], dg._targets("team_victories", data)
    assert all(isinstance(t, int) for t in targets)
    for value in range(1230, 1240):
        assert _value_to_top_percent(value, targets, PERCENTS) == _value_to_top_percent(value, original, PERCENTS)


def test_value_graph_covers_everyone_up_to_the_end():
    counts = {"none": 7, "step": 250, "counts": [n % 9 for n in range(500)], "over": 3}
    graph = dg.build_graph("team_victories", counts, thresholds(lambda p: 100_000 if p <= .05 else 1_000))
    assert len(graph["bins"]) <= dg.MAX_BARS and max(graph["bins"]) == 1000
    assert graph["end"] == graph["step"] * len(graph["bins"]) and graph["end"] > 100_000
    assert not graph["zero_bar"]


def test_zero_bar_and_average_power():
    prestige = dg.build_graph("prestige_3_brawlers", {"none": 90, "step": 1, "counts": [0, 9, 1], "over": 0}, thresholds(lambda p: 2 if p <= 1 else 0))
    assert prestige["zero_bar"] and prestige["bins"][0] == 1000 and prestige["bins"][3:] == [0, 0]
    power = dg.build_graph("average_power", {"none": 0, "step": .1, "counts": [0] * 10 + [1] * 101, "over": 0}, thresholds(lambda p: 11.0 if p < 50 else 5.126))
    assert power["start"] == 1 and power["end"] >= 11.1 and power["targets"][0] == 11.0 and power["targets"][-1] == 5.13
    assert len(power["bins"]) == 51


def test_no_graph_before_the_first_count():
    assert dg.build_graph("team_victories", None, thresholds(lambda p: 1)) is None


@pytest_asyncio.fixture(loop_scope="session")
async def saved(test_db_pool):
    """33指標の集計結果を保存した状態。"""
    from app.services.player_distribution import build_counter

    async def save(db, with_counts, updated_at):
        for key in RATING_METRIC_KEYS:
            counter = build_counter(key)
            for value in range(0, 20):
                counter.add(float(value))
            await db.execute(
                """INSERT INTO player_metric_thresholds (metric_key, updated_at, population, thresholds_json, counts_json, method, top_k)
                   VALUES ($1, $2, 20, $3, $4, 'x', 1)
                   ON CONFLICT (metric_key) DO UPDATE SET updated_at = $2, thresholds_json = $3, counts_json = $4, population = 20""",
                key, updated_at, thresholds(lambda p: max(0, 19 - p / 5)), counter.result() if with_counts else None)
    dg._cache.clear()
    async with test_db_pool.acquire() as db:
        yield types.SimpleNamespace(db=db, save=save)
        await db.execute("DELETE FROM player_metric_thresholds")
    dg._cache.clear()


async def read(db, key="team_victories"):
    updated_at = await db.fetchval("SELECT updated_at FROM player_metric_thresholds WHERE metric_key = $1", key)
    distribution = {key: {"available": True, "updated_at": updated_at.isoformat()}, "none": None}
    await dg.attach_graphs(db, distribution)
    return distribution[key]["graph"]


@pytest.mark.asyncio(loop_scope="session")
async def test_graph_follows_the_daily_update(saved):
    day = dt.datetime(2026, 12, 25, tzinfo=dt.timezone.utc)
    await saved.save(saved.db, False, day)
    assert await read(saved.db) is None
    await saved.save(saved.db, True, day + dt.timedelta(days=1))
    first = await read(saved.db)
    assert first and first["type"] == "value"
    # 更新時刻が同じ間は、作ったものを使い回す
    assert await read(saved.db) is first
    await saved.save(saved.db, True, day + dt.timedelta(days=2))
    assert await read(saved.db) is not first


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("with_counts", [True, False])
async def test_fragments_carry_graph_without_head_counts(client, saved, monkeypatch, with_counts):
    from app.routers import stats

    async def from_db(db):
        return {r["metric_key"]: r["thresholds_json"] for r in await db.fetch("SELECT metric_key, thresholds_json FROM player_metric_thresholds")}
    monkeypatch.setattr(stats, "fetch_rating_thresholds", from_db)
    await saved.save(saved.db, with_counts, dt.datetime.now(dt.timezone.utc))
    for lang in ("ja", "en"):
        for page, keys in (("ranked_rank_distribution", ("highest", "current")), ("player_stats_distribution", PLAYER_STATS_DIST_METRIC_KEYS)):
            response = await client.get(f"/{lang}/stats/{page}/fragment")
            assert response.status_code == 200
            data = json.JSONDecoder().raw_decode(re.search(r"DistPage\((.*)", response.text, re.S).group(1))[0]
            assert set(data) == set(keys)
            assert all((data[key]["graph"] is not None) == with_counts for key in keys)
            assert "counts" not in json.dumps(data) and "biPlayerDistPanel" in response.text


def test_hub_badges_and_notices():
    for key in ("ranked_rank_distribution", "player_stats_distribution"):
        assert hub_catalog.ITEMS[key]["badge"] == "renewal"
    for hub in hub_catalog.HUBS.values():
        shown = [sub for notice in hub["notices"] for sub in notice["subtabs"]]
        assert len(shown) == len(set(shown)), "同じサブタブに2件のお知らせが並ぶ"


def test_templates_compile():
    for name in ("components/hub.html", "stats/ranked_rank_distribution.html", "stats/player_stats_distribution.html", "stats/brawler_stats_distribution.html"):
        templates.env.get_template(name)
