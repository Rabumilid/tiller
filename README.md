# Tiller

A team of agents that sells the products in its registry. Models only propose; plain code and one Postgres database decide
what goes out, and send it once.

This is phase 1 of [the spec](docs/SPEC.md): registries, tables, the executor, the dispatcher and the kill switch.
There are no agents and no model calls yet.

## Run the tests

Needs Docker and [uv](https://docs.astral.sh/uv/).

```
docker compose up -d --wait
uv run pytest
```

Each test process makes its own database and drops it afterwards.

## How a message goes out

1. `triggers.receive` saves an event. A repeat of the same source and id is dropped.
2. A worker gives the event a run. A prospect's thread has one run at a time; later events wait.
3. The agent's program works one step at a time. The step and the actions it proposes are saved in one transaction.
4. The gate gives each action a tier: it goes out, waits for the owner, or is refused.
5. The dispatcher checks everything again (kill switch, opt-outs, live versions, approval), marks the row `sending`, calls
   the provider with the intent key, and saves the receipt.
6. If the worker dies, the next one asks the provider about that intent key. Found: it is recorded. Not found: it goes back
   in line, and every check runs again. If the provider cannot say, the row is `unknown` and the owner decides.

The intent key names what is meant, such as `lucia:week3:1`. It never depends on the wording.

## What this does not promise

Delivery is once per intent key, with reconciliation. It is not exactly-once in general. One gap is left: if a worker's
machine freezes in the middle of the call itself, for longer than its lease, the message can arrive after another worker
looked it up and sent it. A provider that drops repeats of the same key closes that gap, which is why the key is passed on.

## Where things are

| Folder | What it holds |
| --- | --- |
| `registry/` | Owner, products, agents and rules as YAML: the source of truth |
| `src/tiller/schemas/` | What an entry and an action must look like |
| `src/tiller/registry/` | Loads the YAML as immutable versions |
| `src/tiller/executor/` | The run loop, leases, saved steps and budgets |
| `src/tiller/effects/` | Action records and the dispatcher |
| `src/tiller/policy/` | The checks before each send, opt-outs and the kill switch |
| `src/tiller/ports/` | What Tiller needs from the outside |
| `interim/` | The Sim Hours world and scenarios |
