<!-- Made by scripts/reports.py. Do not edit. -->
# What Millrace sells

Built from `registry/products/`, the only place where a price lives. The agents read the same entries.

## delivery-harness 0.3.0

**This product is a draft.** Its prices are not final, and Tiller can send nothing for it.

- **Price:** $750 per accepted change
- **Pilot:** $1,500. Fixed price. One new desk and one change. One pilot at a time.
- **Discounts:** none. Any other price waits for the owner

**Who it is for**

- A software company of up to 100 people
- A backlog with rule-driven support work, such as refunds, plan changes and address changes
- Rules that are written down, or that somebody can explain

**What it has done**

- It built a support desk for a simulated meal-box company in about 10 minutes, and applied a rule change in about 5. ([harness-run-01a2918e.md](../registry/evidence/harness-run-01a2918e.md))
- In the last run it received 311 deliveries, handled 275 of them in the end, and paid each order once. ([harness-run-01a2918e.md](../registry/evidence/harness-run-01a2918e.md))
- Building that desk and applying the change cost $0.21 in model fees. ([harness-run-01a2918e.md](../registry/evidence/harness-run-01a2918e.md))
- Unclear cases go to a person, and money limits are enforced in code. ([harness-money-limits.md](../registry/evidence/harness-money-limits.md))
- It has served one factory-built client so far, and that client was simulated. ([harness-clients.md](../registry/evidence/harness-clients.md))

**What it does not do**

- It does not build mobile apps or general software; only rule-driven desks.
- Its checks have never all passed. Releases so far were fallbacks.
- It has no real customers yet.
- It is not proven on the customer's own stack.

**What people ask**

- “You have no real customers.” True. It has built one desk so far, for a simulated company. That is why the pilot is small and has a fixed price.
- “Can it build our app?” No. It builds only rule-driven desks. It does not build mobile apps or general software.
- “Does it pass its own checks?” Not all of them so far. Its releases were fallbacks, which hand more cases to a person.

## policy-check 0.1.0

**This product is a draft.** Its prices are not final, and Tiller can send nothing for it.

- **Price:** $300 per written review
- **Discounts:** none. Any other price waits for the owner

**Who it is for**

- A written support policy that people read in different ways

**What it does not do**

- It reviews the policy. It changes no software.
