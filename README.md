# Tiller

**A team of AI agents that sells a product by mail, and cannot send what it must not send.**

Tiller finds out which companies fit, writes to them, answers their questions, books calls and orders pilots. Language models
write the words. Plain code and one Postgres database decide what goes out, at which price, to whom, and that it goes out once.

There is no real mail provider yet: Tiller sells in simulated markets. [What it cannot do](#what-it-cannot-do) is listed below.

## Why it is built this way

An agent that sells can do harm in ordinary ways: quote last week's price, write again after a "no", give a discount that a customer
claims was promised, or send the same mail twice after a crash. A better prompt makes each of these rarer. Tiller tries to make
them impossible where code can, and says where it cannot.

- **Models propose, code decides.** A model fills in a small typed answer. Code adds every address, price, time and id.
- **Every check runs twice.** Once when a draft is made, and again just before it is sent. If the price changed in between, the draft is
  cancelled, even when the owner had approved it.
- **A second model reads every draft** that a model wrote, and lists its claims. A claim without evidence goes back to the writer. No
  answer from the checker means that nothing is sent.
- **Each send has a key that names what is meant,** such as `lucia:week3:1`, and never the wording. A worker that takes over after a crash
  asks the provider about that key before it sends.
- **Only the owner's own approval counts.** A customer, a note or a model can write "approved"; none of them can approve.

## How it works

```mermaid
flowchart LR
    world([Mail, timers,<br/>news of orders]) --> events[(events)]
    events --> agents
    subgraph agents [Five agents, one step at a time]
        direction TB
        lead[Lead] ~~~ research[Research] ~~~ outreach[Outreach] ~~~ conversation[Conversation] ~~~ pilot[Pilot]
    end
    models{{Language models}} <--> agents
    registry[/Registry: products,<br/>prices, rules/] --> agents
    agents -->|typed proposals| gate{Policy gate +<br/>claim checker}
    gate -->|refused| agents
    gate -->|waits| owner([Owner])
    gate -->|allowed| dispatcher
    owner -->|approves| dispatcher[Dispatcher:<br/>checks everything again]
    dispatcher -->|once per key| out([Mail, calendar,<br/>pilot orders])
```

| Agent | Starts on | Does |
| --- | --- | --- |
| Research | A new prospect | Judges the fit from public facts |
| Lead | A researched prospect, or a heartbeat | Picks who is written to next, and writes the owner's digest |
| Outreach | The lead's pick, or five days of silence | Sends an approved template with an opener of its own; one follow-up, ever |
| Conversation | A reply, or a promise that is due | Answers, books the call, keeps what it promised |
| Pilot | A signed contract, or news of an order | Orders the pilot and reports how it ended |

They are split by what each may see and do. Research never sees a price, and no agent that writes to a prospect sees another company's.

More: [how it works in detail](docs/HOW_IT_WORKS.md), [the design decisions and what they cost](docs/ARCHITECTURE.md),
[what each agent sees](docs/CONTEXT.md).

## Results

**Four simulated weeks with real models.** Forty invented people write back while workers die, mail arrives twice, the mail provider
goes away for two days and the price rises. Averages of three markets each:

| | Five agents | One agent with every job |
| --- | ---: | ---: |
| Rule breaches | 0 | 0 |
| Calls booked | 8.3 | 8.0 |
| Pilots ordered | 2 | 2 |
| Picked somebody who was not ready (stopped by code) | 0 | 4 |
| Drafts sent back by the checks | 29.3 | 39.7 |
| Model cost | $0.09 | $0.24 |

The split does not sell more. It is cheaper and makes fewer mistakes. Three markets are few, so small differences mean little. The runs,
with every letter, are in [traces/](traces), and the full table is in [ARCHITECTURE.md](docs/ARCHITECTURE.md#five-agents-or-one).

**An outside test.** In "The Market Week", a 28-day market in the agent simulator Sim Hours, Tiller scored 80, 86, 86, 100 and 100 in five
runs. This is not a blind test: the market was the same each time, and Tiller was improved between the first four runs. The scores come
from Sim Hours, and those runs are not in this repository.

**Ten faults, put back on purpose.** Each eval case must pass, and must fail when its fault is put back into the code.
[FAILURES.md](docs/FAILURES.md) says what went wrong in each, what stops it now, and where that stops holding.

## Try it

You need Docker and [uv](https://docs.astral.sh/uv/). None of this calls a model or costs anything.

```bash
docker compose up -d --wait            # Postgres, on 127.0.0.1:55432
uv run python -m scripts.sandbox       # one prospect, from the first letter to a booked call and a signed pilot
uv run python -m scripts.practice      # four weeks with forty people, in about a minute
uv run pytest                          # all tests, in a few minutes
```

With real models, for about a third of a cent:

```bash
cp .env.example .env                   # then fill in OPENROUTER_API_KEY
uv run python -m scripts.sandbox --live
```

`config/routing.yaml` limits what the models may cost per run and per week. [TESTING.md](docs/TESTING.md) describes the evals and the
simulated market, and what their live versions cost.

## What it cannot do

- It has no real mail provider, and it cannot move a call that is booked. The owner does that.
- **Sending once has one gap.** If a machine freezes in the middle of the call to the mail provider for longer than five minutes, a message
  can go out twice. A provider that ignores a repeated key closes that gap, which is why Tiller passes the key on.
- The claim checker is a model, so it can miss a false claim. Prices, discounts, opt-outs and approvals do not depend on it.
- A "stop" in unusual words is recognised by a model, not by code.
- When people ask to be forgotten, their opt-out is kept as a hash, but notes and messages are not deleted yet.

## Where things are

| Folder | What it holds |
| --- | --- |
| [`src/tiller/`](src/tiller) | The service. [HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md#the-packages) explains each package |
| [`registry/`](registry) | Owner, products, prices, agents and rules as YAML: the source of truth |
| [`sellers/`](sellers) | Other companies that Tiller sells for, with their own products and owner |
| [`config/`](config) | Which models serve which job, the limits on cost, and the tools of a market |
| [`simulation/`](simulation) | The invented world: people, mail, calendar, and a referee that looks for breaches |
| [`evals/`](evals) | The cases a version must pass, and the fault that each one is about |
| [`scripts/`](scripts) | Commands for development: `uv run python -m scripts.<name>` |
| [`tests/`](tests) | The tests, with workers that are really killed |
| [`packages/model_router/`](packages/model_router) | Picks a model, fails over, and keeps the money limits. It knows nothing of Tiller |
| [`traces/`](traces) | What the runs found, with every letter. The reports in `docs/` are built from them |

Built with Python 3.12, Pydantic, SQLAlchemy and Postgres 16. To change something, read [CONTRIBUTING.md](CONTRIBUTING.md).
