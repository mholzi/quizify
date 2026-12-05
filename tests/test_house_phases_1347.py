"""Phase transitions reach the room unchanged (#1347).

The phase-driven consumers (lights, voice, lobby music, bus emitter) used to
each keep their own copy of the last phase. This plays a game through
lobby -> question -> reveal -> finale -> lobby, with a repeat of one phase and
a pause in the middle, and compares the ordered service calls and
``quizify_*`` events with a golden recorded before the transitions were
delivered from one place.

Regenerate (only for an intended behaviour change)::

    QUIZIFY_WRITE_GOLDEN=1 pytest tests/test_house_phases_1347.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from custom_components.quizify.game.state import GamePhase  # noqa: E402
from custom_components.quizify.game_events import QuizifyEventEmitter  # noqa: E402
from custom_components.quizify.house_settings import HouseSettings  # noqa: E402
from custom_components.quizify.lights import QuizifyPartyLights  # noqa: E402
from custom_components.quizify.lobby_music import QuizifyLobbyMusic  # noqa: E402
from custom_components.quizify.tts import QuizifyTTSAnnouncer  # noqa: E402
from tests.signal_fakes import FakeHass  # noqa: E402

_GOLDEN = Path(__file__).parent / "golden" / "house_phases_1347.json"


class _PhaseGame:
    """A game whose phase can be moved, firing the registered observers."""

    def __init__(self) -> None:
        self.phase = GamePhase.LOBBY
        self.round = 0
        self.total_rounds = 3
        self.language = "de"
        self.game_id: str | None = None
        self.lobby_music_url: str | None = "http://x/lobby.mp3"
        self.leader = SimpleNamespace(name="Lena", score=90)
        self._cbs: list = []

    def register_state_callback(self, cb) -> None:  # noqa: ANN001
        if cb not in self._cbs:
            self._cbs.append(cb)

    def unregister_state_callback(self, cb) -> None:  # noqa: ANN001
        if cb in self._cbs:
            self._cbs.remove(cb)

    def get_players(self) -> list:
        return [object(), object()]

    def go(self, phase: GamePhase, *, round_no: int | None = None) -> None:
        self.phase = phase
        if round_no is not None:
            self.round = round_no
        for cb in list(self._cbs):
            cb()


async def _play() -> list[dict]:
    hass = FakeHass()
    game = _PhaseGame()
    settings = HouseSettings(
        house_enabled=True,
        light_entities=["light.wohnzimmer"],
        media_player="media_player.wohnzimmer",
        tts_entity="tts.cloud",
    )
    lights = QuizifyPartyLights(hass, game, settings=settings)
    announcer = QuizifyTTSAnnouncer(hass, game, settings=settings)
    announcer.configure(
        enabled=True,
        announce_question=True,
        announce_reveal=True,
        announce_standings=True,
    )
    music = QuizifyLobbyMusic(hass, game, settings=settings)
    emitter = QuizifyEventEmitter(hass, game, settings=settings)
    for consumer in (lights, announcer, music, emitter):
        consumer.attach()
    try:
        game.go(GamePhase.LOBBY)
        game.go(GamePhase.LOBBY)  # a repeat is not a transition
        game.go(GamePhase.QUESTION_ACTIVE, round_no=1)
        await hass.settle()
        game.go(GamePhase.QUESTION_ACTIVE, round_no=1)
        game.go(GamePhase.ANSWER_REVEAL)
        game.go(GamePhase.PAUSED)
        game.go(GamePhase.QUESTION_ACTIVE, round_no=3)  # the last round
        game.go(GamePhase.ANSWER_REVEAL)
        game.go(GamePhase.FINALE)
        await hass.settle()
        game.go(GamePhase.LOBBY)
        await hass.settle()
        # An options reload re-evaluates the lobby on the surviving instances.
        lights.refresh_from_settings()
        music.refresh_from_settings()
        game.go(GamePhase.LOBBY)
        await hass.settle()
    finally:
        for consumer in (lights, announcer, music, emitter):
            consumer.detach()
        await hass.drain()
    assert not game._cbs, "detach must unregister every phase observer"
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
async def test_phase_transitions_reach_the_room_unchanged() -> None:
    timeline = await _play()
    assert timeline, "the script produced no signals at all"
    if os.environ.get("QUIZIFY_WRITE_GOLDEN"):
        _GOLDEN.write_text(json.dumps(timeline, indent=1, sort_keys=True) + "\n")
    assert timeline == json.loads(_GOLDEN.read_text())
