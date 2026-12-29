"""A call that finished must never look like a failed call. A caller that retries would act twice."""

import asyncio
import math
import sqlite3
from datetime import datetime

import pytest

from agent_blackbox import Recorder, Store
from agent_blackbox.schema import BlackboxError
from agent_blackbox.workflow import RecordedIO

ANSWERS = {
    "date": {"id": 1, "at": datetime(2026, 1, 2)},
    "object": object(),
    "not a number": {"price": math.nan},
    "broken text": "\ud800",
    "number as key": {1: "low"},
    "number as key in a list": {"rows": [{1: "low"}]},
    "number as key in a dictionary": {"limits": {1: "low"}},
}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "traces.sqlite")


@pytest.mark.parametrize("answer", ANSWERS.values(), ids=ANSWERS)
@pytest.mark.parametrize("how", ["call", "acall", "model"])
def test_answer_that_cannot_be_stored_is_still_returned(store, how, answer):
    orders = []

    def order(**_):
        orders.append(1)
        return answer

    async def async_order():
        return order()

    with Recorder("shop", store=store, capture_models=True) as recorder:
        if how == "acall":
            result = asyncio.run(recorder.acall("order", async_order))
        else:
            result = getattr(recorder, how)("order", order)
    assert result is answer and len(orders) == 1
    run = store.load(recorder.run.id)
    assert run.status == "ok"
    assert run.events[0].status == "unstored" and run.events[0].result is None
    assert "finished" in run.events[0].error


@pytest.mark.parametrize("value", [{1: "low"}, [{1: "low"}], {1, 2}, math.nan])
@pytest.mark.parametrize("how", ["call", "acall", "model"])
def test_argument_that_json_would_change_is_refused_before_the_tool_runs(store, how, value):
    orders = []

    async def async_order(limits):
        orders.append(limits)

    with Recorder("shop", store=store, capture_models=True) as recorder:
        with pytest.raises((TypeError, ValueError)):
            if how == "acall":
                asyncio.run(recorder.acall("order", async_order, limits=value))
            else:
                getattr(recorder, how)("order", lambda limits: orders.append(limits), limits=value)
    assert orders == []


def test_checkpoint_that_json_would_change_is_refused(store):
    with pytest.raises(TypeError, match="key"):
        with Recorder("shop", store=store) as recorder:
            recorder.emit("checkpoint", "start", {"limits": {1: "low", 2: "high"}})
    assert store.load(recorder.run.id).status == "error"


@pytest.mark.parametrize("how", ["call", "acall"])
def test_tool_gets_the_real_value_and_the_file_does_not(store, how):
    async def async_login(password):
        return password == "pw-1"

    with Recorder("shop", store=store) as recorder:
        if how == "acall":
            assert asyncio.run(recorder.acall("login", async_login, password="pw-1"))
        else:
            assert recorder.call("login", lambda password: password == "pw-1", password="pw-1")
    assert store.load(recorder.run.id).events[0].arguments == {"password": "[REDACTED]"}


def test_acall_takes_a_normal_function_too(store):
    orders = []

    def order(units):
        orders.append(units)
        return {"id": len(orders)}

    async def retry():
        async with Recorder("shop", store=store) as recorder:
            for _ in range(3):
                try:
                    return recorder, await recorder.acall("order", order, units=5)
                except Exception:
                    pass

    recorder, answer = asyncio.run(retry())
    assert orders == [5] and answer == {"id": 1}
    (event,) = store.load(recorder.run.id).events
    assert (event.status, event.result) == ("ok", {"id": 1})


def test_answer_that_was_not_stored_cannot_be_replayed(store):
    with Recorder("shop", store=store) as recorder:
        recorder.call("order", lambda: {1: "low"})
    event = store.load(recorder.run.id).events[0]
    with Recorder("shop", store=store, policy="offline") as replay:
        with pytest.raises(BlackboxError, match="unstored"):
            RecordedIO(replay, [event]).call("order")


def test_storage_fault_after_the_call_does_not_hide_the_answer(store, monkeypatch, caplog):
    save_event, orders = store.save_event, []

    def save_only_the_start(run_id, event):
        if event.status != "running":
            raise sqlite3.OperationalError("database is locked")
        save_event(run_id, event)

    monkeypatch.setattr(store, "save_event", save_only_the_start)
    with Recorder("shop", store=store) as recorder:
        assert recorder.call("order", lambda: orders.append(1) or {"id": 7}) == {"id": 7}
    assert len(orders) == 1
    assert "database is locked" in caplog.text
    assert store.load(recorder.run.id).events[0].status == "running"


def test_storage_fault_at_the_end_of_the_run_does_not_hide_the_work(store, monkeypatch, caplog):
    save_run = store.save_run

    def save_only_the_start(run):
        if run.status != "running":
            raise sqlite3.OperationalError("disk is full")
        save_run(run)

    monkeypatch.setattr(store, "save_run", save_only_the_start)
    with Recorder("shop", store=store) as recorder:
        recorder.call("order", lambda: 1)
    assert "disk is full" in caplog.text
    assert store.load(recorder.run.id).status == "running"


def test_storage_fault_before_the_call_stops_the_call(store, monkeypatch):
    orders = []

    def fail(run_id, event):
        raise sqlite3.OperationalError("database is locked")

    with Recorder("shop", store=store) as recorder:
        monkeypatch.setattr(store, "save_event", fail)
        with pytest.raises(sqlite3.OperationalError):
            recorder.call("order", lambda: orders.append(1))
    assert orders == []


@pytest.mark.parametrize("how", ["call", "model"])
def test_async_function_needs_acall(store, how):
    async def order(**_):
        return {}

    with Recorder("shop", store=store, capture_models=True) as recorder:
        with pytest.raises(BlackboxError, match="async"):
            getattr(recorder, how)("order", order)
    assert store.load(recorder.run.id).events[0].status == "error"


def test_tool_may_have_an_argument_called_name(store):
    async def greet(name):
        return name

    with Recorder("shop", store=store, capture_models=True) as recorder:
        assert recorder.call("greet", lambda name: name, name="Bo") == "Bo"
        assert asyncio.run(recorder.acall("greet", greet, name="Bo")) == "Bo"
        assert recorder.model("greet", lambda name: {"text": name}, name="Bo") == {"text": "Bo"}
    events = store.load(recorder.run.id).events
    assert [event.arguments for event in events] == [{"name": "Bo"}] * 3
    with Recorder("shop", store=store, policy="offline") as replay:
        assert RecordedIO(replay, events).call("greet", name="Bo") == "Bo"
