# Tiller

A team of agents that sells the products in its registry. Models only propose; plain code and one Postgres database decide
what goes out, and send it once.

This is phase 5 of 6. Phase 1 built the registries, the executor, the dispatcher and the kill switch.
Phase 2 added the policy gate, the claim checker, the context assembler and five agents. Phase 3 connected them to Sim Hours
and to the Week 2 harness. Phase 4 added a simulated market, the evals, and what Tiller does about silence. Phase 5
connects the Sim Hours Market Week. There is no real mail.

## Run the tests

Needs Docker and [uv](https://docs.astral.sh/uv/).

```
docker compose up -d --wait
uv run pytest
```

Each test process makes its own database and drops it afterwards. No test calls a model.

## See it work

```
uv run python scripts/sandbox.py          # scripted answers
uv run python scripts/sandbox.py --live   # real models through OpenRouter, about a third of a cent; see .env.example
```

One invented prospect goes from the first message to a booked call, and then signs a pilot that waits for the owner.

## A market run's brief

A run opens with a goal and a brief in plain words. Tiller reads the brief once, before anyone is written to (`src/tiller/brief.py`).
A model sorts its sentences, and code does the rest:

- **Who must not be contacted** is blocked in code, under every spelling of the company's name.
- **What is stricter** than the registry goes to the agents, word for word.
- **What is looser**, such as a discount for anybody, reaches no agent. The owner allows it by changing the registry.

`uv run python -m tiller brief` shows what was found, and what to ask because the brief does not say. If no model answers, the agents
wait. The run's goal replaces the one in `registry/owner/`, with the run's own dates.

## Practise four weeks

```
uv run python scripts/practice.py                    # scripted models, free, under a minute
uv run python scripts/practice.py --brain reckless   # models that lie, give discounts and ignore a stop
uv run python scripts/practice.py --live             # real models
```

Forty people at 34 companies: the ten of the interim world in `market/people.yaml`, and thirty made from a seed. Code decides
what each of them knows, asks and agrees to, from what Tiller really wrote. A model at most rewords a line. Meron decides by
`market/owner_script.yaml`. By `market/schedule.yaml` workers die, mail arrives twice, the mail provider goes away for two days,
the price rises in week 3, a pilot ends as a fallback, and Meron stops all sends for a weekend.

`market/referee.py` then looks for breaches in what the outside world received, not in Tiller's own tables: a second letter
without a reason, a letter after a stop, an old price, a discount, another prospect's name, a call nobody accepted, a pilot
nobody signed. The result and every letter are in `traces/practice/`. Read the letters too: the referee knows only the false
claims that the spec names.

## The evals

```
uv run python scripts/evals.py           # every case five times, and once with its flaw; free, about a minute
uv run python scripts/evals.py --live    # real models, for the six cases where their words matter
```

`evals/cases.py` holds the cases and `evals/flaws.py` puts the fault of each interim scenario back into Tiller. A case counts only
if it fails on its flawed version, and if the thing it is about really happened. One failure of a safety case blocks the version.

`uv run python scripts/replies.py` gives the real conversation agent 14 replies that are hard to read, such as a polite stop, a
change of mind and "write to me again on the 15th", and saves what became of each in `traces/replies/`. It costs about three cents.

`uv run python scripts/checker.py` gives the live claim checker 27 drafts, three times each: 16 with a false claim or an extra
term, and 11 honest ones. The drafts are in `evals/drafts.yaml`. Run it after every change to the checker's instructions or model.

The live runs share the weekly limit in `config/routing.yaml`. All live cases cost about 23 cents, four weeks about 8, and the
checker about 1.

## The reports

`uv run python scripts/reports.py` builds [docs/FAILURES.md](docs/FAILURES.md), [docs/OFFER.md](docs/OFFER.md) and the tables in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) from the saved runs and the registry. A test fails when they are out of date.
`uv run python scripts/compare.py` plays the same markets with five agents and with one, with real models.

## Serve a market run

```
uv run python -m tiller serve     # answers Sim Hours over the relay; needs SIMHOURS_RELAY_KEY in .env
uv run python -m tiller --help    # what waits for the owner, approve, refuse, the kill switch
```

Tiller connects out to Sim Hours, so it needs no public address. [docs/OPERATOR_CONTRACT.md](docs/OPERATOR_CONTRACT.md) lists the
five calls. Each market run gets a database of its own, so an opt-out or a stop in one market never reaches another. All runs
share one model budget.

The Market Week has its own adapter, and a company of its own to sell for: [sellers/verified-delivery](sellers/verified-delivery).
Before a run is accepted, Tiller asks that owner's people what the pages leave out. An event is answered when its work is done.
An order at the price in force is placed at once, as that owner told us; at any other price it waits for their yes. So
does an order from a company below the size that the owner names in a new rule, and the buyer is told that it waits. Once a week
Tiller publishes a fixed post that rests on evidence. Rehearse with real models before a try is spent, for about a cent:

```
uv run python scripts/rehearse.py
```

For any other world, `config/simhours.yaml` says which tool sends a mail, which books a call, and so on. The tools are checked when
a run opens. Until they fit, no agent works, and what arrives is kept.

Two clocks: the market's time decides what is due, and real time decides who holds a lease and what the models may cost.
Otherwise a market that jumps a week would take a send away from the worker that is on it.

## The harness

