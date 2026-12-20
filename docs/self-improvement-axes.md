# Self-improvement loop: measured axes map

Purpose: extend the capability of the deliverable itself, without new third-party
dependencies, by making `tools/evolve` able to choose and gate a work axis from real
evidence. Everything below is measured at `6e400551f` unless marked INFERENCE.

## What the loop is

| Piece | File | Size |
|---|---|---|
| Improvement kernel (plan/evaluate/next/unblock) | `tools/evolve/evolve.py` | 1,239 lines |
| Deterministic metric collector (9 leanness metrics) | `tools/evolve/collect_metrics.py` | 579 lines |
| Kernel tests | `tools/evolve/test_evolve.py` | 996 lines, 26 tests OK |
| Gate | `tools/gate/run_gate.py` + `gate_spec.json` | 20 rungs (`G1` 2, `MW2` 9, `BO1` 9) |
| Release/remote guards | `scripts/release/guard.py` | 7 tests OK |

## Measured state of the loop

Collected from the shipped artifacts (`collect_metrics.py`, deterministic):

```
apk_bytes 63318340   core_bytes 62656936   exported_symbols 145
armsx3_api_symbols 144   third_party_components 25
dependency_audit_errors 0   cold_start_ms 569.0
gate_rungs_passed 0   gate_release_eligible 0
```

Against the current real verdict:

- `plan` → `BLOCKED`, reasons `["EVIDENCE_BLOCKED"]`, axis `null`.
- `unblock` → 22 actions, **all 22** classified `EVIDENCE_BUNDLE`, all eligible.
- Gate → `BLOCKED`, 0/20 rungs, `release_eligible=false`.

**Consequence:** the loop cannot start a work cycle. Every leanness axis exists but is
unreachable while the gate yields zero evidence, so improvements can only be judged by
hand. That is the first capability to fix.

## Why the gate is empty (measured)

`G1.legal_fixture` requires, from `gate_spec.json` and `run_gate.py:856-903`:

| Requirement | Present today |
|---|---|
| `boot` event with `launch_origin` in `ui`/`launcher` | `boot` exists; `launch_origin` **absent** |
| `fixture_state` event with `fixture_id`, `fixture_sha256`, `result=PASS`, `commercial_game=false`, `network=false` | **absent — no such event emitted** |
| `input` event | present (`MainActivity` `onPadUpdate`) |
| `frame` event | present (`frame_id`, `present_mono_ns`, `interval_ms`, `frame_period_ns`, `frame_work_ns`) |
| `exit` event with `clean=true` | `exit` exists; field is `reason`, no `clean` |
| `fixture_tty.log` containing `PASS` | TTY goes to `cache/TTY.log`; no PASS marker, no per-run capture |
| `before.png`, `after.png`, `uiautomator.txt`, `gate_events.jsonl`, `logcat.txt`, `frame.png` | produced ad hoc by hand, not by the app |

INFERENCE: the fixture genuinely runs (measured this session: `sysThreadCreate: 0` …
`sysThreadJoin: 0 - 0` … `Exiting thread test`, `sys_process_exit(status=0)`), so the
missing piece is **evidence plumbing**, not emulator capability.

## Axis map

### A. Loop capability (unblocks everything else)

| Axis | What changes | Gate |
|---|---|---|
| A1 `fixture_state` event | Shell emits fixture id, sha256 of the booted file, result, `commercial_game=false`, `network=false` | `G1.legal_fixture` passes for a MIT fixture run |
| A2 `launch_origin` | Shell records whether boot came from the UI button or an intent | Rung rejects non-UI launches |
| A3 per-run `fixture_tty.log` + PASS marker | Core writes TTY to a per-run file; a returning fixture produces the marker | Rung reads the file |
| A4 `exit.clean` | `exit` carries `clean` = process exit 0 and no fatal | Rung requires it |
| A5 unblock→axis bridge | `plan`/`next` may select a leanness axis under `BLOCKED`, judged only on measured artifact metrics, never implying release | All guards must stay |

Only A1–A4 create evidence. A5 is what turns evidence into a loop. A5 must not weaken
`gate_rungs_passed`, `gate_release_eligible` or `armsx3_api_symbols`.

### B. Size axes (already wired, waiting for A5)

