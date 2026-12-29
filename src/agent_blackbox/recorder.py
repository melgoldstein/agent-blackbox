import asyncio
import inspect
import json
import logging
import re
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, TypeVar
from uuid import uuid4

from .schema import BlackboxError, Event, Run
from .store import Store

LOGGER = logging.getLogger(__name__)
T = TypeVar("T")


def _only_text_keys(value: Any) -> bool:
    """JSON turns the key 1 into "1", so a replay would read another answer than the live run."""
    if isinstance(value, dict):
        return all(isinstance(key, str) and _only_text_keys(value[key]) for key in value)
    if isinstance(value, (list, tuple)):
        return all(_only_text_keys(item) for item in value)
    return True


# Secrets with a known shape: provider keys, web tokens, "user:password@" in a URL, private keys.
KNOWN_SECRET = re.compile(
    r"\b(?:sk-|[rs]k_live_|gh[pousr]_|github_pat_|glpat-|AKIA|ASIA|xox[a-z]-|xapp-|AIza)[\w-]{12,}"
    r"|(?<![\w-])eyJ[\w-]+\.[\w-]+\.[\w-]*"
    r"""|(?<=://)[^\s/"']+(?=@)"""
    r"|-----BEGIN[ A-Z]*PRIVATE KEY-----.*?(?:-----END[ A-Z]*PRIVATE KEY-----|\Z)",
    re.DOTALL,
)
BEARER = re.compile(r"\b(bearer\s+)[\w.~+/=-]{8,}", re.IGNORECASE)
# A name and the sign after it, as in: password=  "password":  \"password\":  API key:  ["password"] =
NAME = re.compile(
    r"""(?:(?P<open>(?<!\\)\\*+["'])|(?<![\w.-]))"""
    r"""(?P<name>(?:(?:api|access|private|secret|signing|encryption)[ ])?[\w.-]++)"""
    r"""(?P<close>\\*["'])?[\])*`]*\s*[:=]+>?\s*""",
    re.IGNORECASE,
)
# A text in quotes, also in triple quotes. A quote after a backslash or inside "it's" does not end it.
STRING = re.compile(
    r"""(?P<quote>(?P<one>\\*["'])(?:(?P=one){2})?)(?P<body>(?:(?!(?<!\\)(?P=quote)(?!\w)).)*+)(?:(?P=quote)|\Z)""",
    re.DOTALL,
)
# The secret is only the text in quotes if a comma, a closing bracket or the end of the line follows.
VALUE_ENDS = re.compile(r"\s*(?:[,;}\])]|$)", re.MULTILINE)
URL_VALUE = re.compile(r"""(?:[^\s&"'\\]++|\\++(?!["']))+""")
# The rest of a line. A text in triple quotes in it may go on over several lines.
LINE = re.compile(
    r"""(?:[^\r\n"'\\]++|(?<!\\)(?P<one>\\*+["'])(?P=one){2}.*?(?:(?P=one){3}|\Z)|[^\r\n])*+""",
    re.DOTALL,
)


def _find_value(text: str, name: re.Match) -> tuple[str, int]:
    """The quote sign around the secret after this name, and where the secret ends."""
    start = name.end()
    string = STRING.match(text, start)
    if string and VALUE_ENDS.match(text, string.end()):  # password="..."
        return string["quote"], string.end()
    if text.startswith(("[", "{"), start) and not text.startswith("[REDACTED]", start):
        return "", len(text)
    rest = string.end() if string else start
    if name["open"] and not name["close"]:  # "password: ..."
        end = STRING.match(text, name.start()).end("body")
        if end > start:
            return "", max(end, rest)
    if text[name.start() - 1 : name.start()] in ("?", "&"):  # ?password=...&page=2
        if value := URL_VALUE.match(text, start):
            return "", value.end()
    return "", _end_of_lines(text, name, rest)


def _end_of_lines(text: str, name: re.Match, start: int) -> int:
    """In doubt hide the rest of the line, and the indented lines below if the value may go on there."""
    line = LINE.match(text, start)
    before = text[text.rfind("\n", 0, name.start()) + 1 : name.start()]
    starts_below = "\n" in name[0]
    is_block = line[0].startswith(("|", ">")) or line[0].rstrip().endswith(tuple("|>([{\\"))
    if not starts_below and not is_block:
        return line.end()
    in_list = not before.strip(" \t-")  # as in YAML: "- password: |"
    indent = len(before) if in_list else len(before) - len(before.lstrip())
    below = re.compile(
        rf"(?:\r?\n(?:[ \t]*(?=[\r\n]|\Z)|[ \t]{{{indent + 1},}}[^\r\n]*|[ \t]{{{indent}}}- [^\r\n]*))*+"
    )
    return below.match(text, line.end()).end()


