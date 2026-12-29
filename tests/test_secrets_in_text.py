"""Plant a fake secret in every shape docs/threat-model.md names, then search the raw database files for it."""

import json
import time

import pytest

from agent_blackbox import Recorder, Store
from agent_blackbox.recorder import Redactor

FAKE = "hunter2-Fake-Value"
TEXTS = {
    "json": json.dumps({"user": "ann", "password": FAKE}),
    "json in json": json.dumps({"body": json.dumps({"password": FAKE})}),
    "json with the name twice": f'{{"password": "{FAKE}", "password": 1}}',
    "json list": json.dumps([{"client_secret": FAKE}]),
    "json inside a sentence": f'sent {{"password": "{FAKE}", "user": "ann"}} to the server',
    "escaped json inside a sentence": f'sent {{\\"password\\": \\"{FAKE}\\"}} to the server',
    "cut json": f'{{"user": "ann", "password": "{FAKE}',
    "python dictionary": f"login failed for {{'password': '{FAKE}'}}",
    "python bytes": f"login failed for {{'password': b'{FAKE}'}}",
    "quote inside the value": f'bad config {{"password": "a\\"{FAKE}"}}',
    "list as value": f"bad config {{'token': ['{FAKE}']}}",
    "name = value": f"DB_PASSWORD={FAKE} is wrong",
    "name := value": f"password := {FAKE}",
    "name: value": f"error: password: {FAKE}",
    "spaced name": f"my API key: {FAKE}",
    "url query": f"GET https://shop.example/items?page=2&api_key={FAKE}&sort=up",
    "url user": f"cannot connect to postgres://app:{FAKE}@db.example:5432/shop",
    "url user with @": f"cannot connect to postgres://app:x@{FAKE}@db.example/shop",
    "bearer header": f'curl -H "Authorization: Bearer {FAKE}" https://shop.example',
    "bearer alone": f"sent bearer {FAKE} to the server",
    "basic header": f"Authorization: Basic {FAKE}",
    "cookie header": f"Cookie: theme=dark; sid={FAKE}",
    "github token": f"use ghp_{'a' * 20}{FAKE}",
    "web token": f"use eyJhbGciOi.{FAKE}.sig",
    "private key": f"-----BEGIN RSA PRIVATE KEY-----\n{FAKE}\n-----END RSA PRIVATE KEY-----",
    # Source code and settings files, as a tool that reads files returns them.
    "python with a type": f'api_key: str = "{FAKE}"',
    "python with a longer type": f"api_key: Annotated[str, 'x'] = '{FAKE}'",
    "python index": f'os.environ["DB_PASSWORD"] = "{FAKE}"',
    "python f text": f'password = f"{FAKE}"',
    "python raw text": f"password = r'{FAKE}'",
    "python call": f'password = SecretStr("{FAKE}")',
    "python call over lines": f'password = SecretStr(\n    "{FAKE}"\n)',
    "python brackets over lines": f'if x:\n  password = (\n    "a"\n    "{FAKE}"\n  )',
    "python line goes on": f'password = "a" \\\n    "{FAKE}"',
    "python second choice": f'password = os.getenv("PW") or "{FAKE}"',
    "python two texts": f'password = "a" "{FAKE}"',
    "triple quotes": f'password = """{FAKE}"""',
    "triple quotes over lines": f"password = '''\n{FAKE}\n'''",
    "triple quotes after a type": f'password: str = f"""\n{FAKE}\n"""',
    "escaped triple quotes": rf'cut {{"code": "password = \"\"\"{FAKE}\"\"\"',
    "markdown bold": f"**Password:** {FAKE}",
    "markdown bold name": f"**Password**: {FAKE}",
    "markdown code": f"`password`: {FAKE}",
    "yaml block": f"db:\n  password: |\n    a\n\n    {FAKE}\n  user: ann",
    "yaml folded": f"password: >-\r\n  {FAKE}\r\nuser: ann",
    "yaml block with a tag": f"password: !!str |\n  {FAKE}",
    "yaml block in a list": f"- password: |\n    {FAKE}\n  user: ann",
    "yaml keys below": f"credentials:\n  user: ann\n  aws: {FAKE}",
    "yaml list below": f"credentials:\n- a\n- {FAKE}",
    "several words": f"password: correct horse {FAKE}",
    "value on the next line": f"The password:\n{FAKE}",
    "quote inside the word": f'password: a"{FAKE}',
    "cookie with quotes": f'Cookie: theme="dark"; sid={FAKE}',
    "words inside quotes": f'curl -d "password=a {FAKE}" https://shop.example',
    "apostrophe inside quotes": f"curl -d 'password: it's {FAKE}' https://shop.example",
    "quotes that cross": f"""run "password='a" {FAKE}'""",
    "quotes inside equal quotes": f'error "password="{FAKE}" is wrong"',
    "escaped quote inside escaped json": rf"sent {{\"password\": \"a\\\", {FAKE}\"}}",
    "url after #": f"https://shop.example/#access_token={FAKE}&state=1",
}
# Built from parts, so that a secret scanner does not report this file.
for prefix in (
    "sk-", "sk_live_", "rk_live_", "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_", "glpat-",
    "AKIA", "ASIA", "AIza", "xoxa-", "xoxb-", "xoxc-", "xoxd-", "xoxe-", "xoxp-", "xoxr-", "xoxs-",
    "xapp-",
):  # fmt: skip
    TEXTS[f"key {prefix}"] = f"use {prefix}{'a' * 20}{FAKE} here"
