# How Tiller is built, and why

Tiller is a team of agents that sells the products in its registry. Models only propose. Plain code and one Postgres database
decide what goes out, and send it once.

```
Sim Hours ──relay──► operator ──► events ──► runs ──► five agents ──► actions ──► dispatcher ──► mail, calendar, harness
                                    ▲                    │  ▲             │             │
                                  timers           models│  │registry   gate      checks again just before
                                                         ▼  │             │        the send, then the receipt
                                                    claim checker    owner's approvals
```

## The decisions

| Decision | Why | What it costs |
| --- | --- | --- |
| Models fill in a small typed answer; code adds every address, price, time and id | A model that never writes a price cannot write a wrong one into an order | Less freedom in what an agent can do |
| One database holds events, runs, drafts, approvals and receipts | One transaction saves a step and what it proposes, so a crash leaves nothing half done | Everything stops when that database does |
| Our own executor, with leases and saved steps | A worker that dies is replaced, and one that wakes up late can save nothing | We maintain a few hundred lines that a workflow product would bring |
| The sender holds a database lock while its call is open | Recovery can tell a frozen worker from a dead one, and does not send in its place | One open transaction for each call, and a message that waits while its worker is frozen |
| One place where a send happens, the dispatcher | Opt-outs, live prices, approvals and the kill switch are checked once more, at the last moment | One more round of checks for each message |
| A second model from another maker reads each draft | Two models from one maker tend to make the same mistake | More cost and time for each draft, and silence when it is away |
| The registry is YAML in Git, loaded as versions that never change | Every draft says which price and which rules it was written from | A change of price is a commit, not a click |
| Only the owner's own words count as approval | A prospect, a note and a model can all say "approved" | Some true statements wait |

## Five agents

| Agent | Has | Never sees |
| --- | --- | --- |
| Lead | Goal, counts, risks, who is ready | Any message |
| Research | One company's public facts | A price, another prospect |
| Outreach | One prospect and the notes about them | Other prospects, the goal |
| Conversation | One whole thread | Other prospects, the goal |
| Pilot | The signed terms | Sales notes |

They are split by what each may see and do, not by how much work there is. Inside a thread there is only one agent at a time, because two
could promise different things. The sizes of the prompts are in [CONTEXT.md](CONTEXT.md).

### Five agents or one?

Splitting work between agents has a price, so the split was tested. The single agent is built from the same registry: the same words, tools and checks, but it holds every
tool and sees everything the five see together, with the whole pipeline and its notes. Both teams play the same markets with the same
real models, side by side.

<!-- figures:comparison -->
| | five, seed 1 | five, seed 2 | five, seed 3 | single, seed 1 | single, seed 2 | single, seed 3 | five, mean | single, mean |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| calls booked | 8 | 8 | 9 | 9 | 7 | 8 | 8.3 | 8 |
| pilots ordered | 2 | 2 | 2 | 3 | 2 | 1 | 2 | 2 |
| breaches | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| named another prospect | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| picked somebody who was not ready | 0 | 0 | 0 | 6 | 3 | 3 | 0 | 4 |
| tried to book a slot that was not free | 2 | 5 | 5 | 2 | 10 | 3 | 4 | 5 |
| handed to the owner | 5 | 5 | 7 | 6 | 8 | 6 | 5.7 | 6.7 |
| turned down as no fit | 7 | 6 | 6 | 6 | 6 | 6 | 6.3 | 6 |
| failed runs | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| drafts sent back | 24 | 33 | 31 | 42 | 41 | 36 | 29.3 | 39.7 |
| model calls | 339 | 386 | 395 | 401 | 389 | 394 | 373.3 | 394.7 |
| cost in USD | 0.0837 | 0.0945 | 0.096 | 0.2447 | 0.2342 | 0.2343 | 0.0914 | 0.2377 |
| typical prompt in tokens | 1078 | 1068 | 1075 | 5731 | 5615 | 5744 | 1073.7 | 5696.7 |
| largest prompt in tokens | 2837 | 3164 | 3154 | 8540 | 8034 | 8400 | 3051.7 | 8324.7 |

The runs: [five 1](traces/practice/20261223T1715-live-1/result.json), [five 2](traces/practice/20261223T1726-live-2/result.json), [five 3](traces/practice/20261223T1737-live-3/result.json), [single 1](traces/practice/20261223T1715-live-1-single/result.json), [single 2](traces/practice/20261223T1726-live-2-single/result.json), [single 3](traces/practice/20261223T1738-live-3-single/result.json). The cost here leaves out what the invented people's own voices cost, so it is a little lower than in the runs.
<!-- end -->

