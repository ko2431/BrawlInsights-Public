"""デイリーミッションの一覧と出し分け（docs/plans/mission_plan_2026-12-26.md 10章）のテスト。"""
import datetime
import random
from collections import Counter

import pytest

from app.services import feature_usage, hub_catalog
from app.services import mission_catalog as c

TODAY = datetime.date(2027, 3, 1)  # 使った日の記録を始めてから30日以上・バッジの期限の後
ALL_FLAGS = frozenset({"can_post", "chatted", "theme_likes_left", "giveaway_open", "not_in_giveaway", "public_tournament"})


def ctx(**kw):
    kw.setdefault("today", TODAY)
    kw.setdefault("flags", ALL_FLAGS - {"giveaway_open"})
    return c.Context(**kw)


def draw(context, slot, n=4000, taken=()):
    rng = random.Random(1)
    return Counter(c.choose(slot, context, rng, taken).key for _ in range(n))


def used(*ago, today=TODAY):
    """n日前に使った記録。"""
    last = min(ago)
    return today - datetime.timedelta(days=last), sum(1 << (a - last) for a in ago)


def test_catalog_is_consistent():
    from app.main import app
    routes = {getattr(r, "name", None) for r in app.routes}
    known = set(feature_usage.ROUTE_FEATURES.values()) | set(feature_usage._BATTLE_TABS.values()) \
        | set(feature_usage._CUSTOM_RANKINGS.values()) | {"player_battles", feature_usage.THEME_THREAD}
    assert len(c.MISSIONS) == len(c._ALL)  # key の重複なし
    assert sum(m.enabled for m in c.MISSIONS.values()) == 60
    for m in c.MISSIONS.values():
        assert m.route in routes, m.key
        assert m.hub_item is None or m.hub_item in hub_catalog.ITEMS, m.key
        assert m.feature is None or m.feature.startswith("image:") or m.feature in known, m.key
        assert m.group in (c.VIEW_GROUPS if m.slot == c.VIEW_SLOT else c.ACTION_GROUPS["none"]), m.key
        assert m.needs <= ALL_FLAGS, m.key
    for weights in (c.VIEW_GROUPS, *c.ACTION_GROUPS.values()):
        assert sum(weights.values()) == 100


@pytest.mark.parametrize("days_ago,expected", [
    ((0,), 1.0),  # 今日だけ
    ((1, 2, 3), 0.0),  # 昨日までの7日間に3日
    ((0, 1, 2), 1.0),  # 今日の分は数えない
    ((5, 6, 7), 0.0),
    ((6, 7, 8), 1.0),
    ((8,), 2.0),
    ((29,), 2.0),
    ((30,), 3.0),
])
def test_usage_factor(days_ago, expected):
    assert c.usage_factor(ctx(usage={"x": used(*days_ago)}), "x") == expected


def test_unknown_usage_is_not_treated_as_unused_until_records_accumulate():
    start = c.USAGE_START
    factors = [c.usage_factor(ctx(today=start + datetime.timedelta(days=d)), "x") for d in (0, 7, 8, 29, 30)]
    assert factors == [1.0, 1.0, 2.0, 2.0, 3.0]
    assert c.usage_factor(ctx(), None) == 1.0


def test_groups_follow_their_weights():
    counts = Counter()
    for key, n in draw(ctx(), c.VIEW_SLOT, 8000).items():
        counts[c.MISSIONS[key].group] += n
    for group, weight in c.VIEW_GROUPS.items():
        assert counts[group] / 80 == pytest.approx(weight, abs=2.5)


@pytest.mark.parametrize("persona,lang,expected", [
    ("talker", "ja", 55), ("reader", "ja", 45), ("none", "ja", 20), ("none", "en", 11),
])
def test_board_missions_depend_on_how_people_use_boards(persona, lang, expected):
    drawn = draw(ctx(persona=persona, lang=lang), c.ACTION_SLOT, 8000)
    share = sum(n for key, n in drawn.items() if c.MISSIONS[key].group in c.BOARD_GROUPS) / 80
    assert share == pytest.approx(expected, abs=2.5)


