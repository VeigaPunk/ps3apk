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

# Classify a BLOCKED/FAIL verdict into concrete, typed, bounded next actions.
python3 tools/evolve/evolve.py unblock \
  --verdict /path/to/verdict.json --state /path/to/state.json \
  [--config /path/to/config.json] \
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

## `unblock` blocker classification

`unblock` turns `verdict.findings` (and metric-referencing rung failure
reasons) into deterministic actions. Every finding is classified and counted;
unknown codes are never dropped. Pinned class precedence:

1. `EVIDENCE_BUNDLE`: `MISSING_MANIFEST`, `MISSING_HASHES_MANIFEST`,
   `MISSING_ARTIFACT`, `UNHASHED_ARTIFACT`, `HASH_MISMATCH`
2. `PHYSICAL_DEVICE`: `PREFLIGHT_ONLY`, `NON_ARM64_DEVICE`
3. `EVIDENCE_REDACTION`: `UNREDACTED_ARTIFACT`, `RAW_IDENTIFIER_KEY`
4. `EVIDENCE_SCOPE`: `OUT_OF_SCOPE_MODE`, `LOGIN_ONLY_NOT_MATCH`,
   `RPCN_PSN_MISREPRESENTATION`, `FALSE_INTEROP_CLAIM`, `THERMAL_SEVERE`
5. `METRIC_AXIS`: non-PASS rung failure reasons referencing pinned metrics:
   `mean_fps`, `p99_frame_ms`, `pct_over_33_3ms` -> `frame_pacing`;
   `input_to_photon_p95_ms` -> `input_latency`; `thermal_drift_pct` -> `thermal`
6. `UNCLASSIFIED`: any other finding code

Each action has a deterministic `action_id` (`<class>:<code>:<scope>`), sorted
unique `blocker_codes`, `blocker_count`, `required_inputs` (for example
`evidence-bundle`, `physical-arm64-device`, `legal-firmware-4.93`,
`game-media`), a `verification` string describing how to prove the blocker is
gone, `attempts`, `max_attempts`, and `eligible`. Actions are ordered by class
priority, then `action_id`. The payload schema is
`ps3apk.evolve.unblock.v1` and includes `findings_total`,
`findings_classified`, `verdict_signature`, `actions`, and `state_after`.
A PASS verdict returns `status: NOTHING_TO_UNBLOCK` with no actions.

### Bounded attempts

Per-action attempts are tracked in `state.unblock_actions` as
`{action_id: {attempts, last_verdict_signature}}`. `max_attempts` defaults to
`1` and can be overridden in the config:

```json
{
  "schema": "ps3apk.evolve.config.v1",
  "unblock": {
    "max_attempts": 1,
    "classes": {"EVIDENCE_BUNDLE": 2},
    "actions": {"EVIDENCE_BUNDLE:MISSING_MANIFEST:": 3}
  }
}
```

A top-level `max_attempts` is also accepted as the unblock default; existing
`axes` config entries remain valid and optional for `unblock`. Attempts are
counted per action for the current `verdict_signature` (hash of the verdict's
findings and rung failure reasons). Rerunning the identical verdict skips
actions with typed reasons: `AXIS_BUDGET_EXHAUSTED` when `attempts >=
max_attempts`, otherwise `UNCHANGED_FAILURE` (an identical failure is never
retried). A changed verdict signature resets the action's attempt budget and
re-enables it. If any action is eligible the payload status is `READY`;
otherwise `EXHAUSTED` with the sorted skip reasons. An unusable verdict
(missing file, invalid JSON/schema, unsupported status) yields `BLOCKED` with
typed reasons.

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
- Candidate is kept only when no protected or target metric gets worse and at
  least one target metric strictly improves, using exact finite deltas. Otherwise:
  `PROTECTED_REGRESSION`, `TARGET_REGRESSION`, `NO_TARGET_IMPROVEMENT`, or `NONFINITE_METRIC`
  (NaN/Infinity). Unknown metric names are BLOCKED (`UNKNOWN_METRIC`).
- When all axes are skipped or blocked, `plan` reports EXHAUSTED or BLOCKED
  with the per-axis reasons recorded.

## Receipts, state, idempotence

Receipt schemas: `ps3apk.evolve.plan.v1`, `ps3apk.evolve.evaluate.v1`,
`ps3apk.evolve.next.v1`, `ps3apk.evolve.unblock.v1`; state schema
`ps3apk.evolve.state.v1`. Every artifact
is content-addressed (`receipts/<kind>-<sha16>.json`, `state/state-<sha16>.json`)
under the caller-provided `--scratch` directory, which must live inside
`/fast/scratch`. Artifacts are immutable: identical inputs reproduce identical
bytes and write nothing; differing bytes at the same path are a hard error.
`next` and `unblock` never mutate the input state — they write a successor
state and print its path (`state_after_path`); pass that path as the next
`--state`. Evaluation and next receipts embed rollback/comparison paths
(baseline vs candidate, state before/after) so any keep can be reverted by
restoring the prior state. Rerunning `unblock` with identical inputs reuses the
same content-addressed receipt and state paths and writes nothing new.

Stdout is a single JSON wrapper `ps3apk.evolve.cli.v1`:
`{"receipt_path", "state_after_path"?, "payload"}`. No timestamps or other
nondeterministic fields are ever emitted.

Exit codes: `0` = READY, `NOTHING_TO_UNBLOCK` (PASS verdict), or keep;
`1` = BLOCKED / EXHAUSTED / reject; `2` = caller/environment error (bad args,
scratch outside `/fast/scratch`, malformed state/config, immutable artifact
conflict).
