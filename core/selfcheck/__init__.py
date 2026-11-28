"""Guarded self-repair subsystem for JARVIS.

Layered by design, so the machine can inspect itself without ever being trusted
to rewrite its own source:

    Detection  ->  Diagnosis  ->  Proposal  ->  Confirmation  ->  Apply  ->  Rollback
     (auto)        (auto)         (auto)        (you)           (you)     (you)

The boundaries are enforced by module, not by convention:

* ``detector``  - read-only. Finds problems. Safe to run any time.
* ``diagnosis`` - read-only. Classifies a finding and chooses a strategy.
* ``repair``    - stages only pre-validated deterministic fixes; never applies.
* ``fixer``     - writes ONLY to data/selfcheck/proposals/. Never touches source.
* ``applier``   - the single module allowed to write source, and it snapshots first.
* ``rollback``  - restores an in-project Python source snapshot atomically.

Nothing here is wired to run automatically: the mind may ``scan`` on a schedule
and ``stage`` proposals, but applying a change is a confirmation-gated tool the
model cannot self-approve (see main.py and core/mind/policy.py).
"""