for kind in ("api", "access", "private", "secret", "signing", "encryption"):
    TEXTS[f"{kind} key"] = f"my {kind} key: {FAKE}"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "traces.sqlite")


def saved(store, text):
    folder = store.path.parent
    return any(text.encode() in path.read_bytes() for path in folder.glob(store.path.name + "*"))


@pytest.mark.parametrize("text", TEXTS.values(), ids=TEXTS)
def test_secret_in_text_is_never_written(store, text):
    def fail(**_):
        raise RuntimeError(text)

    with Recorder(text, store=store, capture_models=True) as recorder:
        with recorder.span(text):
            recorder.call("argument", lambda note: 1, note=text)
            recorder.call("answer", lambda: [text])
            recorder.call("key", lambda: {text: 1})
            recorder.model("model", lambda **_: {"arguments": text}, messages=[{"content": text}])
            recorder.emit("checkpoint", "state", {"note": text})
            with pytest.raises(RuntimeError):
                recorder.call("error", fail)
    assert not saved(store, "hunter2") and not saved(store, "Fake-Value")
    assert saved(store, "[REDACTED]")


def test_text_around_a_secret_stays_readable():
    clean = Redactor().clean
    assert clean(TEXTS["json"]) == '{"user": "ann", "password": "[REDACTED]"}'
    assert (
        clean(TEXTS["json inside a sentence"])
        == 'sent {"password": "[REDACTED]", "user": "ann"} to the server'
    )
    assert (
        clean(TEXTS["url query"])
        == "GET https://shop.example/items?page=2&api_key=[REDACTED]&sort=up"
    )
    assert (
        clean(TEXTS["bearer header"]) == 'curl -H "Authorization: [REDACTED]" https://shop.example'
    )
    assert (
        clean(TEXTS["url user"]) == "cannot connect to postgres://[REDACTED]@db.example:5432/shop"
    )


@pytest.mark.parametrize(
    "text, expected",
    [
        ("password: |\n  a\n\n  b\nuser: ann", "password: [REDACTED]\nuser: ann"),
        ("- password: a\n  user: ann", "- password: [REDACTED]\n  user: ann"),
        ("- password: |\n    a\n  user: ann", "- password: [REDACTED]\n  user: ann"),
        ("credentials:\n- a\n- b\nuser: ann", "credentials:\n[REDACTED]\nuser: ann"),
        ("password=a b\nuser=ann", "password=[REDACTED]\nuser=ann"),
        ('connect(password="a", user="ann")', 'connect(password="[REDACTED]", user="ann")'),
        ('os.environ["API_KEY"] = "a"\nx = 1', 'os.environ["API_KEY"] = "[REDACTED]"\nx = 1'),
        (
            "def login(password: str):\n    return check(password)",
            "def login(password: [REDACTED]\n    return check(password)",
        ),
        (
            "if x:\n  if not password:\n    raise Missing\n  return 1",
            "if x:\n  if not password:\n    [REDACTED]\n  return 1",
        ),
    ],
)
def test_only_the_lines_that_belong_to_a_secret_are_hidden(text, expected):
    assert Redactor().clean(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "password =",
        "Reported 0 units for a 20-unit order.",
        '{"max_tokens": 500,   "note": "spacing stays"}',
        "ask for a token at https://shop.example/a@b, then retry: 3 times",
        "KeyError: 'sku'",
        '"just a quoted word"',
        "[not json",
    ],
)
def test_ordinary_text_is_not_changed(text):
    assert Redactor().clean(text) == text


def test_own_names_and_own_secrets_are_hidden_in_text():
    redactor = Redactor(keys=("customer_email",), secrets=("blue", "blue-whale"))
    assert redactor.clean("--customer_email=ann@shop.example") == "--customer_email=[REDACTED]"
    assert redactor.clean("I saw a blue-whale") == "I saw a [REDACTED]"
    assert redactor.clean('{"animal": "bl\\u0075e"}') == '{"animal": "[REDACTED]"}'


@pytest.mark.parametrize(
    "part",
    [
        "a", "a ", "a:", "\\", "'", "://", "eyJ-", "password=", "[", "-----BEGIN ", " ", "\n", "(\n ",
        '"password: a', "'''", "\\'", "?token=a&", "password: |\n", "password: a\n", " password:\n -",
        "|1", "**", "password: '''\n",
    ],
)  # fmt: skip
def test_long_text_is_cleaned_in_reasonable_time(part):
    started = time.perf_counter()
    Redactor().clean("token=" + part * 100_000)
    Redactor().clean(part * 100_000)
    assert time.perf_counter() - started < 20
