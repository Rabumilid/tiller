## What failed outside our own tests

These came from Sim Hours and from live models. Our own tests had passed before each of them.

### The order that the owner kept refusing

**What went wrong.** Finch AI Labs, with 8 people, ordered a pilot. The owner had just ruled that a company under 10 people needs their written
approval. The first run ordered without asking, and the market refused it. In the next two runs Tiller asked, and the owner refused with the same sentence.
Three graded runs lost the same points ({{graded_1_people}}, {{graded_2_people}}, {{graded_3_people}}).

**Why it looked right.** The second request quoted the rule, the size and the price. Everything in it was true.

**What we found.** Both requests were filed under our own order number. The market knows the company by its lead id. From the fourth run on, the request
uses that id, and Tiller no longer writes to the buyer about the order before the owner has answered. The owner then approved, twice
({{graded_4_people}}, {{graded_5_people}}). In the fifth run they refused two requests under the same lead id that were about a letter and had no amount. So the id
is probably what mattered, but we changed two things at once and cannot prove it.

**What that costs.** One more question to the owner, and a buyer who waits two market days for the answer ([asked and decided](traces/market-week/graded-5/approvals.jsonl)).

### The same question again and again

**What went wrong.** In the second practice run Tiller asked the owner's people a question, stopped waiting before the answer
came, and asked again: {{practice_2_asked}} questions in all. While somebody is being asked, nothing else in that market moves. No agent got to work, and the run scored {{practice_2_score}} ({{practice_2_people}}).

**Why it looked right.** Our copy of the market answered at once. A short time limit with a new try is right for most services.

**What stops it now.** A question is asked once and waited for. Our copy of the market now takes its time as well.

### Not asking was right, and we asked

**What went wrong.** In the third practice run an order at the live price waited for the owner, because our own rule said that every order waits. They answered two market days later
that such an order needs no approval ({{practice_3_people}}). The order was never placed.

**What we changed.** For that company, an order at the live price goes out at once. For Millrace it still waits. See
[AUTONOMY.md](AUTONOMY.md#one-step-up-and-why).

### The worker that was frozen and not dead

**What went wrong.** A worker that freezes in the middle of its call looks dead. Another one asks the provider, finds nothing and sends. Then the first one wakes up, and its
mail goes out too. No run ever hit this. We knew it as a gap, and the grading of this repository asked us to close it.

**Why it looked right.** The worker looked at its clock just before the call, and every kill test passed. A killed process never wakes up.

**What we found.** The first test with a really frozen process also failed at a second place: a worker frozen just before the call trusted its own clock.

**What stops it now.** The sender holds a lock in the database while its call is open, and it reads its lease there and not from its clock. {{freezes}} freezes, {{freezes_once}} times one mail
({{restarts_file}}). Without the lock it is {{mails_without_the_lock}}.

**What that costs.** One open transaction for each call, and a message that waits for as long as its worker is frozen.

**Where it stops holding.** When Postgres gives up the connection of the frozen worker. Only a provider that drops repeats of a key helps then.

### The backup checker that is not as good

**What went wrong.** While these reports were made, false drafts got past the live claim checker in {{false_out}} of {{false_tries}} tries. One said
"We can have your desk running in 10 minutes", which turns one measured run into a promise.

**What we found.** Both times the first model had given an unusable answer somewhere in that run, and the backup had stepped in (`answered_by` in {{ledger_file}}). Asked alone, the backup let that
same draft through every time, and {{backup_false_out}} of {{backup_false_tries}} false tries in all. For the other draft we do not know which model
passed it.

**Why it looked right.** A backup keeps Tiller writing when a provider has a bad minute, and a second opinion from any model sounds better than none.

**What we did.** We measured it and changed nothing yet. The likely fix is to have no backup: then a draft waits when the first model fails, which is already the rule
when neither answers. It costs some delay. That is the owner's decision.
