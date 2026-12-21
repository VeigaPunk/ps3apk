#!/usr/bin/env python3
"""Assemble verified third-party notices into the standalone APK assets.

Inputs are pinned dependency checkouts and two license texts kept under
licenses/external. The script refuses missing sources instead of inventing
license claims. Run from any directory; output is deterministic. Besides what
tools/deps/manifests/fetch-required.sh fetches it needs the 3rdparty/zlib/zlib
submodule, whose license text stands in for the NDK sysroot's zlib.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from ps3apk_cli import StrictArgumentParser, write_atomic  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ASSET_DIR = ROOT / "android/armsx3-ui/app/src/main/assets/licenses"
THIRD_DIR = ASSET_DIR / "third-party"

# component -> (reported license, source paths relative to ROOT)
SIMPLE = {
    "Abseil": ("Apache-2.0", ["build-deps/abseil-cpp/LICENSE"]),
    "FFmpeg": ("LGPL-2.1-or-later (no --enable-gpl/--enable-nonfree)", ["licenses/external/FFmpeg-COPYING.LGPLv2.1"]),
    "LLVM": ("Apache-2.0 WITH LLVM-exception", ["3rdparty/llvm/llvm/LICENSE.TXT"]),
    "LZMA SDK": ("Public domain", ["3rdparty/libchdr/deps/lzma-26.02/LICENSE"]),
    "RtMidi": ("MIT", ["3rdparty/rtmidi/rtmidi/LICENSE"]),
    "SPIRV-Cross": ("Apache-2.0", ["3rdparty/spirv-cross/SPIRV-Cross/LICENSE"]),
    "SoundTouch": ("LGPL-2.1", ["3rdparty/SoundTouch/soundtouch/COPYING.TXT"]),
    "asmjit": ("Zlib", ["3rdparty/asmjit/asmjit/LICENSE.md"]),
    "cubeb": ("ISC", ["3rdparty/cubeb/cubeb/LICENSE"]),
    "fusion": ("MIT", ["3rdparty/fusion/fusion/LICENSE.md"]),
    "glslang": ("BSD-3-Clause and other licenses in LICENSE.txt", ["3rdparty/glslang/glslang/LICENSE.txt"]),
    "hidapi": ("BSD-3-Clause (selected from tri-license)", ["3rdparty/hidapi/hidapi/LICENSE-bsd.txt"]),
    "libchdr": ("BSD-3-Clause", ["3rdparty/libchdr/LICENSE.txt"]),
    "libpng": ("libpng", ["3rdparty/libpng/libpng/LICENSE"]),
    "librashader": ("MIT loader header; MPL-2.0 project license", ["3rdparty/librashader/LICENSE.md"]),
    "libusb": ("LGPL-2.1-or-later", ["3rdparty/libusb/libusb/COPYING"]),
    "mimalloc": ("MIT", ["3rdparty/mimalloc/mimalloc/LICENSE"]),
    "miniupnpc": ("BSD-3-Clause", ["3rdparty/miniupnp/miniupnp/LICENSE"]),
    "miniz": ("MIT", ["licenses/external/miniz-3.1.2-LICENSE"]),
    "oboe": ("Apache-2.0", ["3rdparty/oboe/oboe/LICENSE"]),
    "protobuf": ("BSD-3-Clause", ["3rdparty/protobuf/protobuf/LICENSE"]),
    "pugixml": ("MIT", ["3rdparty/pugixml/LICENSE.md"]),
    "utf8_range": ("MIT", ["3rdparty/protobuf/protobuf/third_party/utf8_range/LICENSE"]),
    "yaml-cpp": ("MIT", ["3rdparty/yaml-cpp/yaml-cpp/LICENSE"]),
    "zlib (NDK sysroot)": ("Zlib", ["3rdparty/zlib/zlib/LICENSE"]),
    "zstd": ("BSD-3-Clause", ["3rdparty/zstd/zstd/LICENSE"]),
}

EXTRA_NOTES = {
    "FFmpeg": "Statically linked; LGPL-2.1 source and relinking obligations apply.",
    "SoundTouch": "Statically linked; LGPL-2.1 source and relinking obligations apply.",
    "libusb": "Statically linked; LGPL-2.1-or-later source and relinking obligations apply.",
    "librashader": "Only the MIT-licensed loader header is compiled into the core; no external librashader.so is shipped.",
    "zlib (NDK sysroot)": "Provided by the Android NDK sysroot; license text from the matching zlib source is included for notice.",
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def assemble() -> tuple[dict[Path, bytes], str]:
    """Return every generated file's content and a one-line description of the set."""
    outputs: dict[Path, bytes] = {}
    entries: list[tuple[str, str, str, str]] = []
    for component, (license_name, paths) in SIMPLE.items():
        chunks: list[bytes] = []
        for rel in paths:
            src = ROOT / rel
            if not src.is_file():
                raise SystemExit(f"missing verified license source for {component}: {rel}")
            chunks.append(src.read_bytes())
        payload = b"\n\n".join(chunks)
        if not payload.endswith(b"\n"):
            payload += b"\n"
        slug = "".join(c if c.isalnum() else "-" for c in component).strip("-").lower()
        out_rel = f"third-party/{slug}.txt"
        outputs[ASSET_DIR / out_rel] = payload
        entries.append((component, license_name, out_rel, digest(payload)))

    # Bundled Speex resampler license is the BSD-3-Clause block in its public header.
    speex = ROOT / "3rdparty/cubeb/cubeb/subprojects/speex/speex_resampler.h"
    if not speex.is_file():
        raise SystemExit("missing verified license source for Speex resampler")
    raw = speex.read_text(encoding="utf-8")
    start = raw.find("/* Copyright (C) 2007 Jean-Marc Valin")
    end = raw.find("*/", start)
    if start < 0 or end < 0:
        raise SystemExit("Speex header license block not found")
    payload = (raw[start : end + 2] + "\n").encode("utf-8")
    outputs[ASSET_DIR / "third-party/speex-resampler.txt"] = payload
    entries.append(("Speex resampler", "BSD-3-Clause", "third-party/speex-resampler.txt", digest(payload)))

    # wolfSSL requires both the GPLv3 COPYING text and the LICENSING exception text.
    wolf_copy = ROOT / "3rdparty/wolfssl/wolfssl/COPYING"
    wolf_lic = ROOT / "3rdparty/wolfssl/wolfssl/LICENSING"
    if not wolf_copy.is_file() or not wolf_lic.is_file():
        raise SystemExit("missing wolfSSL COPYING/LICENSING")
    payload = (
        b"wolfSSL bundled COPYING (GPLv3) and LICENSING (GPLv2 election exception):\n\n"
        + wolf_copy.read_bytes()
        + b"\n\n"
        + wolf_lic.read_bytes()
    )
    if not payload.endswith(b"\n"):
        payload += b"\n"
    outputs[ASSET_DIR / "third-party/wolfssl.txt"] = payload
    entries.append((
        "wolfSSL",
        "GPL-3.0-or-later default OR GPL-2.0 election under Exception Software 'RPCS3' (ARMSX3 is a declared RPCS3 derivative) OR commercial license (not obtained)",
        "third-party/wolfssl.txt",
        digest(payload),
    ))

    entries.sort(key=lambda e: e[0].lower())
    lines = [
        "ps3apk — third-party notices",
        "============================",
        "",
        "This APK contains the RPCS3-derived ARMSX3 emulator core and a minimal",
        "Android shell. The combined work is licensed GPL-2.0-only; the full text",
        "is in GPL-2.0.txt. Corresponding source is the ps3apk repository.",
        "User-supplied firmware and game files are not included.",
        "",
        "Bundled components and license texts",
        "------------------------------------",
    ]
    for component, license_name, rel, sha in entries:
        lines.append(f"{component} — {license_name}")
        lines.append(f"  assets/licenses/{rel} sha256:{sha}")
        if component in EXTRA_NOTES:
            lines.append(f"  {EXTRA_NOTES[component]}")
    lines += [
        "",
        "LGPL static-link source and relinking information",
        "-------------------------------------------------",
        "FFmpeg, SoundTouch and libusb are statically linked into libarmsx3-core.so.",
        "Their complete corresponding source, exact build scripts, toolchain pins and",
        "this repository's source are available from the ps3apk public source release",
        "when published. No public binary release exists while the quality gates are open.",
        "",
        "Legal review status",
        "-------------------",
        "The wolfSSL LICENSING file lists RPCS3 as Exception Software permitting GPLv2",
        "election; ARMSX3 is a declared RPCS3 derivative. Coverage of this derivative",
        "and interaction of Apache-2.0 components with GPL-2.0-only remain subject to",
        "final legal review before any public release. Nothing here asserts legal",
        "clearance or grants rights beyond the included license texts.",
        "",
        "Sony and game trademarks belong to their owners. This project is not affiliated",
        "with, endorsed by or sponsored by Sony Interactive Entertainment.",
        "",
    ]
    notice = "\n".join(lines).encode("utf-8")
    outputs[ASSET_DIR / "THIRD_PARTY_NOTICES.txt"] = notice
    outputs[ROOT / "NOTICE"] = notice
    return outputs, f"{len(entries)} verified components; notice_sha256={digest(notice)}"


def main(argv: list[str] | None = None) -> int:
    parser = StrictArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="write nothing; list files that would change and exit 1 if any")
    args = parser.parse_args(argv)

    # Every source is read before anything is written or removed, so a missing
    # submodule leaves the committed notices alone.
    outputs, description = assemble()
    changed = [p for p, data in outputs.items() if not p.is_file() or p.read_bytes() != data]
    # A removed dependency must not leave a notice behind.
    stale = [p for p in THIRD_DIR.glob("*.txt") if p not in outputs]
    if args.check:
        for path in sorted(changed + stale):
            print(f"out of date: {path.relative_to(ROOT)}")
        return 1 if changed or stale else 0
    THIRD_DIR.mkdir(parents=True, exist_ok=True)
    for path in changed:
        write_atomic(path, outputs[path])
    for path in stale:
        path.unlink()
    print(f"assembled {description}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
