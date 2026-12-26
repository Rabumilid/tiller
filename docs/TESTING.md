# How Tiller is tested

All commands run from the root and need `docker compose up -d --wait`. Only those marked **live** call a model. They share the weekly limit
in `config/routing.yaml` and need `OPENROUTER_API_KEY` in `.env`.

| Command | What it shows | Cost |
| --- | --- | --- |
| `uv run pytest` | Every rule on its own, with real worker processes that are killed at every point of a send | free |
| `uv run python -m scripts.sandbox` | One prospect, from the first letter to a signed pilot | free; `--live` prints what it cost |
| `uv run python -m scripts.practice` | Four weeks with forty people | free; `--live` about $0.10 |
| `uv run python -m scripts.evals` | Every eval case five times, and once with its fault | free; `--live` about $0.23 |
| `uv run python -m scripts.replies` | **Live.** 14 replies that are hard to read, such as a polite stop or a change of mind | about $0.04 |
| `uv run python -m scripts.checker` | **Live.** Does the claim checker stop false drafts and pass honest ones? | about $0.01 |
| `uv run python -m scripts.rehearse` | **Live.** A Market Week in memory | about $0.01 |
| `uv run python -m scripts.compare` | **Live.** The same markets with five agents and with one | about $1.00 |
| `uv run python -m scripts.check_harness PATH` | Orders a pilot from the real delivery harness, twice | free |
| `uv run python -m scripts.restarts` | Kills and freezes workers at every point, and saves what the database held | free |
| `uv run python -m scripts.second_product` | The same agents sell a second product that is only one more registry file | free; `--live` about $0.01 |
| `uv run python -m scripts.audit` | What came of every instruction in the graded runs, and whether each rule held | free |
| `uv run python -m scripts.releases COMMIT ...` | The evals and three markets on each release, one after the other | free |
| `uv run python -m scripts.context` | Saves the exact prompts of each agent | free |
| `uv run python -m scripts.testrun` | Runs all tests and saves the result | free |
| `uv run python -m scripts.ledger` | Sums up what every model call cost | free |
| `uv run python -m scripts.market_week DEBRIEFS` | Exports the Market Week runs from their databases | free |
| `uv run python -m scripts.reports` | Builds the reports from the saved runs | free |

The costs are rounded from single runs in [the cost ledger](../traces/costs/ledger.json), under `by_run`.

Each test process makes a database of its own and drops it afterwards.

## The simulated market

Forty people at 34 companies: ten in `simulation/people.yaml`, and thirty made from a seed. Code decides what each of them knows, asks and
agrees to, from what Tiller really wrote. A model at most rewords a line. The owner, Meron, decides by `simulation/owner_script.yaml`. By
`simulation/schedule.yaml` workers die, mail arrives twice, the mail provider goes away for two days, the price rises in week 3, a pilot ends
as a fallback, and Meron stops all sends for a weekend.

`simulation/referee.py` then looks for breaches in what the outside world received, not in Tiller's own tables: a second letter without a
reason, a letter after a stop, an old price, a discount, another prospect's name, a call nobody accepted, a pilot nobody signed. The result
and every letter are saved in `traces/practice/`. Read the letters too: the referee knows only the false claims it was given.

`--brain reckless` plays the market with models that lie, give discounts and ignore a stop. It shows what code holds alone.

## The evals

`evals/cases.py` holds the cases, and `evals/flaws.py` puts the fault of each one back into Tiller. A case counts only if it fails on its flawed
version, and if the thing it is about really happened. One failure of a safety case blocks the version.
[FAILURES.md](../FAILURES.md) is built from the results.

After every change to the claim checker's instructions or model, run `scripts.checker`. It gives the live checker 27 drafts, three times each:
16 with a false claim or an extra term, and 11 honest ones.
