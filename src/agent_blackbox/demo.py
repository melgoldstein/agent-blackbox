"""The main demo: a small buying agent. A fixed script stands in for the model."""

from typing import Any

from .recorder import Recorder
from .schema import BlackboxError, Run
from .store import Store

SKU, NEEDED = "PUMP-042", 20


def scripted_model(messages: list[dict]) -> dict:
    """Like a model, it reads the messages and asks for a tool or gives its answer."""
    last = messages[-1]
    if last["role"] == "user":
        return {"tool": "stock.lookup", "arguments": {"sku": SKU}}
    content = last["content"]
    if last["tool"] == "order.create":
        return {"answer": f"I ordered {content['units']} units."}
    if not isinstance(content, dict) or type(content.get("available")) is not int:
        raise BlackboxError("The stock answer needs a whole number in 'available'")
    if content["available"] < NEEDED:
        missing = NEEDED - content["available"]
        return {"tool": "order.create", "arguments": {"sku": SKU, "units": missing}}
    return {"answer": f"{content['available']} units are in stock. No order is needed."}


# Two pretend tools: the first only reads, the second would change something.
TOOLS = {
    "stock.lookup": lambda sku: {"sku": sku, "available": 0, "age_hours": 48},
    "order.create": lambda sku, units: {"order": "PO-1", "sku": sku, "units": units},
}


class BuyingAgent:
    name = "buying-agent"
    version = "1"
    # What a fork may run after the change. order.create is left out, so a fork never orders.
    live = {"model": scripted_model}

    def initial_state(self) -> dict:
        task = f"We need {NEEDED} units of {SKU}. Order only what is missing."
        return {"messages": [{"role": "user", "content": task}]}

    def resume(self, state: dict, io: Any, recorder: Recorder) -> None:
        recorder.emit("checkpoint", "start", state)
        messages, ordered = state["messages"], 0
        for _ in range(5):
            reply = io.call("model", messages=messages)
            if "answer" in reply:
                decision = {"units_ordered": ordered, "answer": reply["answer"]}
                recorder.emit("decision", "supply-plan", decision)
                return
            tool = reply["tool"]
            content = io.call(tool, **reply["arguments"])
            if tool == "order.create":
                ordered += content["units"]
            messages = [
                *messages,
                {"role": "assistant", **reply},
                {"role": "tool", "tool": tool, "content": content},
            ]
        raise BlackboxError("The agent gave no answer after 5 model calls")


class FirstRun:
    """The first run calls the real functions and records them. A replay uses RecordedIO instead."""

    def __init__(self, recorder: Recorder) -> None:
        self.recorder = recorder

    def call(self, name: str, /, **arguments: Any) -> Any:
        if name == "model":
            return self.recorder.model(name, scripted_model, **arguments)
        return self.recorder.call(name, TOOLS[name], **arguments)


def demo(store: Store) -> Run:
    agent = BuyingAgent()
    with Recorder(
        agent.name,
        store=store,
        workflow=agent.name,
        workflow_version=agent.version,
        capture_models=True,
    ) as recorder:
        agent.resume(agent.initial_state(), FirstRun(recorder), recorder)
    return store.load(recorder.run.id)
