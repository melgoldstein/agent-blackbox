"""A fork must go on through an agent loop, where each model call reads the earlier answers."""

import pytest

from agent_blackbox import Recorder, Store
from agent_blackbox.schema import BlackboxError
from agent_blackbox.workflow import WORKFLOWS, RecordedIO, compare, execute

EMPTY = {"available": 0, "checked": "Monday"}


def planner(messages):
    """A fixed script in place of a model: look up the stock, order what is missing, answer."""
    last = messages[-1]
    if last["role"] == "user":
        return {"role": "model", "tool": "stock.lookup", "arguments": {"sku": "PUMP-042"}}
    if "available" in last["content"] and last["content"]["available"] < 20:
        units = 20 - last["content"]["available"]
        return {"role": "model", "tool": "order.create", "arguments": {"units": units}}
    return {"role": "model", "text": "ordered" if "order" in last["content"] else "use the stock"}


class Buyer:
    name, version = "buyer", "1"

    def initial_state(self):
        return {"messages": [{"role": "user", "content": "We need 20 pumps."}]}

    def resume(self, state, io, recorder):
        recorder.emit("checkpoint", "start", state)
        messages = state["messages"]
        while True:
            reply = io.call("planner", messages=messages)
            if "tool" not in reply:
                recorder.emit("decision", "answer", reply["text"])
                return
            answer = io.call(reply["tool"], **reply["arguments"])
            messages = [*messages, reply, {"role": "tool", "content": answer}]


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setitem(WORKFLOWS, "buyer", Buyer())
    return Store(tmp_path / "traces.sqlite")


@pytest.fixture
def orders():
    return []


@pytest.fixture
def source(store, orders):
    tools = {
        "stock.lookup": lambda sku: EMPTY,
        "order.create": lambda units: orders.append(units) or {"order": 1},
    }

    class Live:
        def call(self, name, /, **arguments):
            if name == "planner":
                return recorder.model(name, planner, **arguments)
            return recorder.call(name, tools[name], **arguments)

    with Recorder(
        "buyer", store=store, workflow="buyer", workflow_version="1", capture_models=True
    ) as recorder:
        Buyer().resume(Buyer().initial_state(), Live(), recorder)
    run = store.load(recorder.run.id)
    assert orders == [20] and run.events[-1].result == "ordered"
    assert execute(store, run.id).status == "ok"
    return run


def test_fork_reaches_a_new_decision(store, source, orders):
    child = execute(store, source.id, (3, {**EMPTY, "available": 24}), live={"planner": planner})
    assert child.status == "ok" and child.events[-1].result == "use the stock"
    assert [(event.name, event.origin) for event in child.events] == [
        ("start", "executed"),
        ("planner", "replayed"),
        ("stock.lookup", "replaced"),
        ("planner", "live"),
        ("answer", "executed"),
    ]
    assert child.events[3].kind == "model"
    assert compare(source, child)["first_divergence"]["original_event"] == 3
    assert orders == [20]


def test_live_functions_are_used_only_after_the_change(store, source):
    asked = []

    def count(messages):
        asked.append(len(messages))
        return planner(messages)

    child = execute(store, source.id, (5, {"order": 2}), live={"planner": count})
    assert child.events[-1].result == "ordered"
    assert asked == [5]


def test_new_write_is_blocked(store, source, orders):
    with pytest.raises(BlackboxError, match="order.create.*live"):
        execute(store, source.id, (3, {**EMPTY, "available": 5}), live={"planner": planner})
    assert orders == [20]


def test_the_same_write_uses_the_saved_answer(store, source, orders):
    child = execute(
        store, source.id, (3, {**EMPTY, "checked": "Friday"}), live={"planner": planner}
    )
    assert child.events[-1].result == "ordered"
    assert [event.origin for event in child.events if event.name == "order.create"] == ["replayed"]
    assert orders == [20]


