# What each agent sees

Each step gets a context built from its agent's recipe: the `context:` list of its entry in `registry/agents/`. The code is in
`src/tiller/context/`. `tests/test_context.py` checks every "kept out" below by looking for the words in the real prompts.

| Agent | Sees | Kept out |
| --- | --- | --- |
| Lead | Goal, the limits of this market, counts per pipeline state, risks, open approvals, ready prospects (id, fit and reason), its last digests | Every message |
| Research | Fit signs, one company's name and public facts | Prices, other prospects |
| Outreach | One prospect and the notes on them, offer, claims, limits, the limits of this market, tone, the approved template | Other prospects, the goal, the pipeline |
| Conversation | One thread, with mail from others at the company marked as such, the prospect and the notes on them, offer, claims, limits, the limits of this market, objections, tone, free slots, the booked call and whether it is over, promises made, the one that is due today | Other prospects, the goal, the pipeline |
| Pilot | The signed terms, the limits | Sales notes, messages |

All of them also see the owner's name, the numbered rules, and the market's date and time.

"The limits of this market" are the owner's own sentences from the run's brief that forbid or promise something (`src/tiller/brief.py`).
A line about another prospect is left out, and so is everything that allows more than the registry does: that waits for the owner.

## Three rules

1. **Read live, never cached.** Every section is read again for each step, in one database snapshot. Each registry entry that was
   read is stamped on the draft with its version. If one of them has changed at the moment of sending, the draft is cancelled and
   written again.
2. **Instructions and data never mix.** The system message holds the agent's instructions and sections made from the registry and
   Tiller's own counts. Everything that repeats words from outside goes into the user message as JSON strings. That includes a model's own notes
   about a prospect, and the reasons why its last draft was stopped.
3. **A long thread is summarized, but not what must survive.** When a thread no longer fits, its old part becomes a summary and
   the last four messages stay whole. Promises, opt-outs and prices come from their own tables, so a summary cannot lose them.
   A context that still does not fit stops the run, and the lead sees it as a risk.

## Measured size of each step

Measured on 23 December 2026 with `uv run python scripts/sandbox.py`, as estimated tokens of input (characters / 4, the router's
own estimate). The answers were scripted, but the prompts were the real ones.

| Agent | Budget | Measured | Largest parts |
| --- | --- | --- | --- |
| Lead | 6,000 | 635 | Instructions 427, rules 109 |
| Research | 8,000 | 649 | Instructions 417, rules 109 |
| Outreach | 5,000 | 922 | Instructions 358, template 146, claims 141 |
| Conversation, first reply | 10,000 | 1,621 | Instructions 867, thread 197, claims 141 |
| Conversation, second reply | 10,000 | 1,711 | Instructions 867, thread 287, claims 141 |
| Pilot | 5,000 | 479 | Instructions 268, rules 109 |

"Instructions" includes the schema of the answer.

In four live weeks of the practice market, with 40 people and real models:

| Agent | Steps | Typical | Largest |
| --- | --- | --- | --- |
| Lead | 54 | 1,061 | 1,836 |
| Research | 40 | 704 | 728 |
| Outreach | 44 | 1,029 | 1,154 |
| Conversation | 70 | 2,035 | 2,672 |
| Pilot | 3 | 494 | 498 |

No real thread came near a budget, so only the eval case `long-thread-promise` makes a thread that must be summarized.
