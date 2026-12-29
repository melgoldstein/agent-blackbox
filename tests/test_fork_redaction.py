"""A replay or fork must hide the same things as the run it came from."""

import pytest

from agent_blackbox import Recorder, Store
from agent_blackbox.recorder import Redactor
from agent_blackbox.schema import BlackboxError
from agent_blackbox.workflow import WORKFLOWS, execute

EMAIL = "ann@shop.example"


class Contact:
    name, version = "contact", "1"

    def initial_state(self):
        return {}

    def resume(self, state, io, recorder):
        recorder.emit("checkpoint", "start", state)
        recorder.emit("decision", "contact", io.call("customer", id=1))


class OwnRedactor(Redactor):
    def clean(self, value):
        return "[REDACTED]" if value == EMAIL else super().clean(value)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setitem(WORKFLOWS, "contact", Contact())
    return Store(tmp_path / "traces.sqlite")


def record(store, redactor):
    class Live:
        def call(self, name, /, **arguments):
            return recorder.call(name, lambda id: {"found": False}, **arguments)

    with Recorder(
        "contact", store=store, workflow="contact", workflow_version="1", redactor=redactor
    ) as recorder:
        Contact().resume({}, Live(), recorder)
    return recorder.run.id


def saved(store, text):
    folder = store.path.parent
    return any(text.encode() in path.read_bytes() for path in folder.glob(store.path.name + "*"))


def test_fork_hides_the_field_names_of_the_original_run(store):
    run_id = record(store, Redactor(keys=("Customer_Email",)))
    child = execute(store, run_id, (2, {"found": True, "customer_email": EMAIL}))
    assert child.events[-1].result == {"found": True, "customer_email": "[REDACTED]"}
    assert not saved(store, EMAIL)
    assert child.redaction_keys == store.load(run_id).redaction_keys == ["customer_email"]


@pytest.mark.parametrize("redactor", [Redactor(secrets=(EMAIL,)), OwnRedactor()])
def test_rules_that_are_not_in_the_file_must_be_given_again(store, redactor):
    run_id = record(store, redactor)
    for replacement in (None, (2, {"mail": EMAIL})):
        with pytest.raises(BlackboxError, match="redactor="):
            execute(store, run_id, replacement)
    assert len(store.list_runs()) == 1
    execute(store, run_id, (2, {"mail": EMAIL}), redactor=redactor)
    assert not saved(store, EMAIL)


def test_a_weaker_redactor_is_refused(store):
    run_id = record(store, Redactor(keys=("customer_email",)))
    with pytest.raises(BlackboxError, match="customer_email"):
        execute(store, run_id, (2, {"customer_email": EMAIL}), redactor=Redactor())


def test_a_run_with_a_hidden_value_in_its_checkpoint_cannot_be_replayed(store, monkeypatch):
    """Otherwise the agent would go on with the text [REDACTED] as its password."""

    class Login(Contact):
        def resume(self, state, io, recorder):
            recorder.emit("checkpoint", "start", state)
            io.call("customer", id=1)
            recorder.emit("decision", "length", len(state["password"]))

    class Live:
        def call(self, name, /, **arguments):
            return recorder.call(name, lambda id: {"found": False}, **arguments)

    monkeypatch.setitem(WORKFLOWS, "contact", Login())
    with Recorder("c", store=store, workflow="contact", workflow_version="1") as recorder:
        Login().resume({"password": "pw-1"}, Live(), recorder)
    assert store.load(recorder.run.id).events[-1].result == 4
    for replacement in (None, (2, {"found": True})):
        with pytest.raises(BlackboxError, match="Redacted"):
            execute(store, recorder.run.id, replacement)