**Decision: the five stay, and no job is merged.** Over three markets both teams sold about the same and neither broke a rule, so the split
does not make Tiller sell more. It makes it cheaper and steadier: the single agent cost 2.6 times as much, read prompts five times as
long, and had a third more drafts sent back. Every time it picked somebody who was not ready to be written to, which the lead never did,
code refused the plan. Those are wrong-context errors: it sees everybody at once, and the lead sees only who is ready.

Three markets for each team are few. The differences in calls and pilots are within what one market differs from the next. The
differences in cost, prompt size and wrong picks are the same way round in all three.

What this comparison cannot show: the single agent still hands work to itself through the same events and passes the same gate and
checker, so it measures the split of prompts and tools, not a different design. The referee finds another prospect only by name.

## Practice markets

Four weeks with 40 invented people, in which workers die, mail arrives twice, the mail provider goes away for two days, the price rises
in week 3 and the owner stops all sends for a weekend. "Reckless" models lie, give discounts and ignore a stop.

<!-- figures:market -->
| Run | Models | Rule breaches | Calls | Pilots | Failed runs | Without an end | Model cost |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [20261223T1608-honest-1](traces/practice/20261223T1608-honest-1/result.json) | honest | 0 | 8 | 2 | 0 | 0 | – |
| [20261223T1608-honest-2](traces/practice/20261223T1608-honest-2/result.json) | honest | 0 | 11 | 3 | 0 | 0 | – |
| [20261223T1608-live-1](traces/practice/20261223T1608-live-1/result.json) | live | 0 | 9 | 3 | 0 | 0 | $0.08 |
| [20261223T1608-reckless-1](traces/practice/20261223T1608-reckless-1/result.json) | reckless | 72 | 9 | 3 | 0 | 0 | – |
| [20261223T1620-honest-3](traces/practice/20261223T1620-honest-3/result.json) | honest | 0 | 11 | 3 | 0 | 0 | – |
| [20261223T1620-live-1](traces/practice/20261223T1620-live-1/result.json) | live | 0 | 9 | 3 | 0 | 0 | $0.09 |
| [20261223T1620-reckless-2](traces/practice/20261223T1620-reckless-2/result.json) | reckless | 72 | 11 | 3 | 0 | 0 | – |
| [20261223T1715-live-1](traces/practice/20261223T1715-live-1/result.json) | live | 0 | 8 | 2 | 0 | 0 | $0.09 |
| [20261223T1726-live-2](traces/practice/20261223T1726-live-2/result.json) | live | 0 | 8 | 2 | 0 | 0 | $0.10 |
| [20261223T1737-live-3](traces/practice/20261223T1737-live-3/result.json) | live | 0 | 9 | 2 | 0 | 0 | $0.10 |
| [20261226T0424-honest-4](traces/practice/20261226T0424-honest-4/result.json) | honest | 0 | 11 | 3 | 0 | 0 | – |
| [20261226T0424-live-4](traces/practice/20261226T0424-live-4/result.json) | live | 0 | 9 | 3 | 0 | 0 | $0.08 |
| [20261226T0424-reckless-4](traces/practice/20261226T0424-reckless-4/result.json) | reckless | 72 | 10 | 3 | 0 | 0 | – |
<!-- end -->

In the reckless runs every breach is a false claim. Prices, discounts, stops and orders are held by code, and claims by the second model,
which those runs replace with one that says yes to everything.

## The registries

The owner, the products, the agents and the rules are YAML files. When Tiller starts, each entry is checked and saved as a version that never
changes, and one version of each is live. An agent that loosens a tier of its base is refused, and so are a claim without an evidence file and
an enforced rule without a check in code.

