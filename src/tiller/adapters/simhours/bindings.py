"""Which tool of the market's world does what. Each world names its own tools, so the names live in
config/simhours.yaml.

They are checked against the world's own tool list before any agent works. What is not bound waits; nothing is guessed.
"""

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field

from ...schemas import Strict

ACTIONS = ("send_message", "book_call")
READS = {"free_slots": {"id", "starts"}, "public_facts": {"text"}}
EVENTS = {
    "message_received": {"sender", "subject", "body"},
    "prospect_added": {"id", "company", "company_name", "first_name", "role", "email"},
}


class Call(Strict):
    tool: str
    args: dict[str, Any] = {}
    """"$to" is the action's field `to`, "$key" the intent key. Anything else is passed as it is."""


class ActionBinding(Call):
    receipt: str = Field(description="Where the answer holds the id of what was done, such as message.id")
    repeats_are_safe: bool = False
    """True when the world treats a second call with the same key as the first. Then an unclear send can be repeated."""


class ReadBinding(Call):
    rows: str = ""
    fields: dict[str, str]


class EventBinding(Strict):
    kind: Literal["message_received", "prospect_added"]
    fields: dict[str, str]


class Bindings(Strict):
    actions: dict[str, ActionBinding] = {}
    reads: dict[str, ReadBinding] = {}
    events: dict[str, EventBinding] = {}
    world: Literal["", "market-week"] = ""
    """A world with an adapter of its own, which knows the tools. Then nothing is bound by hand."""
    seller: str = ""
    """The folder in sellers/ of the company that Tiller sells for in this world."""

    def problems(self, tools: list[dict]) -> list[str]:
        """What stands between these bindings and this world. Empty when agents may start."""
        offered = {tool["name"]: tool.get("inputSchema") or {} for tool in tools}
        found = [f"action {name} is not bound" for name in ACTIONS if name not in self.actions]
        found += [f"read {name} is not bound" for name in READS if name not in self.reads]
        if not any(event.kind == "message_received" for event in self.events.values()):
            found.append("no event is bound to message_received")
        for name, call in {**self.actions, **self.reads}.items():
            if call.tool not in offered:
                found.append(f"{name}: the world has no tool {call.tool}")
                continue
            schema = offered[call.tool]
            missing = set(schema.get("required", [])) - set(call.args)
            unknown = set(call.args) - set(schema.get("properties", {}))
            found += [f"{name}: {call.tool} needs {arg}" for arg in sorted(missing)]
            found += [f"{name}: {call.tool} takes no {arg}" for arg in sorted(unknown)]
        for name, action in self.actions.items():
            if "$key" not in action.args.values():
                found.append(f"{name}: no argument carries $key, so a repeat could act twice")
        for name, needed in READS.items():
            if name in self.reads and (missing := needed - set(self.reads[name].fields)):
                found.append(f"{name}: no field for {', '.join(sorted(missing))}")
        for name, event in self.events.items():
            if missing := EVENTS[event.kind] - set(event.fields):
                found.append(f"event {name}: no field for {', '.join(sorted(missing))}")
        return found


def read_bindings(path: Path) -> Bindings:
    return Bindings.model_validate(yaml.safe_load(path.read_text()) or {})


def fill(args: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    return {
        name: values[value[1:]] if isinstance(value, str) and value.startswith("$") else value
        for name, value in args.items()
    }


def pick(answer: Any, path: str) -> Any:
    """The value at a dotted path. Raises LookupError when it is not there."""
    for part in filter(None, path.split(".")):
        if not isinstance(answer, dict) or part not in answer:
            raise LookupError(f"no {path} in the answer")
        answer = answer[part]
    return answer