Measured buckets on the 62,656,936 B core: LLVM 19.1 MiB symbol mass, RSX 2.5 MiB,
glslang 686 KiB, FFmpeg 562 KiB, ZSTD 367 KiB, protobuf 217 KiB, SPIRV-Cross 186 KiB,
wolfSSL 139 KiB, yaml-cpp 138 KiB, mimalloc 54 KiB, cubeb 48 KiB. `.eh_frame` 4.93 MB,
`.text` 44.5 MB, `.rodata` 10.7 MB. Export trim already consumed the 30.9 MB win.

### C. Performance axes (need hardware)

`frame` events exist and can be reduced deterministically to `mean_fps`,
`p99_frame_ms`, `pct_over_33_3ms`. `input_to_photon_p95_ms` and `thermal_drift_pct`
have no producer today; the emulator runs on SwiftShader/translation, so claiming
console-equivalent pacing from it would be false.

### D. Capability exposure (feature axes, not size)

`tools/evolve` already protects `armsx3_api_symbols`; nothing measures whether an
exposed feature actually reaches the UI. A later axis could count wired vs exported
entry points from the JNI bridge (measured earlier: 40 reachable of 144, now more after
the RPCN social slice) — INFERENCE until a counter exists.

## Plan (one gated change at a time)

1. **A1–A4 evidence plumbing**, shipped in the shell and core, verified by producing a
   real evidence bundle and running `run_gate.py` on it.
2. **A5 unblock→axis bridge** in `tools/evolve`, with tests proving no leanness win can
   change `gate_rungs_passed` or `gate_release_eligible` upward.
3. First loop iteration: a size lever from §B, evaluated by the kernel, kept only if
   `core_bytes` drops and every guard holds.
4. Performance axes stay parked until a physical ARM64 device exists; the loop must
   report them as unavailable rather than estimate them.

## Non-negotiables

- No new third-party dependency in the app or in the kernel (stdlib only).
- No fabricated evidence: a value the shell cannot know is not emitted.
- No release claim is ever derived from a leanness win.
- Every step has a command whose output is the proof.

## Measured gate ladder for `G1.legal_fixture` (wave 3)

Replayed through the real `run_gate.py` with synthetic-but-shaped events. Each step
fixes exactly the previous failure:

| Step | Bundle | Result |
|---|---|---|
| 01 | today's events | `FAIL CLIENT_ID_MISMATCH` — client_id must be `clientA`/`clientB` |
| 02 | + clientA id | `FAIL LAUNCH_NOT_VIA_UI` — `boot` carries no `launch_origin` |
| 03 | + `launch_origin: ui` | `FAIL MISSING_REQUIRED_EVENT` — no `fixture_state` |
| 04 | + `fixture_state` | `FAIL UNCLEAN_EXIT` — `exit` carries no `clean` |
| 05 | + `exit.clean: true` | `PASS` — documented detail string |
| 06 | 05 minus TTY PASS line | `FAIL FIXTURE_TTY_NO_PASS` |

Two ordering facts that cost the lane a probe each, both measured:
`launch_origin` is read from the **first** `boot` event, and `fixture_state` is read
from the **last** one (a later FAIL overrides an earlier PASS).

Hard constraint found in `run_gate.py:553-564`: `manifest.firmware {version, sha256}`
is a `FAIL` when absent, so **every** rung — G1 included — needs a declared firmware
identity. A legal MIT fixture alone cannot satisfy the gate; the firmware is a Sony
download the user must supply. That bounds what this host can ever prove.

`PASS` in TTY is only honest from `rsxtimestamp` (its source prints `PASS` when
`failures == 0 && gfx_exceptions == 0`); `threadtest` prints no such marker, so
selecting it always yields `FIXTURE_TTY_NO_PASS`.

## Verified size lever, withheld

`--icf=all` on the core link measured **−3,487,168 B (−5.57%)** with exports
unchanged (145 / 144 `_armsx3_`). Not adopted: ICF folds address-taken functions
into one body, and this core resolves guest entry points and JIT tables by
address, so a same-address assumption is exactly what a JIT-heavy build cannot
afford unverified. It stays a measured, unadopted lever until a full legal-fixture
run with firmware can prove guest execution on an ICF build.
