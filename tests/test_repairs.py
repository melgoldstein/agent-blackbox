"""Three faults that the first release had: readable secrets, unreadable runs and a wrong replay."""

import pytest

from agent_blackbox import Recorder, Store
from agent_blackbox import workflow as workflow_module
from agent_blackbox.recorder import Redactor
from agent_blackbox.workflow import execute

FIELDS = [
    "password", "api_key", "Authorization", "token", "secret", "access_token", "refresh_token", "client_secret",
    "apiKey", "x-api-key", "private_key", "aws_secret_access_key", "session_token", "Set-Cookie",
    "passwd", "passphrase", "SECRET_KEY", "aws_secret_key", "signing_key", "encryptionKey", "credentials",
]  # fmt: skip


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "traces.sqlite")


@pytest.mark.parametrize("field", FIELDS)
def test_common_secret_fields_are_cleaned(store, field):
    with Recorder("r", store=store) as recorder:
        recorder.call("t", lambda headers: 1, headers={field: "plain-value-1234"})
    assert store.load(recorder.run.id).events[0].arguments == {"headers": {field: "[REDACTED]"}}


def test_own_field_names_work_in_any_case(store):
    with Recorder("r", store=store, redactor=Redactor(keys=("CustomerNumber",))) as recorder:
        recorder.call("t", lambda row: 1, row={"CustomerNumber": "C-1", "max_tokens": 500})
    row = store.load(recorder.run.id).events[0].arguments["row"]
    assert row == {"CustomerNumber": "[REDACTED]", "max_tokens": 500}


def test_run_with_raw_provider_usage_opens_again(store):
    usage = {
        "input_tokens": 12,
        "output_tokens": 3,
        "service_tier": "standard",
        "cache_creation": {"ephemeral_5m_input_tokens": 0},
    }
    with Recorder("r", store=store, capture_models=True) as recorder:
        recorder.model("m", lambda **_: {"text": "ok", "usage": usage})
    event = store.load(recorder.run.id).events[0]
    assert event.usage == {"input_tokens": 12, "output_tokens": 3}
    assert event.result["usage"] == usage


class Limit:
    """Decides yes only if the run started with a high limit."""

    name, version = "limit", "1"

    def initial_state(self):
        return {"limit": 100}

    def resume(self, state, io, recorder):
        recorder.emit("checkpoint", "start", state)
        amount = io.call("amount", order="A-1")
        recorder.emit("decision", "approve", {"yes": amount <= state["limit"]})


def test_replay_uses_the_starting_values_of_the_run(store, monkeypatch):
    monkeypatch.setitem(workflow_module.WORKFLOWS, "limit", Limit())

    class Live:
        def __init__(self, recorder):
            self.recorder = recorder

        def call(self, name, /, **arguments):
            return self.recorder.call(name, lambda order: 50, **arguments)

    with Recorder("limit", store=store, workflow="limit", workflow_version="1") as recorder:
        Limit().resume({"limit": 10}, Live(recorder), recorder)
    first = store.load(recorder.run.id).events[-1].result
    again = execute(store, recorder.run.id).events[-1].result
    assert first == again == {"yes": False}