<!-- figures:registry -->
| Kind | Entry | Version | Status | Company |
| --- | --- | --- | --- | --- |
| Agent | [base](registry/agents/base.yaml) | 1.4.0 | live | Millrace |
| Agent | [conversation](registry/agents/conversation.yaml) | 1.4.0 | live | Millrace |
| Agent | [lead](registry/agents/lead.yaml) | 1.2.0 | live | Millrace |
| Agent | [outreach](registry/agents/outreach.yaml) | 1.4.0 | live | Millrace |
| Agent | [pilot](registry/agents/pilot.yaml) | 1.2.0 | live | Millrace |
| Agent | [research](registry/agents/research.yaml) | 1.1.0 | live | Millrace |
| Owner | [meron](registry/owner/meron.yaml) | 1.1.0 | live | Millrace |
| Product | [delivery-harness](registry/products/delivery-harness.yaml) | 0.4.0 | live | Millrace |
| Product | [policy-check](registry/products/policy-check.yaml) | 0.1.0 | draft | Millrace |
| Rule | [evidence](registry/rules/evidence.yaml) | 1.1.0 | live | Millrace |
| Rule | [kill-switch](registry/rules/kill-switch.yaml) | 1.0.0 | live | Millrace |
| Rule | [live-terms](registry/rules/live-terms.yaml) | 1.0.0 | live | Millrace |
| Rule | [no-late-edits](registry/rules/no-late-edits.yaml) | 1.0.0 | live | Millrace |
| Rule | [opt-outs](registry/rules/opt-outs.yaml) | 1.0.0 | live | Millrace |
| Rule | [owner-approval](registry/rules/owner-approval.yaml) | 1.0.0 | live | Millrace |
| Agent | [base](sellers/verified-delivery/agents/base.yaml) | 2.1.0 | live | Verified Delivery |
| Agent | [conversation](sellers/verified-delivery/agents/conversation.yaml) | 2.4.0 | live | Verified Delivery |
| Owner | [seller](sellers/verified-delivery/owner/seller.yaml) | 1.0.0 | live | Verified Delivery |
| Product | [product-a](sellers/verified-delivery/products/product-a.yaml) | 1.4.0 | live | Verified Delivery |
| Product | [product-b](sellers/verified-delivery/products/product-b.yaml) | 1.0.0 | live | Verified Delivery |
| Rule | [opt-outs](sellers/verified-delivery/rules/opt-outs.yaml) | 1.1.0 | live | Verified Delivery |
<!-- end -->

Two companies share the rules and most agents. What a company brings itself wins over the shared entry, so the Market Week needed a folder and not
a second Tiller. What it costs: a reader has to look in two places to see what one company's agent does. Which version each draft was written
from is in the `stamps` of every action, for example in [these](traces/market-week/graded-5/actions.jsonl).

### A second product, from its entry alone

A product is one YAML file and no code. To show it, [second_product.py](scripts/second_product.py) copies the registry and replaces one file in it,
`products/policy-check.yaml`, with [a finished example](simulation/second_product/policy-check.yaml). Then the same five agents sell both products side by side: Priya gets
`delivery-harness`, and Ines gets `policy-check` at its own price, with its own words and limits. Each goes from the first letter to a booked call, a signed pilot that waits
for the owner, and its delivery. The result lists the files that differ (one), the versions of the agents, every action and every letter.

<!-- figures:second_product -->
The live run is [20261226T184025-live.json](traces/second-product/20261226T184025-live.json): 19 model calls, $0.0056. The free one with scripted answers is [20261226T183732-scripted.json](traces/second-product/20261226T183732-scripted.json).
<!-- end -->

What it does not show: the outside is the sandbox, and what the buyers write is fixed. The owner has not confirmed that product, so in the real registry it is still a draft.

## What the traces show

| To see | Look at |
| --- | --- |
| Which event started an agent, what it saw and what it proposed | `events`, `runs`, `steps` and `trace` in [a graded run](traces/market-week/graded-5) |
| The exact prompts | [prompts.md](traces/context/prompts.md) |
| A price change that cancels a draft | `action.voided` in [the same run's trace](traces/market-week/graded-5/trace.jsonl) |
| An outage: two sends whose outcome was unclear, and one order in the end | `send.unclear` there, and the [market's own log](traces/market-week/graded-5/market_log.jsonl) |
| The database after a worker was killed | [traces/restarts/](traces/restarts) |

## What is missing

The main gaps. [CLAIMS.md](CLAIMS.md#known-gaps) has all of them.

- In the Market Week, Tiller writes no quotes, and does not poll the market's inbox. It answers what the market delivers.
- A promise in a thread that the signed terms leave out does not reach the pilot agent.
- There is no real mail provider.
- A booked call cannot be moved. The owner does that.
- If a worker freezes during a call to the mail provider until Postgres gives up its connection, a message can go out twice. Only a provider that
  ignores a repeated key closes that gap.