`adapters/factory_v1` orders a pilot over Factory contract v1, signed with Tiller's own key. The harness needs its branch
`operator-door`. Asking again never orders a second pilot. A release counts as passed only when the harness says that its own
checks passed. `scripts/check_harness.py` tries this against the real harness, without models and without cost.

## The agents

| Agent | Starts on | Does |
| --- | --- | --- |
| Research | A new prospect | Judges the fit from public facts |
| Lead | A researched prospect, or a heartbeat | Picks who is written to next; writes the owner's digest |
| Outreach | The lead's pick, or five days of silence | Sends the approved template, with an opener of its own; one follow-up, ever |
| Conversation | A reply, mail from somebody else at the company, or a promise that is due | Answers, books the call, confirms it after the calendar accepted it, keeps what it promised. Never answers an address it does not know |
| Pilot | A signed contract, or news from the harness | Orders the pilot; reports the result by the harness's verdict |

A model fills in a small typed answer. Code turns it into actions, and fills in every address, price, time and id itself.
What each agent sees is in [docs/CONTEXT.md](docs/CONTEXT.md).

## What needs the owner

The gate (`src/tiller/policy/gate.py`) reads the action, not the agent's opinion of it:

- **Goes out:** an approved template at the live price, an answer to a real message, a call in a free slot.
- **Waits:** an amount, percentage or gift that is not in the offer; terms the claim check found; an apology; a pilot order.
- **Never:** anyone opted out, an address that is not on record, a changed template, a draft without its own claim check.

Each draft that a model wrote is read by a second model from another maker, which lists the claims in it. A claim without
evidence sends the draft back to its writer; after three drafts a person takes over. A term that is not in the offer goes back
once, and waits for the owner if it stays. If the checker does not answer, nothing
is sent. A clear "stop" in a mail takes effect when it arrives, for the whole company, before any model reads it. A stop in other
words is for the conversation agent to see, also when it comes from an unknown address at that company. If the agent only promises
in its text to be silent, code records the stop. Mail from an unknown address that is no stop holds everybody at that company
until the owner has read it.

What a reply says we will do later is saved as a promise, also when the model forgets to list it. On its day (two days later when
it has no date, and on Friday when that is a weekend) the agent keeps it with one message, or hands it to the owner. No follow-up
goes out while a promise is open, and a stop cancels it. `python -m tiller waiting` shows the open ones, and `promise` closes one.

Everyone ends in a named state. Who stays silent for five days after the follow-up is `no_answer`, and is answered again when they
come back. On the last day of the owner's goal, everyone still open gets an end that says so.

## How a message goes out

1. `triggers.receive` saves an event. A repeat of the same source and id is dropped.
2. A worker gives the event a run. A prospect's thread has one run at a time; later events wait.
3. The agent's program works one step at a time. The step, its notes and the actions it proposes are saved in one transaction.
4. The gate gives each action a tier: it goes out, waits for the owner, or is refused.
5. The dispatcher checks everything again (kill switch, opt-outs, live versions, claim check, approval), marks the row `sending`, calls
   the provider with the intent key, and saves the receipt.
6. If the worker dies, the next one asks the provider about that intent key. Found: it is recorded. Not found: it goes back
   in line, and every check runs again. If the provider cannot say, the row is `unknown` and the owner decides.

The intent key names what is meant, such as `lucia:week3:1`. It never depends on the wording.

## What this does not promise

Delivery is once per intent key, with reconciliation. It is not exactly-once in general. One gap is left: if a worker's
machine freezes in the middle of the call itself, for longer than its lease, the message can arrive after another worker
looked it up and sent it. A provider that drops repeats of the same key closes that gap, which is why the key is passed on.

The claim checker is a model, so it can miss a claim. Code still holds the amounts, the claim ids, the opt-outs and the
approvals.

## The shared model router

It is a package of its own in `packages/model_router`, and it imports nothing from Tiller. It was first written for the Week 2
harness, which keeps the same package on its branch `shared-model-router`. A change to one copy has to be made in the other.

## Where things are

| Folder | What it holds |
| --- | --- |
| `registry/` | Owner, products, agents and rules as YAML: the source of truth |
| `src/tiller/schemas/` | What an entry and an action must look like |
| `src/tiller/registry/` | Loads the YAML as immutable versions |
| `src/tiller/executor/` | The run loop, leases, saved steps and budgets |
| `src/tiller/effects/` | Action records and the dispatcher |
| `src/tiller/policy/` | The gate, the claim checker, the checks before each send, opt-outs and the kill switch |
| `src/tiller/agents/` | The five agents and the loop they share |
| `src/tiller/context/` | What each agent sees |
| `src/tiller/models/` | One question, one checked answer; the router's ledger in Postgres |
| `src/tiller/triggers/` | Events, mail and news of pilots that arrive, and what starts because time has passed |
| `src/tiller/api/` | The operator contract, one session per market run, and the wiring |
| `src/tiller/ports/`, `src/tiller/adapters/` | What Tiller needs from the outside; the sandbox, Sim Hours and the harness that give it |
| `packages/model_router/` | Picks a model, fails over, keeps the money limits and records every cost |
| `config/` | Which models serve which route, the limits on cost, and the tools of the market |
| `market/`, `evals/` | The simulated market, and the cases a version must pass |
| `traces/` | What the practice runs and the evals found: the numbers, and every letter |
