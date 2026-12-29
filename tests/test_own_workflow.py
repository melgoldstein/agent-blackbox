"""The command line must be able to replay and fork a workflow from the user's own file."""

import json
import subprocess
import sys
from urllib.request import Request, urlopen

import pytest

OWN = """
from agent_blackbox import Recorder, Store

class Adder:
    name, version = "adder", "1"

    def initial_state(self):
        return {"start": 1}

    def resume(self, state, io, recorder):
        recorder.emit("checkpoint", "start", state)
        recorder.emit("decision", "sum", state["start"] + io.call("read", index=0))

class Live:
    def call(self, name, /, **arguments):
        return recorder.call(name, lambda index: 4, **arguments)

if __name__ == "__main__":
    with Recorder("adder", store=Store("own.sqlite"), workflow="adder", workflow_version="1") as recorder:
        Adder().resume({"start": 1}, Live(), recorder)
    print(recorder.run.id)
"""

# An agent loop. "live" names the model function, but not the tool that writes a line to a file.
BUYER = """
from pathlib import Path
from agent_blackbox import Recorder, Store

def planner(messages):
    last = messages[-1]
    if last == "We need 20 pumps.":
        return {"tool": "stock.lookup", "arguments": {}}
    if "available" in last and last["available"] < 20:
        return {"tool": "order.create", "arguments": {"units": 20 - last["available"]}}
    return {"answer": "use the stock" if "available" in last else "ordered"}

def create_order(units):
    with Path("orders.txt").open("a") as file:
        file.write(f"{units}\\n")
    return {"order": 1}

class Buyer:
    name, version = "buyer", "1"
    live = {"planner": planner}

    def initial_state(self):
        return {"messages": ["We need 20 pumps."]}

    def resume(self, state, io, recorder):
        recorder.emit("checkpoint", "start", state)
        messages = state["messages"]
        while "answer" not in (reply := io.call("planner", messages=messages)):
            messages = [*messages, reply, io.call(reply["tool"], **reply["arguments"])]
        recorder.emit("decision", "plan", reply["answer"])

class NeedsArgument(Buyer):
    def __init__(self, size):
        self.size = size

class NoName:
    pass

class Live:
    def call(self, name, /, **arguments):
        if name == "planner":
            return recorder.model(name, planner, **arguments)
        tools = {"stock.lookup": lambda: {"available": 0}, "order.create": create_order}
        return recorder.call(name, tools[name], **arguments)

if __name__ == "__main__":
    store = Store("own.sqlite")
    with Recorder(
        "buyer", store=store, workflow="buyer", workflow_version="1", capture_models=True
    ) as recorder:
        Buyer().resume(Buyer().initial_state(), Live(), recorder)
    print(recorder.run.id)
"""


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "my_agent.py").write_text(OWN, encoding="utf-8")
    (tmp_path / "my_buyer.py").write_text(BUYER, encoding="utf-8")
    (tmp_path / "answer.json").write_text("10", encoding="utf-8")
    return tmp_path


def run(folder, *command):
    # -I: like the installed "blackbox" program, Python does not look in the current folder itself.
    return subprocess.run(
        [sys.executable, *command], cwd=folder, capture_output=True, text=True, timeout=60
    )


def test_replay_and_fork_of_an_own_workflow(folder):
    run_id = run(folder, "my_agent.py").stdout.strip()
    blackbox = ["-I", "-m", "agent_blackbox.cli", "--db", "own.sqlite"]
    own = ["--workflow", "my_agent:Adder"]

    unknown = run(folder, *blackbox, "replay", run_id)
    assert unknown.returncode == 2 and "--workflow module:Class" in unknown.stderr

    replay = run(folder, *blackbox, "replay", run_id, "--check", *own)
    assert replay.returncode == 0, replay.stderr
    assert json.loads(replay.stdout)["events"][-1]["result"] == 5

    fork = run(
        folder, *blackbox, "fork", run_id, "--replace-event", "2", "--response", "answer.json", *own
    )
    assert json.loads(fork.stdout)["events"][-1]["result"] == 11


def outcome(run):
    return run["status"], run["events"][-1]["result"]


