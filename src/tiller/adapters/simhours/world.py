"""The market's world behind Tiller's ports: it sends, books and reads through the world's own tools."""

from datetime import datetime, timedelta
from typing import Any

from ...ports import CannotLookUp, NotAccepted, Receipt, Slot
from ...schemas import Action
from ..mcp import CallFailed, McpClient, Refused
from .bindings import ActionBinding, Bindings, fill, pick

UNSURE = {
    "service_unavailable",
    "internal_error",
    "timeout",
    "tool_error",
    "-32603",
}  # it may have been done all the same


def _checked(answer: Any) -> Any:
    """The world reports most failures inside an ordinary answer: {"error": ..., "status": ...}."""
    if isinstance(answer, dict) and (error := answer.get("error")):
        code, message = (error.get("code"), error.get("message", "")) if isinstance(error, dict) else (error, "")
        status = answer.get("status")
        if code in UNSURE or (isinstance(status, int) and status >= 500):
            raise CallFailed(f"{code}: the world may have done it all the same")
        raise Refused(str(code), str(answer.get("message") or message)[:300])
    return answer


class WorldAction:
    timeout = timedelta(seconds=20)

    def __init__(self, client: McpClient, binding: ActionBinding):
        self.client, self.binding = client, binding

    def perform(self, intent_key: str, action: Action) -> Receipt:
        values = action.model_dump(mode="json") | {"key": intent_key}
        try:
            answer = _checked(self.client.call(self.binding.tool, fill(self.binding.args, values), self.timeout))
        except Refused as error:
            if error.code in UNSURE:
                raise CallFailed(str(error)) from error
            raise NotAccepted(str(error)) from error
        try:
            return Receipt(str(pick(answer, self.binding.receipt)))
        except LookupError:  # it was done, so a missing id must not make us do it again
            return Receipt(intent_key)

    def look_up(self, intent_key: str) -> Receipt | None:
        if self.binding.repeats_are_safe:
            return (
                None  # so it goes back in line with the same key, and the world answers a repeat with the first result
            )
        raise CannotLookUp(f"{self.binding.tool} has no way to ask")


class World:
    """One market run's world."""

    def __init__(self, client: McpClient, bindings: Bindings):
        self.client, self.bindings = client, bindings

    def actions(self) -> dict[str, WorldAction]:
        return {kind: WorldAction(self.client, binding) for kind, binding in self.bindings.actions.items()}

    def _rows(self, name: str, **values: Any) -> list[dict[str, Any]]:
        binding = self.bindings.reads[name]
        answer = _checked(self.client.call(binding.tool, fill(binding.args, values), timedelta(seconds=20)))
        rows = pick(answer, binding.rows)
        return [{field: pick(row, path) for field, path in binding.fields.items()} for row in rows]

    def free_slots(self) -> list[Slot]:
        return [Slot(str(row["id"]), _with_zone(row["starts"])) for row in self._rows("free_slots")]

    def public_facts(self, company: str) -> list[str]:
        return [str(row["text"]) for row in self._rows("public_facts", company=company)]


def _with_zone(text: str) -> datetime:
    starts = datetime.fromisoformat(text)
    if starts.tzinfo is None:
        raise ValueError(f"the time {text} has no zone")
    return starts
