from .conversation import Conversation
from .lead import Lead
from .outreach import Outreach
from .pilot import Pilot
from .program import AgentProgram, Office
from .research import Research

AGENTS: tuple[type[AgentProgram], ...] = (Lead, Research, Outreach, Conversation, Pilot)

__all__ = ["AGENTS", "AgentProgram", "Office"]
