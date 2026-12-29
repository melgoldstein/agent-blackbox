"""A refused call must stop a replay or fork, also when the agent catches the errors of its tools."""

import pytest

from agent_blackbox import Recorder, Store
from agent_blackbox.schema import BlackboxError
from agent_blackbox.workflow import WORKFLOWS, RecordedIO, execute

NEEDED = 20


class CarefulBuyer:
    """Looks up the stock, orders what is missing, sends a note. It goes on when a tool fails."""

    name, version = "careful-buyer", "1"
    sku = "PUMP-042"

    def initial_state(self):
        return {}

    def try_call(self, io, name, **arguments):
        try:
            return io.call(name, **arguments)
        except Exception:
            return None

    def resume(self, state, io, recorder):
        recorder.emit("checkpoint", "start", state)
        available = self.try_call(io, "stock.lookup", sku=self.sku) or 0
        ordered = None
        if available < NEEDED:
            ordered = self.try_call(io, "order.create", units=NEEDED - available)
        noted = self.try_call(io, "note.send", text="done")
        recorder.emit("decision", "plan", {"ordered": ordered, "noted": noted})


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setitem(WORKFLOWS, CarefulBuyer.name, CarefulBuyer())
    return Store(tmp_path / "traces.sqlite")


@pytest.fixture
def real_calls():
    return []


@pytest.fixture
def source(store, real_calls):
    tools = {
        "stock.lookup": lambda sku: 0,
        "order.create": lambda units: real_calls.append(units) or f"{units} units",
        "note.send": lambda text: True,
    }

    class Live:
        def call(self, name, /, **arguments):
            return recorder.call(name, tools[name], **arguments)

    with Recorder(
        "careful", store=store, workflow=CarefulBuyer.name, workflow_version="1"
    ) as recorder:
        CarefulBuyer().resume({}, Live(), recorder)
    run = store.load(recorder.run.id)
    assert run.events[-1].result == {"ordered": "20 units", "noted": True}
    assert execute(store, run.id).status == "ok"
    real_calls.clear()
    return run


def last_status(store):
    return store.list_runs()[0]["status"]


def test_a_blocked_call_stops_the_fork_even_if_the_agent_catches_the_error(
    store, source, real_calls
):
    live = {"note.send": lambda text: real_calls.append(text)}
    with pytest.raises(BlackboxError, match="Blocked.*order.create"):
        execute(store, source.id, (2, 5), live=live)
    assert last_status(store) == "error"
    assert real_calls == []


def test_a_mismatch_stops_the_replay_even_if_the_agent_catches_the_error(
    store, source, monkeypatch
):
    monkeypatch.setattr(CarefulBuyer, "sku", "OTHER-1")
    with pytest.raises(BlackboxError, match="mismatch at event 2"):
        execute(store, source.id)
    assert last_status(store) == "error"


def test_after_a_refusal_every_later_call_gets_the_same_error(store, source):
    failed = source.events[1].model_copy(update={"status": "error"})
    for events, reason in (([], "Missing"), ([failed, source.events[3]], "is error")):
        with Recorder("r", store=store, policy="offline") as recorder:
            io = RecordedIO(recorder, events)
            with pytest.raises(BlackboxError, match=reason):
                io.call("stock.lookup", sku="PUMP-042")
            with pytest.raises(BlackboxError, match=reason):
                io.call("note.send", text="done")
            with pytest.raises(BlackboxError, match=reason):
                io.finish()


class Direct(CarefulBuyer):
    """Calls one function through the recorder itself and not through io."""

    send = None

    def resume(self, state, io, recorder):
        recorder.emit("checkpoint", "start", state)
        available = io.call("stock.lookup", sku=self.sku)
        try:
            type(self).send(recorder)
        except Exception:
            pass
        recorder.emit("decision", "plan", available)


@pytest.mark.parametrize("how", ["call", "model"])
def test_a_replay_and_a_fork_block_direct_calls_of_the_recorder(
    store, source, monkeypatch, real_calls, how
):
    def send(recorder):
        getattr(recorder, how)("send", lambda: real_calls.append(1) or {})

    monkeypatch.setitem(WORKFLOWS, CarefulBuyer.name, Direct())
    monkeypatch.setattr(Direct, "send", send)
    for replacement, policy in ((None, "offline"), ((2, 5), "fork")):
        with pytest.raises(BlackboxError, match="blocked"):
            execute(store, source.id, replacement)
        assert store.list_runs()[0]["policy"] == policy
        assert last_status(store) == "error"
    assert real_calls == []


def test_an_error_of_a_live_function_is_no_refusal(store, source):
    """The agent may handle it, as it would in a first run."""

    def fail(units):
        raise BlackboxError("the shop is closed")

    child = execute(store, source.id, (2, 5), live={"order.create": fail})
    assert child.status == "ok"
    assert child.events[-1].result == {"ordered": None, "noted": True}


def test_a_replacement_that_json_would_change_is_refused(store, source):
    runs = len(store.list_runs())
    for answer in ({1: "low"}, {1, 2}):
        with pytest.raises(TypeError):
            execute(store, source.id, (2, answer))
    assert len(store.list_runs()) == runs


# What a new answer makes unnecessary.


def test_a_fork_may_leave_out_a_later_tool(store, source, real_calls):
    for live in (None, {}, {"other": print}):
        child = execute(store, source.id, (2, 24), live=live)
        assert child.status == "ok"
        assert child.events[-1].result == {"ordered": None, "noted": True}
        assert [event.name for event in child.events] == [
            "start",
            "stock.lookup",
            "note.send",
            "plan",
        ]
    assert real_calls == []


def test_a_fork_that_never_asks_for_the_replaced_answer_is_refused(store, source, monkeypatch):
    def resume(state, io, recorder):
        recorder.emit("checkpoint", "start", state)
        recorder.emit("decision", "plan", "nothing asked")

    monkeypatch.setattr(WORKFLOWS[CarefulBuyer.name], "resume", resume, raising=False)
    for replacement in (None, (2, 24)):
        with pytest.raises(BlackboxError, match="consume"):
            execute(store, source.id, replacement)
    assert last_status(store) == "error"


def test_two_equal_calls_get_their_answers_in_the_recorded_order(store, monkeypatch):
    class Waiter:
        name, version = "waiter", "1"

        def initial_state(self):
            return {}

        def resume(self, state, io, recorder):
            recorder.emit("checkpoint", "start", state)
            io.call("job.start")
            recorder.emit("decision", "seen", [io.call("job.status") for _ in range(2)])

    monkeypatch.setitem(WORKFLOWS, "waiter", Waiter())
    answers = iter(["started", "wait", "done"])

    class Live:
        def call(self, name, /, **arguments):
            return recorder.call(name, lambda: next(answers), **arguments)

    with Recorder("w", store=store, workflow="waiter", workflow_version="1") as recorder:
        Waiter().resume({}, Live(), recorder)
    child = execute(store, recorder.run.id, (2, "started again"))
    assert child.events[-1].result == ["wait", "done"]
