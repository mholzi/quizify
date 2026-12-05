"""The house beats go through one hub, and the room hears the same game (#1347).

A short scripted game is pushed through the nine house beats with the real
consumers (voice, bus emitter, lights, room sounds) wired to one fake HA.
The ordered timeline of everything that reached the room — service calls and
``quizify_*`` bus events, payloads included — is compared with a golden
recorded on the code *before* the beats moved out of the websocket handler.
The refactor must not change a single event, payload or the order.

Regenerate (only for an intended behaviour change)::

    QUIZIFY_WRITE_GOLDEN=1 pytest tests/test_house_beats_hub_1347.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.game_events import QuizifyEventEmitter  # noqa: E402
from custom_components.quizify.house_settings import HouseSettings  # noqa: E402
from custom_components.quizify.lights import QuizifyPartyLights  # noqa: E402
from custom_components.quizify.server.websocket import (  # noqa: E402
    QuizifyWebSocketHandler,
)
from custom_components.quizify.sound_effects import QuizifySoundEffects  # noqa: E402
from custom_components.quizify.tts import QuizifyTTSAnnouncer  # noqa: E402
from tests.signal_fakes import FakeHass  # noqa: E402
from tests.test_streak_at_reveal_1185 import (  # noqa: E402
    _FakeRuntime,
    _Game,
    _question,
    _result,
)

_GOLDEN = Path(__file__).parent / "golden" / "house_beats_1347.json"


class _Seat:
    seat_holder = "Anna"
    winner_name = "Anna"
    winning_pct = 50
    winning_stake = 10
    bids: dict = {"Anna": object()}


async def _play() -> list[dict]:
    hass = FakeHass()
    game = _Game([_result("Lena", streak=3, milestone=25)])
    settings = HouseSettings(
        house_enabled=True,
        light_entities=["light.wohnzimmer"],
        media_player="media_player.wohnzimmer",
        tts_entity="tts.cloud",
        cue_urls={
            "correct": "http://x/correct.mp3",
            "wrong": "http://x/wrong.mp3",
            "streak": "http://x/streak.mp3",
            "winner": "http://x/winner.mp3",
        },
    )
    announcer = QuizifyTTSAnnouncer(hass, game, settings=settings)
    announcer.configure(
        enabled=True,
        announce_question=True,
        announce_reveal=True,
        announce_standings=True,
    )
    emitter = QuizifyEventEmitter(hass, game, settings=settings)
    lights = QuizifyPartyLights(hass, game, settings=settings)
    lights.attach_events()
    sounds = QuizifySoundEffects(hass, game, settings=settings)
    sounds.attach_events()

    handler = QuizifyWebSocketHandler(
        runtime=_FakeRuntime(Path("/nonexistent-1347")),
        game_state_provider=lambda: game,
    )
    handler._conn = MagicMock()
    handler._conn.send = AsyncMock()
    handler._conn.broadcast = AsyncMock()
    handler.set_tts_announcer(announcer)
    handler.set_event_emitter(emitter)
    handler.set_party_lights(lights)
    handler.set_sound_effects(sounds)

    beats = handler.house_beats
    try:
        beats.question_shown(_question(), 3, 10, ["A", "B"])
        for seconds in (11.0, 9.5, 4.5):
            beats.time_running_out(seconds)
        beats.player_joined("Lena", False)
        beats.streak_milestone("Lena", 3, 25, 3)
        beats.streak_milestone("Bob", 5, 50, 3)
        await hass.settle()
        beats.reveal(game)
        await hass.settle()
        beats.hot_seat_started(_Seat())
        beats.wager_open(game, 20.0)
        beats.lightning_started(
            game, SimpleNamespace(num_questions=5, seconds_per_question=15)
        )
        beats.game_ended(game)
        await hass.settle()
    finally:
        await hass.drain()
    return json.loads(
        json.dumps(
            [
                {"kind": s.kind, "name": s.name, "data": s.data}
                for s in hass.signals
            ],
            default=str,
            sort_keys=True,
        )
    )


@pytest.mark.asyncio
async def test_scripted_game_reaches_the_room_unchanged() -> None:
    timeline = await _play()
    assert timeline, "the script produced no signals at all"
    if os.environ.get("QUIZIFY_WRITE_GOLDEN"):
        _GOLDEN.write_text(json.dumps(timeline, indent=1, sort_keys=True) + "\n")
    assert timeline == json.loads(_GOLDEN.read_text())
