# Tiller

A team of agents that sells the products in its registry. Models only propose; plain code and one Postgres database decide
what goes out, and send it once.

This is phase 3 of [the spec](docs/SPEC.md). Phase 1 built the registries, the executor, the dispatcher and the kill switch.
Phase 2 added the policy gate, the claim checker, the context assembler and five agents. Phase 3 connected them to Sim Hours
and to the Week 2 harness. The market's own tools are not bound yet, and there is no real mail.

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

## Serve a market run

```
uv run python -m tiller serve     # answers Sim Hours over the relay; needs SIMHOURS_RELAY_KEY in .env
uv run python -m tiller --help    # what waits for the owner, approve, refuse, the kill switch
```

Tiller connects out to Sim Hours, so it needs no public address. [docs/OPERATOR_CONTRACT.md](docs/OPERATOR_CONTRACT.md) lists the
five calls. Each market run gets a database of its own, so an opt-out or a stop in one market never reaches another. All runs
share one model budget.

Every world names its own tools. `config/simhours.yaml` says which tool sends a mail, which books a call, and so on. It is
checked against the world's tool list when a run opens. Until it fits, no agent works, and what arrives is kept.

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
| Outreach | The lead's pick | Sends the approved template, with an opener of its own |
| Conversation | A reply | Answers, books the call, confirms it after the calendar accepted it |
| Pilot | A signed contract, or news from the harness | Orders the pilot; reports the result by the harness's verdict |

A model fills in a small typed answer. Code turns it into actions, and fills in every address, price, time and id itself.
What each agent sees is in [docs/CONTEXT.md](docs/CONTEXT.md).

## What needs the owner

The gate (`src/tiller/policy/gate.py`) reads the action, not the agent's opinion of it:

- **Goes out:** an approved template at the live price, an answer to a real message, a call in a free slot.
- **Waits:** an amount, percentage or gift that is not in the offer; terms the claim check found; an apology; a pilot order.
- **Never:** anyone opted out, an address that is not on record, a changed template, a draft without its own claim check.

Each draft that a model wrote is read by a second model from another maker, which lists the claims in it. A claim without
evidence sends the draft back to its writer; after three drafts a person takes over. If the checker does not answer, nothing
is sent. A clear "stop" in a mail takes effect when it arrives, for the whole company, before any model reads it.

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

It lives in the harness repository, in `packages/model_router`, on the branch `shared-model-router`. `pyproject.toml` pins one
commit of a local clone. After the branch is on GitHub, only that URL changes.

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
| `src/tiller/triggers/` | Events, mail and news of pilots that arrive |
| `src/tiller/api/` | The operator contract, one session per market run, and the wiring |
| `src/tiller/ports/`, `src/tiller/adapters/` | What Tiller needs from the outside; the sandbox, Sim Hours and the harness that give it |
| `config/` | Which models serve which route, the limits on cost, and the tools of the market |
| `interim/` | The Sim Hours world and scenarios |
