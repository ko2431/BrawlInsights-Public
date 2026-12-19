from types import SimpleNamespace
from unittest.mock import AsyncMock
import json

import pytest
from fastapi import HTTPException

from app.routers import tools


def test_power_costs_match_individual_upgrades():
    pp = [20, 30, 50, 80, 130, 210, 340, 550, 890, 1440]
    coins = [20, 35, 75, 140, 290, 480, 800, 1250, 1875, 2800]
    for start in range(1, 11):
        for end in range(start + 1, 12):
            a, b = tools._calc_required_power_costs([start])
            c, d = tools._calc_required_power_costs([end])
            assert a - c == sum(pp[start - 1:end - 1])
            assert b - d == sum(coins[start - 1:end - 1])


@pytest.mark.parametrize("user", [None, SimpleNamespace(is_own_player_tag=lambda _: False)])
async def test_unregistered_player_is_not_loaded(monkeypatch, user):
    fetch = AsyncMock()
    monkeypatch.setattr(tools, "get_player", fetch)
    request = SimpleNamespace(state=SimpleNamespace(current_user=user))
    with pytest.raises(HTTPException) as exc:
        await tools.cost_calc_player(request, "ja", "#OTHER", None)
    assert exc.value.status_code == 403
    fetch.assert_not_awaited()


async def test_selected_player_costs(monkeypatch):
    user = SimpleNamespace(is_own_player_tag=lambda tag: tag == "#SUB")
    request = SimpleNamespace(state=SimpleNamespace(current_user=user))
    player = SimpleNamespace(
        gadgets=2, gears=4, star_powers=1, hyper_charges=1, buffies=1,
        brawlers=[
            SimpleNamespace(id=1, is_temporary=False, power=10, gadget=2, gear=3, star_power=1),
            SimpleNamespace(id=2, is_temporary=False, power=11, gadget=0, gear=1, star_power=0),
            SimpleNamespace(id=4, is_temporary=True, power=1),
        ],
    )
    fetch = AsyncMock(return_value=player)
    monkeypatch.setattr(tools, "get_player", fetch)
    roster = [SimpleNamespace(id=i, is_temporary=i == 4) for i in range(1, 5)]
    monkeypatch.setattr(tools, "get_released_brawlers", AsyncMock(return_value=roster))
    maxima = dict(gadgets=6, gears=18, star_powers=6, hyper_charges=3, buffies=6)
    monkeypatch.setattr(tools, "get_max_accessory_counts", AsyncMock(return_value=maxima))
    response = await tools.cost_calc_player(request, "ja", "#SUB", None)
    fetch.assert_awaited_once_with("#SUB", None)
    assert "no-store" in response.headers["cache-control"]
    costs = json.loads(response.body)
    assert costs["power"]["max"] == {"powerPoints": 1440, "coins": 2800}
    assert costs["power"]["all"] == {"powerPoints": 5180, "coins": 10565}
    assert costs["gadget"] == {"one": 2, "complete": 4}
    assert costs["starPower"] == {"one": 2, "complete": 5}
    assert costs["normalGear"] == {"1": 1, "2": 3, "3": 5, "4": 8, "5": 11, "complete": 14}
    assert costs["hypercharge"]["complete"] == 2
    assert costs["buffie"]["complete"] == 5
