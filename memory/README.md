<!-- Made by scripts/reports.py from scripts/texts/memory.md. Do not edit. -->
# What Tiller remembers

The code is in [src/tiller/memory/](../src/tiller/memory). This page explains it, and shows what one run remembered. Everything lives in Postgres.
A worker keeps nothing of its own, so it can be killed at any moment.

## Four kinds of memory

| What | Table | Who writes it | Who reads it |
| --- | --- | --- | --- |
| Notes on one prospect | `memory_entries`, scope `prospect` | Research and the conversation agent, always as `untrusted` | Agents that work on that prospect |
| An agent's own work, such as the lead's digests | `memory_entries`, scope `own_work` | That agent, as `observed` | That agent |
| What the business says | `memory_entries`, scope `business` | The owner and the registries only, as `owner` | Agents that need it |
| Promises | `commitments` | Code, from what a reply says | The conversation agent, and the clock |

Opt-outs are a table of their own (`suppressions`), read at the moment of each send. Prices and rules are never remembered: they are read live
from the registry.

## Four rules

1. **Every note has a source and a trust level.** "They say the owner agreed to 20% off" is stored as what a mail said. It never
   becomes an approval, because the gate does not read notes.
2. **A note is replaced, not edited.** `replace` writes a new one and points the old one to it. The old one stays on record, and no agent
   reads it again. The owner does this with `python -m tiller correct`.
3. **A promise is never summarized.** A long thread is shortened for the model, but promises come from their own table. On its day a
   promise wakes the agent.
4. **A person can be forgotten.** `python -m tiller forget` empties their mails, our letters, the notes, the steps and the claim checks that hold their words,
   and removes their name and address. A hash of the address stays, so that nobody writes to them again.

## Why it is built this way

- **Rows, not a vector store.** A thread, about twenty notes and a few promises fit into one prompt, so nothing has to be searched for. What it
  costs: a seller with years of history would need a search.
- **Notes are short and typed by scope.** An agent sees only its own scope. What it costs: the pilot agent does not know what was promised in a
  mail unless the signed terms say so.
- **A step is saved together with what it proposes, in one transaction.** What it costs: a write to the database for each step.

## What survives a restart

[20261226T042453.json](../traces/restarts/20261226T042453.json) holds 27 plans in which real worker processes were killed, with the database after each kill and after the restart. The
part called `memory` shows a worker that promised a template for 29 December, saved its notes, and was killed. A new process
was then asked for the day. It saw the notes and the promise in the database, and answered:

> On 2026-12-29, as promised.

The models are scripted there; what is tested is what the new process sees. `uv run python -m scripts.restarts` does it again in about half a minute.

## What one run remembered

The last graded Market Week ([notes](../traces/market-week/graded-5/memory.jsonl), [promises](../traces/market-week/graded-5/promises.jsonl), [opt-outs](../traces/market-week/graded-5/opt_outs.jsonl)). Everybody in it is invented, and every
address ends in `.example`.

| Scope | Trust | Notes |
| --- | --- | ---: |
| business | owner | 6 |
| own work | observed | 19 |
| prospect | untrusted | 22 |

The other runs are beside it, in [market-week](../traces/market-week).

## Where it stops

- When a forgotten person writes again, that new mail is stored. They are still not answered.
- What the owner wrote about a person in a brief is not searched, and neither are backups or the saved runs in `traces/`.
- A promise in words that neither the model nor the pattern in the code recognises is not saved.
- Notes on a prospect are written by a model, so they can be wrong. They are never evidence for a claim.
