"""Saving a large store must not stall the event loop (#1605).

Moving ``json.dumps`` to the executor (#304) was not enough: the C encoder
holds the GIL for the whole payload. ``encode_json`` encodes record by record
and sleeps between batches, and the question-stats service has to stay correct
now that rounds can be recorded while a write is running.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from custom_components.quizify import storage
from custom_components.quizify.question_stats import QuestionStatsService
from custom_components.quizify.runtime import StandaloneRuntime


@pytest.mark.parametrize(
    "data",
    [
        {},
        [],
        None,
        "Zürich",
        3.5,
        {"version": 1, "questions": {}},
        {"version": 1, "questions": {"q": {"shown_count": 2, "t": 1.5}}},
        {"version": 2, "games": [], "all_time_players": {"Jörg": {"wins": 1}}},
        {"games": [{"winners": ["a", "b"]}, [], {}]},
        {"keys": {2: "int key", None: (1, 2), True: float("inf")}},
        [{"a": 1}, [2, [3]]],
    ],
)
def test_output_is_byte_identical_to_json_dumps(data) -> None:
    """The on-disk format users already have does not change."""
    assert storage.encode_json(data) == json.dumps(data)


def test_no_single_encode_call_covers_the_whole_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = {
        "version": 1,
        "questions": {f"q{i}": {"shown_count": i} for i in range(500)},
    }
    sizes: list[int] = []
    real_dumps = json.dumps

    def spy(value, *args, **kwargs):
        out = real_dumps(value, *args, **kwargs)
        sizes.append(len(out))
        return out

    monkeypatch.setattr(storage.json, "dumps", spy)
    assert storage.write_json(tmp_path / "s.json", data)

    assert max(sizes) < 100
    assert json.loads((tmp_path / "s.json").read_text(encoding="utf-8")) == data


def test_a_large_store_hands_over_to_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One real sleep per batch of records; a small store never pays it."""
    sleeps: list[float] = []
    monkeypatch.setattr(storage.time, "sleep", sleeps.append)

    storage.encode_json({"version": 1, "questions": {"q": {"n": 1}}})
    assert not sleeps

    records = {f"q{i}": {"n": i} for i in range(storage.YIELD_EVERY * 4)}
    storage.encode_json({"questions": records})

    assert sleeps == [storage.YIELD_SECONDS] * 4


def test_a_record_added_during_the_encode_does_not_break_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The loop keeps running between records, so the dict can grow."""
    questions = {"a": {"n": 1}, "b": {"n": 2}}
    real_dumps = json.dumps

    def growing(value, *args, **kwargs):
        questions[f"new{len(questions)}"] = {"n": 0}
        return real_dumps(value, *args, **kwargs)

    monkeypatch.setattr(storage.json, "dumps", growing)
    encoded = storage.encode_json({"questions": questions})

    assert set(json.loads(encoded)["questions"]) >= {"a", "b"}


class _GatedFile:
    """Stands in for ``JsonFile``: each save waits until released."""

    def __init__(self) -> None:
        self.gate = asyncio.Event()
        self.started = asyncio.Event()
        self.written: list[set[str]] = []
        self.result = True

    async def save(self, data) -> bool:
        snapshot = set(data["questions"])
        self.started.set()
        await self.gate.wait()
        self.written.append(snapshot)
        return self.result


def _service(tmp_path: Path) -> tuple[QuestionStatsService, _GatedFile]:
    svc = QuestionStatsService(StandaloneRuntime(tmp_path))
    fake = _GatedFile()
    svc._file = fake  # type: ignore[assignment]
    return svc, fake


async def test_round_recorded_during_a_write_is_flushed_later(tmp_path) -> None:
    svc, fake = _service(tmp_path)
    svc.record_round("q1", [(True, 1.0)])
    writing = asyncio.ensure_future(svc.save_if_dirty())
    await fake.started.wait()

    svc.record_round("q2", [(True, 1.0)])
    fake.gate.set()
    await writing
    await svc.async_flush()

    assert fake.written == [{"q1"}, {"q1", "q2"}]


async def test_flush_waits_for_a_write_already_in_flight(tmp_path) -> None:
    """Unload/stop must not return while the debounced write is still running."""
    svc, fake = _service(tmp_path)
    svc.SAVE_DEBOUNCE_SECONDS = 0
    svc.record_round("q1", [(True, 1.0)])
    await fake.started.wait()

    flush = asyncio.ensure_future(svc.async_flush())
    await asyncio.sleep(0.01)
    assert not flush.done()

    fake.gate.set()
    await flush
    assert fake.written == [{"q1"}]


async def test_a_new_round_does_not_cancel_a_running_write(tmp_path) -> None:
    svc, fake = _service(tmp_path)
    svc.SAVE_DEBOUNCE_SECONDS = 0
    svc.record_round("q1", [(True, 1.0)])
    writer = svc._save_timer
    await fake.started.wait()

    svc.record_round("q2", [(True, 1.0)])
    fake.gate.set()
    await writer
    await svc.async_flush()

    assert not writer.cancelled()
    assert fake.written[-1] == {"q1", "q2"}


async def test_a_failed_write_stays_pending(tmp_path) -> None:
    svc, fake = _service(tmp_path)
    fake.gate.set()
    fake.result = False
    svc.record_round("q1", [(True, 1.0)])
    await svc.save_if_dirty()

    fake.result = True
    await svc.async_flush()

    assert fake.written == [{"q1"}, {"q1"}]
