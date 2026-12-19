import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.routers import tools


@pytest.mark.parametrize("tag", ["#MAIN", "#SUB"])
async def test_registered_player_highest(monkeypatch, tag):
    user = SimpleNamespace(is_own_player_tag=lambda value: value in ("#MAIN", "#SUB"))
    request = SimpleNamespace(state=SimpleNamespace(current_user=user))
    fetch = AsyncMock(return_value=SimpleNamespace(current_trophies=37000, highest_trophies=39500))
    monkeypatch.setattr(tools, "get_player", fetch)
    response = await tools.trophy_reward_highest(request, "ja", tag, None)
    fetch.assert_awaited_once_with(tag, None)
    assert json.loads(response.body) == {"highest": 39500}
    assert "no-store" in response.headers["cache-control"]


@pytest.mark.parametrize("user", [None, SimpleNamespace(is_own_player_tag=lambda _: False)])
async def test_unregistered_player_not_fetched(monkeypatch, user):
    request = SimpleNamespace(state=SimpleNamespace(current_user=user))
    fetch = AsyncMock()
    monkeypatch.setattr(tools, "get_player", fetch)
    with pytest.raises(HTTPException) as exc:
        await tools.trophy_reward_highest(request, "ja", "#OTHER", None)
    assert exc.value.status_code == 403
    fetch.assert_not_awaited()
