"""掲示板の一覧のリアルタイム更新（B-118 段階2）: 配信のまとめ・ids の読み取り・チャネルの振り分け。"""
import asyncio
import datetime
import json

import pytest

from app.core import realtime
from app.routers.boards import BOARD_LIVE_MAX_IDS, _board_live_ids, _parse_board_cursor_at
from app.services import board_live


class _FakeClient:
    def __init__(self):
        self.sent: list[str] = []

    def push(self, data: str) -> None:
        self.sent.append(data)


def test_board_live_ids_parses_and_limits():
    assert _board_live_ids(None) is None
    assert _board_live_ids("") == []
    # 並びをそろえる（人によって届いた順が違っても、get_posts のキャッシュを分け合える）
    assert _board_live_ids("3, 1,x,3,0,-2,2") == [1, 2, 3]
    many = ",".join(str(i) for i in range(1, 100))
    assert _board_live_ids(many) == list(range(1, BOARD_LIVE_MAX_IDS + 1))


def test_parse_board_cursor_at():
    utc = datetime.timezone.utc
    assert _parse_board_cursor_at("2026-12-07 10:00:05Z") == datetime.datetime(2026, 12, 7, 10, 0, 5, tzinfo=utc)
    assert _parse_board_cursor_at("2026-12-07T10:00:05+09:00") == datetime.datetime(2026, 12, 7, 1, 0, 5, tzinfo=utc)
    assert _parse_board_cursor_at("2026-12-07 10:00:05") == datetime.datetime(2026, 12, 7, 10, 0, 5, tzinfo=utc)
    assert _parse_board_cursor_at("") is None
    assert _parse_board_cursor_at("yesterday") is None


def test_board_of_groups_theme_boards():
    assert board_live.board_of("general") == "general"
    assert board_live.board_of("brawler_guide") == "theme"
    assert board_live.board_of("theme") == "theme"
    assert board_live.board_of("tournament_lobby") is None
    assert board_live.board_of(None) is None
    assert board_live.channel("team") == "board_live:team"
    assert board_live.user_channel(5) == "board_live:u:5"


@pytest.mark.asyncio
async def test_hub_batches_board_live_channels(monkeypatch):
    monkeypatch.setattr(realtime, "BATCH_PREFIXES", {"board_live:": 0.05})
    hub = realtime.RealtimeHub()
    client = _FakeClient()
    hub._channels["board_live:general"] = {client}
    hub._channels["chat_1"] = {client}

    assert hub._batch("board_live:general", '{"e":"new","id":1}') is True
    assert hub._batch("board_live:general", '{"e":"cnt","id":1,"k":"like","n":2}') is True
    # チャットはまとめない
    assert hub._batch("chat_1", '{"type":"new_message"}') is False
    assert client.sent == []

    await asyncio.sleep(0.1)
    assert len(client.sent) == 1
    data = json.loads(client.sent[0])
    assert data["type"] == "batch"
    assert data["items"] == [{"e": "new", "id": 1}, {"e": "cnt", "id": 1, "k": "like", "n": 2}]
    # 送ったあとは、次の1件から新しくためる
    assert hub._batches == {}
