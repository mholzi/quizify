"""Atomic JSON-on-disk store for saved game presets (#433).

A host reconfigures the same two or three setups every session — packs,
difficulty, rounds, timer, lightning, hot seat, power-ups, wager. This keeps
named copies of them so the
setup screen collapses to one tap.

The presets live on the **server**, not in the browser: a preset saved on the
living-room tablet has to exist on the host's phone too, and a browser-local
store fails that the first time a second device is used.

Persistence goes through :class:`custom_components.quizify.storage.JsonFile`
(#790) — same executor-offloaded, atomic write-then-replace as every other
store, and the same tolerance for a corrupt file (a broken presets file must
never stop the game from starting; it degrades to "no presets").
"""

from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, Any

from ..const import (
    MAX_TIMER_DURATION,
    MIN_TIMER_DURATION,
    coerce_auto_advance,
)
from ..storage import JsonFile

if TYPE_CHECKING:
    from ..runtime import Runtime

#: Hard caps. A JSON file that grows without limit is a slow leak, and the
#: chip row stops being one-tap long before twenty entries.
MAX_PRESETS = 20
MAX_PRESET_NAME_LENGTH = 40

#: Fields a preset carries. Deliberately NOT the TTS / house settings: those
#: belong to devices, not to the shape of an evening, and a preset that
#: silently repoints a speaker surprises more than it helps.
_INT_FIELDS = ("rounds", "timer")
#: ``language`` joined the list in #889. The packs a preset names belong to
#: one language — a Spanish preset restored on a German host activated the
#: hidden ES chips while the session language stayed ``de``, and the pool
#: came back empty. A preset saved before this is simply missing the key,
#: and the admin page then leaves the room's current language alone.
_STR_FIELDS = ("difficulty", "category", "language")

#: Per-question timer bounds in seconds (#1328) — the same 5..300 the game
#: accepts at start, so a saved preset can never hold a value the start path
#: would silently drop.
MIN_TIMER = MIN_TIMER_DURATION
MAX_TIMER = MAX_TIMER_DURATION

SCHEMA_VERSION = 1


class PresetValidationError(ValueError):
    """A preset was rejected — the message is safe to return to the caller.

    ``code`` is the stable machine-readable form (#1332): the admin UI maps it
    to a localized sentence, so the English ``str(err)`` never has to be shown.
    """

    def __init__(self, message: str, code: str = "invalid") -> None:
        super().__init__(message)
        self.code = code


class PresetStore:
    """Named game setups, persisted as one small JSON file."""

    def __init__(self, runtime: Runtime, filename: str = "presets.json") -> None:
        self._file = JsonFile(
            runtime, runtime.data_dir / filename, label="Preset store"
        )
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Disk
    # ------------------------------------------------------------------

    async def _read(self) -> list[dict[str, Any]]:
        data = await self._file.load({})
        presets = data.get("presets") if isinstance(data, dict) else None
        if not isinstance(presets, list):
            return []
        return [p for p in presets if isinstance(p, dict)]

    async def _write(self, presets: list[dict[str, Any]]) -> None:
        await self._file.save({"version": SCHEMA_VERSION, "presets": presets})

    # ------------------------------------------------------------------
    # API
    # ------------------------------------------------------------------

    async def list(self) -> list[dict[str, Any]]:
        """Return the saved presets in host order."""
        return await self._read()

    async def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Create or update one preset and return the stored record.

        Raises :class:`PresetValidationError` for anything the caller can fix.
        """
        record = _validate(payload)
        async with self._lock:
            presets = await self._read()
            existing = payload.get("id")
            if existing:
                for index, preset in enumerate(presets):
                    if preset.get("id") == existing:
                        record["id"] = existing
                        record["created"] = preset.get("created", record["created"])
                        presets[index] = record
                        break
                else:
                    raise PresetValidationError("unknown preset id", "unknown_id")
            else:
                if len(presets) >= MAX_PRESETS:
                    raise PresetValidationError(
                        f"at most {MAX_PRESETS} presets can be saved", "limit_reached"
                    )
                presets.append(record)
            await self._write(presets)
        return record

    async def delete(self, preset_id: str) -> bool:
        """Remove a preset. Returns False when the id was unknown."""
        async with self._lock:
            presets = await self._read()
            remaining = [p for p in presets if p.get("id") != preset_id]
            if len(remaining) == len(presets):
                return False
            await self._write(remaining)
        return True


def _validate(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalise an incoming preset, raising on anything unusable."""
    if not isinstance(payload, dict):
        raise PresetValidationError("preset must be an object", "invalid")

    name = str(payload.get("name", "")).strip()
    if not name:
        raise PresetValidationError("name is required", "name_required")
    if len(name) > MAX_PRESET_NAME_LENGTH:
        raise PresetValidationError(
            f"name must be at most {MAX_PRESET_NAME_LENGTH} characters", "name_too_long"
        )

    record: dict[str, Any] = {
        "id": payload.get("id") or f"p_{secrets.token_hex(3)}",
        "name": name,
        "created": str(payload.get("created") or ""),
    }

    for field in _INT_FIELDS:
        value = payload.get(field)
        if value is None:
            continue
        try:
            record[field] = int(value)
        except (TypeError, ValueError):
            raise PresetValidationError(
                f"{field} must be a number", "invalid_number"
            ) from None

    timer = record.get("timer")
    if timer is not None and not MIN_TIMER <= timer <= MAX_TIMER:
        raise PresetValidationError(
            f"timer must be between {MIN_TIMER} and {MAX_TIMER} seconds",
            "timer_out_of_range",
        )

    for field in _STR_FIELDS:
        value = payload.get(field)
        if value is not None:
            record[field] = str(value)

    if payload.get("lightning") is not None:
        record["lightning"] = bool(payload["lightning"])

    # #616: the Hot Seat auction rides the bundle exactly like Lightning. Left
    # out, a saved preset would drop the setting silently and come back with
    # the default — the host would switch the auction off, save, reload, and
    # find it on again with nothing to explain why.
    if payload.get("hot_seat") is not None:
        record["hot_seat"] = bool(payload["hot_seat"])

    # #742: power-ups and the final-round wager ride the bundle for the same
    # reason. These two are the ones the *With kids* preset most needs to
    # carry — a preset that forgets them hands a children's game Steal, Freeze
    # and a last question that can wipe a score.
    if payload.get("powerups") is not None:
        record["powerups"] = bool(payload["powerups"])

    if payload.get("wager") is not None:
        record["wager"] = bool(payload["wager"])

    # #1249: the pause after the reveal, in seconds (0 = Off). Stored only as
    # one of the values the setup offers, so a preset can never come back with
    # a pace the chips cannot show.
    if payload.get("auto_advance") is not None:
        record["auto_advance"] = coerce_auto_advance(payload["auto_advance"])

    packs = payload.get("packs")
    if isinstance(packs, list):
        record["packs"] = [str(p) for p in packs]

    return record
