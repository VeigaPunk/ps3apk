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
(`frame_pacing`, `input_latency`, `thermal`, `apk_size`, `core_size`,
`symbol_surface`, `dependency_surface`, `dependency_audit`, `cold_start`),
callers only reorder and bound them. `frame_pacing` stays first in
`DEFAULT_CONFIG`; the six leanness axes are appended after the existing three.
Unknown axis ids are BLOCKED (`UNKNOWN_AXIS`). Candidate JSON is
`{"axis": "<id>", "metrics": {...}}`; baseline defaults to
`state.baseline_metrics`, or `--baseline` supplies a metrics JSON directly.

## Leanness metrics, axes, and guards

The registry requires 15 metrics per evaluated axis: the six existing
performance metrics (from gate sustained evidence) plus nine leanness/guard
metrics collected by `tools/evolve/collect_metrics.py`.

| Metric | Unit | Direction | Role | Source |
|---|---|---|---|---|
| `apk_bytes` | bytes (int) | `min` | target of `apk_size` | `Path(apk).stat().st_size` |
| `core_bytes` | bytes (int) | `min` | target of `core_size` | ZIP_STORED APK entry `lib/arm64-v8a/libarmsx3-core.so`, cross-checked with the core file size |
| `exported_symbols` | count (int) | `min` | target of `symbol_surface` | defined (`st_shndx != 0`) GLOBAL/WEAK symbols in core `.dynsym` |
| `third_party_components` | count (int) | `min` | target of `dependency_surface` | audit `matrix` entries with `effective is true` |
| `dependency_audit_errors` | count (int) | `min` | target of `dependency_audit` | `len(summary.invariants_failed_errors) + summary.blocked_count` |
| `cold_start_ms` | ms (float) | `min` | target of `cold_start` | median of `coldstart.json` `samples_ms` or logcat `Displayed` samples |
| `armsx3_api_symbols` | count (int) | `max` | guard | defined GLOBAL/WEAK `.dynsym` names starting with `_armsx3_` |
| `gate_rungs_passed` | count (int) | `max` | guard | verdict rungs with `status == "PASS"` |
| `gate_release_eligible` | 0/1 (int) | `max` | guard | verdict `release_eligible` (`1` for `true`, `0` for `false`) |

Six single-target axes are appended after the existing three (`frame_pacing`
stays first in `DEFAULT_CONFIG`):

| Axis | Evidence rungs | Target metric | Protected metrics |
|---|---|---|---|
| `apk_size` | `[]` | `apk_bytes` | the other 14 metrics (six perf + five other leanness + three guards) |
| `core_size` | `[]` | `core_bytes` | the other 14 metrics |
| `symbol_surface` | `[]` | `exported_symbols` | the other 14 metrics |
| `dependency_surface` | `[]` | `third_party_components` | the other 14 metrics |
| `dependency_audit` | `[]` | `dependency_audit_errors` | the other 14 metrics |
| `cold_start` | `["G1.installed_launch"]` | `cold_start_ms` | the other 14 metrics |

Single-target axes avoid multi-target masking: evaluation rejects only
*protected* regressions, so with two targets a worsened target could be hidden
by an improved one. Each leanness axis protects every other registry metric,
and the existing `frame_pacing`, `input_latency`, and `thermal` axes now also
protect the six leanness targets and three guards, so a performance win that
grows the APK/core, drops API symbols, or regresses gate results is rejected
(`PROTECTED_REGRESSION`).

Guard semantics:

- `armsx3_api_symbols` prevents shrinking the `_armsx3_*` public API while
  minimizing `exported_symbols`; removing a `_armsx3_*` export is a protected
  regression.
- `gate_rungs_passed` and `gate_release_eligible` prevent keeping a smaller
  build whose gate results got worse (for example when `next` evaluates a
  `FAIL` verdict). They are scalar guards: equal counts/flags do not prove the
  same set of rungs passed. Strict rung-set equivalence requires a `PASS`
  baseline or a stricter gate comparison.
- `gate_release_eligible` is emitted as integer `0`/`1`, never a JSON boolean,
  because metric evaluation rejects booleans.

### Artifact-only evaluation (gate verdict is `BLOCKED`)

The gate is `BLOCKED` until real title evidence exists, which used to stop the
loop at `EVIDENCE_BLOCKED` with no axis. `plan` now yields a runnable axis in
that state under an explicit mode:

- `evidence_mode: "ARTIFACT_METRICS_ONLY"` and `release_eligible: false` on the
  plan payload.
- Only **rung-free** axes (`rungs: []`, i.e. the six leanness axes) are
  actionable. `frame_pacing`, `input_latency` and `thermal` stay `BLOCKED` with
  `EVIDENCE_BLOCKED`, and `next` refuses a perf candidate with
  `RUNG_EVIDENCE_REQUIRED`.
- `evaluate_metrics(..., measured_only=True)` requires only the metrics measured
  on both sides, but the three guards stay mandatory and must be **strictly
  equal**; any movement is `GUARD_DRIFT` and blocks.
- A `KEEP` under this mode copies the candidate's non-guard metrics into
  `state.baseline_metrics` and re-pins `gate_release_eligible` from the verdict,
  so a hand-edited `1` can never be laundered into the baseline.

`evaluate --artifact-only --candidate <new> --baseline <old>` runs the same
judgement without a plan, which is the quick way to compare two builds:

