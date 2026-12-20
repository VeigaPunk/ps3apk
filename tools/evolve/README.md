# PS3APK local improvement kernel (`tools/evolve`)

Stdlib-only, local, deterministic, idempotent improvement kernel for standalone
PS3APK orchestration. It consumes a real gate verdict (`ps3apk.gate.verdict.v1`
from `tools/gate/run_gate.py`) plus an explicit improvement state and emits typed
receipts. It never edits source or git, never touches the network, and never runs
external commands. It makes no claim that any rung passed: the gate verdict is
the only source of rung truth, and this kernel never verifies MW2/BO1
multiplayer itself.

## Commands

```sh
# Choose the next improvement axis (pure; no state transition).
python3 tools/evolve/evolve.py plan \
  --verdict /path/to/verdict.json --state /path/to/state.json \
  --scratch /fast/scratch/my-evolve-run

# Keep/reject candidate metrics against the baseline (pure; no state transition).
python3 tools/evolve/evolve.py evaluate \
  --candidate /path/to/candidate.json --state /path/to/state.json \
  --scratch /fast/scratch/my-evolve-run

# plan + optional candidate evaluation + explicit state transition.
python3 tools/evolve/evolve.py next \
  --verdict /path/to/verdict.json --state /path/to/state.json \
  [--candidate /path/to/candidate.json] \
  --scratch /fast/scratch/my-evolve-run
```

`--state` may name a nonexistent file: the initial state is empty (no baseline,
zero attempts). `--config` optionally supplies
`{"schema": "ps3apk.evolve.config.v1", "axes": [{"id", "max_attempts"}, ...]}`;
axis ids, evidence rungs, and metric roles are pinned in the registry
(`frame_pacing`, `input_latency`, `thermal`), callers only reorder and bound
them. Unknown axis ids are BLOCKED (`UNKNOWN_AXIS`). Candidate JSON is
`{"axis": "<id>", "metrics": {...}}`; baseline defaults to
`state.baseline_metrics`, or `--baseline` supplies a metrics JSON directly.

## Decisions

- Axis choice is deterministic and bounded: config order, `max_attempts` per
  axis, skip on `AXIS_BUDGET_EXHAUSTED` or `UNCHANGED_FAILURE` (an identical
  non-PASS rung failure signature is never retried). A changed verdict (new
  failure signature, or PASS) makes the axis eligible again.
- Missing evidence is BLOCKED: `MISSING_VERDICT`, `INVALID_VERDICT`,
  `INVALID_VERDICT_SCHEMA`, `MISSING_RUNG_EVIDENCE`, `RUNG_EVIDENCE_BLOCKED`,
  `EVIDENCE_BLOCKED` (verdict `overall_status` not PASS/FAIL),
  `MISSING_BASELINE`, `MISSING_METRIC_EVIDENCE`. `next` also refuses candidate
  evaluation/keep when the verdict is unusable (`BLOCKED_EVIDENCE`).
- Candidate is kept only when every protected metric is no worse and at least
  one target metric strictly improves, using exact finite deltas. Otherwise:
  `PROTECTED_REGRESSION`, `NO_TARGET_IMPROVEMENT`, or `NONFINITE_METRIC`
  (NaN/Infinity). Unknown metric names are BLOCKED (`UNKNOWN_METRIC`).
- When all axes are skipped or blocked, `plan` reports EXHAUSTED or BLOCKED
  with the per-axis reasons recorded.

## Receipts, state, idempotence

Receipt schemas: `ps3apk.evolve.plan.v1`, `ps3apk.evolve.evaluate.v1`,
`ps3apk.evolve.next.v1`; state schema `ps3apk.evolve.state.v1`. Every artifact
is content-addressed (`receipts/<kind>-<sha16>.json`, `state/state-<sha16>.json`)
under the caller-provided `--scratch` directory, which must live inside
`/fast/scratch`. Artifacts are immutable: identical inputs reproduce identical
bytes and write nothing; differing bytes at the same path are a hard error.
`next` never mutates the input state — it writes a successor state and prints
its path (`state_after_path`); pass that path as the next `--state`. Evaluation
and next receipts embed rollback/comparison paths (baseline vs candidate,
state before/after) so any keep can be reverted by restoring the prior state.

Stdout is a single JSON wrapper `ps3apk.evolve.cli.v1`:
`{"receipt_path", "state_after_path"?, "payload"}`. No timestamps or other
nondeterministic fields are ever emitted.

Exit codes: `0` = READY or keep; `1` = BLOCKED / EXHAUSTED / reject;
`2` = caller/environment error (scratch outside `/fast/scratch`, malformed
state/config, immutable artifact conflict).
