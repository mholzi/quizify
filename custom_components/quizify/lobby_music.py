"""Lobby music player for Quizify.

Subscribes to ``QuizifyGameState`` state callbacks and loops an ambient
audio file on a configured Home Assistant ``media_player`` entity while
the game sits in the LOBBY phase, then stops it as soon as the game
starts (leaves the lobby).

The audio is routed through the SAME ``media_player`` entity used for TTS
announcements (no separate config field). The trade-off: lobby music and
in-game TTS share one speaker, so the music is deliberately stopped at
game start to avoid overlapping the "Quizify starting!" announcement.

No audio asset ships with the integration. The feature is completely
inert unless the user supplies their own URL via the options flow
(e.g. ``/local/quizify-lobby.mp3`` served from ``config/www``).

The service no-ops cleanly when:
- no media_player entity is configured
- no lobby_music_url is configured
- the runtime has no HA instance (standalone dev server)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .game.state import GamePhase, QuizifyGameState
from .ha_service import fire_and_forget_service
from .house_settings import HouseSettings, clean_str
from .phase_feed import PhaseFeed, PhaseSubscription

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


class QuizifyLobbyMusic:
    """Plays/stops lobby music on an HA media_player based on game phase."""

    def __init__(
        self,
        hass: HomeAssistant | None,
        game_state: QuizifyGameState,
        media_player_entity_id: str | None = None,
        settings: HouseSettings | None = None,
        phases: PhaseFeed | None = None,
    ) -> None:
        """Build the lobby-music player.

        ``settings`` is the shared :class:`HouseSettings` (#789): the speaker is
        read through it, so an options reload updates it in place rather than
        rebuilding this object. ``media_player_entity_id`` is the standalone form
        used by the dev server and the unit tests.
        """
        self._hass = hass
        self._settings = settings or HouseSettings(
            media_player=clean_str(media_player_entity_id)
        )
        self._game = game_state
        # Phase transitions arrive as (prev, new) from the shared feed (#1347).
        self._phases = phases if phases is not None else PhaseFeed(game_state)
        self._phase_sub: PhaseSubscription | None = None
        # Track whether we currently believe music is playing so we only
        # issue one stop on leaving the lobby (not on every state push), and on
        # WHICH speaker — the configured entity can change under us now that an
        # options reload updates the settings in place instead of rebuilding
        # this object (#789), and the stop has to reach the speaker that is
        # actually playing, not the one just configured.
        self._playing = False
        self._playing_entity: str | None = None

    @property
    def _media_player_entity_id(self) -> str | None:
        """The config-entry speaker, read live off the settings."""
        return self._settings.media_player

    @property
    def is_configured(self) -> bool:
        # The lobby_music_url lives on the shared game state so options
        # reloads update it without rebuilding this object. We still read it
        # lazily in the handler — here we only gate on the static pieces.
        return self._hass is not None and bool(self._media_player_entity_id)

    def attach(self) -> None:
        self._phase_sub = self._phases.subscribe(self._on_phase)
        # Evaluate the current phase once on attach (#411). The state-callback
        # path only fires on a phase *change*, so a fresh instance built by an
        # options reload while the game already sits in the LOBBY would never
        # start the music until the phase moved away and back. Reusing
        # ``_on_state_changed`` (after a ``resync``) resumes LOBBY
        # music immediately and is a safe no-op for any non-lobby phase.
        self._on_state_changed()

    def refresh_from_settings(self) -> None:
        """Re-evaluate after the config entry's options changed (#789).

        The old reload path stopped this player, threw it away and attached a
        fresh one, whose ``attach()`` re-evaluated the current phase and so
        resumed LOBBY music under the new speaker/URL (#411). The instance now
        survives the reload, so the same stop-then-re-evaluate has to be done
        explicitly — otherwise a host who changes the speaker mid-lobby keeps
        hearing the old one, and a host who sets the URL for the first time
        hears nothing until the phase moves away and back.
        """
        if self._playing:
            self._stop()
        if self._phase_sub is not None:
            self._phase_sub.resync()
        self._on_state_changed()

    def detach(self) -> None:
        if self._phase_sub is not None:
            self._phase_sub.close()
            self._phase_sub = None
        # Best-effort: stop any lingering playback when we're torn down
        # (e.g. options reload swaps this instance for a fresh one).
        if self._playing:
            self._stop()

    def _on_state_changed(self) -> None:
        """Re-read the game's phase (a state callback fired)."""
        self._phases.notify(self._on_phase)

    def _on_phase(self, prev: GamePhase | None, phase: GamePhase) -> None:
        if not self.is_configured:
            return

        if phase == GamePhase.LOBBY:
            self._start()
        else:
            # Any non-lobby phase (game started, paused, finale, reveal) →
            # stop so the music never overlaps in-game TTS announcements.
            if self._playing:
                self._stop()

    def _start(self) -> None:
        url = self._game.lobby_music_url
        if not url:
            return
        self._playing = True
        self._playing_entity = self._media_player_entity_id
        # play_media starts the file; repeat_set with "all" loops it. The
        # repeat call is best-effort — players that don't support repeat
        # just ignore it (single play-through).
        self._call(
            "media_player",
            "play_media",
            {
                "entity_id": self._media_player_entity_id,
                "media_content_id": url,
                "media_content_type": "music",
            },
        )
        self._call(
            "media_player",
            "repeat_set",
            {
                "entity_id": self._media_player_entity_id,
                "repeat": "all",
            },
        )

    def _stop(self) -> None:
        entity_id = self._playing_entity or self._media_player_entity_id
        self._playing = False
        self._playing_entity = None
        self._call(
            "media_player",
            "media_stop",
            {"entity_id": entity_id},
        )

    def _call(self, domain: str, service: str, data: dict[str, object]) -> None:
        fire_and_forget_service(
            self._hass,
            domain,
            service,
            data,
            f"Lobby music {domain}.{service} "
            f"(media_player={self._media_player_entity_id})",
        )