```sh
python3 tools/evolve/collect_metrics.py --apk new.apk --core new.so \
  --audit audit.json --verdict verdict.json --evidence cold/ --axis apk_size \
  --out new.json
python3 tools/evolve/evolve.py evaluate --artifact-only \
  --candidate new.json --baseline old.json --scratch /fast/scratch/ev
```

Baseline migration: baselines captured before these metrics existed contain
only the original six performance metrics. Because every protected metric is
required, old baselines return `BLOCKED` / `MISSING_METRIC_EVIDENCE` until a
fresh full 15-metric baseline is collected (the nine collector metrics merged
with the six sustained-performance metrics).

## Metric collector (`tools/evolve/collect_metrics.py`)

`collect_metrics.py` is an executable Python 3 script that uses only the
standard library (`argparse`, `json`, `math`, `re`, `statistics`, `struct`,
`sys`, `zipfile`, `hashlib`, `pathlib`). It runs no subprocess, performs no
network access, reads no wall clock, and requires every input path explicitly:

```sh
python3 tools/evolve/collect_metrics.py \
  --apk /path/to/app.apk \
  --core /path/to/libarmsx3-core.so \
  --audit /path/to/audit.json \
  --verdict /path/to/verdict.json \
  --evidence /path/to/cold-evidence \
  --out /fast/scratch/my-evolve-run/metrics.json
```

Output is written deterministically as
`json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n"` with
 shape `{"axis": "leanness", "metrics": {...}}` containing exactly the nine
 metrics listed above (finite int/float values, no booleans, no extra keys).
 No output file is written when any validation fails.

The output covers the nine leanness/guard metrics only. Merge its `metrics`
object with the six sustained-performance metrics (`mean_fps`, `p99_frame_ms`,
`pct_over_33_3ms`, `input_to_photon_p95_ms`, `thermal_drift_pct`, `duration_s`)
to form a full 15-metric baseline, or copy its `metrics` into a candidate and
set `axis` to the axis being evaluated.

Evidence rules:

- `apk_bytes` / `core_bytes`: `apk_bytes` is the APK file size; if
  `verdict.identity.apk_sha256` is a non-empty string, the APK SHA-256 is
  verified case-insensitively. `core_bytes` requires APK entry
  `lib/arm64-v8a/libarmsx3-core.so` with `compress_type == 0` (`ZIP_STORED`)
  and cross-checks `file_size` against `--core`.
- `exported_symbols` / `armsx3_api_symbols`: pure-Python ELF64 little-endian
  parse of `--core` (validates magic, class `2`, data `1`), reading only the
  header, section headers, `.dynsym`, and linked `.dynstr` slices. Defined
  (`st_shndx != 0`) GLOBAL/WEAK symbols are counted; `armsx3_api_symbols`
  counts those whose NUL-terminated name starts with `_armsx3_`.
- `third_party_components` / `dependency_audit_errors`: audit JSON must be an
  object with `schema == "armsx3-deps-audit/1"`, a `matrix` list, and a
  `summary` object. `third_party_components` counts `matrix` entries with
  `effective is True`; `dependency_audit_errors` is
  `len(summary.invariants_failed_errors) + summary.blocked_count` with type
  checks (list, non-negative non-bool int).
- `cold_start_ms`: prefers `coldstart.json` (the `--evidence` file itself when
  named `coldstart.json`, or every `coldstart.json` recursively under an
  evidence directory in sorted path order), combining non-empty `samples_ms`
  lists of finite numbers and emitting their median. An invalid or empty
  `coldstart.json` fails without falling back. Otherwise the collector scans
  `logcat.txt` or `logcat*.txt` files recursively (or the single `--evidence`
  file), matches `Displayed com\.armsx3/\.?MainActivity.*\+(\d+)ms` per line,
  deduplicates identical matched raw lines across files, and emits the median
  as a float. At least one sample is required.
- `gate_rungs_passed` / `gate_release_eligible`: verdict JSON must be an
  object with `schema == "ps3apk.gate.verdict.v1"` and a `rungs` object;
  `gate_rungs_passed` counts rung results with `status == "PASS"` across all
  groups. `release_eligible` must be a boolean and is emitted as int `0`/`1`.
- Audit freshness: `audit.meta` must be an object with a string `root` and a
  non-empty `input_sha256` object. Every listed input is re-hashed relative
  to `root`, which itself is relative to the audit JSON's directory when it is
  not absolute; a missing file or hash mismatch fails with the stale input name.
  `meta.generated_at` and `meta.git_head` are not checked. If inputs changed,
  regenerate the committed audit (for example
  `python3 tools/deps/audit/audit.py --root . --json tools/deps/audit/audit-lead.json --quiet`,
  with the required submodules checked out);
  `python3 tools/deps/audit/audit.py --check tools/deps/audit/audit-lead.json`
  lists the inputs that changed since.

Exit codes: `0` on success; `2` on missing or invalid evidence, unreadable
paths, malformed JSON/ELF/zip data, or CLI argument errors, with a concise
error on stderr and no traceback. The collector never emits default `0`
metrics for missing evidence. Identical inputs produce byte-identical output.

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
   `input_to_photon_p95_ms` -> `input_latency`; `thermal_drift_pct` -> `thermal`;
   `cold_start_ms` -> `cold_start`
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
