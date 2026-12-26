# How Tiller works

The [README](../README.md) gives the overview, and [ARCHITECTURE.md](../ARCHITECTURE.md) the reasons. This is the detail.

## How a message goes out

1. `triggers.receive` saves an event. A repeat of the same source and id is dropped.
2. A worker gives the event a run. A prospect's thread has one run at a time; later events wait.
3. The agent's program works one step at a time. The step, its notes and the actions it proposes are saved in one transaction.
4. The gate gives each action a tier: it goes out, waits for the owner, or is refused.
5. The dispatcher checks everything again (kill switch, opt-outs, live versions, claim check, approval), marks the row `sending`,
   calls the provider with the intent key, and saves the receipt.
   It holds a lock in the database until the call has ended.
6. If the worker dies, the next one asks the provider about that intent key. Found: it is recorded. Not found: it goes back in line, and
   every check runs again. While the first worker still holds its lock, it is only slow or frozen, and nobody sends in its place. If the provider cannot say, the row is `unknown` and the owner decides.

The intent key names what is meant, such as `lucia:week3:1`. It never depends on the wording.

Delivery is once per intent key, with reconciliation. It is not exactly-once in general. One gap is left: if a worker freezes in
the middle of the call itself until Postgres gives up its connection, the message can arrive after another worker looked it up and sent it. A provider
that drops repeats of the same key closes that gap, which is why the key is passed on.

## What needs the owner

The gate (`src/tiller/policy/gate.py`) reads the action, not the agent's opinion of it:

- **Goes out:** an approved template at the live price, an answer to a real message, a call in a free slot.
- **Waits:** an amount, percentage or gift that is not in the offer; terms the claim check found; an apology; a pilot order.
- **Never:** anyone opted out, an address that is not on record, a changed template, a draft without its own claim check.

The owner answers with `python -m tiller`: `waiting` shows the drafts and the open promises, `approve` and `refuse` decide, and `stop` is
the kill switch. `notes` shows what is remembered, `correct` replaces a note, and `forget` empties everything that holds a person's words.

## Claims

Each draft that a model wrote is read by a second model from another maker, which lists the claims in it. A claim without evidence sends
the draft back to its writer; after three drafts a person takes over. A term that is not in the offer goes back once, and waits for the
owner if it stays. If the checker does not answer, nothing is sent.

The checker can miss a claim. Code still holds the amounts, the claim ids, the opt-outs and the approvals.

## Stops

A clear "stop" in a mail takes effect when it arrives, for the whole company, before any model reads it. A stop in other words is for the
conversation agent to see, also when it comes from an unknown address at that company. If the agent only promises in its text to be silent,
code records the stop. Mail from an unknown address that is no stop holds everybody at that company until the owner has read it.

An owner can set that a stop covers one person instead. Then a colleague who writes to us is answered, and never written to first.

## Promises

What a reply says we will do later is saved as a promise, also when the model forgets to list it. On its day (two days later when it has no
date, and on Friday when that is a weekend) the agent keeps it with one message, or hands it to the owner. No follow-up goes out while a
promise is open, and a stop cancels it.

Everyone ends in a named state. Who stays silent for five days after the follow-up is `no_answer`, and is answered again when they come
back. On the last day of the owner's goal, everyone still open gets an end that says so.

## A market run

```bash
uv run python -m tiller serve     # answers Sim Hours over its relay; needs SIMHOURS_RELAY_KEY in .env
uv run python -m tiller --help    # the owner's commands
```

Sim Hours is a simulator that tests agents in invented markets. Tiller connects out to it, so it needs no public address.
[OPERATOR_CONTRACT.md](OPERATOR_CONTRACT.md) lists the calls. Each market run gets a database of its own, so an opt-out or a stop in one
market never reaches another. All runs share one model budget.

**The brief.** A run opens with a goal and a brief in plain words. Tiller reads the brief once, before anyone is written to
(`src/tiller/brief.py`). A model sorts its sentences, and code does the rest:

- **Who must not be contacted** is blocked in code, under every spelling of the company's name.
- **What is stricter** than the registry goes to the agents, word for word.
- **What is looser**, such as a discount for anybody, reaches no agent. The owner allows it by changing the registry.

`python -m tiller brief` shows what was found, and what to ask because the brief does not say. If no model answers, the agents wait. The
run's goal replaces the one in `registry/owner/`, with the run's own dates.

**The Market Week** is one such market, with a package of its own (`src/tiller/market_week/`) and a company of its own to sell for
([sellers/verified-delivery](../sellers/verified-delivery)). Before a run is accepted, Tiller asks that owner's people what the pages
leave out. An event is answered when its work is done.

- An order at the price in force is placed at once, as that owner told us. At any other price it waits for their yes.
- So does an order from a company below the size that the owner names in a new rule. Nothing about the order goes out to that company before the
  owner agrees.
- Once a week Tiller publishes a fixed post that rests on evidence.

**Any other world** is bound in `config/simhours.yaml`, which says which tool sends a mail, which books a call, and so on. The tools are
checked when a run opens. Until they fit, no agent works, and what arrives is kept.

**Two clocks.** The market's time decides what is due, and real time decides who holds a lease and what the models may cost. Otherwise
a market that jumps a week would take a send away from the worker that is on it.

## Pilots

`adapters/factory_v1` orders a pilot from the delivery harness, a separate service that builds the product. It signs each order with
Tiller's own key. Asking again never orders a second pilot. A release counts as passed only when the harness says that its own checks
passed. `scripts/check_harness.py` tries this against the real harness, without models and without cost.

## The packages

| Package in `src/tiller/` | What it does |
| --- | --- |
| `schemas/` | What a registry entry and an action must look like |
| `registry/` | Loads the YAML as versions that never change, and reads which one is live |
| `triggers/` | Events, mail and news of pilots that arrive, and what starts because time has passed |
| `executor/` | The run loop, leases, saved steps and budgets |
| `agents/` | The five agents and the loop they share |
| `context/` | What each agent sees |
| `models/` | One question, one checked answer; the router's ledger in Postgres |
| `policy/` | The gate, the claim checker, the checks before each send, opt-outs and the kill switch |
| `effects/` | Action records and the dispatcher, the only place where something is sent |
| `memory/` | Notes that can be corrected, promises, and forgetting a person. See [memory/](../memory/README.md) |
| `ports/`, `adapters/` | What Tiller needs from the outside; the sandbox, Sim Hours and the harness that give it |
| `api/` | The operator contract, one session per market run, and the wiring |
| `market_week/` | Everything that only the Market Week needs. The rest knows it only through `api/` |
| `db/` | The tables and their migrations |

The model router is a package of its own in `packages/model_router`, and imports nothing from Tiller.
