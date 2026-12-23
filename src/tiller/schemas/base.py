import hashlib
import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

# Ids never contain ":" or "/", because intent keys and version stamps are built from them.
Id = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_.-]*$")]
Version = Annotated[str, StringConstraints(pattern=r"^\d+\.\d+\.\d+$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Strict(BaseModel):
    """An unknown field is an error, not something to ignore."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def content_hash(model: BaseModel) -> str:
    data = json.dumps(model.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()
