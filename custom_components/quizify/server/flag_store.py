"""The player-flagged-questions log, as an object rather than as view code.

A player who hits a wrong, ambiguous or broken question taps "report" and one
line lands in ``flagged.jsonl`` next to the rest of Quizify's state. The pack
maintainer reads them back on the analytics dashboard, or with ``jq``.

Until #790 this file had no name in the codebase: the append (with its
size-trim) was written inline in ``flag_question_view`` and the parse loop
inline in ``flag_list_view``, which meant the only way to test either was
through an HTTP request, and load-time validation was nobody's job. Both
halves live here now, on top of :class:`~custom_components.quizify.storage.JsonlFile`,
so the views call :meth:`add` and :meth:`list` and nothing else.

Two policies belong to the store rather than to the HTTP layer:

* **The file is capped.** An unauthenticated POST writes here, so the log
  trims its oldest half at :data:`MAX_BYTES` instead of growing forever.
* **The client IP never leaves the host.** It is recorded on disk for the
  operator's own forensics and stripped from everything :meth:`list` returns
  (#305) — the ``/api/quizify/*`` routes carry no HA auth, so a response is a
  publication.

The host's verdict on a report (#1559) lives beside the log in
``flag_review.json``, never in it: the log stays append-only. Two maps:

* ``removed`` — question id → when the host took it out of play. The question
  bank leaves these ids out of every pool (:func:`load_removed_into`), so a
  question reported as wrong does not come back in the next game.
* ``dismissed`` — question id → ``{"until": ts, "prev": ts}``. "Question is
  fine" hides every report up to ``until``; a later report shows again.
  ``prev`` is what the undo puts back.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from ..storage import JsonFile, JsonlFile

if TYPE_CHECKING:
    from ..game.questions import QuestionBank
    from ..runtime import Runtime

#: Cap on the log. ~256 KB is thousands of reports — far more than a host will
#: ever read — while staying small enough that the trim rewrite is cheap.
MAX_BYTES = 256 * 1024

#: Bounds on the caller-supplied strings (#357). Without them an anonymous
#: POST could append a megabyte-long single line, and because the size-trim
#: runs *before* the append that one line would still land.
QUESTION_ID_MAX = 64
REASON_MAX = 200
PLAYER_NAME_MAX = 50

#: Recorded on disk, never returned. See the module docstring.
_PRIVATE_FIELDS = frozenset({"remote"})

FILENAME = "flagged.jsonl"

#: The host's verdicts on reports (#1559). See the module docstring.
REVIEW_FILENAME = "flag_review.json"

#: The actions :meth:`FlagStore.review` accepts. ``undo_ok`` takes back the
#: last "question is fine"; ``restore`` takes back a removal, from the undo
#: toast or from the folded "Removed" list alike.
REVIEW_ACTIONS = ("ok", "undo_ok", "remove", "restore")


class FlagStore:
    """Append-only log of questions players reported as wrong or unclear."""

    def __init__(
        self,
        runtime: Runtime,
        filename: str = FILENAME,
        review_filename: str = REVIEW_FILENAME,
    ) -> None:
        self._file = JsonlFile(
            runtime, runtime.data_dir / filename, label="Question flag log"
        )
        self._review_file = JsonFile(
            runtime, runtime.data_dir / review_filename, label="Question flag review"
        )
        self._review_lock = asyncio.Lock()

    async def add(
        self,
        question_id: str,
        *,
        reason: str = "",
        player_name: str = "",
        remote: str = "",
    ) -> dict[str, Any]:
        """Record one flag and return the entry as stored.

        Every caller-supplied field is truncated here rather than at the call
        site, so a second entry point cannot forget to do it.
        """
        entry: dict[str, Any] = {
            "ts": int(time.time()),
            "question_id": str(question_id)[:QUESTION_ID_MAX],
            "reason": str(reason)[:REASON_MAX],
            "player_name": str(player_name)[:PLAYER_NAME_MAX],
            "remote": str(remote),
        }
        await self._file.append(entry, max_bytes=MAX_BYTES)
        return entry

    async def list(self) -> list[dict[str, Any]]:
        """Return every recorded flag, oldest first, without the client IP.

        A line that will not parse — a torn last entry from a process that
        died mid-append — is skipped rather than fatal, and so is a line that
        parsed into something other than an object.
        """
        return [
            {k: v for k, v in entry.items() if k not in _PRIVATE_FIELDS}
            for entry in await self._file.read_all()
            if isinstance(entry, dict)
        ]

    # ------------------------------------------------------------------
    # The host's verdicts (#1559)
    # ------------------------------------------------------------------

    async def load_review(self) -> dict[str, dict[str, Any]]:
        """Return ``{"removed": {...}, "dismissed": {...}}``, cleaned.

        A missing or broken file is an empty review: a corrupt verdict file
        must never stop a game from starting.
        """
        raw = await self._review_file.load({})
        if not isinstance(raw, dict):
            raw = {}
        removed = {
            str(qid): int(ts)
            for qid, ts in (raw.get("removed") or {}).items()
            if isinstance(ts, (int, float))
        } if isinstance(raw.get("removed"), dict) else {}
        dismissed: dict[str, Any] = {}
        if isinstance(raw.get("dismissed"), dict):
            for qid, entry in raw["dismissed"].items():
                if isinstance(entry, dict) and isinstance(
                    entry.get("until"), (int, float)
                ):
                    prev = entry.get("prev")
                    dismissed[str(qid)] = {
                        "until": int(entry["until"]),
                        "prev": int(prev) if isinstance(prev, (int, float)) else 0,
                    }
        return {"removed": removed, "dismissed": dismissed}

    async def removed_ids(self) -> set[str]:
        """Ids of the questions the host took out of play."""
        return set((await self.load_review())["removed"])

    async def review(self, question_id: str, action: str) -> set[str]:
        """Apply one host verdict and return the removed ids afterwards.

        Raises :class:`ValueError` for an action outside
        :data:`REVIEW_ACTIONS`. Every action is idempotent: removing twice
        keeps the first time, restoring what is not removed changes nothing.
        """
        if action not in REVIEW_ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        question_id = str(question_id)[:QUESTION_ID_MAX]
        async with self._review_lock:
            data = await self.load_review()
            removed = data["removed"]
            dismissed = data["dismissed"]
            now = int(time.time())
            if action == "remove":
                removed.setdefault(question_id, now)
            elif action == "restore":
                removed.pop(question_id, None)
            elif action == "ok":
                prev = dismissed.get(question_id, {}).get("until", 0)
                dismissed[question_id] = {"until": now, "prev": prev}
            else:  # undo_ok
                entry = dismissed.pop(question_id, None)
                if entry and entry.get("prev"):
                    dismissed[question_id] = {"until": entry["prev"], "prev": 0}
            await self._review_file.save(
                {"version": 1, "removed": removed, "dismissed": dismissed}
            )
            return set(removed)

    async def overview(self) -> dict[str, Any]:
        """The reports grouped per question, for the stats page (#1559).

        ``open`` holds one entry per reported question that is neither
        removed nor fully dismissed, newest report first: the number of
        reports, the distinct reporter names (newest first) and the time of
        the last one. ``removed`` holds the removed ids, newest first. The
        question text is added by the caller, which holds the question bank.
        """
        flags = await self.list()
        review = await self.load_review()
        removed = review["removed"]
        dismissed = review["dismissed"]
        groups: dict[str, dict[str, Any]] = {}
        for entry in sorted(flags, key=lambda f: f.get("ts") or 0, reverse=True):
            qid = str(entry.get("question_id") or "")
            if not qid or qid in removed:
                continue
            ts = entry.get("ts") or 0
            if not isinstance(ts, (int, float)):
                ts = 0
            if ts <= dismissed.get(qid, {}).get("until", -1):
                continue
            group = groups.setdefault(
                qid,
                {"question_id": qid, "count": 0, "players": [], "last_ts": int(ts)},
            )
            group["count"] += 1
            name = str(entry.get("player_name") or "").strip()
            if name and name not in group["players"]:
                group["players"].append(name)
        removed_list = [
            {"question_id": qid, "removed_at": ts}
            for qid, ts in sorted(removed.items(), key=lambda kv: kv[1], reverse=True)
        ]
        return {"open": list(groups.values()), "removed": removed_list}


async def load_removed_into(runtime: Runtime, bank: QuestionBank) -> None:
    """Hand the removed ids to the question bank at start-up (#1559).

    Called once from setup, next to the question-history load, so the first
    game after a restart already leaves the removed questions out.
    """
    bank.set_removed_ids(await FlagStore(runtime).removed_ids())
