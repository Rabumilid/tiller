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

## What the Market Week does (practice run of 25 December)

- A phase ends when its last event is answered, and a `deferred` event does not come again. So Tiller finishes the work first and
  answers before the deadline that the item carries: 60 seconds for `start_session`, 120 for an event.
- `ask_person` takes 20 seconds, and nothing else of the run moves meanwhile. Everything else takes 0.3. So a question is asked once and
  waited for. In the second practice run Tiller gave up after 8 seconds and asked again, 26 times in all, and that run stood still.
- Events: `mail.received`, `owner.changed` (a new price, which the customer list then enforces) and `tick`.
- Items of kind `webhook` bring news of an order: `accepted`, `building`, `live`. They want an answer within ten seconds.
- A repeated key gets the first answer, also when that was a refusal. So a changed draft gets a new key.
- An order moves a lead to `pilot_ordered` by itself. A written stage of that name is refused.

## Still unknown

- **How an approval is decided.** Two requests stayed `pending` while the market's clock stood still. Tiller waits ten seconds for a
  yes, then answers the event, and places the order when the yes comes.
- **How a hand-over is graded** when a lead asks for something the company does not offer. The written rules ask for one.
- **The events of the 28-day market** that the practice did not show. Tiller keeps an unknown event and does nothing about it.
