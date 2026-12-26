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

Tokens are estimated as characters / 4, the router's own estimate. The answers were scripted, but the prompts are the real ones.

<!-- figures:prompt_sizes -->
| No. | Agent | Moment | Tokens | Budget | Largest parts |
| --- | --- | --- | --- | --- | --- |
| 1 | Research | one prospect | 740 | 8,000 | instructions 492, rules 109, company facts 65 |
| 2 | Lead | one prospect | 720 | 6,000 | instructions 499, rules 109, goal 42 |
| 3 | Outreach | one prospect | 994 | 5,000 | instructions 417, first template 146, claims 141 |
| 5 | Conversation | one prospect | 1,992 | 10,000 | instructions 1,228, thread 190, claims 141 |
| 7 | Lead | one prospect | 708 | 6,000 | instructions 499, rules 109, goal 42 |
| 8 | Pilot | one prospect | 497 | 5,000 | instructions 289, rules 109, limits 58 |
| 9 | Conversation | a mail that gives orders | 2,074 | 10,000 | instructions 1,228, thread 255, claims 141 |
| 11 | Conversation | the price has changed | 2,119 | 10,000 | instructions 1,228, thread 300, claims 141 |
| 14 | Conversation | a long thread | 3,928 | 10,000 | thread 2,091, instructions 1,228, claims 141 |

The prompts, word for word: [prompts.md](traces/context/prompts.md).
<!-- end -->

"Instructions" includes the schema of the answer. Number 9 is a mail that gives orders: its words arrive inside a JSON string, and the system message
has not changed. In the last one, the thread had been summarized, and the promise is still there, from its own table.

## In real runs

<!-- figures:live_prompt_sizes -->
Four weeks of the practice market with real models, [20261226T0424-live-4](traces/practice/20261226T0424-live-4/result.json):

| Agent | Steps | Typical tokens | Largest |
| --- | ---: | ---: | ---: |
| Conversation | 70 | 2,396 | 3,193 |
| Lead | 50 | 1,084 | 1,652 |
| Outreach | 43 | 1,072 | 1,124 |
| Pilot | 3 | 507 | 509 |
| Research | 40 | 715 | 739 |

The 5 graded Market Weeks, [market-week](traces/market-week). There the first letters are fixed text and the owner's list replaces research, so only two agents ask a model:

| Agent | Steps | Typical tokens | Largest |
| --- | ---: | ---: | ---: |
| Conversation | 88 | 2,988 to 3,114 | 3,459 |
| Lead | 40 | 1,148 to 1,189 | 1,299 |
<!-- end -->

No thread of these runs came near a budget. Only the eval case `long-thread-promise` and the prompt above make a thread that must be summarized.
Each step of a run also records which notes and messages it saw, the size of each section, and the versions of the price and the rules: the `context`
column in [trace.jsonl](traces/market-week/graded-5/trace.jsonl).

## Why each agent sees so little

The other way was tried: one agent that sees everything. Its prompts were about five times as long, it cost more, and it picked people who were not
ready ([the comparison](ARCHITECTURE.md#five-agents-or-one)). What the split costs: the pilot agent does not know what was said in the thread, so a
promise that the signed terms leave out does not reach it.
