"""One test for each safeguard that a search of the code found and whose loss no test noticed."""

import sqlite3

import pytest

from agent_blackbox import Recorder, Store
from agent_blackbox.schema import BlackboxError
from agent_blackbox.workflow import demo, execute

KEY = "sk-abcdefghijklmnop"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "traces.sqlite")


def test_secrets_in_names_are_cleaned(store):
    with Recorder(f"run {KEY}", store=store) as recorder:
        recorder.call("step", lambda: 1)
    assert KEY not in store.load(recorder.run.id).name
    with Recorder("run", store=store) as recorder:
        recorder.call(f"step {KEY}", lambda: 1)
    assert KEY not in store.load(recorder.run.id).events[0].name


def test_database_of_another_version_is_refused(tmp_path):
    connection = sqlite3.connect(tmp_path / "other.sqlite")
    connection.execute("PRAGMA user_version=99")
    connection.commit()
    connection.close()
    with pytest.raises(BlackboxError, match="database schema"):
        Store(tmp_path / "other.sqlite")


def test_answer_for_another_part_and_edited_checkpoint_are_refused(store):
    run = demo(store)
    answer = {"sku": "PUMP-042", "available": 24, "age_hours": 0}
    with pytest.raises(BlackboxError, match="SKU"):
        execute(store, run.id, (3, {**answer, "sku": "OTHER-1"}))
    checkpoint = run.events[1]
    checkpoint.result["required"] = 1
    store.save_event(run.id, checkpoint)
    with pytest.raises(BlackboxError, match="checkpoint"):
        execute(store, run.id, (3, answer))
