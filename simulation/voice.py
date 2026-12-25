"""The words of the people. The meaning is fixed before a model sees it."""

import json

from model_router import StageFallback

from tiller.models import Models
from tiller.schemas import Strict, Text

from .player import Player, Say


def plain(player: Player, say: Say) -> str:
    return say.text


class Worded(Strict):
    text: Text


class ModelVoice:
    """Rewords a line in the person's style. If something that matters gets lost, the plain line goes out."""

    def __init__(self, models: Models):
        self.models, self.people = models, {}

    def __call__(self, player: Player, say: Say) -> str:
        if say.raw:
            return say.text
        who = player.person
        run = self.people.setdefault(who.id, len(self.people) + 1)
        question = [
            {
                "role": "system",
                "content": (
                    f"The user message is JSON with one line that {who.first_name}, {who.role} at {player.team.name},"
                    f" wants to write. Reword that line. Style: {who.style}. Keep its whole meaning: every question,"
                    " fact, number, day and time. Add no question, fact, promise or opinion. At most 60 words, no"
                    ' greeting needed. Answer with one JSON object: {"text": "..."}'
                ),
            },
            {"role": "user", "content": json.dumps({"line": say.text}, ensure_ascii=False)},
        ]
        try:
            answer = self.models.ask("economy", question, Worded, run_id=run, who="market-voice").value.text
        except StageFallback:
            return say.text
        return answer if all(part in answer for part in say.keep) else say.text
