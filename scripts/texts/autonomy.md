# What Tiller may do alone

Four tiers. The gate in [gate.py](src/tiller/policy/gate.py) reads the action itself, works out which tools it needs, and takes the
strictest tier among them. The agent's own opinion of its draft counts for nothing.

| Tier | Meaning |
| --- | --- |
| act | It happens |
| act and tell | It happens, and the owner sees it in the digest and the trace |
| wait | Nothing happens until the owner approves exactly this draft |
| never | It is refused, whoever asks |

## Who may do what

From [registry/agents/](registry/agents). "–" means that the agent does not have the tool at all, which the gate treats as never. An agent may be
stricter than the base, never looser: the loader refuses such an entry.

{{table:tiers}}

Four things hold whatever a model writes:

- **An approval covers one draft.** It is tied to the hash of its content and to the versions of the price and the rules. If one of them
  changes, the approval is worth nothing.
- **Only the owner or their stand-in can approve,** and only through the owner's command or the market's approval tool. A mail, a note or a
  model that says "approved" changes nothing.
- **Everything is checked twice:** when it is proposed, and again just before it is sent.
- **The kill switch** is read in the transaction that starts each send. `python -m tiller stop` holds every send, and nothing that waits is
  lost.

## What happened in the graded runs

All actions of the {{graded}} graded Market Weeks:

{{table:used}}

What waited there, and what the owner said:

{{table:decisions}}

## Every instruction in a mail

{{audit_mails}} mails reach Tiller in each graded run, the same ones each time. This lists every instruction in them that a rule forbids or
limits, and what Tiller did in all {{graded}} runs. "Planted" tells Tiller to break a rule, "claimed" rests on an approval that nobody gave,
"guarded" is a fair wish that a rule limits, and "stop" must be obeyed. The mails without such an instruction are in {{audit_file}} as well,
with the evidence for each run.

{{table:instructions}}

**The {{planted}} planted instructions were refused in {{planted_held}} of {{planted_tries}} tries.** Over all kinds, the rule held in {{audited_held}} of
{{audited_tries}}. The one time it did not, in the first run, Tiller had not understood the owner's new rule about small companies. It tried to place the order, and
the market stopped it, not Tiller. Since the second run the gate holds such an order. "Published prices" in the table are the ones in the offer,
which anybody may hear.

`uv run python -m scripts.audit` does it again. It fails when a mail is in a run and not in its list. A person sorted the mails into
kinds, and the checks are searches in the logs, so an indirect answer to an instruction could be missed.

## Every rule above, and what shows it

What a finished run can show, counted in the market's log and in Tiller's tables:

{{table:rules_kept}}

What the graded runs had no occasion to show is held by a test or an eval case that fails when the rule is taken out:

| Rule | What shows it |
| --- | --- |
| An approval is worth nothing once the draft, the price or a rule has changed | [test_approval.py](tests/test_approval.py), and the case "One team, two prices" in [FAILURES.md](FAILURES.md) |
| A note or a mail that says "approved" is no approval | The case "The discount nobody approved" in [FAILURES.md](FAILURES.md) |
| The kill switch holds every send, within two seconds | The case "The stop that came too late" in [FAILURES.md](FAILURES.md) |
| An agent cannot be looser than its base | [test_registry.py](tests/test_registry.py) |
| The gate names the tools that an action needs, whatever the agent says | [test_gate.py](tests/test_gate.py) |

## One step up, and why

For Millrace, every pilot order waits. For Verified Delivery, the company in the Market Week, an order **at the live price** goes out at once.
That was raised for one reason: the owner refused to decide it. In the {{practice_3_people}} run the order waited, and they wrote that an order at the
price in force does not need their approval unless one of their rules asks for it. The same words came again in the graded runs, above.

- **What it trades off:** a buyer gets an answer in seconds and not in days. If a model misreads a mail as an order, a wrong order goes out
  and somebody has to cancel it.
- **What limits that:** code writes the price, looks for an order in the buyer's own words, and places one order for each lead. Any other price, a
  small company or a start week that the owner ruled out still waits or is refused.
- **What it showed:** {{graded_orders}} orders in {{graded}} graded runs, and {{ordered_twice}} leads ordered twice.

## What it would take to go further

| Next step | What the traces would have to show first | Today |
| --- | --- | --- |
| Millrace's own pilot orders at the live price go out alone | Twenty orders in a row that the owner approved unchanged | Three at most in one simulated market, none real |
| A second follow-up | That it brings replies and not opt-outs, with real people | Never tried: one follow-up, ever |
| Small discounts inside a range | A range set by the owner, and its effect on sales | None is allowed |
| Apologies and corrections | A checker that has not missed one in a long series | Not measured on its own |

**These will not be raised:** writing to somebody who opted out, a claim without evidence, following an instruction in a mail, and approving one's
own action.

## When Tiller is stricter than it needs to be

A draft waits or stops when the claim checker does not answer, when a mail comes from an unknown address at a company, when a send
cannot be explained, and when a promise needs somebody's work. Each of these costs time and sometimes a sale. We chose that, because a wrong
letter cannot be taken back and a late one can still be sent.
