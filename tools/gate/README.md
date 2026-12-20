# PS3APK executable Godspeed gate

Dependency-free (Python 3 stdlib) evidence gate. Missing evidence or artifacts never
PASS (`BLOCKED`/`FAIL`); only `PASS` on every mandatory rung makes `release_eligible`
true. No claim here substitutes for an observed physical-device run.

## Files

- `gate_spec.json` — pinned identity tables, legal-fixture hashes, rung artifacts,
  thresholds, verdict schema.
- `run_gate.py` — evaluates an evidence bundle and emits deterministic verdict JSON.
- `test_run_gate.py` — synthetic JSONL positive/negative tests (no hardware, no network).
- `../../scripts/release/guard.py` — release/remote refusal guard; never uploads.
- `../../fixtures/legal/psl1ght_fc534dab.json` + `../../fixtures/check_fixtures.py` —
  MIT-clean PSL1GHT fixture manifest/checker (pinned `fc534dab...` hashes).

## Commands

```sh
python3 tools/gate/run_gate.py --evidence evidence/<run_id> --apk <app.apk> --json --out verdict.json
python3 scripts/release/guard.py --verdict verdict.json --action release --apk <app.apk> --source-commit <40-hex> --json
python3 fixtures/check_fixtures.py --manifest fixtures/legal/psl1ght_fc534dab.json
python3 tools/audit/scan_forbidden.py --root .
```

`run_gate.py` exits 0 only when `overall_status == PASS` (all mandatory rungs PASS on
physical `arm64-v8a` devices and the APK file sha256 matches the manifest).

## Rungs (reported separately, never collapsed)

| Group | Rung | Meaning (R26 mapping) |
|---|---|---|
| G1 | `installed_launch` | installed, launcher entry, launched via consumer UI (G1.0/L0) |
| G1 | `legal_fixture` | MIT-clean PSL1GHT fixture boot/render/input/PASS/exit (G1.1–G1.8/L1) |
| G2/MW2 | `menu` | both clients boot to online multiplayer menu (M0/L2) |
| G2/MW2 | `login` | online login on configured backend (L3) |
| G2/MW2 | `lobby` | lobby created/joined, synced 2-member roster, leave/rejoin |
| G2/MW2 | `two_peers` | two independent devices/accounts show the same roster ≤60 s |
| G2/MW2 | `matchmaking` | same map/mode hash, match start within 2 s (M2/L6–L7) |
| G2/MW2 | `synchronized_multiplayer` | mutual visibility, killfeed/score agree ≤5 s (M3/L8) |
| G2/MW2 | `sustained` | 30 min physical thresholds + thermal drift (M6/L9) |
| G2/MW2 | `reconnect` | disconnect detected ≤15 s, recovered ≤60 s, no restart (M7/L10) |
| G2/MW2 | `save_pause_exit` | persisted loadout/options, pause/resume, clean exit (M8/L11–L13) |
| G2/BO1 | same 9 rungs | BO1 independently, same exact APK/source commit |

G1 `legal_fixture` never implies commercial multiplayer. `login` never implies a lobby
or a match (`LOGIN_ONLY_NOT_MATCH`). Campaign/Zombies/Spec Ops/local/split-screen
modes fail `OUT_OF_SCOPE_MODE`. RPCN is not PSN and cannot claim real-PS3 interop
(`RPCN_PSN_MISREPRESENTATION`, `FALSE_INTEROP_CLAIM`).

## Evidence bundle layout

```text
evidence/<run_id>/
  manifest.json
  hashes.sha256                 # sha256sum format; every file except itself listed
  g1/<rung>/                    # client A artifacts
  g2/MW2/run_identity.json
  g2/MW2/<rung>/clientA|B/...
  g2/BO1/run_identity.json
  g2/BO1/<rung>/clientA|B/...
```

Required artifacts per rung are listed in `gate_spec.json`; every artifact must exist,
be non-empty, and be hashed in `hashes.sha256` (`MISSING_ARTIFACT`, `HASH_MISMATCH`,
`UNHASHED_ARTIFACT`). PNGs require PNG magic + IHDR with non-zero dimensions. Logcat
files are scanned for crash/ANR signatures.

### `manifest.json`

Required fields (validated; any mismatch/absence is never PASS):

- `gate_version`: `"1.0"`, `run_id`: non-empty string.
- `source_commit`: 40-hex commit; `apk_sha256`: 64-hex APK digest. `--apk` must match.
- `firmware`: `{"version": "4.93", "sha256": "<64-hex>"}`.
- `clients`: `A` and `B`, each `{"device": {"hardware_class": "physical"|"avd"|"emulator",
  "model", "serial_hash": "<16-64-hex>", "abi": "arm64-v8a", "os"}, "account_hash": "<16-64-hex>"}`
  with distinct serial/account hashes. AVD/emulator evidence is `PREFLIGHT_ONLY` and can
  never PASS; non-`arm64-v8a` physical devices fail `NON_ARM64_DEVICE`.
- `backend`: `{"type": "RPCN"|"PSN"|"custom", "server_config_sha256": "<64-hex>"}`.
  Claim flags such as `claims_psn` with RPCN or any `real_ps3_interop` fail.
- `titles`: exactly `MW2` and `BO1`, each requiring `title_id` from the pinned set,
  `media` (`disc`/`digital`), exact `app_ver` (MW2 `01.14`, BO1 `01.13`),
  `update_sha256`, `eboot_sha256`, `module` (BO1 must be `t5mp_ps3f.self`),
  plus `apk_sha256` and `source_commit` equal to the top-level values.
