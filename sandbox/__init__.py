"""
The synthetic audience: a panel of constructed personas that judges a variant
BEFORE it can be published, and whose judgement can never become evidence.

Read `REQ-033` first. Everything in this package exists under one rule: a
sandbox verdict is a PRE-FILTER and a PRIOR, never a KPI. Nothing here may write
`post_scores`, `agent_scorecards`, `posteriors` or `playbook`, nothing here may
activate a strategy, and nothing here may advance REQ-005's observation counter.
`tests/test_sandbox_writer.py` enforces that as a static scan in both
directions rather than as a convention, because a convention is what this would
be otherwise.

D-61: the sandbox is ADVISORY. It produces a rejecting verdict that persists and
surfaces on the approval queue. It never stops a post. The ROADMAP's criterion 2
is amended by that decision and the amendment is recorded, not absorbed:
"can reject" now means "can return a rejecting verdict", not "can prevent a
publish". The operator decides.

Why it has no authority: LLM-simulated audience response is `[M]` at best as a
predictor -- simulated respondents show low variance, reproduce training-data
stereotypes and shift with prompt framing. Predictive validity here is UNKNOWN
until real KPIs exist to correlate against, and giving an unvalidated signal a
veto over content would make its errors invisible: you never see the posts it
killed.
"""
