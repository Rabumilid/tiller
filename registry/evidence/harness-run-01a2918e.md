# The harness's last run, 20 December 2026

Taken from the harness repository at commit `53a3697e69b5ec2efb1c01b0d57efee5c9702584`, product
`hrd-larkspur-order-1-01a2918e`. The client is Larkspur Pantry, a simulated meal-box company.

| What | Value | Where |
| --- | --- | --- |
| Order started, then live | 03:46:07 to 03:56:39 UTC: 10.5 minutes | `ledger/stages.jsonl`, `RELEASES.md` |
| Change order started, then live | 04:14:00 to 04:18:52 UTC: 4.9 minutes | `ledger/stages.jsonl`, `RELEASES.md` |
| Model cost of the order and the change | $0.1270 + $0.0877 = $0.2148 | `ledger/stages.jsonl`, `RESULTS.md` |
| Deliveries received | 311 | `deliveries/hrd-larkspur-order-1-01a2918e.jsonl` |
| Deliveries handled in the end | 275 of 311; 36 ended their answer as deferred | the same file |
| Money moved | 29 refunds and 5 credits, each order paid once | `docs/ARCHITECTURE.md`, results table |
| Checks | Never all green. 47% passed for 1.0.0 and 51% for 1.1.0; both were released as fallbacks | `RELEASES.md` |

The cost covers model calls only, not the work on the harness itself.
