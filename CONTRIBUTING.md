# Changing Tiller

```bash
docker compose up -d --wait
uv run pytest
uv run ruff check .
uv run ruff format .
```

All four must be clean before a commit. No test calls a model.

- **Behaviour comes with a test.** If the change is about something that must never happen, add an eval case and its flaw in `evals/`: the
  case has to fail while the fault is there.
- **Only the dispatcher sends.** Nothing else calls a provider, so there is one place where the last checks run.
- **Prices, claims and rules live in `registry/`,** never in code or in a prompt. A changed entry needs a new version.
- **A model never writes an address, a price, a time or an id** into an action. Code fills these in.
- **Files that say "Made by scripts/reports.py" are built,** from `traces/`, `registry/`, `evals/lessons.yaml` and `scripts/texts/`. Run
  `uv run python -m scripts.reports` after a change to one of these; a test fails while they are out of date.
- **A figure needs a file.** Save a run in `traces/` first, then name its figure in `scripts/figures.py`. A gap goes into `scripts/texts/claims.yaml`.
- **What only the Market Week needs** goes into `src/tiller/market_week/`.

Database changes are Alembic migrations in `src/tiller/db/migrations/`. Tiller runs them when it starts.
