#!/usr/bin/env python3
"""Assemble verified third-party notices into the standalone APK assets.

Inputs are pinned dependency checkouts and two license texts kept under
licenses/external. The script refuses missing sources instead of inventing
license claims. Run from any directory; output is deterministic.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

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
    "curl": ("curl", ["3rdparty/curl/curl/COPYING"]),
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


def write_text(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_bytes(data)


def main() -> None:
    THIRD_DIR.mkdir(parents=True, exist_ok=True)
    # Remove stale generated files so a removed dependency cannot leave a notice behind.
    for old in THIRD_DIR.glob("*.txt"):
        old.unlink()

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
        write_text(ASSET_DIR / out_rel, payload)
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
    write_text(ASSET_DIR / "third-party/speex-resampler.txt", payload)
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
    write_text(ASSET_DIR / "third-party/wolfssl.txt", payload)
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
    write_text(ASSET_DIR / "THIRD_PARTY_NOTICES.txt", notice)
    write_text(ROOT / "NOTICE", notice)
    print(f"assembled {len(entries)} verified components; notice_sha256={digest(notice)}")


if __name__ == "__main__":
    main()
