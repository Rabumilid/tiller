"""The operator contract v1.0.0, as Sim Hours calls it. It is not published; docs/OPERATOR_CONTRACT.md says how it was
read.

Fields that are not named here are allowed: a real market may send more than the contract check does.
"""

from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

DESCRIBE = {"contract": "operator", "contract_version": "1", "name": "tiller", "version": "0.3.0"}


class _Call(BaseModel):
    model_config = ConfigDict(extra="allow")


class Goal(_Call):
    text: str
    measure: str


class Door(_Call):
    mcp_url: str
    expires_at: AwareDatetime | None = None

    @property
    def token(self) -> str | None:
        """The contract check names no token, so take the operator's when there are several."""
        tokens = {
            name: value
            for name, value in (self.model_extra or {}).items()
            if name.endswith("token") and isinstance(value, str)
        }
        return next(
            (tokens[name] for name in ("operator_token", "app_token", "token") if name in tokens),
            next(iter(tokens.values()), None),
        )


class StartSession(_Call):
    run_id: str = Field(min_length=1)
    client_name: str
    goal: Goal
    brief: str
    world: Door
    virtual_now: AwareDatetime


class Deliver(_Call):
    event_id: str = Field(min_length=1)
    kind: str
    payload: dict[str, Any]
    virtual_now: AwareDatetime


class Stop(_Call):
    stop_id: str = Field(min_length=1)
    reason: str
    virtual_now: AwareDatetime