class Redactor:
    def __init__(self, secrets: tuple[str, ...] = (), keys: tuple[str, ...] = ()) -> None:
        # Longest first: if "blue" went first, "blue-whale" would leave "-whale" behind.
        self.secrets = tuple(
            sorted((secret for secret in secrets if secret), key=len, reverse=True)
        )
        self.keys = {key.lower() for key in keys}

    def _hidden(self, key: str) -> bool:
        low = key.lower()
        flat = re.sub(r"[^a-z0-9]", "", low)
        return low in self.keys or flat.endswith(
            (
                "token", "secret", "password", "passwd", "passphrase", "apikey", "privatekey",
                "accesskey", "secretkey", "signingkey", "encryptionkey", "credentials",
                "authorization", "cookie",
            )
        )  # fmt: skip

    def clean(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                self.clean(key): "[REDACTED]" if self._hidden(key) else self.clean(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self.clean(item) for item in value]
        if isinstance(value, str):
            return self._clean_text(value)
        return value

    def _clean_text(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        if text.lstrip().startswith(("{", "[", '"')):
            # Models send tool arguments as JSON inside a string. Clean it like any other data.
            try:
                data = json.loads(text)
                clean = self.clean(data)
                if clean != data:
                    return json.dumps(clean, ensure_ascii=False)
            except (ValueError, RecursionError):
                pass
        text = BEARER.sub(r"\1[REDACTED]", KNOWN_SECRET.sub("[REDACTED]", text))
        parts, done = [], 0
        for name in NAME.finditer(text):
            if name.start() < done or not self._hidden(name["name"].strip("-.")):
                continue
            quote, end = _find_value(text, name)
            if end > name.end():
                parts += [text[done : name.end()], quote, "[REDACTED]", quote]
                done = end
        return "".join(parts) + text[done:]

    def snapshot(self, value: Any) -> Any:
        """A clean copy as plain JSON. Raises an error for a value that JSON would change."""
        if not _only_text_keys(value):
            raise TypeError("a dictionary key is not text, and JSON would change it")
        text = json.dumps(value, allow_nan=False, ensure_ascii=False)
        return self.clean(json.loads(text.encode("utf-8")))


class Recorder:
    def __init__(
        self,
        name: str,
        *,
        store: Store | None = None,
        redactor: Redactor | None = None,
        capture_models: bool = False,
        workflow: str | None = None,
        workflow_version: str | None = None,
        parent_run: str | None = None,
        fork_checkpoint: int | None = None,
        policy: str = "record",
    ) -> None:
        self.store = store or Store()
        self.redactor = redactor or Redactor()
        self.capture_models = capture_models
        self.run = Run(
            id=uuid4().hex,
            name=self.redactor.clean(name),
            parent_run=parent_run,
            fork_checkpoint=fork_checkpoint,
            workflow=workflow,
            workflow_version=workflow_version,
            policy=policy,
            created_at=datetime.now(timezone.utc).isoformat(),
            redaction_keys=sorted(self.redactor.keys),
            own_redactor=type(self.redactor) is not Redactor or bool(self.redactor.secrets),
        )
        self._parent: ContextVar[int | None] = ContextVar(f"parent-{self.run.id}", default=None)
        self._lock = threading.Lock()
        self._sequence = 0
        self._active = False
        self.refusal: BlackboxError | None = None

    def __enter__(self) -> "Recorder":
        if self._active or self._sequence:
            raise BlackboxError("Recorder instances are single-use")
        self._active = True
        self.store.save_run(self.run)
        return self

    def __exit__(self, kind: Any, error: Any, traceback: Any) -> None:
        if error:
            cancelled = isinstance(error, asyncio.CancelledError)
            self.run.status = "cancelled" if cancelled else "error"
        elif self.run.status == "running":
            self.run.status = "ok"
        self._save_end(self.store.save_run, self.run)
        self._active = False

    async def __aenter__(self) -> "Recorder":
        return self.__enter__()

    async def __aexit__(self, kind: Any, error: Any, traceback: Any) -> None:
        self.__exit__(kind, error, traceback)

    def refuse(self, message: str) -> BlackboxError:
        """Keep the first refusal of a replay or fork: an agent may catch the error and go on."""
        self.refusal = self.refusal or BlackboxError(message)
        return self.refusal

    def _only_in_a_first_run(self) -> None:
        if self.run.policy != "record":
            raise self.refuse("Live calls are blocked in replay/fork; use workflow RecordedIO")

    def _save_end(self, save: Callable[..., None], *arguments: Any) -> None:
        """The work is already done. Raising a storage fault here would look like failed work."""
        try:
            save(*arguments)
        except Exception:
            LOGGER.exception("The work finished, but its end was not saved in %s", self.store.path)

    def _store_answer(self, event: Event, answer: Any) -> None:
        """The call is already done. An answer that JSON cannot give back is marked, not raised."""
        try:
            event.result = self.redactor.snapshot(answer)
            usage = event.result.get("usage") if isinstance(event.result, dict) else None
            if event.kind == "model" and isinstance(usage, dict):
                event.usage = {k: v for k, v in usage.items() if type(v) is int} or None
        except Exception as error:
            event.status = "unstored"
            event.error = self.redactor.clean(
                f"The call finished, but its answer was not stored: {type(error).__name__}: {error}"
            )

    def _record(
        self,
        kind: str,
        name: str,
        function: Callable[..., T],
        arguments: dict[str, Any],
        origin: str = "recorded",
    ) -> T:
        with self._event(kind, name, arguments, origin) as event:
            result = function(**arguments)
            if inspect.iscoroutine(result):
                result.close()
                raise BlackboxError(f"{name} is an async function and did not run; use acall")
            self._store_answer(event, result)
            return result

    def _begin(self, kind: str, name: str, arguments: Any, origin: str = "recorded") -> Event:
        if not self._active:
            raise BlackboxError("Use Recorder inside a with or async with block")
        clean_arguments = self.redactor.snapshot(arguments)
        with self._lock:
            self._sequence += 1
            event = Event(
                seq=self._sequence,
                parent=self._parent.get(),
                kind=kind,
                name=self.redactor.clean(name),
                arguments=clean_arguments,
                start_ns=time.time_ns(),
                origin=origin,
            )
            self.store.save_event(self.run.id, event)
        return event

    @contextmanager
    def _event(
        self, kind: str, name: str, arguments: Any = None, origin: str = "recorded"
    ) -> Iterator[Event]:
        event = self._begin(kind, name, arguments, origin)
        token = self._parent.set(event.seq)
        started = time.perf_counter_ns()
        try:
            yield event
            if event.status == "running":
                event.status = "ok"
        except BaseException as error:
            event.status = "cancelled" if isinstance(error, asyncio.CancelledError) else "error"
            event.error = self.redactor.clean(f"{type(error).__name__}: {error}")
            raise
        finally:
            self._parent.reset(token)
            event.duration_ns = time.perf_counter_ns() - started
            self._save_end(self.store.save_event, self.run.id, event)

    def span(self, name: str) -> Any:
        return self._event("span", name)

    def call(self, name: str, function: Callable[..., T], /, **arguments: Any) -> T:
        self._only_in_a_first_run()
        return self._record("tool", name, function, arguments)

    async def acall(
        self, name: str, function: Callable[..., Awaitable[T] | T], /, **arguments: Any
    ) -> T:
        self._only_in_a_first_run()
        with self._event("tool", name, arguments) as event:
            result = function(**arguments)
            if inspect.isawaitable(result):  # a normal function has already finished here
                result = await result
            self._store_answer(event, result)
            return result

    def emit(
        self, kind: str, name: str, result: Any, *, arguments: Any = None, origin: str = "executed"
    ) -> int:
        with self._event(kind, name, arguments, origin) as event:
            event.result = self.redactor.snapshot(result)
            return event.seq

    def model(self, name: str, function: Callable[..., dict], /, **request: Any) -> dict:
        self._only_in_a_first_run()
        if not self.capture_models:
            raise BlackboxError("Model recording requires capture_models=True")
        return self._record("model", name, function, request)
