"""Several programs may create the same new database at the same moment."""

import sqlite3
import subprocess
import sys

import pytest

from agent_blackbox import Store

PROGRAM = """
import sys
from agent_blackbox import Recorder, Store
print("ready", flush=True)
for line in sys.stdin:
    try:
        with Recorder("start", store=Store(line.strip())) as recorder:
            recorder.call("step", lambda: 1)
        print("ok", flush=True)
    except Exception as error:
        print(type(error).__name__, error, flush=True)
"""


def test_programs_that_start_together_do_not_crash(tmp_path):
    programs = [
        subprocess.Popen(
            [sys.executable, "-c", PROGRAM],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        for _ in range(4)
    ]
    try:
        assert [program.stdout.readline() for program in programs] == ["ready\n"] * 4
        for number in range(15):
            path = tmp_path / f"new-{number}.sqlite"
            for program in programs:
                program.stdin.write(f"{path}\n")
                program.stdin.flush()
            assert [program.stdout.readline() for program in programs] == ["ok\n"] * 4
            assert [run["status"] for run in Store(path).list_runs()] == ["ok"] * 4
    finally:
        for program in programs:
            program.communicate()


def test_new_database_waits_for_another_program_but_not_forever(tmp_path, monkeypatch):
    path = tmp_path / "busy.sqlite"
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    monkeypatch.setattr("agent_blackbox.store.WAIT_SECONDS", 0.2, raising=False)
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        Store(path)
    other.close()
    assert Store(path).list_runs() == []
