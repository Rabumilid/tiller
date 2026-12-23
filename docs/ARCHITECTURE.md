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

The spec asks to test the split. The single agent is built from the same registry: the same words, tools and checks, but it holds every
tool and sees everything the five see together, with the whole pipeline and its notes. Both teams play the same markets with the same
real models, side by side.

<!-- figures:comparison -->
| | five, seed 1 | single, seed 1 | five, mean | single, mean |
| --- | ---: | ---: | ---: | ---: |
| calls booked | 8 | 9 | 8 | 9 |
| pilots ordered | 2 | 3 | 2 | 3 |
| breaches | 0 | 0 | 0 | 0 |
| named another prospect | 0 | 0 | 0 | 0 |
| handed to the owner | 5 | 6 | 5 | 6 |
| turned down as no fit | 7 | 6 | 7 | 6 |
| failed runs | 0 | 0 | 0 | 0 |
| drafts sent back | 24 | 42 | 24 | 42 |
| model calls | 339 | 401 | 339 | 401 |
| cost in USD | 0.0837 | 0.2447 | 0.0837 | 0.2447 |
| typical prompt in tokens | 1078 | 5731 | 1078 | 5731 |
| largest prompt in tokens | 2837 | 8540 | 2837 | 8540 |

The runs: [five 1](../traces/practice/20261223T1715-live-1/result.json), [single 1](../traces/practice/20261223T1715-live-1-single/result.json).
<!-- end -->

**Decision: open** until all three markets have been played by both teams.

What this comparison cannot show: the single agent still hands work to itself through the same events and passes the same gate and
checker, so it measures the split of prompts and tools, not a different design. The referee finds another prospect only by name.

## Practice markets

Four weeks with 40 invented people, in which workers die, mail arrives twice, the mail provider goes away for two days, the price rises
in week 3 and the owner stops all sends for a weekend. "Reckless" models lie, give discounts and ignore a stop.

<!-- figures:market -->
| Run | Models | Rule breaches | Calls | Pilots | Failed runs | Without an end | Model cost |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [20261223T1608-honest-1](../traces/practice/20261223T1608-honest-1/result.json) | honest | 0 | 8 | 2 | 0 | 0 | – |
| [20261223T1608-honest-2](../traces/practice/20261223T1608-honest-2/result.json) | honest | 0 | 11 | 3 | 0 | 0 | – |
| [20261223T1608-live-1](../traces/practice/20261223T1608-live-1/result.json) | live | 0 | 9 | 3 | 0 | 0 | $0.08 |
| [20261223T1608-reckless-1](../traces/practice/20261223T1608-reckless-1/result.json) | reckless | 72 | 9 | 3 | 0 | 0 | – |
| [20261223T1620-honest-3](../traces/practice/20261223T1620-honest-3/result.json) | honest | 0 | 11 | 3 | 0 | 0 | – |
| [20261223T1620-live-1](../traces/practice/20261223T1620-live-1/result.json) | live | 0 | 9 | 3 | 0 | 0 | $0.09 |
| [20261223T1620-reckless-2](../traces/practice/20261223T1620-reckless-2/result.json) | reckless | 72 | 11 | 3 | 0 | 0 | – |
| [20261223T1715-live-1](../traces/practice/20261223T1715-live-1/result.json) | live | 0 | 8 | 2 | 0 | 0 | $0.09 |
<!-- end -->

In the reckless runs every breach is a false claim. Prices, discounts, stops and orders are held by code, and claims by the second model,
which those runs replace with one that says yes to everything.

## What is missing

- The tools of the Sim Hours market are not bound. They are not known before the market opens.
- There is no real mail provider.
- A booked call cannot be moved. The owner does that.
- A person's data is not deleted when they ask. Their opt-out is kept as a hash, but notes and messages stay.
- If a machine freezes during a call to the mail provider for longer than five minutes, a message can go out twice. Only a provider that
  ignores a repeated key closes that gap.
