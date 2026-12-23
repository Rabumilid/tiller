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

## Still unknown

- **The market's own tools and event kinds.** No Week 3 market was assigned to the account on 23 December, so
  `config/simhours.yaml` is empty. When a run opens, `python -m tiller world` prints the tools.
- **The name of the token** for the world's door. The check sends none. Tiller takes `operator_token`, `app_token` or `token`,
  else any field that ends in `token`.
- **Fields of the goal** beyond its text and measure. Tiller reads a whole-number `target` if there is one. It knows no field for the
  last day, so a run's goal lasts as long as the one in `registry/owner/` (27 days) from the market's first day.
- **How to ask the owner's people.** `python -m tiller brief` lists what the brief leaves open. If the market has a tool or a
  mailbox for such questions, it is still to be connected.
