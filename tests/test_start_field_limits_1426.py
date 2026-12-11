"""One source for the round and timer limits (#1426)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify import const  # noqa: E402
from custom_components.quizify.server import preset_store  # noqa: E402
from custom_components.quizify.server.start_settings import (  # noqa: E402
    coerce_start_fields,
)
from tests.test_lobby_settings_push_1406 import (  # noqa: E402
    _setup,
    _ws,
)


@pytest.mark.asyncio
async def test_unparseable_rounds_agree_between_start_and_lobby_push(tmp_path) -> None:  # noqa: ANN001
    """A garbage ``num_rounds`` means the default on BOTH paths, not dropped on one."""
    gs, h = _setup(tmp_path)
    gs.start_game(num_rounds=5, language="en", category="animals-nature")
    await h.handle_set_lobby_settings(_ws(), {"num_rounds": "abc"}, gs)
    assert gs.last_settings["num_rounds"] == const.DEFAULT_NUM_ROUNDS


@pytest.mark.asyncio
async def test_lobby_push_missing_keys_stay_untouched(tmp_path) -> None:  # noqa: ANN001
    gs, h = _setup(tmp_path)
    gs.start_game(num_rounds=5, language="en", category="animals-nature")
    await h.handle_set_lobby_settings(_ws(), {"timer_duration": 20}, gs)
    assert gs.last_settings["num_rounds"] == 5
    assert gs.last_settings["timer_duration"] == 20


def test_coerce_start_fields_limits() -> None:
    f = coerce_start_fields(
        {"num_rounds": 999, "timer_duration": 4, "category": ["a", "b"]}
    )
    assert f["num_rounds"] == const.MAX_NUM_ROUNDS
    assert f["timer_duration"] is None
    assert f["categories"] == ["a", "b"] and f["category"] is None
    assert coerce_start_fields({"num_rounds": 0})["num_rounds"] == const.MIN_NUM_ROUNDS
    assert coerce_start_fields({"timer_duration": 300})["timer_duration"] == 300
    assert coerce_start_fields({}) == {}


def test_preset_store_and_service_share_the_limits() -> None:
    from custom_components.quizify import services

    assert preset_store.MIN_TIMER == const.MIN_TIMER_DURATION
    assert preset_store.MAX_TIMER == const.MAX_TIMER_DURATION
    ok = services.START_GAME_SCHEMA(
        {
            "num_rounds": const.MAX_NUM_ROUNDS,
            "timer_duration": const.MIN_TIMER_DURATION,
        }
    )
    assert ok["num_rounds"] == const.MAX_NUM_ROUNDS
    with pytest.raises(Exception):  # noqa: B017, PT011
        services.START_GAME_SCHEMA({"num_rounds": const.MAX_NUM_ROUNDS + 1})
