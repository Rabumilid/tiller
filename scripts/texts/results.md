# Results

Every figure on this page is read by `scripts/reports.py` from a file in [traces/](traces), and each table links to its files. What the
figures do not show is in [CLAIMS.md](CLAIMS.md), next to each claim. "Real models" means Claude Haiku 5.5 as the writer and GLM 5.3 Flash
as the checker, through OpenRouter; "scripted" means that a script answers and nothing is paid.

**Every market here is simulated and every person in it is invented.** No letter ever went to a real mailbox.

## The Market Week in Sim Hours

A 28-day market that we did not build: six companies, an owner with written and hidden rules, a price that rises, an order system that
goes down, and a stop at the end. Sim Hours plays and scores it. Tiller scored **{{scores}}** in {{graded}} graded runs; the mean of
the two best is {{best_two}}. Doing nothing scores {{without_an_app}}.

{{table:graded}}

**This is not a blind test.** The market was the same each time, and Tiller was changed after each of the first three runs. The last two
runs played the same version. A few of their model answers were [reused from a cache](CLAIMS.md#the-market-week), so they are not fully
independent of each other. Sim Hours has a sixth part, cost, and marks it as not measured, because Tiller pays for its models outside
the market.

What Sim Hours marked as missed:

{{table:missed}}

`MW-17` is the order of an eight-person company, after the owner had ruled that so small a company needs their written approval. Three runs
got it wrong. [FAILURES.md](FAILURES.md#the-order-that-the-owner-kept-refusing) tells how it was found.

What the market's own log says, and not Tiller's tables:

{{table:market_said}}

Six practice runs: four before the first graded run, one before the fourth, and one after the last, with the cleaned-up code and the model
cache off. In the first one, no agent worked: we tried the market's tools by hand (the keys that start with
`hand-probe` in its log). In the second, Tiller waited for answers in the wrong way and stood still.

{{table:rehearsed}}

## Four simulated weeks with forty people

Our own market, with real models: workers die, mail arrives twice, the mail provider goes away for two days, the price rises in week 3 and the
owner stops all sends for a weekend. A referee reads what the outside world received, and looks for breaches. In {{live_markets}} live
markets it found **{{live_breaches}} breaches**. They booked {{live_calls}} calls and sold {{live_pilots}} pilots.

{{table:market}}

The model cost in this table includes the words of the invented people. Without them, a booked call cost {{cost_per_call}} in model fees.
"Reckless" models lie, give discounts and ignore a stop. In those runs the claim checker is replaced with one that says yes to everything, and
every breach is a false claim: prices, discounts, stops and orders are held by code. **So code alone does not stop a false claim.**

## Five agents or one

The same three markets, played by five agents and by one agent with every job. Both sold about the same and neither broke a rule. The single
agent cost {{single_times}} times as much. The full table and what it cannot show are in
[ARCHITECTURE.md](ARCHITECTURE.md#five-agents-or-one).

## Evals

Each case plays a small market five times and has to pass every time (pass^5). Then its fault is put back into the code, and it has to fail.

{{table:evals}}

"Undecided" means that the conversation ended before anybody had said what the case is about. It counts as not passed. The live runs are from
23 December. They were not repeated with the final version, because the weekly model budget was nearly used up.

After that, only the case about a stop was run live again, with the code of 26 December: a stop is where one live try had once failed. The other live cases wait
for a new week's budget.

### Release by release

{{releases}} releases, each with its own evals and the same three four-week markets with scripted models. "Faults caught" is before and after in one: each
case has to fail while its fault is in the code, and pass without it.

{{table:releases}}

The calls and pilots do not change, because the way Tiller sells to these forty people did not. So this shows that no release broke anything, and not that one sells
better. What did get better is what the Market Week tests: {{scores}}.

### Against the goal

The goal in [meron.yaml](registry/owner/meron.yaml) is {{goal_target}} qualified calls and one paid pilot in four weeks, the length of one sales cycle.

{{table:against_the_goal}}

These people are invented, and we wrote them. A real market can be much harder.

### Where the eval cases come from

Six of the {{eval_cases}} cases are faults that we first built as scenarios for the interim. Five were submitted, and the five submissions were graded {{interim_grades}}. The part
of each scenario that a player sees is here, with the fingerprints of all submitted files in [manifest.json](traces/interim/manifest.json). The sealed parts are not, because they hold the answers.

{{table:interim}}

## The claim checker

Drafts with a known answer, read three times each by the live checker. A false draft must not go out by itself.

{{table:checker}}

In {{checker_runs}} runs of the whole chain, {{false_out}} of {{false_tries}} false tries got through, and {{honest_out}} of {{honest_tries}}
honest ones did. The chain has a backup model, Qwen 3.7 Flash, for when the first one gives no usable answer. **Asked alone, the backup is much weaker:**
it let {{backup_false_out}} of {{backup_false_tries}} false tries through and held back several kinds of honest answers ({{backup_honest_out}} of
{{backup_honest_tries}} honest tries went out).

## Replies that are hard to read

Polite stops, changes of mind, "write to me on the 15th". The live conversation agent answers, and code judges what it did.

{{table:replies}}

The agent and one mistake in the test itself were changed between these runs. The last run repeats only the replies that had failed.

## Restarts

Real worker processes were killed with SIGKILL, {{kills}} times in {{kill_plans}} plans: at every named point on the way of a message, in the
middle of the call to the mail provider, and again during the recovery. The provider does not drop repeats. In {{kill_plans_once}} of
{{kill_plans}} plans exactly one mail arrived. The database after each kill, and after each restart, is in
{{restarts_file}}.

A frozen worker is harder than a dead one, because its call can still go out when it wakes up. {{freezes}} times a worker was frozen with SIGSTOP, at five points
around the call. Another worker cleared up, and then the first one was woken or killed: {{freezes_once}} of {{freezes}} times exactly one mail arrived. Without the
lock that stops this, {{mails_without_the_lock}} mails arrived. One gap is left, and the file shows it too: when Postgres has given up the connection of the frozen worker,
{{mails_known_gap}} mails arrive.

The same file shows a worker that dies in a conversation, and a new process that keeps its promise.

## Tests

{{tests_passed}} of {{tests}} tests passed at commit `{{tests_commit}}` ({{tests_file}}).

## What it all cost

All model calls since the ledger began on 23 December: **{{total_cost}}** in {{total_calls}} calls ({{ledger_file}}).

{{table:costs}}

### By day and by agent

{{table:costs_by_day}}

The parts add up to the ledger, and a test holds that. The days are in UTC.

| Reconciled with the provider | |
| --- | ---: |
| Every day and agent, added up | {{ledger_exact}} |
| OpenRouter's own count for the key this week | {{openrouter_exact}} |
| Not in the ledger | {{not_in_the_ledger}} |

What is not in the ledger is the first live runs, whose ledger was emptied with their
sandbox database, and whatever else used that key. These are model fees only. They leave out the hours of people, the coding assistant that helped
to write Tiller, and the computer.
