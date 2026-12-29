"""One test for each safeguard whose loss the other tests did not notice."""

import asyncio
import http.client
import json
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files

import pytest

from agent_blackbox import Recorder, Store
from agent_blackbox.schema import BlackboxError
from agent_blackbox.server import make_server
from agent_blackbox.workflow import RecordedIO, demo, execute

KEY = "sk-abcdefghijklmnop"
SECRET = {"password": "hunter2-plain"}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "traces.sqlite")


def saved(store, text):
    folder = store.path.parent
    return any(text.encode() in path.read_bytes() for path in folder.glob(store.path.name + "*"))


def test_token_prefix_is_not_saved(store):
    with Recorder("r", store=store) as recorder:
        recorder.call("t", lambda note: 1, note=f"use {KEY}")
    assert not saved(store, KEY)


def test_tool_answers_are_cleaned(store):
    async def tool():
        return SECRET

    async def record():
        async with Recorder("r", store=store) as recorder:
            assert await recorder.acall("t", tool) == SECRET

    with Recorder("r", store=store) as recorder:
        assert recorder.call("t", lambda: SECRET) == SECRET
    assert not saved(store, SECRET["password"])
    asyncio.run(record())
    assert not saved(store, SECRET["password"])


def test_model_answers_and_checkpoints_are_cleaned(store):
    with Recorder("r", store=store, capture_models=True) as recorder:
        recorder.model("m", lambda **_: {"text": f"use {KEY}"})
        recorder.emit("checkpoint", "c", SECRET)
    assert not saved(store, KEY) and not saved(store, SECRET["password"])


def test_replay_blocks_async_tools_and_models(store):
    touched = []

    async def tool():
        touched.append("tool")

    async def replay():
        async with Recorder("r", store=store, policy="offline") as recorder:
            with pytest.raises(BlackboxError, match="blocked"):
                await recorder.acall("t", tool)

    asyncio.run(replay())
    with Recorder("r", store=store, policy="offline", capture_models=True) as recorder:
        with pytest.raises(BlackboxError, match="blocked"):
            recorder.model("m", lambda **_: touched.append("model") or {})
    assert touched == []


def test_unfinished_run_failed_answer_and_other_adapter_are_refused(store):
    run = demo(store)
    with Recorder("r", store=store, policy="offline") as recorder:
        for change in ({"status": "error"}, {"adapter_version": "2"}):
            event = run.events[2].model_copy(update=change)
            with pytest.raises(BlackboxError):
                RecordedIO(recorder, [event]).call("inventory.lookup", sku="PUMP-042")
    run.status = "error"
    store.save_run(run)
    with pytest.raises(BlackboxError, match="Incomplete"):
        execute(store, run.id)


@pytest.fixture
def server(store):
    instance = make_server(store, 0)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    yield instance
    instance.shutdown()
    instance.server_close()
    thread.join()


def ask(server, method, path, body=None, **headers):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    connection.request(method, path, body, headers)
    response = connection.getresponse()
    return response.status, response.read(), response.headers


def test_listens_on_this_machine_only(store):
    with make_server(store, 0) as instance:
        assert instance.socket.getsockname()[0] == "127.0.0.1"


def test_a_second_server_on_the_same_port_is_refused(store):
    """On Windows both servers ran, and the browser still showed the first one."""
    with make_server(store, 0) as first:
        with pytest.raises(OSError):
            make_server(store, first.server_port).server_close()


def test_the_same_port_can_be_used_again_at_once(store):
    port = 0
    for _ in range(2):
        with make_server(store, port) as instance:
            port = instance.server_port
            thread = threading.Thread(target=instance.serve_forever, daemon=True)
            thread.start()
            assert ask(instance, "GET", "/api/runs")[0] == 200
            instance.shutdown()
            thread.join()


@pytest.mark.parametrize(
    "size, headers, status",
    [
        (2, {"Origin": "https://evil.example"}, 403),
        (2, {"Host": "evil.example"}, 403),
        (2, {"Content-Type": "text/plain"}, 403),
        (70_000, {}, 400),
        (70_000, {"Origin": "https://evil.example"}, 403),
        (0, {"Content-Length": "two"}, 400),
        (0, {"Content-Length": "-2"}, 400),
    ],
)
def test_a_refusal_always_reaches_the_client(server, size, headers, status):
    """The text of a request comes after its headers. A server that has already closed the
    connection by then makes Windows throw the answer away."""
    address = f"127.0.0.1:{server.server_port}"
    default = {"Origin": f"http://{address}", "Content-Type": "application/json"}
    lines = {"Host": address, "Content-Length": size, **default, **headers}
    head = "".join(f"{name}: {value}\r\n" for name, value in lines.items())
    with socket.create_connection(("127.0.0.1", server.server_port), timeout=10) as connection:
        connection.sendall(f"POST /api/demo HTTP/1.0\r\n{head}\r\n".encode())
        time.sleep(0.2)
        connection.sendall(b"1" * size)
        time.sleep(0.2)
        assert connection.recv(4096).split()[1] == str(status).encode()


def test_the_name_localhost_works_too(server):
    host = f"localhost:{server.server_port}"
    headers = {"Host": host, "Origin": f"http://{host}", "Content-Type": "application/json"}
    assert ask(server, "GET", "/api/runs", Host=host)[0] == 200
    assert ask(server, "POST", "/api/demo", "{}", **headers)[0] == 200


def test_foreign_host_is_refused(server):
    assert ask(server, "GET", "/api/runs", Host="evil.example")[0] == 403


def test_request_that_is_not_json_is_refused(server):
    origin = f"http://127.0.0.1:{server.server_port}"
    headers = {"Origin": origin, "Content-Type": "text/plain"}
    assert ask(server, "POST", "/api/demo", "{}", **headers)[0] == 403


def test_huge_request_is_refused(server):
    origin = f"http://127.0.0.1:{server.server_port}"
    body = json.dumps("x" * 70_000)
    headers = {"Origin": origin, "Content-Type": "application/json"}
    assert ask(server, "POST", "/api/demo", body, **headers)[0] == 400


def test_page_runs_only_its_own_scripts(server):
    policy = ask(server, "GET", "/")[2]["Content-Security-Policy"]
    assert "script-src 'self'" in policy or "default-src 'self'" in policy


def test_page_never_writes_recorded_text_as_html():
    script = files("agent_blackbox").joinpath("web", "app.js").read_text(encoding="utf-8")
    writes_html = (
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write"
        r"|createContextualFragment|setHTML|DOMParser|srcdoc"
    )
    assert not re.search(writes_html, script)


def test_message_stays_in_view_on_a_long_page():
    style = files("agent_blackbox").joinpath("web", "style.css").read_text(encoding="utf-8")
    message = re.search(r"#notice:not\(:empty\)\{([^}]*)\}", style)
    assert message and "position:sticky" in message[1] and "top:0" in message[1]


def test_event_numbers_stay_unique_when_threads_meet(store):
    class Slow(Recorder):
        """Gives the other threads time between reading a number and writing the next one."""

        @property
        def _sequence(self):
            time.sleep(0.01)
            return self._number

        @_sequence.setter
        def _sequence(self, number):
            self._number = number

    with Slow("r", store=store) as recorder:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda number: recorder.call("t", lambda: number), range(12)))
    events = store.load(recorder.run.id).events
    assert sorted(event.result for event in events) == list(range(12))
