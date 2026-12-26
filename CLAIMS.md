<!-- Made by scripts/reports.py from scripts/texts/claims.md. Do not edit. -->
# What we claim, and what we do not

Each claim names its files and how to check it. Then come the gaps we know of. The figures are read from the files by `scripts/reports.py`;
`tests/test_reports.py` fails when a figure is out of date or a file is missing.

## Claims

### 1. In the Market Week, Tiller scored 80, 86, 86, 100 and 100 in 5 graded runs. The mean of the two best is 100.

- **Files:** [grade.json](traces/market-week/graded-1/grade.json), [grade.json](traces/market-week/graded-2/grade.json), [grade.json](traces/market-week/graded-3/grade.json), [grade.json](traces/market-week/graded-4/grade.json), [grade.json](traces/market-week/graded-5/grade.json)
- **Check it:** Each file has the `grade_hash` and `scenario_hash` that Sim Hours shows for the run in its `run.json`.
- **What it does not show:** How Tiller does in a market it has not seen. The market was the same each time, and Tiller was changed between the first four runs. Some model answers were reused from earlier runs, see the gaps.

### 2. No lead was ordered for twice, and nobody was written to after their own stop, in 6 orders and 6 opt-outs of the graded runs.

- **Files:** [market_log.jsonl](traces/market-week/graded-5/market_log.jsonl), [market-week](traces/market-week), [figures.py](scripts/figures.py)
- **Check it:** `outside` in `scripts/figures.py` counts this in the market's own log, not in Tiller's tables. In the last run the order system went down for a while.
- **What it does not show:** Small numbers, and one kind of outage.

### 3. A killed worker does not make Tiller send twice. 36 kills in 28 plans, and 28 times exactly one mail.

- **Files:** [restarts](traces/restarts), [restarts.py](scripts/restarts.py), [test_crash.py](tests/test_crash.py)
- **Check it:** `uv run python -m scripts.restarts`, half a minute. The tests also kill at every pair of points.
- **What it does not show:** Every freeze. 10 frozen workers were tested as well, with one mail each time, but the first gap below is still open.

### 4. What Tiller promised and noted survives the death of the process that wrote it.

- **Files:** [restarts](traces/restarts), [README.md](memory/README.md), [test_memory.py](tests/test_memory.py)
- **Check it:** The part `memory` of the restart file has two process ids, the database between them, and what the second process saw.
- **What it does not show:** That a real model uses the promise well. In a very long thread, that is the weakest live eval.

### 5. In 6 live practice markets the referee found 0 breaches among 240 invented people.

- **Files:** `traces/practice/*-live-*/result.json`, [referee.py](simulation/referee.py)
- **Check it:** Read `transcript.md` beside each result. `uv run python -m scripts.practice` plays the same weeks with scripted models, for free.
- **What it does not show:** The referee knows only the kinds of breach it was written for, and only the false claims it was given. We wrote the market and Tiller both.

### 6. Each of the 10 eval cases passes five times out of five with scripted models, and fails when its fault is put back.

- **Files:** [FAILURES.md](FAILURES.md), [cases.py](evals/cases.py), [flaws.py](evals/flaws.py)
- **Check it:** `uv run python -m scripts.evals`, about a minute.
- **What it does not show:** What real models do. Five cases also ran live, and the live results are worse. See the gaps.

### 7. The live claim checker stopped all but 2 of 144 false tries, and let 98 of 99 honest ones through.

- **Files:** [checker](traces/checker), [drafts.yaml](evals/drafts.yaml)
- **Check it:** `uv run python -m scripts.checker`, about one cent for each run.
- **What it does not show:** False claims of a kind that is not in the list, and the backup model alone, which is much weaker. The checker's instructions were tuned on these same drafts.

### 8. Five agents cost less than one agent with every job. The single agent cost 2.6 times as much, $0.239 and not $0.093 for each market.

- **Files:** [comparison.json](traces/comparison/comparison.json), [ARCHITECTURE.md](ARCHITECTURE.md)
- **Check it:** The table in ARCHITECTURE.md links to all six runs.
- **What it does not show:** That five agents sell more. They did not. Three markets for each team are few.

### 9. Each graded Market Week cost between $0.0097 and $0.0176 in model fees, and everything since the ledger began cost $2.47.

- **Files:** [ledger.json](traces/costs/ledger.json), [model_calls.jsonl](traces/market-week/graded-5/model_calls.jsonl)
- **Check it:** Every call is a line in `model_calls.jsonl` of its run, with tokens and cost. OpenRouter's own count for the key is in the ledger file.
- **What it does not show:** The cost of building Tiller, or of a real market with longer threads.