def test_fork_of_an_own_agent_loop_uses_the_functions_named_in_the_class(folder):
    run_id = run(folder, "my_buyer.py").stdout.strip()

    def fork(available):
        (folder / "answer.json").write_text(json.dumps({"available": available}), encoding="utf-8")
        command = ["fork", run_id, "--replace-event", "3", "--response", "answer.json"]
        blackbox = ["-I", "-m", "agent_blackbox.cli", "--db", "own.sqlite"]
        return run(folder, *blackbox, *command, "--workflow", "my_buyer:Buyer")

    enough = fork(24)
    assert enough.returncode == 0, enough.stderr
    assert outcome(json.loads(enough.stdout)) == ("ok", "use the stock")
    too_few = fork(5)
    assert too_few.returncode == 2 and "Blocked" in too_few.stderr
    assert (folder / "orders.txt").read_text().split() == ["20"]


def test_web_page_server_replays_and_forks_an_own_agent_loop(folder):
    run_id = run(folder, "my_buyer.py").stdout.strip()
    command = ["--db", "own.sqlite", "serve", "--port", "0", "--workflow", "my_buyer:Buyer"]
    server = subprocess.Popen(
        [sys.executable, "-I", "-m", "agent_blackbox.cli", *command],
        cwd=folder,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        line = server.stderr.readline()
        assert "ready at http" in line, line + server.stderr.read()
        origin = line.split("ready at ")[1].split()[0]

        def ask(path, body):
            headers = {"Content-Type": "application/json", "Origin": origin}
            request = Request(origin + path, json.dumps(body).encode(), headers=headers)
            with urlopen(request, timeout=60) as response:
                return outcome(json.load(response))

        assert ask("/api/replay", {"run_id": run_id}) == ("ok", "ordered")
        change = {"run_id": run_id, "event": 3, "response": {"available": 24}}
        assert ask("/api/fork", change) == ("ok", "use the stock")
    finally:
        server.terminate()
        server.communicate()
    assert (folder / "orders.txt").read_text().split() == ["20"]


@pytest.mark.parametrize(
    "code, reason",
    [
        (
            "from my_agent import *\nclass Adder(Adder):\n    def resume(self, *_): {}['units']",
            "KeyError",
        ),
        (
            "from my_agent import *\nclass Adder(Adder):\n    def resume(self, *_): None + 1",
            "TypeError",
        ),
        ("from my_agent import *\nclass Adder(Adder)", "SyntaxError"),
        ("from my_agent import *\nAder", "NameError"),
        ("import sys\nsys.exit(0)", "SystemExit"),
        ("import sys\nsys.exit(1)", "SystemExit"),
    ],
)
def test_code_that_crashes_is_not_another_decision(folder, code, reason):
    """Exit code 1 means another decision. A crash must end with 2 and show where it happened."""
    run_id = run(folder, "my_agent.py").stdout.strip()
    (folder / "broken.py").write_text(code, encoding="utf-8")
    command = ["--db", "own.sqlite", "replay", run_id, "--check", "--workflow", "broken:Adder"]
    result = run(folder, "-I", "-m", "agent_blackbox.cli", *command)
    assert result.returncode == 2, result.stderr
    assert result.stderr.splitlines()[-1].startswith(f"blackbox: {reason}")
    assert "broken.py" in result.stderr


def test_a_file_that_is_no_database_gives_a_short_error(folder):
    result = run(
        folder, "-m", "agent_blackbox.cli", "--db", "my_agent.py", "replay", "x", "--check"
    )
    assert result.returncode == 2
    assert "not a database" in result.stderr and "Traceback" not in result.stderr


@pytest.mark.parametrize(
    "name",
    [
        "my_agent",
        "my_agent:Nothing",
        "no_such_module:Adder",
        ":Adder",
        "my_buyer:NeedsArgument",
        "my_buyer:NoName",
        "my_buyer:planner",
    ],
)
def test_wrong_workflow_name_gives_a_clear_error(folder, name):
    result = run(folder, "-I", "-m", "agent_blackbox.cli", "replay", "x", "--workflow", name)
    assert result.returncode == 2
    assert "module:Class" in result.stderr and "Traceback" not in result.stderr