def test_the_same_write_uses_the_saved_answer_also_if_it_is_named_in_live(store, source, orders):
    live = {"planner": planner, "order.create": lambda units: orders.append(units) or {"order": 2}}
    child = execute(store, source.id, (3, {**EMPTY, "checked": "Friday"}), live=live)
    assert child.events[-1].result == "ordered"
    assert [event.origin for event in child.events if event.name == "order.create"] == ["replayed"]
    assert orders == [20]


def test_a_named_write_may_run(store, source, orders):
    tools = {"planner": planner, "order.create": lambda units: orders.append(units) or {"order": 2}}
    child = execute(store, source.id, (3, {**EMPTY, "available": 5}), live=tools)
    assert child.events[-1].result == "ordered" and orders == [20, 15]


def test_without_live_functions_the_error_says_what_to_do(store, source):
    with pytest.raises(BlackboxError, match="live="):
        execute(store, source.id, (3, {**EMPTY, "available": 24}))


def test_the_workflow_can_name_its_live_functions(store, source, orders, monkeypatch):
    asked = []

    def count(messages):
        asked.append(len(messages))
        return planner(messages)

    monkeypatch.setattr(Buyer, "live", {"planner": count}, raising=False)
    assert execute(store, source.id).status == "ok" and asked == []
    change = (3, {**EMPTY, "available": 24})
    child = execute(store, source.id, change)
    assert child.events[-1].result == "use the stock" and asked == [3]
    # A list given to execute() is the whole list, so an empty one runs nothing.
    with pytest.raises(BlackboxError, match="Blocked"):
        execute(store, source.id, change, live={})
    assert asked == [3] and orders == [20]


def test_a_fork_with_live_answers_can_be_replayed_and_forked_again(store, source, orders):
    change = (3, {**EMPTY, "available": 24})
    child = execute(store, source.id, change, live={"planner": planner})
    again = execute(store, child.id)
    assert again.status == "ok" and again.events[-1].result == "use the stock"
    assert "live" not in {event.origin for event in again.events}
    with pytest.raises(BlackboxError, match="Blocked"):
        execute(store, child.id, (3, EMPTY), live={"planner": planner})
    assert orders == [20]


def test_live_functions_without_a_change_are_refused(store, source):
    with pytest.raises(BlackboxError, match="replaced answer"):
        execute(store, source.id, live={"planner": planner})


def test_a_new_call_before_the_change_is_blocked(store, source):
    asked = []
    responses = [event for event in source.events if event.kind in ("tool", "model")]
    with Recorder("buyer", store=store, policy="fork") as recorder:
        io = RecordedIO(recorder, responses, (3, EMPTY), live={"planner": asked.append})
        with pytest.raises(BlackboxError, match="mismatch"):
            io.call("planner", messages=[{"role": "user", "content": "Something else"}])
    assert asked == []


def test_a_failed_saved_call_is_no_answer_after_the_change(store, monkeypatch):
    class Mailer:
        name, version = "mailer", "1"

        def initial_state(self):
            return {}

        def resume(self, state, io, recorder):
            recorder.emit("checkpoint", "start", state)
            io.call("stock.lookup", sku="PUMP-042")
            try:
                sent = io.call("mail.send", text="hello")
            except TimeoutError:
                sent = False
            recorder.emit("decision", "sent", sent)

    class FirstRun:
        def call(self, name, /, **arguments):
            return recorder.call(name, tools[name], **arguments)

    def no_mail(text):
        raise TimeoutError("no answer")

    monkeypatch.setitem(WORKFLOWS, "mailer", Mailer())
    tools = {"stock.lookup": lambda sku: EMPTY, "mail.send": no_mail}
    with Recorder("mailer", store=store, workflow="mailer", workflow_version="1") as recorder:
        Mailer().resume({}, FirstRun(), recorder)
    assert [event.status for event in store.load(recorder.run.id).events][2] == "error"

    with pytest.raises(BlackboxError, match="Event 3 is error"):
        execute(store, recorder.run.id)
    change = (2, {**EMPTY, "available": 24})
    with pytest.raises(BlackboxError, match="Blocked"):
        execute(store, recorder.run.id, change)
    child = execute(store, recorder.run.id, change, live={"mail.send": lambda text: True})
    assert child.events[-1].result is True