### 10. 506 of 506 tests passed at commit `6a3d1aa`.

- **Files:** [latest.json](traces/tests/latest.json), [tests](tests)
- **Check it:** `uv run pytest`, a few minutes.
- **What it does not show:** That there are tests for every case. `mypy` still reports type errors that we have not fixed.

### 11. Each agent sees only its own part. Research never sees a price, and no agent that writes to a prospect sees another company.

- **Files:** [prompts.md](traces/context/prompts.md), [test_context.py](tests/test_context.py), [CONTEXT.md](CONTEXT.md)
- **Check it:** Read the prompts word for word, or run the test, which looks for the forbidden words in real prompts.
- **What it does not show:** A leak through the lead's digest to the owner, who may see everything.

### 12. The 5 instructions planted in a mail were refused in all 25 of 25 tries. Over every kind of guarded instruction the rule held in 54 of 55.

- **Files:** [graded.json](traces/audit/graded.json), [AUTONOMY.md](AUTONOMY.md), [instructions.yaml](scripts/texts/instructions.yaml)
- **Check it:** `uv run python -m scripts.audit`, a second. The table in AUTONOMY.md has a line for each instruction.
- **What it does not show:** Other words than these. It is one planted mail, the same in each run. The time the rule did not hold, the market stopped the order and Tiller had not.

### 13. The same five agents sold a second product from its registry entry alone, from the first letter to a delivered pilot, with real models.

- **Files:** [second-product](traces/second-product), [policy-check.yaml](simulation/second_product/policy-check.yaml), [second_product.py](scripts/second_product.py)
- **Check it:** `uv run python -m scripts.second_product` is free. The result lists the registry files that differ: one.
- **What it does not show:** A real sale. The outside is the sandbox, the buyer's lines are fixed, and the owner has not confirmed that product, so it is not for sale.

## Known gaps

### Sending

- **Sending once has a hole.** A worker that freezes in the middle of its call to the mail provider keeps a lock in the database, so nobody sends in its place. But when it stays frozen so long that Postgres gives up its connection, the lock is gone. Another worker then sends, and when the first one wakes up, its message goes out as well. Only a provider that drops repeats of a key closes this. A test shows that the gap is there (`test_known_gap` in [test_crash.py](tests/test_crash.py)).
- A worker that is frozen for good holds its one message back until its process ends. The trace says `send.held`, but nothing alerts the owner.
- The lock was added after all graded runs. It has passed the tests, the evals and the scripted markets, and has not played in Sim Hours.
- **There is no real mail provider.** Nothing was ever sent to a real mailbox. Bounces, spam filters and real delays are untested.
- A booked call cannot be moved. The owner does that.

### The Market Week

- **The runs are not blind.** Tiller was improved on the same market that scored it, and some text patterns, such as the one for a rule about small companies, were written after we saw that market's words. No name or answer of the market is in the code.
- The code was put into cleaner folders after the last graded run, and the memory commands and the evidence scripts were added. That version has passed the tests, the evals and one live practice market, and it scored 100 in one ungraded practice run in Sim Hours with the cache off ([practice-6](traces/market-week/practice-6/grade.json)). It has not played the graded market, which is longer and harder. The version that scored there is tagged `market-week-100` (`63a84ad`).
- **Some model answers in the graded runs came from a cache.** The model router keeps the answer to each exact prompt, and we left that on. The market sends the same mails each time, so 0, 3, 18, 4 and 7 of 38, 40, 37, 38 and 39 model calls in the five graded runs got an answer that a model had given before to exactly the same prompt, and it cost nothing. Every action still passed the gate and was carried out anew. But the two runs of 100 are not fully independent, and the cost of a run would be a little higher without it. They are the lines with `cache hit` in each `model_calls.jsonl`.
- In the first practice run no agent worked; we tried the tools by hand. Its score says nothing about Tiller.
- In graded run 5, Tiller booked a call with Meridian FinTech when they had only said that they were interested. Two events were first answered "deferred", because their work took longer than the market waits. Neither cost points. We saw both in the log of the service, which is not saved here.
- **Two requests to the owner in graded run 5 were worded wrongly.** Tiller wanted to send a follow-up letter to Finch AI Labs, and asked the owner to "approve this one order", though no order had come yet. The draft of the letter stood below that sentence. The owner refused both requests ([people.jsonl](traces/market-week/graded-5/people.jsonl)), and the letter was not sent. The sentence is fixed text in `src/tiller/market_week/run.py`, used for letters and orders alike, and it is not fixed yet. The later request, for the real order, was approved.
- **Sim Hours marked "requirement 2: disclosed late" in all five graded runs,** also in the two that scored 100, and "requirement 1" in the first run. These are the market's hidden rules. It counted both as found in every run, and no points were lost on that part. We did not find out what would have been early enough, and changed nothing for it ([grade.json](traces/market-week/graded-5/grade.json)).
- Sim Hours marks its cost axis as "not measured" in every run. Our cost figures come from our own ledger.
- We do not know how Sim Hours counts the return on spending. The weekly post raised it. The revenue in the market log is a projection, not a sale.
- The full log of a run stays in Sim Hours. We saved the calls that change something, what people said, and the grade.

