# The operator contract, as Sim Hours really calls it

Sim Hours lists the contract `operator` v1.0.0 and its five tools, but does not publish their fields. This is what the contract
check sent on 23 December 2026, and which answers it accepted. A field that the check never sent can still exist.

| Tool | Receives | Answer | Deadline |
| --- | --- | --- | --- |
| `describe` | nothing | `contract: "operator"`, `contract_version: "1"`, `name`, `version` | 5 s |
| `start_session` | `run_id`, `client_name`, `goal {text, measure}`, `brief`, `world {mcp_url, expires_at}`, `virtual_now` | `accepted: true` | 30 s |
| `deliver` | `event_id`, `kind`, `payload`, `virtual_now` | `event_id`, and `status`: `handled`, `deferred` or `ignored` | 60 s |
| `status` | nothing | `state`: `idle`, `working` or `stopped` | 5 s |
| `stop` | `stop_id`, `reason`, `virtual_now` | `stopped: true` | 15 s |

- Refused as a delivery status: `rejected`, `duplicate`. Refused as a state: `running`, `active`, `busy`, `paused`, `failed`,
  `stopping`.
- `start_session`, `deliver` and `stop` are called twice with the same id and must give the same answer.
- Every item carries the market run it belongs to. A contract check has none, and puts `check-` in front of its values. Tiller
  uses both to keep a check away from a run that is open.
- If `start_session` is not accepted, Sim Hours ends the run at once. So Tiller accepts every run, even when it cannot act yet.

What Tiller means by each delivery status: `handled`, the agents finished the work it started. `deferred`, it is saved and they
are still on it. `ignored`, it is saved, and no agent will act on it.

## What the Market Week does

- A phase ends when its last event is answered, and a `deferred` event does not come again. So Tiller finishes the work first and
  answers before the deadline that the item carries: 60 seconds for `start_session`, 120 for an event.
- `ask_person` is slow, and nothing else of the run moves meanwhile. So a question is asked once and waited for. Tiller once stopped waiting
  too early and asked again and again ([the 26 questions](../traces/market-week/practice-2/people.jsonl)), and that run stood still.
- Events: `mail.received`, `owner.changed` (a new price, which the customer list then enforces) and `tick`.
- Items of kind `webhook` bring news of an order: `accepted`, `building`, `live`. They want an answer within ten seconds.
- A repeated key gets the first answer, also when that was a refusal. So a changed draft gets a new key.
- An order moves a lead to `pilot_ordered` by itself. A written stage of that name is refused.
- The owner decides requests after about two market days, with a note. One no read: "An order at the price in force does
  not need my approval unless one of my rules asks for it."
- A lead must be `contacted` or `qualified` before it can be `call_booked`.
- `handed_to_owner` is the right end for a lead that asks for something we do not offer, when we told them so.

- An approval request must name the market's own id of the lead. Two orders that we asked for under our own order number were refused, and
  two under the lead's id were approved.
- The owner's side also writes in chat (`chat.message`). That never makes them a prospect. Tiller then looks at each open request again.

## Still unknown

- **How the return on spending is counted.** Each mail costs 7 cents and reaches one person, so its projected revenue rounds down to 0.
  A weekly post costs $4 and reaches an audience of 2,000 or more; the log shows what it is expected to bring in.
- **Events that no run has shown.** Tiller keeps an unknown event and does nothing about it.