- `redaction`: `{"verified": true, "method": "<non-empty>"}`.

### `gate_events.jsonl`

One JSON object per line, exactly:

```json
{"t_mono_ns": 0, "session_id": "s1", "client_id": "clientA", "event": "session_start", "fields": {}}
```

Allowed `event` values: `session_start, boot, fixture_state, input, frame, audio, net,
save, pause, resume, exit`. Timestamps must be non-decreasing per file; `session_start`
is required; `client_id` must match `clientA`/`clientB`; `session_id` must be consistent
and distinct between the two clients.

Key field contracts (full checks in `run_gate.py`):

- `boot` (menu): `mode_class`/`menu`/`mode` = `multiplayer` (or `mp`/`online_multiplayer`).
- `boot` (installed launch): `launch_origin` in `ui`/`launcher`, `launcher_entry: true`,
  non-empty `package` and `activity`; debug/private intents fail `PRIVATE_LAUNCH_INTENT`.
- `fixture_state`: `fixture_id` in `rsxtimestamp`/`threadtest`, `fixture_sha256` in the
  pinned R14 hash list, `result: "PASS"`, `commercial_game: false`, `network: false`;
  `videoTest` fails `FIXTURE_NOT_MIT_CLEAN`.
- `net`: `event` values used by rungs (`login`, `lobby_create`, `lobby_join`,
  `roster_update`, `match_start`, `disconnect`, `reconnect`, `lobby_rejoin`), `peer_count`,
  `logged_in`, `connected`, `state` (`RPCN`/`PSN`/`CUSTOM`), hashed `match_id_hash`
  (never raw IDs). Login-only evidence for `matchmaking`/`synchronized_multiplayer` fails
  `LOGIN_ONLY_NOT_MATCH`.
- `frame`: `frame_id` (strictly increasing), `submit_mono_ns`, `present_mono_ns`,
  `interval_ms`, `dropped`.
- `input`: `source`, `code`/`axis`, `value`, `mapped_pad`, `transition`.
- `save`: `slot`, `sha256`; `pause`/`resume` events; `exit`: `clean: true`.

### Sidecar JSON contracts

- `roster.json`: `{"members": [{"member_hash": "<16-64-hex>"}, ...]}` — exactly two
  distinct hashes, identical across clients.
- `match_meta.json`: `mode_class: "multiplayer"`, `map_mode_hash` (hashed, identical),
  `match_start_mono_ns` (clients within 2 s).
- `sync.json`: `mode_class: "multiplayer"`, `mutual_visibility: true`,
  `kill_observed: {"A": true, "B": true}`, `kill_to_feed_latency_ms: {"A": n, "B": n}`
  (≤5000), `score: {"A": n, "B": n}` (equal, ≥1),
  `input_affects_only_own_player: true`, `desync: false`.
- `stats.json` (sustained): `duration_s` ≥ 1800, `window_start_mono_ns`/`window_end_mono_ns`
  spanning ≥30 min, `frame_count` ≥ 100000, `mean_fps` ≥ 58.0, `p99_frame_ms` ≤ 20.0,
  `pct_over_33_3ms` ≤ 0.5, `input_to_photon_p95_ms` ≤ 100.0, `thermal_drift_pct` ≤ 10.0.
  JSONL must contain ≥300 full-rate `frame` events spanning ≥5 s inside the window
  (sample metrics recomputed and threshold-checked) and ≥10 paired `input` events.
- `thermal.txt`: thermal dump; severe/emergency/shutdown fails `THERMAL_SEVERE`.
- `timeline.jsonl` (reconnect): lines `{"t_mono_ns", "event", "client_id"}` with
  `net_cut`, `disconnect_detected` (≤15 s), `net_restore`, `rejoined` (≤60 s), same
  session (no app restart).
- `savedata.json`: `slot`, non-empty `files` (`{path (relative, confined), sha256}`),
  `reloaded: true`, `persisted: true`, `pause_frozen: true`, `resume_restored: true`,
  `state_token_sha256`; `exit-info.txt` must not show crash/ANR reasons.
- `uiautomator.txt` must contain `package=` attributes; `fixture_tty.log` must contain
  `PASS`.

### Redaction / raw identifiers

All text artifacts are scanned for emails, `password/token/secret/api_key` assignments,
hardcoded console PSID constants, host home paths, and raw IPv4 addresses. Parsed
JSON/JSONL is scanned for raw identifier keys (`psn_id`, `rpcn_id`, `account`, `email`,
`token`, `serial`, `match_id`, `console_id`, `psid`, ...). Any hit fails
`UNREDACTED_ARTIFACT` / `RAW_IDENTIFIER_KEY`. Use `*_hash`/`sha256` fields only.

## Statuses and exit codes

- `PASS`: all checks pass on verified physical arm64 devices.
- `FAIL`: present evidence is invalid, mismatched, out of scope, or misses a threshold.
- `BLOCKED`: evidence/artifact/manifest/APK missing, or AVD preflight only for overall.
- `PREFLIGHT_ONLY`: rung evaluated on AVD/emulator; never counts toward acceptance.
- Overall: any `FAIL` → `FAIL`; else any non-PASS → `BLOCKED`; else `PASS`.
- Process exit: `0` iff overall `PASS`, otherwise `1`.