def test_frequent_and_disabled_missions_are_not_chosen():
    drawn = draw(ctx(usage={"player_profile": used(1, 2, 3), "random_brawler": used(1, 2, 3)}), c.VIEW_SLOT)
    assert "player_profile" not in drawn and "player_battles" in drawn
    assert not {"pick_tool", "brawl_videos"} & (set(drawn) | set(draw(ctx(), c.ACTION_SLOT)))


def test_conditions():
    nothing = ctx(flags=frozenset(), persona="talker")
    drawn = set(draw(nothing, c.ACTION_SLOT)) | set(draw(nothing, c.VIEW_SLOT))
    assert not {"post_any", "chat_any", "chat_general", "chat_theme", "react_chat", "like_theme", "giveaway", "tournament_detail"} & drawn
    # 発言したことがない人には「いずれかの掲示板」だけ
    newcomer = set(draw(ctx(flags=ALL_FLAGS - {"chatted"}), c.ACTION_SLOT))
    assert "chat_any" in newcomer and not {"chat_general", "chat_theme"} & newcomer


def test_two_slots_do_not_share_a_topic():
    rng = random.Random(3)
    for _ in range(1500):
        day = c.choose_day(ctx(persona="talker"), rng)
        view, action = day[c.VIEW_SLOT], day[c.ACTION_SLOT]
        assert not (view.group in c.BOARD_GROUPS and action.group in c.BOARD_GROUPS)
        assert view.hub_item is None or view.hub_item != action.hub_item


def test_no_repeat_within_14_days():
    recent = {"trophy_table": TODAY - datetime.timedelta(days=14), "map_rotation": TODAY - datetime.timedelta(days=15)}
    drawn = draw(ctx(recent=recent), c.VIEW_SLOT)
    assert "trophy_table" not in drawn and "map_rotation" in drawn


def test_falls_back_to_the_oldest_when_everything_was_shown():
    recent = {k: TODAY - datetime.timedelta(days=3) for k in c.MISSIONS}
    recent["all_maps"] = TODAY - datetime.timedelta(days=9)
    recent["trophy_table"] = TODAY - datetime.timedelta(days=12)
    # 一番前に出たものに戻す。ただし、よく使っているものには戻さない
    assert set(draw(ctx(recent=recent), c.VIEW_SLOT, 20)) == {"trophy_table"}
    frequent = {"trophy_table": used(1, 2, 3)}
    assert set(draw(ctx(recent=recent, usage=frequent), c.VIEW_SLOT, 20)) == {"all_maps"}


def test_badged_features_and_open_giveaway_get_priority(monkeypatch):
    monkeypatch.setitem(hub_catalog.ITEMS, "map_rotation", {**hub_catalog.ITEMS["map_rotation"], "badge": "new", "badge_until": TODAY})
    share = draw(ctx(), c.VIEW_SLOT)["map_rotation"] / 40
    assert share == pytest.approx(41.5, abs=3)  # 40% + 通常の選び方の分
    assert draw(ctx(usage={"map_rotation": used(1, 2, 3)}), c.VIEW_SLOT)["map_rotation"] == 0
    after = draw(ctx(today=TODAY + datetime.timedelta(days=1)), c.VIEW_SLOT)["map_rotation"] / 40
    assert after < 6  # 期限の翌日から普通に戻る
    monkeypatch.setitem(hub_catalog.ITEMS, "map_rotation", {**hub_catalog.ITEMS["map_rotation"], "badge": None})
    assert draw(ctx(flags=ALL_FLAGS), c.VIEW_SLOT)["giveaway"] / 40 > 35
    assert "giveaway" not in draw(ctx(flags=ALL_FLAGS - {"not_in_giveaway"}), c.VIEW_SLOT)
