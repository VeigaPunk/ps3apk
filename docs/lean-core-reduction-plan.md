# Lean-core reduction plan (wave 2 synthesis)

Source: 31 read-only recon notes under `/fast/scratch/ps3-android-tower/recon2/notes`
(lanes S01–S19, X20–X32), measured at commit `d60f16a1c` on the 94,317,344 B core and
re-measured after the export-surface trim at `5250b3877` on the 63,441,536 B stripped core.

## Baseline after the export trim (5250b3877)

| Metric | Value |
|---|---|
| Release APK (unsigned) | 64,083,142 B |
| Stripped core | 63,441,536 B |
| `.text` / `.rodata` / `.eh_frame` / `.eh_frame_hdr` | 45,085,656 / 10,748,216 / 5,019,100 / 766,508 B |
| `.bss` (file bytes 0) | 60,940,336 B |
| Defined dynamic symbols | 145 (144 `_armsx3_*` + `JNI_OnLoad`) |
| Runtime libraries | NDK/system only (`libz.so`, `liblog`, `libandroid`, `libamidi`, `libmediandk`, …) |

Every reduction below is **one gated change at a time**: build → measure core/APK bytes,
exports, `tools/deps/audit` and `tools/gate/run_gate.py` → keep only if no guard regresses.

## Ranking (shipped bytes first, risk second)

| # | Lane | Change | Type | Est. saved | Risk |
|---|---|---|---|---|---|
| 1 | X22 | LLVM `-DLLVM_ENABLE_UNWIND_TABLES=OFF`; `-fno-unwind-tables -fno-asynchronous-unwind-tables` on exception-free third-party C/C++ | TRIM-CONFIG | ~4.5 MB + ~0.7 MB | Full LLVM recompile; loses backtraces into LLVM/third-party |
| 2 | X32 | HLE `BIND_FUNC` trampoline army (4,462 copies) → shared dispatcher | REPLACE-ORIGINAL | ~1.75 MB | Measure-first; HLE hot path |
| 3 | X32 | Config-dead first-party UI (OSK panels, home menu, Big Picture) | TRIM-CONFIG | ~1.0 MB | Feature decision — not taken without approval |
| 4 | S15 | FFmpeg encoders/muxers not used by `cellVdec`/`cellAdec`/`cellAtracXdec` | TRIM-CONFIG | ~0.62 MB | Rebuilds FFmpeg archives |
| 5 | S05 | Replace protobuf + abseil with an original proto3 wire encoder for the 91 `np2_structs` messages | REPLACE-ORIGINAL | ~216 KB symbols now (~738 KB pre-trim) | Wire-compat risk on RPCN |
| 6 | S03 | Replace libcurl in `rpcs3/Emu/NP/clans_client.cpp` with an original wolfSSL HTTPS client; drop curl on Android | REPLACE-ORIGINAL | curl + its dependency closure | TLS/HTTP correctness; clans default-off |
| 7 | S01 | yaml-cpp emit half only (config write path) | REPLACE-ORIGINAL | ~138 KB symbols | Must match yaml-cpp byte-for-byte on emitted YAML |
| 8 | S07 | zstd `ZSTD_LEGACY_SUPPORT=0`, no dict builder | TRIM-CONFIG | ~93 KB | Old-format savestates/CHD only |
| 9 | S18 | mimalloc `-fvisibility=hidden` | TRIM-CONFIG | ~54 KB + 363 exports | None measured |
| 10 | S12 | Drop cubeb on Android (Oboe is the only exposed renderer) | DROP | ~48 KB | Unexposed alternate backend |
| 11 | S02 | pugixml `PUGIXML_NO_XPATH` | TRIM-CONFIG | ~30 KB | XPath unused in trophy/clan XML |
| 12 | S16/S17/S13/S04 | Hidden visibility for glslang/SPIRV-Cross/asmjit/SoundTouch/miniupnpc | TRIM-CONFIG | tens of KB each | None measured |
| 13 | S14 | Drop RtMidi on Android (no Java listener, no UI) | DROP | ~3 KB | Dead path |
| 14 | X23 | First-party over-provisioned tables (PPU decoder tables, 32 MiB arena) | REPLACE-ORIGINAL | RSS only, 0 APK bytes | Address-space only |
| 15 | X31 | Trim fetched submodule/LLVM inputs | TRIM-CONFIG | 0 shipped bytes | Repo footprint only |

## Clean-room replacement rules

1. Implement only from public protocol/format specifications (RFC 9110/9112, proto3 wire
   format, YAML 1.2 emit grammar, wolfSSL public API). Never copy the replaced library's
   source, comments or tables.
2. Keep the public behaviour and file formats byte-identical; prove equivalence with a
   differential test against the replaced implementation before removing it.
3. No new third-party dependency. Use only what is already linked (wolfSSL, NDK `libz`,
   Android platform libs) or original code in this repository.
4. Do not drop a user-visible capability. Features stay exposed; only unexposed or dead
   code paths may be dropped.
5. One gated change per commit. Every reduction reports: core bytes, APK bytes, export
   count, `_armsx3_*` count, dependency audit result, gate verdict, and the narrow test
   evidence that the behaviour is unchanged.
6. Every metric is a single-target axis with all other metrics protected
   (`tools/evolve`), so a smaller build that worsens any guard or rung is rejected.

## Wave-2 milestone split (disjoint paths)

- **m1-evolve-lean** — `tools/evolve/**`: leanness metrics, six single-target axes, three
  guards and a stdlib collector (X29).
- **m1-npwire** — `android/armsx3-ui/app/src/main/cpp/jni_bridge.cpp`,
  `android/armsx3-ui/app/src/main/java/com/armsx3/**`: expose the 12 RPCN social/account
  exports (friends, invites, session keepalive, account recovery) (X27).
- **m1-clanshttp** — `rpcs3/Emu/NP/clans_client.cpp`, `3rdparty/CMakeLists.txt`,
  `rpcs3/Emu/CMakeLists.txt`, `rpcs3/CMakeLists.txt`, `android/CMakeLists.txt`: original
  wolfSSL HTTPS client replacing curl for clans (S03).
- **m1-trimdrop** — `android/CMakeLists.txt`, `android/configure.sh`,
  `3rdparty/CMakeLists.txt`: low-risk build-flag trims (S02, S07, S18, S13, S04).