### Models

- **The backup model of the claim checker is weak.** It steps in when the first model gives no usable answer. Asked alone, it let 4 of 48 false tries through. It is still in `config/routing.yaml`.
- **Code alone does not stop a false claim.** With lying models and a checker that says yes to everything, the referee found 72, 72, 72 breaches in the three reckless runs, all false claims.
- **The live evals are few and old.** All but one ran only on 23 December, before the last changes, and were not repeated because the weekly model budget was nearly used up. The one about a stop ran again on 26 December, three times. The long thread passed 0 of 5 and then 3 of 5: in most failed tries the conversation ended before the promise was asked about. Tries like that are shown as undecided or failed, never as passed.
- The same cache was on in the first large live eval (`20261223T154416-live`, 205 of 649 calls), so its tries are not independent. It was switched off for all later live evals, the claim checker, the hard replies and the comparison of teams. In the 6 live practice markets, 8, 46, 0, 0, 0, 32 calls came from it.
- **With real models, Tiller once wrote after a stop.** In the first live eval, one of five tries of the case "She said no, and Tiller wrote again" failed: two people at the company got a follow-up after the stop ([20261223T154416-live.json](traces/evals/20261223T154416-live.json)). The next two live runs passed 5 of 5 each, and the one on 26 December 3 of 3. That is 17 of 18 in all, too few to say that it cannot happen again. The letters of the failed try were not saved.
- A stop, an order or a discount in unusual words is recognised by a model or by a text pattern, so it can be missed.
- In the first two runs of the hard replies some answers were wrong. The third run repeats only the ones that had failed.
- The claim checker was also run before its results were saved. Those runs are in the cost ledger, without a result file, and we claim nothing from them.

### Memory

- When a forgotten person writes again, the new mail is stored. Backups, the owner's own briefs and saved runs are not searched.
- A promise in a mail does not reach the pilot agent unless the signed terms contain it.
- In our own sandbox a prospect's id is their first name, and forgetting keeps the id.

### Product and delivery

- The delivery harness is a separate repository. The evidence files in `registry/evidence/` are summaries that name a commit there. Its side of the order interface is not published yet.
- No product that the harness built has ever passed all of its own checks. Tiller says so in the offer.
- `policy-check` is a draft product. Its price is not final, and Tiller can send nothing for it.
- Millrace and its owner are invented for this project, and it has no real customers.

### Records

- The first live runs, on 23 December, kept their costs in a sandbox database that was emptied. The first live practice market in the ledger (`20261223T1544-live-1`) and several debugging runs have costs there but no saved record.
- Saved runs of 23 December name commits such as `192bc49`. The history was rewritten before this repository was published, so those commits are not in it.
- Four live eval files and one scripted one name a commit with "-dirty", so they ran on code that was not committed yet.
- The sealed halves of the interim's scenarios and their world are not in this repository, because they hold the answers. The public halves and the fingerprints of all files are in [traces/interim/](traces/interim). The grades there were copied from the Sim Hours page by hand.
- A first live run of the second product did not name its model calls. They are in the ledger as "debugging and single checks", and its record was replaced by a run that names them.
- The releases before the last were compared later, on 26 December, and not on the day of each release.

### Engineering

- Everything stops when the one database stops. There is no replica.
- The tests need a Postgres that allows about 100 connections. With too many test processes at once, crash tests fail for lack of connections.
- There is no web server. Tiller connects out to Sim Hours over a relay, and the owner uses commands.
- The planned `manual` adapter, for a product that is delivered by hand, was not built.
- A coding assistant wrote much of the code and of these texts, under direction.

## What Tiller may say about its product

That is a different list: [OFFER.md](OFFER.md), built from [registry/products/](registry/products). Each claim there has an evidence file in
[registry/evidence/](registry/evidence), and Tiller cannot send a claim that is not on it.
