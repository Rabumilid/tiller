# For the owner: what is left to decide

One page. Tiller sells in simulated markets and keeps its rules there: {{live_breaches}} breaches in {{live_markets}} live four-week markets, and {{scores}} in the Market Week.
**It should not write to real people before decisions 1 and 2 are made.** Everything else can wait.

| | Decision | Recommended | If you do nothing |
| --- | --- | --- | --- |
| 1 | Which mail provider? | One that drops repeats of a key, such as an `Idempotency-Key` header | Nothing can be sent for real |
| 2 | Keep the weak backup of the claim checker? | Remove it. Drafts then wait when the first checker is away | A false claim can go out when the backup steps in |
| 3 | Spend about $0.25 on live evals for each release? | Yes, from Monday, when the weekly limit starts again | The words of the models stay untested on the newest version |
| 4 | Sell `policy-check`? | Not yet. Confirm its price, its pilot and its limits first | It stays a draft, and Tiller sends nothing for it |
| 5 | Let Millrace's pilot orders go out alone? | No. Look again after twenty approvals without a change | Each order waits for you |

## The risks behind them

1. **A message can go out twice** if a worker freezes in the middle of its call and Postgres gives up its connection. {{freezes_once}} of {{freezes}} other freezes and {{kill_plans_once}} of {{kill_plans}}
   kill plans ended with one mail ({{restarts_file}}).
2. **A false claim can get out.** The whole checker let {{false_out}} of {{false_tries}} false tries through. The backup alone let {{backup_false_out}} of {{backup_false_tries}} through and held back
   honest answers. You lose some speed without it, and no safety ([RESULTS.md](RESULTS.md#the-claim-checker)).
3. **A stop can be missed** when it is worded in an unusual way. In 18 live tries it happened once, on 23 December ([CLAIMS.md](CLAIMS.md#models)).
4. **An approval request can be worded wrongly.** Twice Tiller asked you to approve "this one order" when it was a letter. You refused, and nothing went out. It is not fixed yet
   ([CLAIMS.md](CLAIMS.md#the-market-week)).
5. **Nothing here has met a real customer.** The people are invented, and the Market Week was the same market each time.

## Money

| | |
| --- | ---: |
| All model calls since 23 December | {{ledger_exact}} |
| The weekly limit in `config/routing.yaml` | $2.50 |
| Left until Monday 28 December | {{budget_left}} |
| Model fees for one booked call in a live market | {{cost_per_call}} |

By day and by agent: [RESULTS.md](RESULTS.md#by-day-and-by-agent). OpenRouter counts {{openrouter_exact}} for the key, which also paid for calls outside this ledger.
