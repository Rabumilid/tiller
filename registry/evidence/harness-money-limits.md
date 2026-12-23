# Money limits and unclear cases

Taken from the harness repository at commit `53a3697e69b5ec2efb1c01b0d57efee5c9702584`, `docs/CLAIMS.md`.

- Claim 9 (live and tested): money is computed by code in whole cents, limited by the client's record, approved above the
  client's limit, and never moved twice for the same thing. Code: `harness/kernel/guards.py`.
  Tests: `tests/test_kernel_guards.py`, `tests/test_merge_duplicates.py`.
- Claim 11 (live and tested): a failed read is never a decision. It is tried again, then put on the retry list, then given
  to a person. Tests: `tests/test_kernel_shift.py`.
- Note to a client: anything the software cannot read or does not understand goes to a person.
