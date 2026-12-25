import pytest

from app.routers.boards import (
    GENERAL_BOARD_NONE_CATEGORY,
    GENERAL_BOARD_PICKABLE_CATEGORIES,
    _normalize_general_board_query,
)


# 戻り値は (tab, filter, category_filter, exclude_categories, include_categories)


def test_all_filter_and_legacy_except_filters():
    assert _normalize_general_board_query("all", "latest") == ("latest", "all", None, (), ())
    # 旧の書き方は "ex-..." に読み替える
    assert _normalize_general_board_query("all_except_tournament", "latest") == (
        "latest", "ex-tournament", None, ("tournament",), ())
    assert _normalize_general_board_query("all_except_offtopic", "latest") == (
        "latest", "ex-offtopic", None, ("offtopic",), ())
    assert _normalize_general_board_query("all_except_tournament_offtopic", "trending") == (
        "trending", "ex-tournament-offtopic", None, ("tournament", "offtopic"), ())


def test_category_filter_and_unknown_filter():
    assert _normalize_general_board_query("tournament", "latest") == ("latest", "tournament", "tournament", (), ())
    assert _normalize_general_board_query("unknown", "latest") == ("latest", "all", None, (), ())
    assert _normalize_general_board_query("in-chat-unknown", "latest") == ("latest", "all", None, (), ())
    assert _normalize_general_board_query("all", "unknown") == ("latest", "all", None, (), ())


def test_include_and_exclude_filters_are_normalized():
    # 並びは画面と同じ順にそろえる
    assert _normalize_general_board_query("in-question-chat", "latest") == (
        "latest", "in-chat-question", None, (), ("chat", "question"))
    assert _normalize_general_board_query("ex-offtopic-tournament", "latest") == (
        "latest", "ex-tournament-offtopic", None, ("tournament", "offtopic"), ())
    # 1つだけ選んだときは、カテゴリー1つの書き方にそろえる
    assert _normalize_general_board_query("in-chat", "latest") == ("latest", "chat", "chat", (), ())


@pytest.mark.parametrize("filter", ["none", "ex-" + "-".join(GENERAL_BOARD_PICKABLE_CATEGORIES)])
def test_nothing_selected_returns_no_posts(filter):
    assert _normalize_general_board_query(filter, "latest") == (
        "latest", "none", None, (), (GENERAL_BOARD_NONE_CATEGORY,))
