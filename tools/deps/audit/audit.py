#!/usr/bin/env python3
"""ARMSX3 Android arm64 core dependency, invariant, remote-play and licence audit.

Python 3 standard library only. Static analysis: never configures, builds or runs the core.

Reads the effective Android arm64 configuration of a tree:
  * android/configure.sh (-D overrides and pinned variables)
  * root CMakeLists.txt option() defaults
  * android/CMakeLists.txt and android/ffmpeg.cmake
  * 3rdparty/CMakeLists.txt and 3rdparty/*/CMakeLists.txt
  * rpcs3/CMakeLists.txt and rpcs3/Emu/CMakeLists.txt
  * source references (remote play, ZeroFG, licence evidence, SPDX headers)

Usage:
    tools/deps/audit/audit.py --root <repo-root> [--json PATH] [--strict] [--shell-root PATH]
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ps3apk_cli import StrictArgumentParser, write_atomic  # noqa: E402

AUDIT_SCHEMA = "armsx3-deps-audit/1"

MATRIX_ORDER = [
    "vulkan", "glslang", "spirv-cross", "llvm", "asmjit", "cubeb", "oboe",
    "soundtouch", "faudio", "sdl3", "openal", "hidapi", "libusb", "fusion",
    "miniupnpc", "wolfssl", "curl", "protobuf", "pugixml", "yaml-cpp", "zlib",
    "zstd", "libchdr", "libpng", "7zip", "rtmidi", "librashader", "ffmpeg",
    "mimalloc", "opencv", "discord-rpc", "feralinteractive", "zerofg",
    "remote-play",
]

CMake_OPTION_FILES = [
    "CMakeLists.txt",
    "android/CMakeLists.txt",
    "3rdparty/CMakeLists.txt",
    "rpcs3/CMakeLists.txt",
    "rpcs3/Emu/CMakeLists.txt",
]

# JSON component names that correspond to each matrix key. Empty list means the
# component is either a platform library or intentionally not built on Android.
JSON_NAME_MAP = {
    "vulkan": [],
    "glslang": ["glslang"],
    "spirv-cross": ["SPIRV-Cross"],
    "llvm": ["LLVM (with libc++)"],
    "asmjit": ["AsmJit"],
    "cubeb": ["cubeb", "Speex resampler"],
    "oboe": ["Oboe"],
    "soundtouch": ["SoundTouch"],
    "faudio": [],
    "sdl3": [],
    "openal": [],
    "hidapi": ["HIDAPI"],
    "libusb": ["libusb"],
    "fusion": ["Fusion"],
    "miniupnpc": ["miniupnpc"],
    "wolfssl": ["wolfSSL"],
    "curl": ["curl"],
    "protobuf": ["Protocol Buffers", "Abseil", "utf8_range"],
    "pugixml": ["pugixml"],
    "yaml-cpp": ["yaml-cpp"],
    "zlib": [],
    "zstd": ["Zstandard"],
    "libchdr": ["libchdr", "LZMA SDK", "miniz", "Zstandard"],
    "libpng": ["libpng"],
    "7zip": [],
    "rtmidi": ["RtMidi"],
    "librashader": ["librashader"],
    "ffmpeg": ["FFmpeg"],
    "mimalloc": ["mimalloc"],
    "opencv": [],
    "discord-rpc": [],
    "feralinteractive": [],
    "zerofg": ["ZeroFG", "Xenia", "{fmt}"],
    "remote-play": [],
}

# JSON entries that are not part of the Android core dependency closure:
# app-side UI/native libraries, optional off-by-default core features, assets.
APP_SIDE_UI_NAMES = {
    "AndroidX and Jetpack Compose", "Material Components for Android", "Accompanist",
    "Kotlin, kotlinx.coroutines and kotlinx.serialization", "JetBrains Java Annotations",
    "Coil", "OkHttp and Okio", "Guava ListenableFuture", "Error Prone annotations",
    "JSpecify", "compose-icons", "Font Awesome Free", "Line Awesome", "Bebas Neue",
    "Echoes of the Past", "Solar System Scope planet maps",
    "Planck cosmic microwave background map", "HYG star database",
}
APP_SIDE_NATIVE_NAMES = {
    "ARMSX2 Turnip (Mesa)", "ANGLE", "libadrenotools", "Flurry",
    "Really Slick Screensavers", "Discord Social SDK", "WebRTC",
    "stream-webrtc-android", "BoringSSL", "libvpx", "libaom", "dav1d", "libsrtp",
    "usrsctp", "libyuv", "Opus", "libevent",
}
CORE_OPTIONAL_OFF_JSON_NAMES = {"ZeroFG", "Xenia", "{fmt}"}


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

def norm_bool(value):
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.startswith("$"):
        return None
    up = s.upper()
    if up in ("ON", "TRUE", "YES", "Y", "1"):
        return "ON"
    if up in ("OFF", "FALSE", "NO", "N", "0"):
        return "OFF"
    return None


def is_on(value):
    return norm_bool(value) == "ON"


def strip_cmake_comment(line):
    """Remove an unquoted CMake comment from a line."""
    out = []
    quote = None
    esc = False
    for ch in line:
        if esc:
            out.append(ch)
            esc = False
            continue
        if ch == "\\":
            out.append(ch)
            esc = True
            continue
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            out.append(ch)
            continue
        if ch == "#":
            break
        out.append(ch)
    return "".join(out)


def paren_balance(text):
    bal = 0
    quote = None
    esc = False
    for ch in text:
        if esc:
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
            continue
        if ch == "(":
            bal += 1
        elif ch == ")":
            bal -= 1
    return bal


def sha256_file(path):
    p = Path(path)
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Repo:
    """Read-only view of a repository tree with cached lines and evidence lookup."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self._lines = {}

    def rel(self, path):
        try:
            return str(Path(path).resolve().relative_to(self.root))
        except Exception:
            return str(path)

    def path(self, rel):
        return self.root / rel

    def exists(self, rel):
        return self.path(rel).exists()

    def text(self, rel):
        try:
            return self.path(rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def lines(self, rel):
        if rel not in self._lines:
            t = self.text(rel)
            self._lines[rel] = t.splitlines() if t is not None else []
        return self._lines[rel]

    def sha(self, rel):
        return sha256_file(self.path(rel))

    def _iter_matches(self, rel, pattern, flags=0, comment_prefixes=("#", "`#"),
                      start=None, end=None):
        rx = re.compile(pattern, flags) if isinstance(pattern, str) else pattern
        lines = self.lines(rel)
        lo = 1 if start is None else start
        hi = len(lines) if end is None else end
        for i in range(lo, min(hi, len(lines)) + 1):
            raw = lines[i - 1]
            if comment_prefixes:
                s = raw.lstrip()
                if any(s.startswith(p) for p in comment_prefixes):
                    continue
            if rx.search(raw):
                yield {"file": rel, "line": i, "text": raw.strip()[:240]}

    def first(self, rel, pattern, flags=0, comment_prefixes=("#", "`#"),
              start=None, end=None):
        for m in self._iter_matches(rel, pattern, flags, comment_prefixes, start, end):
            return m
        return None

    def all(self, rel, pattern, flags=0, comment_prefixes=("#", "`#"),
            start=None, end=None):
        return list(self._iter_matches(rel, pattern, flags, comment_prefixes, start, end))


def git_run(root, args):
    try:
        res = subprocess.run(
            ["git", "-C", str(root)] + list(args),
            capture_output=True, text=True, timeout=15,
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except Exception as exc:  # git missing or timeout
        return 1, "", str(exc)


# ---------------------------------------------------------------------------
# configure.sh and CMake parsing
# ---------------------------------------------------------------------------

def parse_configure(repo, rel="android/configure.sh"):
    lines = repo.lines(rel)
    variables = {}
    args = {}
    var_rx = re.compile(r'^\s*:\s*"\$\{([A-Za-z0-9_]+):=([^}]*)\}"')
    arg_rx = re.compile(r'-D([A-Za-z0-9_]+)=("[^"]*"|\'[^\']*\'|[^\s\\]+)')
    for i, raw in enumerate(lines, 1):
        m = var_rx.match(raw)
        if m:
            variables[m.group(1)] = {"name": m.group(1), "value": m.group(2), "line": i,
                                     "file": rel, "text": raw.strip()}
            continue
        s = raw.strip()
        if s.startswith("#") or s.startswith("`#"):
            continue
        for m in arg_rx.finditer(raw):
            name, value = m.group(1), m.group(2)
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            args[name] = {"name": name, "raw": value, "line": i, "file": rel,
                          "text": raw.strip()}

    def resolve(value, depth=0):
        if depth > 6:
            return value

        def repl(match):
            name = match.group(1)
            if name in variables:
                return variables[name]["value"]
            return match.group(0)

        out = re.sub(r"\$\{([A-Za-z0-9_]+)\}", repl, value)
        out = re.sub(r"\$([A-Za-z0-9_]+)", repl, out)
        return out

    for a in args.values():
        a["value"] = resolve(a["raw"])
    return {"file": rel, "vars": variables, "args": args, "line_count": len(lines)}


def collect_option_files(repo):
    files = list(CMake_OPTION_FILES)
    three = repo.path("3rdparty")
    if three.is_dir():
        for child in sorted(three.iterdir()):
            cand = child / "CMakeLists.txt"
            if cand.is_file():
                files.append(f"3rdparty/{child.name}/CMakeLists.txt")
    seen = set()
    out = []
    for rel in files:
        if rel in seen:
            continue
        seen.add(rel)
        if repo.exists(rel):
            out.append(rel)
    return out


def parse_cmake_options(repo, files):
    records = {}
    order = []
    rx = re.compile(
        r'\b(option|cmake_dependent_option)\s*\(\s*([A-Za-z0-9_]+)\s+"([^"]*)"\s+([^\s)]+)'
    )
    for rel in files:
        for i, raw in enumerate(repo.lines(rel), 1):
            code = strip_cmake_comment(raw)
            m = rx.search(code)
            if not m:
                continue
            kind, name, desc, default = m.group(1), m.group(2), m.group(3), m.group(4)
            rec = {"name": name, "kind": kind, "desc": desc, "default": default,
                   "file": rel, "line": i, "text": raw.strip()[:240]}
            if name not in records:
                order.append(name)
            records.setdefault(name, []).append(rec)
    return records, order


def option_record_first(options, name):
    recs = options.get(name)
    return recs[0] if recs else None


def build_effective_options(repo, cfg, options):
    eff = {}

    def put(name, value, file_rel=None, line=None, text=None, configured=False, note=None):
        eff[name] = {
            "name": name, "value": value, "normalized": norm_bool(value),
            "file": file_rel, "line": line, "text": text,
            "configured": configured, "note": note,
        }

    # Platform facts for this audit (Android arm64).
    put("ANDROID", "ON", "platform:android-arm64", 1, "ANDROID=ON")
    put("CMAKE_SYSTEM_NAME", "Android", "platform:android-arm64", 1, "CMAKE_SYSTEM_NAME=Android")
    put("CMAKE_SYSTEM_PROCESSOR", "aarch64", "platform:android-arm64", 1,
        "CMAKE_SYSTEM_PROCESSOR=aarch64")
    abi_arg = cfg["args"].get("ANDROID_ABI")
    put("CMAKE_ANDROID_ARCH_ABI", abi_arg["value"] if abi_arg else "arm64-v8a",
        abi_arg["file"] if abi_arg else "android/configure.sh",
        abi_arg["line"] if abi_arg else None,
        abi_arg["text"] if abi_arg else "ANDROID_ABI=arm64-v8a")

    # Root default for USE_SYSTEM_OPENAL_DEFAULT: ON except APPLE/WIN32.
    openal_default = "ON"
    openal_default_ev = repo.first("CMakeLists.txt", r"set\s*\(\s*USE_SYSTEM_OPENAL_DEFAULT\s+ON\s*\)")
    if openal_default_ev is None:
        openal_default = "OFF"

    # First option()/cmake_dependent_option() definition sets the CMake cache default.
    for name, recs in options.items():
        rec = recs[0]
        default = rec["default"]
        if default == "${USE_SYSTEM_OPENAL_DEFAULT}":
            default = openal_default
            ev = openal_default_ev
        else:
            ev = rec
        put(name, default, ev["file"] if ev else rec["file"], ev["line"] if ev else rec["line"],
            ev["text"] if ev else rec["text"])

    # Platform-forced switches in rpcs3/CMakeLists.txt.
    bdf = repo.first("rpcs3/CMakeLists.txt", r"if\s*\(\s*ANDROID\s+OR\s+IOS\s*\)")
    if bdf is not None:
        put("BUILD_DESKTOP_FRONTEND", "OFF", bdf["file"], bdf["line"],
            "if(ANDROID OR IOS) force BUILD_DESKTOP_FRONTEND OFF; " + bdf["text"])

    # android/configure.sh -D overrides.
    for name, a in cfg["args"].items():
        put(name, a["value"], a["file"], a["line"], a["text"], configured=True,
            note="android/configure.sh -D override")

    # STATIC_LINK_LLVM is forced ON by 3rdparty/llvm when BUILD_LLVM is ON.
    force = repo.first("3rdparty/llvm/CMakeLists.txt",
                       r"set\s*\(\s*STATIC_LINK_LLVM\s+ON\b.*FORCE\s*\)")
    if force is not None and is_on(eff.get("BUILD_LLVM", {}).get("value")):
        eff["STATIC_LINK_LLVM"]["value"] = "ON"
        eff["STATIC_LINK_LLVM"]["normalized"] = "ON"
        eff["STATIC_LINK_LLVM"]["note"] = (
            "forced ON by 3rdparty/llvm/CMakeLists.txt when BUILD_LLVM=ON")

    # Pinned script variables exposed as effective facts.
    for var in ("NDK_VERSION", "CMAKE_VERSION", "ANDROID_API"):
        if var in cfg["vars"]:
            v = cfg["vars"][var]
            put(var, v["value"], v["file"], v["line"], v["text"], configured=True,
                note="android/configure.sh pinned variable")
    if "ANDROID_API" in eff:
        put("ANDROID_PLATFORM", f"android-{eff['ANDROID_API']['value']}",
            eff["ANDROID_API"]["file"], eff["ANDROID_API"]["line"],
            eff["ANDROID_API"]["text"], configured=True, note="derived from ANDROID_API")
    return eff


def opt_bool(eff, name):
    v = eff.get(name, {}).get("value")
    return is_on(v)


def opt_ev(eff, name):
    e = eff.get(name)
    if not e or not e.get("file"):
        return None
    return {"file": e["file"], "line": e["line"], "text": e.get("text") or ""}


def conf_ev(cfg, name):
    a = cfg["args"].get(name)
    if not a:
        return None
    return {"file": a["file"], "line": a["line"], "text": a["text"]}


def var_ev(cfg, name):
    v = cfg["vars"].get(name)
    if not v:
        return None
    return {"file": v["file"], "line": v["line"], "text": v["text"]}


# ---------------------------------------------------------------------------
# CMake call / if-block helpers
# ---------------------------------------------------------------------------

def cmake_call_blocks(repo, rel, call_pattern):
    """Collect CMake function call blocks (balanced parentheses), with line numbers."""
    lines = repo.lines(rel)
    rx = re.compile(call_pattern)
    out = []
    i = 0
    while i < len(lines):
        code = strip_cmake_comment(lines[i])
        if code.strip().startswith("#"):
            i += 1
            continue
        if rx.search(code):
            buf = []
            bal = 0
            seen_open = False
            j = i
            while j < len(lines):
                rawj = lines[j]
                codej = strip_cmake_comment(rawj)
                buf.append((j + 1, rawj))
                if "(" in codej:
                    seen_open = True
                bal += paren_balance(codej)
                if seen_open and bal <= 0:
                    break
                j += 1
            out.append({
                "file": rel,
                "start_line": i + 1,
                "end_line": j + 1,
                "lines": buf,
                "text": "\n".join(x[1] for x in buf),
                "code": "\n".join(strip_cmake_comment(x[1]) for x in buf),
            })
            i = j + 1
        else:
            i += 1
    return out


def cmake_target_link_blocks(repo, rel, target):
    pat = r'\btarget_link_libraries\s*\(\s*' + re.escape(target) + r'\b'
    return cmake_call_blocks(repo, rel, pat)


def block_find(blocks, pattern, flags=0):
    rx = re.compile(pattern, flags) if isinstance(pattern, str) else pattern
    out = []
    for b in blocks:
        for lineno, raw in b["lines"]:
            code = strip_cmake_comment(raw)
            if rx.search(code):
                out.append({"file": b["file"], "line": lineno, "text": raw.strip()[:240]})
    return out


def cmake_if_block(repo, rel, condition_pattern):
    """Return the top-level if() body / else body for the first matching if."""
    lines = repo.lines(rel)
    rx = re.compile(condition_pattern)
    for i, raw in enumerate(lines):
        code = strip_cmake_comment(raw)
        if not re.search(r'\bif\s*\(', code, re.I) or not rx.search(code):
            continue
        depth = 0
        body = []
        else_body = []
        in_else = False
        endif_line = None
        else_line = None
        for j in range(i, len(lines)):
            rawj = lines[j]
            codej = strip_cmake_comment(rawj).strip()
            kw = None
            m = re.match(r'^(if|elseif|else|endif)\s*\(', codej, re.I)
            if m:
                kw = m.group(1).lower()
            if j == i:
                depth = 1
                continue
            if kw == "if":
                depth += 1
            elif kw == "endif":
                depth -= 1
                if depth == 0:
                    endif_line = j + 1
                    break
            elif kw in ("else", "elseif") and depth == 1:
                if kw == "else":
                    in_else = True
                    else_line = j + 1
                continue
            (else_body if in_else else body).append((j + 1, rawj))
        return {"file": rel, "if_line": i + 1, "if_text": raw.strip(),
                "body": body, "else_line": else_line, "else_body": else_body,
                "endif_line": endif_line}
    return None


def cmake_if_stack_by_line(repo, rel):
    lines = repo.lines(rel)
    stack = []
    out = {}
    for i, raw in enumerate(lines, 1):
        code = strip_cmake_comment(raw).strip()
        m = re.match(r'^(if|elseif|else|endif)\s*\(?\s*(.*)$', code, re.I)
        if m:
            kw = m.group(1).lower()
            rest = m.group(2) or ""
            if kw == "if":
                stack.append(rest)
            elif kw == "elseif":
                if stack:
                    stack[-1] = stack[-1] + " OR " + rest
            elif kw == "else":
                pass
            elif kw == "endif":
                if stack:
                    stack.pop()
        out[i] = list(stack)
    return out


# ---------------------------------------------------------------------------
# Submodules
# ---------------------------------------------------------------------------

def parse_gitmodules(repo):
    entries = []
    cur = None
    for i, raw in enumerate(repo.lines(".gitmodules"), 1):
        m = re.match(r'^\s*\[submodule\s+"([^"]+)"\]', raw)
        if m:
            cur = {"name": m.group(1), "path": None, "url": None, "line": i}
            entries.append(cur)
            continue
        if cur is not None:
            m = re.match(r'^\s*(path|url|branch)\s*=\s*(.+?)\s*$', raw)
            if m:
                cur[m.group(1)] = m.group(2)
    return entries


def git_submodule_status(repo):
    states = {}
    rc, out, _ = git_run(repo.root, ["submodule", "status"])
    if rc != 0:
        return states
    for raw in out.splitlines():
        m = re.match(r'^([ +\-U])([0-9a-f]+)\s+(\S+)', raw)
        if not m:
            continue
        code, sha, path = m.group(1), m.group(2), m.group(3)
        states[path] = {
            "git_state": {" ": "initialized", "-": "uninitialized",
                          "+": "initialized_modified", "U": "conflict"}[code],
            "git_sha": sha, "raw": raw,
        }
    return states


def build_submodule_index(repo):
    gm = parse_gitmodules(repo)
    declared = {e["path"]: e for e in gm if e.get("path")}
    gs = git_submodule_status(repo)
    paths = set(declared) | set(gs)
    info = {}
    for path in sorted(paths):
        p = repo.path(path)
        exists = p.is_dir()
        entries = []
        if exists:
            try:
                entries = sorted(os.listdir(p))
            except OSError:
                entries = []
        git_st = gs.get(path, {})
        state = None
        if git_st.get("git_state") == "uninitialized":
            state = "uninitialized"
        elif not exists:
            state = "missing"
        elif not entries:
            state = "initialized_empty"
        elif entries == [".git"]:
            state = "initialized_empty"
        elif git_st:
            state = git_st["git_state"]
        else:
            state = "present"
        info[path] = {
            "path": path,
            "declared_submodule": path in declared,
            "url": declared.get(path, {}).get("url"),
            "git_state": git_st.get("git_state"),
            "git_sha": git_st.get("git_sha"),
            "exists": exists,
            "entry_count": len(entries),
            "state": state,
        }
    return info


def submodule_state(index, path):
    if not path:
        return None
    if path in index:
        return index[path]["state"]
    return "not-declared"


def external_checkout_state(repo, rel):
    p = repo.path(rel)
    if not p.exists():
        return "missing"
    try:
        entries = [e for e in os.listdir(p) if e != ".git"]
    except OSError:
        entries = []
    if not entries:
        return "empty"
    return "present"


# ---------------------------------------------------------------------------
# Preprocessor guard & reference scanning
# ---------------------------------------------------------------------------

def _cond_flags(cond, macro):
    """(compiled_when_macro_defined, compiled_when_macro_undefined) for a condition."""
    c = cond.strip()
    mre = re.escape(macro)
    if not re.search(r"\b" + mre + r"\b", c):
        return (True, True)
    simple = [
        (r'^!\s*defined\s*(?:\(\s*' + mre + r'\s*\)|\s+' + mre + r')\s*$', (False, True)),
        (r'^defined\s*(?:\(\s*' + mre + r'\s*\)|\s+' + mre + r')\s*$', (True, False)),
        (r'^!\s*' + mre + r'\s*$', (False, True)),
        (r'^' + mre + r'\s*$', (True, False)),
        (r'^defined\s*(?:\(\s*' + mre + r'\s*\)|\s+' + mre + r')\s*==\s*0\s*$', (False, True)),
        (r'^!\s*defined\s*(?:\(\s*' + mre + r'\s*\)|\s+' + mre + r')\s*==\s*0\s*$', (True, False)),
    ]
    for pat, flags in simple:
        if re.match(pat, c):
            return flags
    # Unknown expression that mentions the macro: be conservative.
    return (True, True)


def preprocessor_line_flags(lines, macro):
    """Map 1-based line number -> (when_defined, when_undefined, is_directive)."""
    stack = []
    out = {}
    dir_rx = re.compile(r'^#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)$')
    for i, raw in enumerate(lines, 1):
        s = raw.strip()
        m = dir_rx.match(s)
        if m:
            kw, rest = m.group(1), m.group(2).strip()
            if kw in ("if", "ifdef", "ifndef"):
                if kw == "ifndef":
                    name = rest.split()[0].strip("()") if rest else ""
                    cond = f"!defined({name})"
                elif kw == "ifdef":
                    name = rest.split()[0].strip("()") if rest else ""
                    cond = f"defined({name})"
                else:
                    cond = rest
                f = _cond_flags(cond, macro)
                stack.append({"first": f, "flags": f})
            elif kw == "else":
                if stack:
                    first = stack[-1]["first"]
                    stack[-1]["flags"] = (not first[1], not first[0])
            elif kw == "elif":
                if stack:
                    cf = _cond_flags(rest, macro)
                    if cf == (True, True):
                        stack[-1]["flags"] = (True, True)
                    else:
                        prev = stack[-1]["flags"]
                        stack[-1]["flags"] = (
                            cf[0] and not prev[0],
                            cf[1] and not prev[1],
                        )
            elif kw == "endif":
                if stack:
                    stack.pop()
            out[i] = (False, False, True)
            continue
        when_def = True
        when_undef = True
        for fr in stack:
            when_def = when_def and fr["flags"][0]
            when_undef = when_undef and fr["flags"][1]
        out[i] = (when_def, when_undef, False)
    return out


def scan_reference_guard(repo, rel, pattern, macro="ARMSX3_NO_REMOTE_PLAY"):
    lines = repo.lines(rel)
    if not lines:
        return None
    flags = preprocessor_line_flags(lines, macro)
    rx = re.compile(pattern)
    unguarded = []
    guarded = []
    for i, raw in enumerate(lines, 1):
        s = raw.strip()
        when_def, _, is_dir = flags.get(i, (True, True, False))
        if is_dir:
            continue
        if s.startswith("//") or s.startswith("/*") or s.startswith("*"):
            continue
        if not rx.search(raw):
            continue
        entry = {"file": rel, "line": i, "text": s[:240]}
        if when_def:
            unguarded.append(entry)
        else:
            guarded.append(entry)
    return {"file": rel, "unguarded": unguarded, "guarded": guarded}


def preproc_guard_covers(repo, rel, pattern, macro="ARMSX3_NO_REMOTE_PLAY"):
    """Return lines matching pattern that are NOT excluded when macro is defined."""
    res = scan_reference_guard(repo, rel, pattern, macro)
    return res["unguarded"] if res else []


# ---------------------------------------------------------------------------
# Matrix
# ---------------------------------------------------------------------------

def dedupe_evidence(items):
    out = []
    seen = set()
    for e in items:
        if not e:
            continue
        key = (e.get("file"), e.get("line"))
        if key in seen:
            continue
        seen.add(key)
        out.append({"file": e.get("file"), "line": e.get("line"),
                    "text": (e.get("text") or "")[:240]})
    return out


def mk_entry(repo, sm, key, name, state, effective, evidence, required_submodule=None,
             notes="", externals=None):
    sub_state = None
    if required_submodule:
        sub_state = submodule_state(sm, required_submodule)
    entry = {
        "key": key,
        "name": name,
        "state": state,
        "effective": bool(effective),
        "required_submodule": required_submodule,
        "submodule_state": sub_state,
        "evidence": dedupe_evidence(evidence),
        "notes": notes,
    }
    if externals:
        entry["external_checkout"] = externals
    return entry


def build_matrix(repo, cfg, eff, sm, remote_play):
    m = []
    E = repo.first

    def add(key, name, state, effective, evidence, required_submodule=None, notes="",
            externals=None):
        m.append(mk_entry(repo, sm, key, name, state, effective, evidence,
                          required_submodule, notes, externals))

    def on(name):
        return opt_bool(eff, name)

    # Vulkan
    use_vulkan = on("USE_VULKAN")
    add("vulkan", "Vulkan", "ON" if use_vulkan else "OFF", use_vulkan, [
        opt_ev(eff, "USE_VULKAN"), conf_ev(cfg, "USE_VULKAN"),
        E("3rdparty/CMakeLists.txt", r"^\s*if\s*\(\s*USE_VULKAN\s*\)"),
        E("3rdparty/CMakeLists.txt", r"find_package\s*\(\s*Vulkan\b"),
        E("3rdparty/CMakeLists.txt", r"^\s*if\s*\(\s*VULKAN_FOUND\s*\)"),
        E("3rdparty/CMakeLists.txt", r"set\s*\(\s*VULKAN_TARGET\s+3rdparty_vulkan"),
        E("rpcs3/Emu/CMakeLists.txt", r"if\s*\(\s*TARGET\s+3rdparty_vulkan\s*\)"),
        *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                    r"3rdparty::vulkan"),
    ], notes="Android NDK sysroot supplies libvulkan.so + vulkan headers; if find_package(Vulkan) "
             "fails CMake warns and compiles without Vulkan (configure-time invariant).")

    # glslang
    use_sys_glslang = on("USE_SYSTEM_GLSLANG")
    add("glslang", "glslang", "ON" if not use_sys_glslang else "ON_SYSTEM",
        not use_sys_glslang, [
            opt_ev(eff, "USE_SYSTEM_GLSLANG"), conf_ev(cfg, "USE_SYSTEM_GLSLANG"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*glslang\b"),
            E("3rdparty/glslang/CMakeLists.txt", r"if\s*\(\s*USE_SYSTEM_GLSLANG\s*\)"),
            E("3rdparty/glslang/CMakeLists.txt", r"add_subdirectory\s*\(\s*glslang\b"),
            *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                        r"3rdparty::glslang"),
        ], required_submodule="3rdparty/glslang/glslang",
        notes="Bundled submodule built EXCLUDE_FROM_ALL; linked PRIVATE into rpcs3_emu.")

    # SPIRV-Cross
    android = on("ANDROID")
    add("spirv-cross", "SPIRV-Cross", "ON" if android else "OFF", android, [
        E("3rdparty/CMakeLists.txt", r"if\s*\(\s*ANDROID\s*\)"),
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*spirv-cross\b"),
        E("3rdparty/spirv-cross/CMakeLists.txt", r"add_subdirectory\s*\(\s*SPIRV-Cross\b"),
        *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                    r"3rdparty::spirv-cross"),
    ], required_submodule="3rdparty/spirv-cross/SPIRV-Cross",
        notes="Android-only GLSL ES lowering for the OpenGL ES renderer; static spirv_to_essl.")

    # LLVM
    with_llvm = on("WITH_LLVM")
    build_llvm = on("BUILD_LLVM")
    static_llvm = on("STATIC_LINK_LLVM")
    llvm_state = "ON" if (with_llvm and build_llvm) else ("ON_PRECHECK" if with_llvm else "OFF")
    add("llvm", "LLVM", llvm_state, bool(with_llvm and build_llvm), [
        opt_ev(eff, "WITH_LLVM"), opt_ev(eff, "BUILD_LLVM"), opt_ev(eff, "STATIC_LINK_LLVM"),
        conf_ev(cfg, "WITH_LLVM"), conf_ev(cfg, "BUILD_LLVM"), conf_ev(cfg, "STATIC_LINK_LLVM"),
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*llvm\b"),
        E("3rdparty/llvm/CMakeLists.txt", r"^\s*if\s*\(\s*WITH_LLVM\s*\)"),
        E("3rdparty/llvm/CMakeLists.txt", r"^\s*if\s*\(\s*BUILD_LLVM\s*\)"),
        E("3rdparty/llvm/CMakeLists.txt", r"add_subdirectory\s*\(\s*\$\{CMAKE_CURRENT_SOURCE_DIR\}/llvm/llvm\b"),
        E("3rdparty/llvm/CMakeLists.txt", r"set\s*\(\s*STATIC_LINK_LLVM\s+ON\b"),
        E("3rdparty/llvm/CMakeLists.txt", r"find_package\s*\(\s*LLVM\s+23\.1\b"),
        *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                    r"3rdparty::llvm"),
    ], required_submodule="3rdparty/llvm/llvm",
        notes="LLVM 23.1 built from pinned submodule; AArch64 target only on Android; "
              "STATIC_LINK_LLVM forced ON.")

    # asmjit
    add("asmjit", "asmjit", "ON", True, [
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*asmjit\b"),
        E("3rdparty/asmjit/CMakeLists.txt", r"set\s*\(\s*ASMJIT_BUILD_X86\s+TRUE"),
        E("3rdparty/asmjit/CMakeLists.txt", r"set\s*\(\s*ASMJIT_BUILD_ARM\s+FALSE"),
        E("3rdparty/asmjit/CMakeLists.txt", r"include\s*\(\s*\"\$\{ASMJIT_DIR\}/CMakeLists\.txt\""),
        *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                    r"3rdparty::asmjit"),
    ], required_submodule="3rdparty/asmjit/asmjit",
        notes="Upstream 3rdparty wrapper sets ASMJIT_BUILD_X86 TRUE/ARM FALSE; target still built "
              "and linked for host-side assembler helpers.")

    # cubeb
    use_sys_cubeb = on("USE_SYSTEM_CUBEB")
    add("cubeb", "cubeb", "ON" if not use_sys_cubeb else "ON_SYSTEM",
        not use_sys_cubeb, [
            opt_ev(eff, "USE_SYSTEM_CUBEB"), conf_ev(cfg, "USE_SYSTEM_CUBEB"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*cubeb\b"),
            E("3rdparty/cubeb/CMakeLists.txt", r"add_subdirectory\s*\(\s*cubeb\b"),
            E("rpcs3/Emu/CMakeLists.txt", r"Audio/Cubeb/CubebBackend\.cpp"),
            *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                        r"3rdparty::cubeb"),
        ], required_submodule="3rdparty/cubeb/cubeb",
        notes="Static cubeb + bundled speex; CubebBackend compiled unconditionally.")

    # oboe
    add("oboe", "oboe", "ON" if android else "OFF", android, [
        E("3rdparty/CMakeLists.txt", r"^\s*if\s*\(\s*ANDROID\s*\)"),
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*oboe\b"),
        E("3rdparty/oboe/CMakeLists.txt", r"add_subdirectory\s*\(\s*oboe\b"),
        E("rpcs3/Emu/CMakeLists.txt", r"Audio/Oboe/OboeBackend\.cpp"),
        E("rpcs3/Emu/CMakeLists.txt", r"Audio/Oboe/OboeCapture\.cpp"),
        *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                    r"3rdparty::oboe"),
    ], required_submodule="3rdparty/oboe/oboe",
        notes="Android-only; headers exist only on Android; linked through generator expression.")

    # SoundTouch
    add("soundtouch", "SoundTouch", "ON", True, [
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*SoundTouch\b"),
        E("3rdparty/SoundTouch/CMakeLists.txt", r"add_library\s*\(\s*soundtouch\s+STATIC"),
        *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                    r"3rdparty::soundtouch"),
    ], required_submodule="3rdparty/SoundTouch/soundtouch",
        notes="Static LGPL-2.1 library built from bundled sources.")

    # FAudio
    use_faudio = on("USE_FAUDIO")
    add("faudio", "FAudio", "ON" if use_faudio else "OFF", use_faudio, [
        opt_ev(eff, "USE_FAUDIO"), opt_ev(eff, "USE_SYSTEM_FAUDIO"),
        conf_ev(cfg, "USE_FAUDIO"),
        E("3rdparty/CMakeLists.txt", r"^\s*if\s*\(\s*USE_FAUDIO\s*\)"),
        E("rpcs3/Emu/CMakeLists.txt", r"^\s*if\s*\(\s*USE_FAUDIO\s*\)"),
    ], required_submodule="3rdparty/FAudio",
        notes="Disabled by configure.sh (USE_FAUDIO=OFF); note USE_SYSTEM_FAUDIO is not explicitly "
              "pinned in configure.sh (covered by USE_SYSTEM_* invariant).")

    # SDL3
    use_sdl = on("USE_SDL")
    add("sdl3", "SDL3", "ON" if use_sdl else "OFF", use_sdl, [
        opt_ev(eff, "USE_SDL"), opt_ev(eff, "USE_SYSTEM_SDL"),
        conf_ev(cfg, "USE_SDL"), conf_ev(cfg, "USE_SYSTEM_SDL"),
        E("3rdparty/CMakeLists.txt", r"^\s*if\s*\(\s*USE_SDL\s*\)"),
        E("3rdparty/CMakeLists.txt", r"set\s*\(\s*SDL3_TARGET\s+3rdparty_dummy_lib\s*\)"),
    ], required_submodule="3rdparty/libsdl-org/SDL",
        notes="USE_SDL=OFF -> SDL3_TARGET stays 3rdparty_dummy_lib; submodule not needed.")

    # OpenAL
    openal_android = android
    openal_state = "STUB" if openal_android else ("ON" if is_on(eff.get("USE_SYSTEM_OPENAL", {}).get("value")) else "ON")
    add("openal", "OpenAL", openal_state, False, [
        opt_ev(eff, "USE_SYSTEM_OPENAL"), conf_ev(cfg, "USE_SYSTEM_OPENAL"),
        E("3rdparty/CMakeLists.txt", r"if\s*\(\s*NOT\s+ANDROID\s*\)"),
        E("3rdparty/CMakeLists.txt", r"target_compile_definitions\s*\(\s*3rdparty_openal\s+INTERFACE\s+WITHOUT_OPENAL=1"),
        E("3rdparty/CMakeLists.txt", r"target_include_directories\s*\(\s*3rdparty_openal"),
        E("rpcs3/Emu/CMakeLists.txt", r"^\s*if\s*\(\s*NOT\s+USE_SYSTEM_OPENAL\s*\)"),
    ], required_submodule="3rdparty/OpenAL/openal-soft",
        notes="Android takes the else branch: WITHOUT_OPENAL=1 INTERFACE target, headers exposed "
              "only because cellMic.h includes alc.h for ALC types; no OpenAL library linked.")

    # hidapi
    use_sys_hidapi = on("USE_SYSTEM_HIDAPI")
    add("hidapi", "hidapi", "ON" if not use_sys_hidapi else "ON_SYSTEM",
        not use_sys_hidapi, [
            opt_ev(eff, "USE_SYSTEM_HIDAPI"), conf_ev(cfg, "USE_SYSTEM_HIDAPI"),
            E("3rdparty/CMakeLists.txt", r"^\s*if\s*\(\s*NOT\s+IOS\s*\)"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*hidapi\b"),
            E("3rdparty/hidapi/CMakeLists.txt", r"elseif\(ANDROID\)"),
            E("3rdparty/hidapi/CMakeLists.txt", r"target_link_libraries\(3rdparty_hidapi INTERFACE hidapi::libusb\)"),
            E("android/CMakeLists.txt", r"3rdparty/hidapi/hidapi/hidapi"),
            *block_find(cmake_target_link_blocks(repo, "android/CMakeLists.txt", "armsx3-core"),
                        r"3rdparty::hidapi"),
        ], required_submodule="3rdparty/hidapi/hidapi",
        notes="Linked into armsx3-core (not rpcs3_emu); Android branch links hidapi::libusb.")

    # libusb
    use_sys_libusb = on("USE_SYSTEM_LIBUSB")
    add("libusb", "libusb", "ON" if not use_sys_libusb else "ON_SYSTEM",
        not use_sys_libusb, [
            opt_ev(eff, "USE_SYSTEM_LIBUSB"), conf_ev(cfg, "USE_SYSTEM_LIBUSB"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*libusb\b"),
            E("3rdparty/libusb/CMakeLists.txt", r"set\s*\(\s*LIBUSB_SOURCE_DIR\b"),
            *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                        r"3rdparty::libusb"),
            *block_find(cmake_target_link_blocks(repo, "android/CMakeLists.txt", "armsx3-core"),
                        r"3rdparty::libusb"),
        ], required_submodule="3rdparty/libusb/libusb",
        notes="Static libusb; linked into both rpcs3_emu and armsx3-core.")

    # fusion
    add("fusion", "fusion", "ON", True, [
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*fusion\b"),
        E("3rdparty/fusion/CMakeLists.txt", r"add_subdirectory\s*\(\s*fusion\b"),
        *block_find(cmake_target_link_blocks(repo, "android/CMakeLists.txt", "armsx3-core"),
                    r"3rdparty::fusion"),
    ], required_submodule="3rdparty/fusion/fusion",
        notes="Fusion AHRS solver linked into armsx3-core for ps_move_tracker/calibration.")

    # miniupnpc
    use_sys_mini = on("USE_SYSTEM_MINIUPNPC")
    add("miniupnpc", "miniupnpc", "ON" if not use_sys_mini else "ON_SYSTEM",
        not use_sys_mini, [
            opt_ev(eff, "USE_SYSTEM_MINIUPNPC"), conf_ev(cfg, "USE_SYSTEM_MINIUPNPC"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*miniupnp\b"),
            E("3rdparty/miniupnp/CMakeLists.txt", r"add_subdirectory\s*\(\s*miniupnp/miniupnpc\b"),
            E("rpcs3/Emu/NP/upnp_handler.cpp", r"upnpDiscover\s*\("),
            *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                        r"3rdparty::miniupnpc"),
        ], required_submodule="3rdparty/miniupnp/miniupnp",
        notes="Still linked into rpcs3_emu and used by NP/upnp_handler.cpp (RPCN/NP UPnP), "
              "independent of remote play.")

    # wolfssl
    use_sys_wolf = on("USE_SYSTEM_WOLFSSL")
    add("wolfssl", "wolfSSL", "ON" if not use_sys_wolf else "ON_SYSTEM",
        not use_sys_wolf, [
            opt_ev(eff, "USE_SYSTEM_WOLFSSL"), conf_ev(cfg, "USE_SYSTEM_WOLFSSL"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*wolfssl\b"),
            E("3rdparty/wolfssl/CMakeLists.txt", r"add_subdirectory\s*\(\s*wolfssl\b"),
            E("3rdparty/curl/CMakeLists.txt", r"find_package\s*\(\s*WolfSSL\s+REQUIRED\s*\)"),
            *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                        r"3rdparty::wolfssl"),
        ], required_submodule="3rdparty/wolfssl/wolfssl",
        notes="Static wolfSSL used by curl and RPCN; licence exception must be read from LICENSING.")

    # curl
    use_sys_curl = on("USE_SYSTEM_CURL")
    curl_links = block_find(
        cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
        r"3rdparty::libcurl")
    # Configured for every platform, but linked through $<$<NOT:$<BOOL:${ANDROID}>>:...>.
    curl_desktop_only = bool(curl_links) and all(
        "NOT:$<BOOL:${ANDROID}>" in link["text"] for link in curl_links)
    curl_state = "STUB" if curl_desktop_only else ("ON_SYSTEM" if use_sys_curl else "ON")
    add("curl", "curl", curl_state, curl_state == "ON", [
            opt_ev(eff, "USE_SYSTEM_CURL"), conf_ev(cfg, "USE_SYSTEM_CURL"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*curl\b"),
            E("3rdparty/curl/CMakeLists.txt", r"^\s*if\s*\(\s*USE_SYSTEM_CURL\s*\)"),
            E("3rdparty/curl/CMakeLists.txt", r"set\s*\(\s*CURL_USE_WOLFSSL\s+ON"),
            E("3rdparty/curl/CMakeLists.txt", r"add_subdirectory\s*\(\s*curl\b"),
            *curl_links,
        ], required_submodule="3rdparty/curl/curl",
        notes="Configured but not linked on Android; desktop builds link it."
              if curl_desktop_only else
              "Static libcurl (+ wolfSSL), HTTP_ONLY, no libssh2/idn2/psl.")

    # protobuf
    use_sys_proto = on("USE_SYSTEM_PROTOBUF")
    add("protobuf", "protobuf", "ON" if not use_sys_proto else "ON_SYSTEM",
        not use_sys_proto, [
            opt_ev(eff, "USE_SYSTEM_PROTOBUF"), conf_ev(cfg, "USE_SYSTEM_PROTOBUF"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*protobuf\b"),
            E("3rdparty/protobuf/CMakeLists.txt", r"add_subdirectory\s*\(\s*protobuf\b"),
            E("3rdparty/protobuf/CMakeLists.txt", r"FetchContent_Declare\s*\(\s*absl\b"),
            E("3rdparty/protobuf/CMakeLists.txt", r"GIT_TAG\s+76bb24329e8bf5f39704eb10d21b9a80befa7c81"),
            E("rpcs3/Emu/CMakeLists.txt", r"NP/generated/np2_structs\.pb\.cc"),
            *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                        r"3rdparty::protobuf"),
        ], required_submodule="3rdparty/protobuf/protobuf",
        notes="Bundled submodule; protobuf CMake FetchContents Abseil pinned at "
              "76bb24329e8bf5f39704eb10d21b9a80befa7c81 (configure-time network unless "
              "FETCHCONTENT_SOURCE_DIR_ABSL is provided).")

    # pugixml
    use_sys_pugi = on("USE_SYSTEM_PUGIXML")
    add("pugixml", "pugixml", "ON" if not use_sys_pugi else "ON_SYSTEM",
        not use_sys_pugi, [
            opt_ev(eff, "USE_SYSTEM_PUGIXML"), conf_ev(cfg, "USE_SYSTEM_PUGIXML"),
            E("3rdparty/CMakeLists.txt", r"^\s*if\s*\(\s*USE_SYSTEM_PUGIXML\s*\)"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*pugixml\b"),
            *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                        r"3rdparty::pugixml"),
        ], required_submodule="3rdparty/pugixml",
        notes="Submodule path is 3rdparty/pugixml itself (no nested directory).")

    # yaml-cpp
    add("yaml-cpp", "yaml-cpp", "ON", True, [
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*yaml-cpp\b"),
        E("3rdparty/yaml-cpp/CMakeLists.txt", r"add_subdirectory\s*\(\s*yaml-cpp\b"),
        E("android/CMakeLists.txt", r"3rdparty/yaml-cpp/yaml-cpp/include"),
        *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                    r"3rdparty::yaml-cpp"),
    ], required_submodule="3rdparty/yaml-cpp/yaml-cpp",
        notes="Linked PRIVATE into rpcs3_emu; include dir added to armsx3-core for bin_patch.")

    # zlib
    use_sys_zlib = on("USE_SYSTEM_ZLIB")
    add("zlib", "zlib", "ON_SYSTEM" if use_sys_zlib else "ON", use_sys_zlib, [
        opt_ev(eff, "USE_SYSTEM_ZLIB"), conf_ev(cfg, "USE_SYSTEM_ZLIB"),
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*zlib\b"),
        E("3rdparty/zlib/CMakeLists.txt", r"find_package\s*\(\s*ZLIB\s+QUIET\s+REQUIRED\s*\)"),
        E("3rdparty/zlib/CMakeLists.txt", r"target_link_libraries\s*\(\s*3rdparty_zlib\s+INTERFACE\s+ZLIB::ZLIB\s*\)"),
        *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                    r"3rdparty::zlib"),
    ], required_submodule="3rdparty/zlib/zlib",
        notes="USE_SYSTEM_ZLIB=ON: NDK sysroot libz.a (zlib.h / libz.a in NDK). Submodule not used.")

    # zstd
    use_sys_zstd = on("USE_SYSTEM_ZSTD")
    add("zstd", "zstd", "ON" if not use_sys_zstd else "ON_SYSTEM",
        not use_sys_zstd, [
            opt_ev(eff, "USE_SYSTEM_ZSTD"), conf_ev(cfg, "USE_SYSTEM_ZSTD"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*zstd\b"),
            E("3rdparty/zstd/CMakeLists.txt", r"add_subdirectory\s*\(\s*zstd/build/cmake\b"),
            *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                        r"3rdparty::zstd"),
        ], required_submodule="3rdparty/zstd/zstd",
        notes="Static zstd built from submodule.")

    # libchdr
    add("libchdr", "libchdr", "ON", True, [
        E("3rdparty/CMakeLists.txt", r"add_library\s*\(\s*3rdparty_chdr\s+STATIC"),
        E("3rdparty/CMakeLists.txt", r"CHDR_SYSTEM_ZLIB\s+CHDR_SYSTEM_ZSTD"),
        E("3rdparty/libchdr/LICENSE.txt", r"Copyright\s+Romain\s+Tisserand", comment_prefixes=()),
        *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                    r"3rdparty::chdr"),
    ], required_submodule="3rdparty/libchdr",
        notes="Built directly from submodule sources (not its own CMakeLists); links zlib/zstd.")

    # libpng
    use_sys_png = on("USE_SYSTEM_LIBPNG")
    add("libpng", "libpng", "ON" if not use_sys_png else "ON_SYSTEM",
        not use_sys_png, [
            opt_ev(eff, "USE_SYSTEM_LIBPNG"), conf_ev(cfg, "USE_SYSTEM_LIBPNG"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*libpng\b"),
            E("3rdparty/libpng/CMakeLists.txt", r"add_subdirectory\s*\(\s*libpng\b"),
            *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                        r"3rdparty::libpng"),
        ], required_submodule="3rdparty/libpng/libpng",
        notes="Static png_static built from submodule.")

    # 7zip
    add("7zip", "7zip (SDK)", "STUB", False, [
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*7zip\b"),
        E("3rdparty/7zip/CMakeLists.txt", r"^\s*if\s*\(\s*WIN32\s+OR\s+APPLE\s*\)"),
        E("3rdparty/7zip/CMakeLists.txt", r"add_library\s*\(\s*3rdparty_7zip\s+INTERFACE\s*\)"),
        E("3rdparty/CMakeLists.txt", r"add_library\s*\(\s*3rdparty::7zip\s+ALIAS\s+3rdparty_7zip"),
    ], required_submodule=None,
        notes="On Android 3rdparty/7zip/CMakeLists creates an INTERFACE library; no 7-Zip sources "
              "are compiled, so submodule 3rdparty/7zip/7zip (uninitialized) is not needed on Android.")

    # rtmidi
    use_sys_rtmidi = on("USE_SYSTEM_RTMIDI")
    add("rtmidi", "RtMidi", "ON" if not use_sys_rtmidi else "ON_SYSTEM",
        not use_sys_rtmidi, [
            opt_ev(eff, "USE_SYSTEM_RTMIDI"), conf_ev(cfg, "USE_SYSTEM_RTMIDI"),
            E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*rtmidi\b"),
            E("3rdparty/rtmidi/CMakeLists.txt", r"add_subdirectory\s*\(\s*rtmidi\b"),
            *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                        r"3rdparty::rtmidi"),
        ], required_submodule="3rdparty/rtmidi/rtmidi",
        notes="Static RtMidi built from submodule.")

    # librashader (external checkout, header-only loader + runtime .so)
    libra_header = repo.exists("3rdparty/librashader/include/librashader_ld.h")
    libra_ext_state = external_checkout_state(repo, "3rdparty/librashader")
    add("librashader", "librashader", "ON" if libra_header else "MISSING_REQUIRED_CHECKOUT",
        libra_header, [
        E("android/CMakeLists.txt", r"^\s*if\s*\(\s*NOT\s+EXISTS\s+\"\$\{CMAKE_SOURCE_DIR\}/3rdparty/librashader/include/librashader_ld\.h\"\s*\)"),
        E("android/CMakeLists.txt", r"message\s*\(\s*FATAL_ERROR"),
        E("android/CMakeLists.txt", r"target_include_directories\s*\(\s*rpcs3_emu\s+PRIVATE"),
        E("rpcs3/Emu/RSX/VK/upscalers/librashader_pass.h", r"#include\s*<librashader_ld\.h>"),
        E("3rdparty/librashader/include/librashader_ld.h", r"SPDX-License-Identifier:\s*MIT", comment_prefixes=()),
    ], required_submodule=None,
        notes="External checkout (not a git submodule); header-only dlopen loader compiled into "
              "rpcs3_emu; librashader.so is an external runtime artifact, not linked.",
        externals={"path": "3rdparty/librashader", "state": libra_ext_state,
                   "pin_in_cmake": "87e8a97b50516d997defeaa168173dcd185d4022"})

    # ffmpeg
    add("ffmpeg", "FFmpeg", "ON", True, [
        E("CMakeLists.txt", r"^\s*if\s*\(\s*ANDROID\s*\)"),
        E("CMakeLists.txt", r"include\s*\(\s*\$\{CMAKE_CURRENT_SOURCE_DIR\}/android/ffmpeg\.cmake\s*\)"),
        E("android/ffmpeg.cmake", r"set\s*\(\s*FFMPEG_VERSION\s+8\.1\.1\s*\)"),
        E("android/ffmpeg.cmake", r"COMMAND\s+\"\$\{CMAKE_SOURCE_DIR\}/android/build-ffmpeg\.sh\""),
        E("android/ffmpeg.cmake", r"add_library\s*\(\s*3rdparty_ffmpeg\s+INTERFACE\s*\)"),
        E("android/build-ffmpeg.sh", r"^VERSION=8\.1\.1"),
        E("android/build-ffmpeg.sh", r"^SHA512="),
        E("3rdparty/CMakeLists.txt", r"^\s*if\s*\(\s*NOT\s+ANDROID\s*\)"),
        *block_find(cmake_target_link_blocks(repo, "rpcs3/Emu/CMakeLists.txt", "rpcs3_emu"),
                    r"3rdparty::ffmpeg"),
    ], required_submodule=None,
        notes="Android builds FFmpeg 8.1.1 from the official tarball via android/build-ffmpeg.sh at "
              "configure time into build-ffmpeg/; the 3rdparty/ffmpeg submodule is skipped on Android.")

    # mimalloc
    add("mimalloc", "mimalloc", "ON", True, [
        E("android/CMakeLists.txt", r"set\s*\(\s*ARMSX3_MIMALLOC_DIR\s+\$\{CMAKE_SOURCE_DIR\}/3rdparty/mimalloc/mimalloc"),
        E("android/CMakeLists.txt", r"\$\{ARMSX3_MIMALLOC_DIR\}/src/static\.c"),
        E("android/CMakeLists.txt", r"src/armsx3-mimalloc\.cpp"),
    ], required_submodule="3rdparty/mimalloc/mimalloc",
        notes="mimalloc static.c compiled directly into armsx3-core as the core's operator new/delete.")

    # OpenCV
    add("opencv", "OpenCV", "OFF", False, [
        opt_ev(eff, "USE_SYSTEM_OPENCV"), conf_ev(cfg, "USE_SYSTEM_OPENCV"),
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*opencv\b"),
        E("3rdparty/opencv/CMakeLists.txt", r"^\s*if\s*\(\s*USE_SYSTEM_OPENCV\s*\)"),
        E("3rdparty/opencv/CMakeLists.txt", r"Building without OpenCV support"),
    ], required_submodule="3rdparty/opencv/opencv",
        notes="USE_SYSTEM_OPENCV=OFF selects the else() branch which warns and leaves "
              "OPENCV_TARGET=3rdparty_dummy_lib; OpenCV is not built on Android.")

    # discord-rpc
    use_discord = on("USE_DISCORD_RPC")
    add("discord-rpc", "discord-rpc", "ON" if use_discord else "OFF", use_discord, [
        opt_ev(eff, "USE_DISCORD_RPC"), conf_ev(cfg, "USE_DISCORD_RPC"),
        E("CMakeLists.txt", r'option\s*\(\s*USE_DISCORD_RPC\b'),
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*discord-rpc\b"),
        E("3rdparty/discord-rpc/CMakeLists.txt", r"if\s*\(\s*USE_DISCORD_RPC\s+AND\s+"),
        E("rpcs3/CMakeLists.txt", r"3rdparty::discordRPC"),
    ], required_submodule="3rdparty/discord-rpc/discord-rpc",
        notes="USE_DISCORD_RPC=OFF and BUILD_DESKTOP_FRONTEND forced OFF on Android; "
              "app-side Discord Social SDK is a separate proprietary optional bundle.")

    # feralinteractive
    add("feralinteractive", "feralinteractive (GameMode)", "STUB", False, [
        E("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*feralinteractive\b"),
        E("3rdparty/feralinteractive/CMakeLists.txt", r'^\s*if\s*\(\s*CMAKE_SYSTEM\s+MATCHES\s+"Linux"\s*\)'),
        E("3rdparty/feralinteractive/CMakeLists.txt", r"add_library\s*\(\s*3rdparty_feralinteractive\s+INTERFACE"),
        opt_ev(eff, "USE_GAMEMODE"), conf_ev(cfg, "USE_GAMEMODE"),
        E("CMakeLists.txt", r"if\s*\(\s*LINUX\s*\)"),
    ], required_submodule="3rdparty/feralinteractive/feralinteractive",
        notes="CMAKE_SYSTEM_NAME=Android does not match Linux regex; USE_GAMEMODE=OFF; INTERFACE "
              "target only, no sources linked. Submodule unused on Android.")

    # ZeroFG
    zg_ev_opt = E("android/CMakeLists.txt",
                  r'option\s*\(\s*ARMSX3_ENABLE_ZEROFG\s+"[^"]*"\s+OFF\s*\)')
    zg_if = E("android/CMakeLists.txt",
              r"^\s*if\s*\(\s*ARMSX3_ENABLE_ZEROFG\s+AND\s+CMAKE_ANDROID_ARCH_ABI\s+STREQUAL\s+\"arm64-v8a\"\s*\)")
    zg_fetch = E("android/CMakeLists.txt", r"FetchContent_Declare\s*\(\s*zerofg\b")
    zg_eff = opt_bool(eff, "ARMSX3_ENABLE_ZEROFG")
    add("zerofg", "ZeroFG", "ON" if zg_eff else "OFF", zg_eff, [
        zg_ev_opt, conf_ev(cfg, "ARMSX3_ENABLE_ZEROFG"), zg_if, zg_fetch,
        E("android/CMakeLists.txt", r"set\s*\(\s*_zerofg_adapter\b"),
        E("android/CMakeLists.txt", r"target_sources\s*\(\s*rpcs3_emu\s+PRIVATE\s+\"\$\{_zerofg_adapter\}\""),
        E("android/CMakeLists.txt", r"GIT_TAG\s+2d15f6e935aae056fabb57a8fde196475fb92a77"),
        E("CMakeLists.txt", r"^\s*if\s*\(\s*ANDROID\s*\)"),
    ], required_submodule=None,
        notes="Default OFF and configure.sh passes OFF; adapter VKZeroFG.cpp/VKZeroFGLog.cpp always "
              "compile into rpcs3_emu as no-op stubs without ARMSX3_HAS_ZEROFG; FetchContent only "
              "inside if(ARMSX3_ENABLE_ZEROFG AND CMAKE_ANDROID_ARCH_ABI STREQUAL \"arm64-v8a\").")

    # remote-play
    rp_eff = opt_bool(eff, "ARMSX3_ENABLE_REMOTE_PLAY")
    rp_state = "ON" if rp_eff else ("OFF" if remote_play["consistent"] else "OFF_INCONSISTENT")
    add("remote-play", "remote-play", rp_state, rp_eff, [
        E("android/CMakeLists.txt", r'option\s*\(\s*ARMSX3_ENABLE_REMOTE_PLAY\b'),
        conf_ev(cfg, "ARMSX3_ENABLE_REMOTE_PLAY"),
        E("android/CMakeLists.txt", r"^\s*if\s*\(\s*ARMSX3_ENABLE_REMOTE_PLAY\s*\)"),
        E("android/CMakeLists.txt", r"src/remote_play\.cpp"),
        E("android/CMakeLists.txt", r"src/remote_play_upnp\.cpp"),
        E("android/CMakeLists.txt", r"ARMSX3_NO_REMOTE_PLAY"),
        E("rpcs3/Emu/RSX/VK/VKPresent.cpp", r"#ifndef\s+ARMSX3_NO_REMOTE_PLAY"),
        E("rpcs3/Emu/RSX/VK/VKGSRender.h", r"#ifndef\s+ARMSX3_NO_REMOTE_PLAY"),
        E("android/src/armsx3-core.cpp", r"remote_play_on_run"),
    ], required_submodule=None,
        notes=remote_play["verdict"])

    return m


# ---------------------------------------------------------------------------
# Remote play audit
# ---------------------------------------------------------------------------

def build_remote_play(repo, cfg, eff, sm):
    rel = "android/CMakeLists.txt"
    option_ev = repo.first(rel, r'option\s*\(\s*ARMSX3_ENABLE_REMOTE_PLAY\b')
    option_default = None
    if option_ev:
        m = re.search(r'option\s*\(\s*ARMSX3_ENABLE_REMOTE_PLAY\s+"[^"]*"\s+(\S+)\s*\)',
                      option_ev["text"])
        if m:
            option_default = norm_bool(m.group(1)) or m.group(1)

    if_block = cmake_if_block(repo, rel, r'^\s*if\s*\(\s*ARMSX3_ENABLE_REMOTE_PLAY\s*\)')
    base_blocks = cmake_call_blocks(repo, rel, r'\badd_library\s*\(\s*armsx3-core\b')
    base_start, base_end = None, None
    if base_blocks:
        base_start = base_blocks[0]["start_line"]
        base_end = base_blocks[0]["end_line"]

    def in_base_call(lineno, needle):
        if base_start is None or not (base_start <= lineno <= base_end):
            return False
        code = strip_cmake_comment(repo.lines(rel)[lineno - 1])
        return needle in code

    def in_if_block(lineno, needle):
        if not if_block or not (if_block["if_line"] < lineno <= (if_block["endif_line"] or 0)):
            return False
        if if_block["else_line"] and lineno >= if_block["else_line"]:
            return False
        code = strip_cmake_comment(repo.lines(rel)[lineno - 1])
        return needle in code

    rp_cpp_mentions = repo.all(rel, r"src/remote_play\.cpp")
    upnp_cpp_mentions = repo.all(rel, r"src/remote_play_upnp\.cpp")
    base_rp = any(in_base_call(e["line"], "src/remote_play.cpp") for e in rp_cpp_mentions)
    base_upnp = any(in_base_call(e["line"], "src/remote_play_upnp.cpp") for e in upnp_cpp_mentions)
    cond_rp = [e for e in rp_cpp_mentions if in_if_block(e["line"], "src/remote_play.cpp")]
    cond_upnp = [e for e in upnp_cpp_mentions if in_if_block(e["line"], "src/remote_play_upnp.cpp")]

    macro_lines = []
    macro_targets = []
    if if_block:
        for lineno, raw in if_block["else_body"]:
            if "ARMSX3_NO_REMOTE_PLAY" in raw:
                macro_lines.append({"file": rel, "line": lineno, "text": raw.strip()[:240]})
                for tgt in ("rpcs3_emu", "armsx3-core"):
                    if re.search(r"target_compile_definitions\s*\(\s*" + re.escape(tgt) + r"\b", raw):
                        macro_targets.append(tgt)

    ref_specs = [
        ("android/src/armsx3-core.cpp",
         r"\b(?:remote_play_on_run|g_remote_play_[A-Za-z0-9_]+|m_remote_capture_[A-Za-z0-9_]+|remote_play_capture_pass)\b"),
        ("rpcs3/Emu/RSX/VK/VKPresent.cpp",
         r"\b(?:g_remote_play_[A-Za-z0-9_]+|m_remote_capture_[A-Za-z0-9_]+|remote_capture(?:::[A-Za-z0-9_]+|_[A-Za-z0-9_]+)?|remote_play_capture_pass|remote_play_max_size|remote_play_capture)\b"),
        ("rpcs3/Emu/RSX/VK/VKGSRender.h",
         r"\b(?:remote_capture(?:::[A-Za-z0-9_]+|_[A-Za-z0-9_]+)?|m_remote_capture_[A-Za-z0-9_]+|remote_capture_hardware)\b"),
        ("rpcs3/Emu/RSX/VK/VKGSRender.cpp",
         r"\b(?:remote_capture(?:::[A-Za-z0-9_]+|_[A-Za-z0-9_]+)?|m_remote_capture_[A-Za-z0-9_]+)\b"),
    ]
    scans = []
    unguarded = []
    guarded = []
    for f, pat in ref_specs:
        res = scan_reference_guard(repo, f, pat)
        if res is None:
            continue
        scans.append({"file": f, "unguarded_count": len(res["unguarded"]),
                      "guarded_count": len(res["guarded"])})
        for e in res["unguarded"]:
            e = dict(e)
            e["guarded_by"] = None
            unguarded.append(e)
        guarded.extend(res["guarded"])

    dlsym = repo.all("android/armsx3-ui/app/src/main/cpp/native-lib.cpp",
                     r'dlsym\s*\(\s*handle\s*,\s*"_armsx3_remotePlay', comment_prefixes=("//",))
    native_lib_exists = repo.exists("android/armsx3-ui/app/src/main/cpp/native-lib.cpp")

    effective_on = opt_bool(eff, "ARMSX3_ENABLE_REMOTE_PLAY")
    effective_val = eff.get("ARMSX3_ENABLE_REMOTE_PLAY", {}).get("normalized")
    if effective_on:
        consistent = bool(cond_rp) and bool(cond_upnp) and not base_rp and not base_upnp
    else:
        consistent = (
            not base_rp and not base_upnp and not unguarded
            and "armsx3-core" in macro_targets and "rpcs3_emu" in macro_targets
        )

    cross_scope = []
    seen_cs = set()
    for e in unguarded:
        key = (e["file"], e["line"])
        if key in seen_cs:
            continue
        seen_cs.add(key)
        cross_scope.append({
            "file": e["file"],
            "line": e["line"],
            "text": e["text"],
            "why": ("compiled in the ARMSX3_ENABLE_REMOTE_PLAY=OFF path while "
                    "src/remote_play.cpp is not compiled; needs an ARMSX3_NO_REMOTE_PLAY "
                    "guard in this file (outside tools/deps/audit/**)"),
        })

    if effective_on:
        verdict = ("ARMSX3_ENABLE_REMOTE_PLAY=ON: remote_play.cpp and remote_play_upnp.cpp "
                   "built into armsx3-core; ARMSX3_NO_REMOTE_PLAY not defined.")
    elif base_rp or base_upnp:
        verdict = ("ARMSX3_ENABLE_REMOTE_PLAY=OFF but remote_play sources are still in the base "
                   "add_library(armsx3-core) sources.")
    elif unguarded:
        files = sorted({e["file"] for e in unguarded})
        verdict = (
            "ARMSX3_ENABLE_REMOTE_PLAY=OFF switch incomplete: remote_play.cpp and "
            "remote_play_upnp.cpp are excluded from the OFF path and VK files are guarded, but "
            f"{len(unguarded)} unguarded reference(s) remain in {', '.join(files)} "
            "(remote_play_on_run() is not compiled when remote_play.cpp is excluded) -> "
            "undefined symbol / link or dlopen failure; cross-scope guard required."
        )
    else:
        verdict = (
            "ARMSX3_ENABLE_REMOTE_PLAY=OFF consistent: remote_play.cpp and remote_play_upnp.cpp "
            "are only added in the ON branch; ARMSX3_NO_REMOTE_PLAY is defined for rpcs3_emu and "
            "armsx3-core; all core references are guarded; app-side UPnP entry points are "
            "dlsym()'d and absent (nullptr) when excluded; miniupnpc remains linked for RPCN/NP UPnP."
        )

    evidence = dedupe_evidence([
        option_ev,
        conf_ev(cfg, "ARMSX3_ENABLE_REMOTE_PLAY"),
        {"file": rel, "line": if_block["if_line"], "text": if_block["if_text"]} if if_block else None,
        *macro_lines,
        *cond_rp, *cond_upnp,
        *unguarded,
    ])

    return {
        "option": "ARMSX3_ENABLE_REMOTE_PLAY",
        "option_default": option_default,
        "configure_value": cfg["args"].get("ARMSX3_ENABLE_REMOTE_PLAY", {}).get("value"),
        "effective": eff.get("ARMSX3_ENABLE_REMOTE_PLAY", {}).get("value"),
        "effective_on": effective_on,
        "base_add_library_includes_remote_play_cpp": base_rp,
        "base_add_library_includes_remote_play_upnp_cpp": base_upnp,
        "conditional_on_sources": dedupe_evidence(cond_rp + cond_upnp),
        "off_compile_definitions": dedupe_evidence(macro_lines),
        "off_compile_definition_targets": sorted(set(macro_targets)),
        "source_files_present": {
            "android/src/remote_play.cpp": repo.exists("android/src/remote_play.cpp"),
            "android/src/remote_play_upnp.cpp": repo.exists("android/src/remote_play_upnp.cpp"),
        },
        "reference_scans": scans,
        "unguarded_references": unguarded,
        "guarded_reference_count": len(guarded),
        "dlsym_references": dlsym,
        "native_lib_present": native_lib_exists,
        "consistent": consistent,
        "cross_scope_blockers": cross_scope,
        "verdict": verdict,
        "evidence": evidence,
    }


# ---------------------------------------------------------------------------
# Required-backend configure gate (android/CMakeLists.txt)
# ---------------------------------------------------------------------------

REQUIRED_BACKEND_GATE_TARGETS = [
    "3rdparty_vulkan", "3rdparty_llvm", "glslang", "spirv-cross-core",
    "spirv-cross-glsl", "wolfssl", "libprotobuf",
    "libminiupnpc-static", "yaml-cpp", "cubeb", "oboe", "soundtouch",
    "hidapi::libusb", "usb-1.0-static", "Fusion",
]


def parse_backend_gate(repo):
    rel = "android/CMakeLists.txt"
    blocks = cmake_call_blocks(repo, rel, r'\bforeach\s*\(\s*_armsx3_required_target\b')
    gate = {
        "present": False,
        "file": rel,
        "line": None,
        "targets": [],
        "required_expected": list(REQUIRED_BACKEND_GATE_TARGETS),
        "missing_expected": list(REQUIRED_BACKEND_GATE_TARGETS),
        "fatal_error_guard": None,
        "fatal_message": None,
        "evidence": [],
    }
    if not blocks:
        return gate
    b = blocks[0]
    gate["present"] = True
    gate["line"] = b["start_line"]
    m = re.search(r'foreach\s*\(\s*_armsx3_required_target\b(.*)\)', b["code"], re.S)
    body = m.group(1) if m else ""
    tokens = [t.strip() for t in re.split(r"\s+", body) if t.strip()]
    gate["targets"] = tokens
    gate["missing_expected"] = [t for t in REQUIRED_BACKEND_GATE_TARGETS if t not in tokens]
    ev = []
    for lineno, raw in b["lines"]:
        code = strip_cmake_comment(raw)
        line_tokens = {t.strip("()") for t in code.split()}
        if "_armsx3_required_target" in code or (line_tokens & set(tokens)):
            ev.append({"file": rel, "line": lineno, "text": raw.strip()[:240]})
    lines = repo.lines(rel)
    for i in range(b["end_line"] + 1, min(len(lines), b["end_line"] + 10) + 1):
        code = strip_cmake_comment(lines[i - 1])
        if gate["fatal_error_guard"] is None and re.search(
                r'if\s*\(\s*NOT\s+TARGET\s+\$\{_armsx3_required_target\}', code):
            gate["fatal_error_guard"] = {"file": rel, "line": i, "text": lines[i - 1].strip()[:240]}
            ev.append(gate["fatal_error_guard"])
        if gate["fatal_message"] is None and re.search(r'message\s*\(\s*FATAL_ERROR', code):
            gate["fatal_message"] = {"file": rel, "line": i, "text": lines[i - 1].strip()[:240]}
            ev.append(gate["fatal_message"])
    gate["evidence"] = dedupe_evidence(ev)
    return gate


# ---------------------------------------------------------------------------
# Invariants
# ---------------------------------------------------------------------------

def build_invariants(repo, cfg, eff, sm, matrix, remote_play):
    by_key = {e["key"]: e for e in matrix}
    inv = []

    def add(inv_id, title, ok, detail, evidence=None, severity="error"):
        inv.append({
            "id": inv_id,
            "title": title,
            "ok": bool(ok),
            "severity": severity,
            "detail": detail,
            "evidence": dedupe_evidence(evidence or []),
        })

    def link_hits(rel, target, pattern):
        return block_find(cmake_target_link_blocks(repo, rel, target), pattern)

    # 1. Vulkan
    v_opt = opt_bool(eff, "USE_VULKAN")
    v_cond = repo.first("3rdparty/CMakeLists.txt", r"^\s*if\s*\(\s*USE_VULKAN\s*\)")
    v_find = repo.first("3rdparty/CMakeLists.txt", r"find_package\s*\(\s*Vulkan\b")
    v_okfound = repo.first("3rdparty/CMakeLists.txt", r"^\s*if\s*\(\s*VULKAN_FOUND\s*\)")
    v_target = repo.first("3rdparty/CMakeLists.txt",
                          r"set\s*\(\s*VULKAN_TARGET\s+3rdparty_vulkan")
    v_emu_if = repo.first("rpcs3/Emu/CMakeLists.txt",
                          r"if\s*\(\s*TARGET\s+3rdparty_vulkan\s*\)")
    v_link = link_hits("rpcs3/Emu/CMakeLists.txt", "rpcs3_emu", r"3rdparty::vulkan")
    v_missing = [name for name, item in [
        ("configure.sh -DUSE_VULKAN=ON", conf_ev(cfg, "USE_VULKAN")),
        ("3rdparty if(USE_VULKAN)", v_cond), ("find_package(Vulkan)", v_find),
        ("if(VULKAN_FOUND)", v_okfound), ("VULKAN_TARGET=3rdparty_vulkan", v_target),
        ("Emu if(TARGET 3rdparty_vulkan)", v_emu_if), ("Emu link 3rdparty::vulkan", v_link or None),
    ] if not item]
    add("INV-VULKAN", "USE_VULKAN=ON effective",
        v_opt and not v_missing,
        "USE_VULKAN effective={}; missing wiring: {}".format(
            eff.get("USE_VULKAN", {}).get("value"), v_missing or "none"),
        [opt_ev(eff, "USE_VULKAN"), conf_ev(cfg, "USE_VULKAN"), v_cond, v_find, v_okfound,
         v_target, v_emu_if, *(v_link or [])])

    # 2. LLVM
    w_llvm = opt_bool(eff, "WITH_LLVM")
    b_llvm = opt_bool(eff, "BUILD_LLVM")
    s_llvm = opt_bool(eff, "STATIC_LINK_LLVM")
    l_sub = repo.first("3rdparty/CMakeLists.txt", r"add_subdirectory\s*\(\s*llvm\b")
    l_with = repo.first("3rdparty/llvm/CMakeLists.txt", r"^\s*if\s*\(\s*WITH_LLVM\s*\)")
    l_build = repo.first("3rdparty/llvm/CMakeLists.txt", r"^\s*if\s*\(\s*BUILD_LLVM\s*\)")
    l_add = repo.first("3rdparty/llvm/CMakeLists.txt",
                       r"add_subdirectory\s*\(\s*\$\{CMAKE_CURRENT_SOURCE_DIR\}/llvm/llvm\b")
    l_static = repo.first("3rdparty/llvm/CMakeLists.txt",
                          r"set\s*\(\s*STATIC_LINK_LLVM\s+ON\b")
    l_link = link_hits("rpcs3/Emu/CMakeLists.txt", "rpcs3_emu", r"3rdparty::llvm")
    l_missing = [name for name, item in [
        ("WITH_LLVM=ON", opt_bool(eff, "WITH_LLVM")),
        ("BUILD_LLVM=ON", opt_bool(eff, "BUILD_LLVM")),
        ("STATIC_LINK_LLVM=ON", opt_bool(eff, "STATIC_LINK_LLVM")),
        ("3rdparty add_subdirectory(llvm)", l_sub),
        ("3rdparty/llvm if(WITH_LLVM)", l_with),
        ("3rdparty/llvm if(BUILD_LLVM)", l_build),
        ("3rdparty/llvm add_subdirectory submodule", l_add),
        ("STATIC_LINK_LLVM FORCE", l_static),
        ("Emu link 3rdparty::llvm", l_link or None),
    ] if not item]
    add("INV-LLVM", "WITH_LLVM=ON, BUILD_LLVM=ON, STATIC_LINK_LLVM=ON",
        w_llvm and b_llvm and s_llvm and not l_missing,
        "WITH_LLVM={} BUILD_LLVM={} STATIC_LINK_LLVM={}; submodule 3rdparty/llvm/llvm state={}; "
        "missing wiring: {}".format(
            eff.get("WITH_LLVM", {}).get("value"),
            eff.get("BUILD_LLVM", {}).get("value"),
            eff.get("STATIC_LINK_LLVM", {}).get("value"),
            submodule_state(sm, "3rdparty/llvm/llvm"), l_missing or "none"),
        [opt_ev(eff, "WITH_LLVM"), opt_ev(eff, "BUILD_LLVM"), opt_ev(eff, "STATIC_LINK_LLVM"),
         conf_ev(cfg, "WITH_LLVM"), conf_ev(cfg, "BUILD_LLVM"), conf_ev(cfg, "STATIC_LINK_LLVM"),
         l_sub, l_with, l_build, l_add, l_static, *(l_link or [])])

    # 3. RPCN / sys_net network stack
    net_map = [("wolfssl", "3rdparty::wolfssl"),
               ("protobuf", "3rdparty::protobuf"), ("miniupnpc", "3rdparty::miniupnpc")]
    net_problems = []
    net_ev = []
    for key, token in net_map:
        entry = by_key.get(key, {})
        if entry.get("state") not in ("ON", "ON_SYSTEM"):
            net_problems.append(f"{key} state={entry.get('state')}")
        hits = link_hits("rpcs3/Emu/CMakeLists.txt", "rpcs3_emu", re.escape(token))
        if not hits:
            net_problems.append(f"{token} not linked into rpcs3_emu")
        net_ev.extend(hits)
    for src in ("NP/rpcn_client.cpp", "NP/upnp_handler.cpp", "NP/signaling_handler.cpp",
                "NP/generated/np2_structs.pb.cc"):
        ev = repo.first("rpcs3/Emu/CMakeLists.txt", re.escape(src))
        if not ev:
            net_problems.append(f"missing Emu source {src}")
        net_ev.append(ev)
    for key in ("wolfssl", "protobuf", "miniupnpc"):
        net_ev.append(opt_ev(eff, f"USE_SYSTEM_{key.upper()}" if key != "miniupnpc" else "USE_SYSTEM_MINIUPNPC"))
    add("INV-NET", "RPCN/sys_net keeps wolfssl, protobuf, miniupnpc wired",
        not net_problems,
        "problems: {}".format(net_problems or "none"),
        net_ev)

    # 4. Audio stack
    audio_map = [("cubeb", "3rdparty::cubeb"), ("oboe", "3rdparty::oboe"),
                 ("soundtouch", "3rdparty::soundtouch")]
    audio_problems = []
    audio_ev = []
    for key, token in audio_map:
        entry = by_key.get(key, {})
        if entry.get("state") not in ("ON", "ON_SYSTEM"):
            audio_problems.append(f"{key} state={entry.get('state')}")
        hits = link_hits("rpcs3/Emu/CMakeLists.txt", "rpcs3_emu", re.escape(token))
        if not hits:
            audio_problems.append(f"{token} not linked into rpcs3_emu")
        audio_ev.extend(hits)
    for src in ("Audio/Cubeb/CubebBackend.cpp", "Audio/Oboe/OboeBackend.cpp",
                "Audio/Oboe/OboeCapture.cpp"):
        ev = repo.first("rpcs3/Emu/CMakeLists.txt", re.escape(src))
        if not ev:
            audio_problems.append(f"missing Emu source {src}")
        audio_ev.append(ev)
    for key in ("cubeb", "oboe", "soundtouch"):
        audio_ev.extend([conf_ev(cfg, f"USE_SYSTEM_{key.upper()}"), opt_ev(eff, f"USE_SYSTEM_{key.upper()}")])
    add("INV-AUDIO", "Audio cubeb/oboe/SoundTouch still wired",
        not audio_problems,
        "problems: {}".format(audio_problems or "none"), audio_ev)

    # 5. Pad stack
    pad_map = [("hidapi", "3rdparty::hidapi"), ("libusb", "3rdparty::libusb"),
               ("fusion", "3rdparty::fusion")]
    pad_problems = []
    pad_ev = []
    for key, token in pad_map:
        entry = by_key.get(key, {})
        if entry.get("state") not in ("ON", "ON_SYSTEM"):
            pad_problems.append(f"{key} state={entry.get('state')}")
        hits = block_find(cmake_target_link_blocks(repo, "android/CMakeLists.txt", "armsx3-core"),
                          re.escape(token))
        if not hits:
            pad_problems.append(f"{token} not linked into armsx3-core")
        pad_ev.extend(hits)
    if not link_hits("rpcs3/Emu/CMakeLists.txt", "rpcs3_emu", r"3rdparty::libusb"):
        pad_problems.append("3rdparty::libusb not linked into rpcs3_emu")
    input_blocks = cmake_call_blocks(repo, "android/CMakeLists.txt",
                                     r"\bset\s*\(\s*ARMSX3_INPUT_SOURCES\b")
    for src in ("hid_pad_handler.cpp", "ds3_pad_handler.cpp", "ds4_pad_handler.cpp",
                "dualsense_pad_handler.cpp", "ps_move_tracker.cpp", "pad_thread.cpp"):
        hits = block_find(input_blocks, re.escape(src))
        if not hits:
            pad_problems.append(f"ARMSX3_INPUT_SOURCES missing {src}")
        pad_ev.extend(hits)
    hid_branch = repo.first("3rdparty/hidapi/CMakeLists.txt",
                            r"target_link_libraries\(3rdparty_hidapi INTERFACE hidapi::libusb\)")
    if not hid_branch:
        pad_problems.append("hidapi Android branch no longer links hidapi::libusb")
    pad_ev.append(hid_branch)
    for key in ("hidapi", "libusb"):
        pad_ev.extend([conf_ev(cfg, f"USE_SYSTEM_{key.upper()}"), opt_ev(eff, f"USE_SYSTEM_{key.upper()}")])
    add("INV-PAD", "Pad hidapi/libusb/fusion still wired",
        not pad_problems,
        "problems: {}".format(pad_problems or "none"), pad_ev)

    # 6. Discord RPC off
    discord_val = eff.get("USE_DISCORD_RPC", {}).get("value")
    discord_off = norm_bool(discord_val) == "OFF"
    add("INV-DISCORD", "USE_DISCORD_RPC=OFF effective", discord_off,
        "USE_DISCORD_RPC effective={} (root default OFF, configure override)".format(discord_val),
        [opt_ev(eff, "USE_DISCORD_RPC"), conf_ev(cfg, "USE_DISCORD_RPC"),
         repo.first("CMakeLists.txt", r"^\s*option\s*\(\s*USE_DISCORD_RPC\b"),
         repo.first("3rdparty/discord-rpc/CMakeLists.txt",
                    r"if\s*\(\s*USE_DISCORD_RPC\s+AND\s+")])

    # 7. ZeroFG default OFF + FetchContent guarded
    zg_opt_ev = repo.first("android/CMakeLists.txt",
                           r'option\s*\(\s*ARMSX3_ENABLE_ZEROFG\s+"[^"]*"\s+OFF\s*\)')
    zg_eff_norm = eff.get("ARMSX3_ENABLE_ZEROFG", {}).get("normalized")
    zg_if_ev = repo.first("android/CMakeLists.txt",
                          r"^\s*if\s*\(\s*ARMSX3_ENABLE_ZEROFG\s+AND\s+")
    stack_map = cmake_if_stack_by_line(repo, "android/CMakeLists.txt")
    fetch_lines = []
    fetch_unguarded = []
    for i, raw in enumerate(repo.lines("android/CMakeLists.txt"), 1):
        code = strip_cmake_comment(raw)
        if re.search(r'\b(?:FetchContent_(?:Declare|MakeAvailable)|include\s*\(\s*FetchContent\s*\))', code):
            stack = stack_map.get(i, [])
            guarded = any("ARMSX3_ENABLE_ZEROFG" in c for c in stack)
            item = {"file": "android/CMakeLists.txt", "line": i,
                    "text": raw.strip()[:240], "guarded_by_zerofg_if": guarded}
            fetch_lines.append(item)
            if not guarded:
                fetch_unguarded.append(item)
    adapter_ev = repo.first("android/CMakeLists.txt", r"set\s*\(\s*_zerofg_adapter\b")
    zg_ok = bool(zg_opt_ev) and zg_eff_norm == "OFF" and not fetch_unguarded
    add("INV-ZEROFG", "ARMSX3_ENABLE_ZEROFG defaults OFF and OFF path does not enter FetchContent",
        zg_ok,
        "option default OFF evidence={}; effective={}; FetchContent/include lines={} "
        "(guarded={}, unguarded={})".format(
            bool(zg_opt_ev), eff.get("ARMSX3_ENABLE_ZEROFG", {}).get("value"),
            len(fetch_lines), len(fetch_lines) - len(fetch_unguarded), len(fetch_unguarded)),
        [zg_opt_ev, conf_ev(cfg, "ARMSX3_ENABLE_ZEROFG"), zg_if_ev, adapter_ev,
         *fetch_lines])

    # 8. All USE_SYSTEM_* explicitly pinned in configure.sh
    option_files = collect_option_files(repo)
    defs = {}
    for rel in option_files:
        for i, raw in enumerate(repo.lines(rel), 1):
            code = strip_cmake_comment(raw)
            m = re.search(r'\b(?:option|cmake_dependent_option)\s*\(\s*(USE_SYSTEM_[A-Z0-9_]+)\b', code)
            if m:
                defs.setdefault(m.group(1), []).append({
                    "file": rel, "line": i, "text": raw.strip()[:240]})
    pinned = []
    missing = []
    use_system_ev = []
    for name in sorted(defs):
        if name in cfg["args"]:
            pinned.append(name)
            use_system_ev.append(conf_ev(cfg, name))
        else:
            missing.append(name)
            use_system_ev.extend(defs[name][:1])
    add("INV-USE-SYSTEM", "Every USE_SYSTEM_* option is explicitly pinned in android/configure.sh",
        not missing,
        "{} USE_SYSTEM_* definitions across option files; pinned={}; missing explicit pin={} "
        "(CMake defaults still apply, but the invariant requires explicit -D in configure.sh)".format(
            len(defs), len(pinned), missing or "none"),
        use_system_ev)

    # 9. README vs configure.sh pin consistency (face value)
    ndk = eff.get("NDK_VERSION", {}).get("value")
    cmake_v = eff.get("CMAKE_VERSION", {}).get("value")
    api = eff.get("ANDROID_API", {}).get("value")
    pin_problems = []
    readme_ev = []
    if ndk:
        ev = repo.first("README.md", r"\bNDK\s+" + re.escape(str(ndk)), comment_prefixes=())
        readme_ev.append(ev)
        if not ev:
            pin_problems.append(f"README does not mention NDK {ndk}")
    else:
        pin_problems.append("configure.sh has no NDK_VERSION pin")
    if cmake_v:
        ev = repo.first("README.md", r"\bCMake\s+" + re.escape(str(cmake_v)), comment_prefixes=())
        readme_ev.append(ev)
        if not ev:
            pin_problems.append(f"README does not mention CMake {cmake_v}")
    else:
        pin_problems.append("configure.sh has no CMAKE_VERSION pin")
    if api:
        ev = repo.first("README.md", r"ANDROID_API=" + re.escape(str(api)), comment_prefixes=())
        readme_ev.append(ev)
        if not ev:
            pin_problems.append(f"README does not mention ANDROID_API={api}")
        else:
            m_gradle = repo.first("android/armsx3-ui/app/build.gradle.kts",
                                  r'minSdk\s*=\s*([0-9]+)')
            readme_ev.append(m_gradle)
            if m_gradle:
                m = re.search(r'minSdk\s*=\s*([0-9]+)', m_gradle["text"])
                if m and m.group(1) != str(api):
                    pin_problems.append(
                        f"gradle minSdk {m.group(1)} != configure ANDROID_API {api}")
            else:
                pin_problems.append("cannot find minSdk in app/build.gradle.kts")
    else:
        pin_problems.append("configure.sh has no ANDROID_API pin")

    add("INV-README-PINS", "README and configure.sh NDK/CMake/API pins agree (face value)",
        not pin_problems,
        "NDK={} CMake={} ANDROID_API={}; problems: {}".format(
            ndk, cmake_v, api, pin_problems or "none"),
        [var_ev(cfg, "NDK_VERSION"), var_ev(cfg, "CMAKE_VERSION"), var_ev(cfg, "ANDROID_API"),
         *readme_ev])

    # 10. README's referenced manifest paths exist (warning)
    ref_patterns = r'tools/deps/manifests/[A-Za-z0-9_.-]+'
    refs = {}
    for rel in ("README.md", "android/CMakeLists.txt", "android/configure.sh"):
        for e in repo.all(rel, ref_patterns):
            for match in re.findall(ref_patterns, e["text"]):
                refs.setdefault(match, []).append(e)
    missing_refs = sorted(r for r in refs if not repo.exists(r))
    add("WARN-README-REFS", "Paths referenced by README/CMake (tools/deps/manifests/...) exist",
        not missing_refs,
        "referenced missing paths: {}".format(missing_refs or "none"),
        [e for r in missing_refs for e in refs[r][:3]],
        severity="warning")

    # 11. protobuf Abseil FetchContent vs README documentation of the pin/offline override
    absl_decl = repo.first("3rdparty/protobuf/CMakeLists.txt", r"FetchContent_Declare\s*\(\s*absl\b")
    absl_pin = repo.first("3rdparty/protobuf/CMakeLists.txt",
                          r"GIT_TAG\s+76bb24329e8bf5f39704eb10d21b9a80befa7c81")
    readme_absl = repo.first("README.md", r"76bb24329e8bf5f39704eb10d21b9a80befa7c81",
                             comment_prefixes=())
    readme_offline = repo.first("README.md", r"FETCHCONTENT_SOURCE_DIR_ABSL",
                                comment_prefixes=())
    absl_fetch = bool(absl_decl) and not is_on(eff.get("USE_SYSTEM_PROTOBUF", {}).get("value"))
    absl_undocumented = absl_fetch and not (readme_absl and readme_offline)
    add("WARN-CONFIGURE-NETWORK",
        "configure-time Abseil FetchContent is pinned and documented in README",
        not absl_undocumented,
        ("protobuf CMake declares FetchContent for Abseil when USE_SYSTEM_PROTOBUF=OFF; "
         "README must document the pinned commit and -DFETCHCONTENT_SOURCE_DIR_ABSL offline override."
         if absl_undocumented else
         "protobuf CMake declares FetchContent for Abseil (pinned 76bb243...) when "
         "USE_SYSTEM_PROTOBUF=OFF; README documents the pin and the "
         "-DFETCHCONTENT_SOURCE_DIR_ABSL=<checkout> offline path"),
        [readme_absl, readme_offline, absl_decl, absl_pin,
         repo.first("3rdparty/protobuf/CMakeLists.txt", r"^\s*if\s*\(\s*NOT\s+TARGET\s+absl::strings\s*\)"),
         conf_ev(cfg, "USE_SYSTEM_PROTOBUF")],
        severity="warning")

    # 12. Required-backend configure gate in android/CMakeLists.txt
    gate = parse_backend_gate(repo)
    gate_ok = (gate["present"] and not gate["missing_expected"]
               and gate["fatal_error_guard"] is not None)
    add("INV-BACKEND-GATE",
        "Required-backend configure gate covers Vulkan, LLVM, RPCN/sys_net, audio and pad",
        gate_ok,
        "gate present={} line={} targets={} missing_expected={} fatal_error_guard={}".format(
            gate["present"], gate["line"], len(gate["targets"]), gate["missing_expected"],
            bool(gate["fatal_error_guard"])),
        gate["evidence"])

    # 13. Remote play OFF path consistency
    rp_ok = True if remote_play.get("effective_on") else remote_play.get("consistent", False)
    add("INV-REMOTE-PLAY-OFF",
        "ARMSX3_ENABLE_REMOTE_PLAY=OFF path has no unguarded remote_play references",
        rp_ok,
        remote_play.get("verdict", ""),
        remote_play.get("unguarded_references", []) + remote_play.get("off_compile_definitions", []) +
        ([{"file": "android/CMakeLists.txt", "line": remote_play["evidence"][0]["line"],
           "text": remote_play["evidence"][0]["text"]}] if remote_play.get("evidence") else []))

    return inv


# ---------------------------------------------------------------------------
# Licence audit
# ---------------------------------------------------------------------------

SIMPLE_LICENSE_FILES = {
    "glslang": "3rdparty/glslang/glslang/LICENSE.txt",
    "spirv-cross": "3rdparty/spirv-cross/SPIRV-Cross/LICENSE",
    "llvm": "3rdparty/llvm/llvm/LICENSE.TXT",
    "asmjit": "3rdparty/asmjit/asmjit/LICENSE.md",
    "cubeb": "3rdparty/cubeb/cubeb/LICENSE",
    "oboe": "3rdparty/oboe/oboe/LICENSE",
    "soundtouch": "3rdparty/SoundTouch/soundtouch/COPYING.TXT",
    "hidapi": "3rdparty/hidapi/hidapi/LICENSE.txt",
    "libusb": "3rdparty/libusb/libusb/COPYING",
    "fusion": "3rdparty/fusion/fusion/LICENSE.md",
    "miniupnpc": "3rdparty/miniupnp/miniupnp/miniupnpc/LICENSE",
    "curl": "3rdparty/curl/curl/COPYING",
    "protobuf": "3rdparty/protobuf/protobuf/LICENSE",
    "pugixml": "3rdparty/pugixml/LICENSE.md",
    "yaml-cpp": "3rdparty/yaml-cpp/yaml-cpp/LICENSE",
    "zstd": "3rdparty/zstd/zstd/LICENSE",
    "libchdr": "3rdparty/libchdr/LICENSE.txt",
    "libpng": "3rdparty/libpng/libpng/LICENSE",
    "rtmidi": "3rdparty/rtmidi/rtmidi/LICENSE",
    "mimalloc": "3rdparty/mimalloc/mimalloc/LICENSE",
    "openal": "3rdparty/OpenAL/openal-soft/COPYING",
}


def classify_license_text(text):
    # Collapse whitespace so license phrases wrapped across lines still match.
    head = " ".join(text[:12000].split())
    if "Apache License v2.0 with LLVM Exceptions" in head or \
       "Apache License 2.0 with LLVM Exceptions" in head or \
       "Apache License Version 2.0 with LLVM Exceptions" in head:
        return "Apache-2.0 WITH LLVM-exception"
    if "PNG Reference Library License version 2" in head:
        return "libpng-2.0"
    if "Mozilla Public License Version 2.0" in head:
        return "MPL-2.0"
    if "GNU LESSER GENERAL PUBLIC LICENSE" in head and "Version 2.1" in head:
        return "LGPL-2.1"
    if "GNU LIBRARY GENERAL PUBLIC LICENSE" in head and "Version 2" in head:
        return "LGPL-2.0"
    if "GNU GENERAL PUBLIC LICENSE" in head and "Version 3" in head:
        return "GPL-3.0-or-later"
    if "GNU GENERAL PUBLIC LICENSE" in head and "Version 2" in head:
        return "GPL-2.0-only"
    if "Apache License" in head and "Version 2.0" in head:
        return "Apache-2.0"
    if "BSD 3-Clause" in head or (
            "Redistribution and use in source and binary forms" in head
            and "Neither the name" in head):
        return "BSD-3-Clause"
    if "Redistribution and use in source and binary forms" in head:
        return "BSD-2-Clause"
    if "COPYRIGHT AND PERMISSION NOTICE" in head:
        return "curl"
    if ("Permission to use, copy, modify, and distribute this software for any purpose with or without fee"
            in head):
        return "ISC"
    if "origin of this software must not be misrepresented" in head or "zlib/libpng license" in head:
        return "Zlib"
    if "Choice of public domain or MIT-0" in head:
        return "Public domain OR MIT-0"
    if "This software is available under 2 licenses" in head:
        return "MIT OR Unlicense"
    if "MIT License" in head or "The MIT License (MIT)" in head or \
       "Permission is hereby granted, free of charge" in head:
        return "MIT"
    if "public domain" in head.lower():
        return "Public domain"
    return "UNKNOWN"


def first_file_line(repo, rel, pattern=None, comment_prefixes=()):
    if not repo.exists(rel):
        return None
    if pattern:
        return repo.first(rel, pattern, comment_prefixes=comment_prefixes)
    for i, raw in enumerate(repo.lines(rel), 1):
        if raw.strip():
            return {"file": rel, "line": i, "text": raw.strip()[:240]}
    return None


def find_ndk_zlib_header(cfg):
    candidates = []
    home = Path.home()
    ndk_ver = cfg["vars"].get("NDK_VERSION", {}).get("value", "29.0.14206865")
    for base in (os.environ.get("ANDROID_HOME"), str(home / "Android" / "Sdk"),
                 str(home / "Library" / "Android" / "sdk")):
        if not base:
            continue
        ndk_dir = Path(base) / "ndk" / ndk_ver
        if not ndk_dir.is_dir():
            continue
        for prebuilt in sorted((ndk_dir / "toolchains" / "llvm" / "prebuilt").glob("*")):
            cand = prebuilt / "sysroot" / "usr" / "include" / "zlib.h"
            if cand.is_file():
                candidates.append(cand)
    return candidates[0] if candidates else None


def display_sdk_path(path):
    """SDK file as evidence text: from ndk/ on, so the snapshot names no host directory."""
    parts = Path(path).parts
    return "/".join(("$ANDROID_HOME",) + parts[parts.index("ndk"):])


def portable_root(root, out_path):
    """How a report written to out_path names an audited directory.

    A report kept inside the repository names it relative to its own directory, so
    the file is the same in every checkout; elsewhere only the absolute path works.
    """
    out_dir = out_path.resolve().parent
    if out_dir.is_relative_to(root):
        return Path(os.path.relpath(root, out_dir)).as_posix()
    return str(root)


def check_snapshot(path):
    """List the inputs of the report at path whose content has changed since."""
    meta = json.loads(path.read_text(encoding="utf-8"))["meta"]
    root = path.resolve().parent / meta["root"]
    return ["{}: {}".format(rel, "missing" if not (root / rel).is_file() else "changed")
            for rel, want in sorted(meta["input_sha256"].items())
            if sha256_file(root / rel) != want]


def analyze_shell_notices(repo, shell_root, required_entries):
    info = {"available": False}
    candidate = Path(shell_root).resolve() if shell_root else None
    if candidate is None:
        candidate = repo.root
    if not candidate.is_dir():
        info["reason"] = "shell root is not a directory: {}".format(candidate)
        return info
    srepo = Repo(candidate)
    rc, head, _ = git_run(candidate, ["rev-parse", "HEAD"])
    _, branch, _ = git_run(candidate, ["branch", "--show-current"])
    lic_dir = "android/armsx3-ui/app/src/main/assets/licenses"
    json_rel = lic_dir + "/open_source_licenses.json"
    gpl_rel = lic_dir + "/GPL-2.0.txt"
    notice_rel = lic_dir + "/THIRD_PARTY_NOTICES.txt"
    notices_text = srepo.text(notice_rel) or ""
    notice_lines = notices_text.splitlines()
    pending_lines = []
    pending_block = set()
    in_pending_block = False
    for i, raw in enumerate(notice_lines, 1):
        if "PENDING" in raw:
            pending_lines.append({"file": notice_rel, "line": i, "text": raw.strip()})
        if in_pending_block or "PENDING" in raw:
            pending_block.add(i)
            if "]" in raw:
                in_pending_block = False
            else:
                in_pending_block = True
    required_names = [e["component"] for e in required_entries if e.get("required_notice")]
    effective_text = "\n".join(
        raw for i, raw in enumerate(notice_lines, 1) if i not in pending_block).lower()
    present = [n for n in required_names if n.lower() in effective_text]
    missing = [n for n in required_names if n not in present]
    gpl_sha = sha256_file(srepo.path(gpl_rel))
    license_sha = repo.sha("LICENSE")
    info = {
        "available": True,
        "root": str(candidate),
        "head": head or None,
        "branch": branch or None,
        "files": {
            "open_source_licenses.json": srepo.exists(json_rel),
            "GPL-2.0.txt": srepo.exists(gpl_rel),
            "THIRD_PARTY_NOTICES.txt": srepo.exists(notice_rel),
        },
        "gpl_2_0_sha256": gpl_sha,
        "repo_license_sha256": license_sha,
        "gpl_matches_repo_license": bool(gpl_sha and gpl_sha == license_sha),
        "pending_markers": pending_lines,
        "pending_integration": bool(pending_lines),
        "required_core_notice_entries": required_names,
        "present_core_notice_entries": present,
        "missing_core_notice_entries": missing,
        "notice_rel": notice_rel,
    }
    if notices_text:
        src = first_file_line(srepo, notice_rel)
        if src:
            info["notice_first_line"] = src
    return info


def build_licenses(repo, cfg, eff, matrix, sm, shell_root):
    by_key = {e["key"]: e for e in matrix}
    json_path = "android/armsx3-ui/app/src/main/assets/licenses/open_source_licenses.json"
    json_exists = repo.exists(json_path)
    json_list = []
    json_components = {}
    json_error = None
    if json_exists:
        try:
            jd = json.loads(repo.text(json_path))
            json_list = jd.get("components", [])
            json_components = {c.get("name"): c for c in json_list}
        except Exception as exc:
            json_error = str(exc)

    licenses = []

    def json_claims_for(key):
        out = []
        for n in JSON_NAME_MAP.get(key, []):
            if n in json_components:
                out.append({"name": n, "license": json_components[n].get("license")})
        return out

    def add(key, name, label, status, sources, notes="", required_notice=True, extra=None):
        entry = by_key.get(key, {})
        claims = json_claims_for(key)
        rec = {
            "key": key,
            "component": name,
            "license": label,
            "status": status,
            "required_notice": required_notice,
            "submodule": entry.get("required_submodule"),
            "submodule_state": entry.get("submodule_state"),
            "json_claims": claims,
            "sources": dedupe_evidence(sources),
            "notes": notes,
        }
        # Flag obvious JSON/observed mismatch.
        if claims and label != "UNKNOWN":
            claim_texts = [c["license"] for c in claims if c.get("license")]
            if claim_texts and not any((ct in label or label in ct) for ct in claim_texts):
                rec["json_discrepancy"] = "JSON claims {}; observed {}".format(
                    ", ".join(claim_texts), label)
        if extra:
            rec.update(extra)
        licenses.append(rec)
        return rec

    def sub_unknown_reason(key):
        entry = by_key.get(key, {})
        sub = entry.get("required_submodule")
        st = entry.get("submodule_state")
        rel = SIMPLE_LICENSE_FILES.get(key)
        notes = f"licence file/source absent"
        if sub:
            notes += f" (submodule {sub} state={st})"
        if rel:
            notes += f"; looked for {rel}"
        notes += "; UNKNOWN, not inferred from package metadata"
        return notes, sub, st

    for key in MATRIX_ORDER:
        entry = by_key.get(key, {})
        name = entry.get("name", key)
        sub = entry.get("required_submodule")
        sub_st = entry.get("submodule_state")

        if key == "vulkan":
            add(key, "Vulkan (platform library)", "Platform library (NDK sysroot libvulkan.so and headers)",
                "SYSTEM_PLATFORM", [
                    repo.first("3rdparty/CMakeLists.txt", r"find_package\s*\(\s*Vulkan\b"),
                ],
                notes="Not redistributed with the core; supplied by the Android NDK sysroot and "
                      "present on-device; no third-party notice required for the library itself.",
                required_notice=False)
            continue

        if key in SIMPLE_LICENSE_FILES:
            rel = SIMPLE_LICENSE_FILES[key]
            sources = []
            notes = ""
            if repo.exists(rel):
                text = repo.text(rel) or ""
                label = classify_license_text(text)
                if key == "glslang":
                    label = "BSD-3-Clause and others (multi-license; LICENSE.txt)"
                    sources.append(first_file_line(repo, rel))
                elif key == "hidapi":
                    label = "BSD-3-Clause (chosen from tri-license: GPLv3 / BSD-3-Clause / original)"
                    sources.append(first_file_line(repo, rel, r"HIDAPI can be used under one of three"))
                    bsd = "3rdparty/hidapi/hidapi/LICENSE-bsd.txt"
                    if repo.exists(bsd):
                        sources.append(first_file_line(repo, bsd))
                else:
                    sources.append(first_file_line(repo, rel))
                    ver = repo.first(rel, r"Version\s+[0-9]+\.[0-9]+", comment_prefixes=())
                    if ver:
                        sources.append(ver)
                if key == "openal":
                    label += " (Android: headers only, WITHOUT_OPENAL=1, not linked)"
                    notes = ("The OpenAL submodule is built on desktop, but Android uses an INTERFACE "
                             "target with WITHOUT_OPENAL=1 and only exposes headers for cellMic.h.")
                elif key in ("soundtouch", "libusb"):
                    notes = ("LGPL-2.1 static linking obligations apply (provide corresponding source "
                             "and relinking mechanism / object files); see licence risk table.")
                elif key == "curl" and entry.get("effective"):
                    notes = "Static libcurl is built with wolfSSL (CURL_USE_WOLFSSL=ON); see wolfSSL risk."
                elif key == "protobuf":
                    notes = ("protobuf's CMake FetchContents Abseil pinned at "
                             "76bb24329e8bf5f39704eb10d21b9a80befa7c81 (Apache-2.0 per JSON); "
                             "utf8_range is JSON-listed MIT.")
                    pin = repo.first("3rdparty/protobuf/CMakeLists.txt",
                                     r"GIT_TAG\s+76bb24329e8bf5f39704eb10d21b9a80befa7c81")
                    if pin:
                        sources.append(pin)
                elif key == "cubeb":
                    notes = "Bundles the Speex resampler (JSON: BSD-3-Clause)."
                elif key == "libchdr":
                    notes = "Bundled deps: LZMA SDK (JSON: Public domain), miniz (JSON: MIT), " \
                            "Zstandard (BSD-3-Clause)."
                    for dep_rel in ("3rdparty/libchdr/deps/lzma-26.02/LICENSE",
                                    "3rdparty/libchdr/deps/zstd-1.5.7/LICENSE"):
                        if repo.exists(dep_rel):
                            sources.append(first_file_line(repo, dep_rel))
                add(key, name, label, "OBSERVED_FILE", sources, notes=notes,
                    required_notice=(entry.get("state") != "STUB"))
            else:
                reason, sub, st = sub_unknown_reason(key)
                add(key, name, "UNKNOWN", "UNKNOWN_SUBMODULE_UNINITIALIZED", [],
                    notes=reason, required_notice=False)
            continue

        if key == "wolfssl":
            files = {
                "copying": "3rdparty/wolfssl/wolfssl/COPYING",
                "licensing": "3rdparty/wolfssl/wolfssl/LICENSING",
                "ssl_c": "3rdparty/wolfssl/wolfssl/src/ssl.c",
            }
            if all(repo.exists(p) for p in files.values()):
                w_sha = (sm.get("3rdparty/wolfssl/wolfssl") or {}).get("git_sha")
                lic_lines = repo.lines(files["licensing"])
                quote = " ".join(x.strip() for x in lic_lines[:6] if x.strip())
                sources = [
                    repo.first(files["copying"], r"Version 3, 29 June 2007", comment_prefixes=()),
                    repo.first(files["licensing"], r"made available under the GNU General Public License version 3", comment_prefixes=()),
                    repo.first(files["licensing"], r"instead of GPLv3", comment_prefixes=()),
                    repo.first(files["licensing"], r"^RPCS3$", comment_prefixes=()),
                    repo.first(files["licensing"], r"commercial license", comment_prefixes=()),
                    repo.first(files["ssl_c"], r"either version 3 of the License", comment_prefixes=()),
                    repo.first(files["ssl_c"], r"or \(at your option\) any later version", comment_prefixes=()),
                ]
                label = ("GPL-3.0-or-later default (COPYING + source headers) OR GPL-2.0 "
                         "election under wolfSSL LICENSING Exception Software entry 'RPCS3' "
                         "(ARMSX3 is a declared RPCS3 derivative) OR commercial license (not obtained)")
                add(key, "wolfSSL", label, "OBSERVED_FILE", sources,
                    notes=(
                        "wolfSSL submodule commit {}. LICENSING verbatim (lines 1-6): \"{}\" "
                        "LICENSING:22 lists RPCS3 in Exception Software; LICENSING:29 offers a "
                        "commercial license (not obtained). ARMSX3 is a declared RPCS3 derivative "
                        "work (README: 'Based on RPCS3'), documented basis for electing GPLv2 when "
                        "combined with RPCS3. Residual risk: scope of derivative-work coverage under "
                        "the literal 'RPCS3' entry and final legal review (not an established "
                        "conflict). open_source_licenses.json's GPL-3.0-or-later is erroneous/"
                        "incomplete because it omits the exception and commercial option; Shell "
                        "THIRD_PARTY_NOTICES.txt must carry the actual COPYING + LICENSING text."
                    ).format(w_sha or "unknown", quote),
                    required_notice=True,
                    extra={
                        "submodule_commit": w_sha,
                        "verbatim_quote": quote,
                        "json_discrepancy":
                            "open_source_licenses.json says GPL-3.0-or-later only; erroneous/incomplete: "
                            "omits LICENSING GPLv2 election for RPCS3 (ARMSX3 is a declared RPCS3 "
                            "derivative) and the GPLv3-default / commercial options.",
                    })
            else:
                reason, sub, st = sub_unknown_reason(key)
                add(key, "wolfSSL", "UNKNOWN", "UNKNOWN_SUBMODULE_UNINITIALIZED", [],
                    notes=reason + "; open_source_licenses.json claims GPL-3.0-or-later",
                    required_notice=True)
            continue

        if key == "zlib":
            ndk_h = find_ndk_zlib_header(cfg)
            if ndk_h is not None:
                lines = ndk_h.read_text(encoding="utf-8", errors="replace").splitlines()
                src = None
                for i, raw in enumerate(lines[:60], 1):
                    if "Copyright" in raw:
                        src = {"file": display_sdk_path(ndk_h), "line": i, "text": raw.strip()[:240]}
                        break
                add(key, "zlib (NDK sysroot)", "zlib (NDK sysroot libz.a; zlib.h header observed)",
                    "OBSERVED_ENV_HEADER",
                    [src, repo.first("3rdparty/zlib/CMakeLists.txt", r"find_package\s*\(\s*ZLIB\b")],
                    notes="USE_SYSTEM_ZLIB=ON: Android links NDK sysroot libz.a, not the zlib submodule; "
                          "open_source_licenses.json has no zlib component (repository JSON only carries "
                          "miniz). Add a zlib notice entry. Header evidence path is outside the repo.",
                    required_notice=True)
            else:
                add(key, "zlib (NDK sysroot)", "UNKNOWN", "UNKNOWN_SYSTEM_LIBRARY", [],
                    notes="USE_SYSTEM_ZLIB=ON; NDK sysroot zlib.h not found for local inspection; "
                          "open_source_licenses.json has no zlib component.",
                    required_notice=True)
            continue

        if key == "librashader":
            lic_md = "3rdparty/librashader/LICENSE.md"
            lic_gpl = "3rdparty/librashader/LICENSE-GPL.md"
            hdr = "3rdparty/librashader/include/librashader_ld.h"
            sources = []
            if repo.exists(lic_md):
                sources.append(first_file_line(repo, lic_md))
                sources.append(repo.first(hdr, r"SPDX-License-Identifier:\s*MIT", comment_prefixes=()))
                if repo.exists(lic_gpl):
                    sources.append(first_file_line(repo, lic_gpl))
                add(key, "librashader",
                    "MPL-2.0 (external runtime librashader.so) / MIT (included header librashader_ld.h, SPDX)",
                    "OBSERVED_FILE", sources,
                    notes="Only the MIT-licensed loader header librashader_ld.h is compiled into "
                          "rpcs3_emu; librashader.so is a separately built external runtime artifact "
                          "dlopen()ed by the app. LICENSE-GPL.md offers GPLv3 as an alternative. "
                          "If the APK ships librashader.so, MPL-2.0 notice/source obligations apply "
                          "to that .so, not to the core.",
                    required_notice=True,
                    extra={"json_discrepancy":
                           "JSON lists MPL-2.0 only; the included header is MIT (SPDX) and librashader.so "
                           "is not linked into the core."})
            else:
                reason, sub, st = sub_unknown_reason(key)
                add(key, "librashader", "UNKNOWN", "UNKNOWN_EXTERNAL_CHECKOUT", [],
                    notes=reason, required_notice=True)
            continue

        if key == "ffmpeg":
            sources = [
                repo.first("android/ffmpeg.cmake", r"set\s*\(\s*FFMPEG_VERSION\s+8\.1\.1\s*\)"),
                repo.first("android/build-ffmpeg.sh", r"^VERSION=8\.1\.1"),
                repo.first("android/build-ffmpeg.sh", r"^SHA512="),
                repo.first("android/tools/gen_open_source_licenses.py",
                           r'"lgpl-2\.1":\s*read\("3rdparty/ffmpeg/copyright"\)'),
            ]
            sub_state = by_key.get("ffmpeg", {}).get("submodule_state")
            add(key, "FFmpeg",
                "UNKNOWN locally (external FFmpeg 8.1.1 source tarball; JSON claims LGPL-2.1-or-later; "
                "build flags contain no --enable-gpl/--enable-nonfree)",
                "UNKNOWN_EXTERNAL_SOURCE", sources,
                notes="Android builds FFmpeg 8.1.1 from the official tarball (SHA512 pinned in "
                      "android/build-ffmpeg.sh), not from 3rdparty/ffmpeg (state={}). The repository "
                      "has no FFmpeg licence file; gen_open_source_licenses.py reads "
                      "3rdparty/ffmpeg/copyright, which is absent while that submodule is uninitialised."
                      .format(sub_state),
                required_notice=True,
                extra={"json_claim": json_components.get("FFmpeg", {}).get("license")})
            continue

        if key == "zerofg":
            cmake_ev = repo.first("android/CMakeLists.txt", r"dual-licensed Apache-2\.0 OR GPL-2\.0-or-later")
            add(key, "ZeroFG",
                "GPL-2.0-or-later (declared; Apache-2.0 OR GPL-2.0-or-later dual license)",
                "DECLARED_ONLY_NOT_BUILT", [
                    cmake_ev,
                    repo.first("android/CMakeLists.txt", r'option\s*\(\s*ARMSX3_ENABLE_ZEROFG\b'),
                    repo.first("android/CMakeLists.txt", r"GIT_TAG\s+2d15f6e935aae056fabb57a8fde196475fb92a77"),
                ],
                notes="ARMSX3_ENABLE_ZEROFG=OFF by default: only the in-repo no-op adapter "
                      "VKZeroFG.cpp/VKZeroFGLog.cpp is compiled; ZeroFG, Xenia and {fmt} sources are "
                      "not fetched or built. The JSON lists ZeroFG, Xenia and {fmt} regardless.",
                required_notice=False,
                extra={"json_discrepancy": "JSON lists ZeroFG/Xenia/{fmt} although not built by default."})
            continue

        if key == "remote-play":
            add(key, "remote-play (in-repo ARMSX3 code)",
                "GPL-2.0-only (in-repo ARMSX3 sources; no separate third-party licence)",
                "OBSERVED_FILE", [
                    repo.first("LICENSE", r"GNU GENERAL PUBLIC LICENSE", comment_prefixes=()),
                    repo.first("README.md", r"GPL-2\.0-only", comment_prefixes=()),
                    repo.first("android/CMakeLists.txt", r'option\s*\(\s*ARMSX3_ENABLE_REMOTE_PLAY\b'),
                ],
                notes="remote_play.cpp/remote_play_upnp.cpp are in-repo GPL-2.0-only code and OFF by "
                      "default; if enabled, remote_play_upnp.cpp uses miniupnpc (BSD-3-Clause) and the "
                      "app side uses WebRTC/stream-webrtc-android (JSON-listed app-side entries).",
                required_notice=False)
            continue

        if key in ("faudio", "sdl3", "opencv", "discord-rpc", "feralinteractive", "7zip"):
            reason, sub, st = sub_unknown_reason(key)
            off_note = {
                "faudio": "USE_FAUDIO=OFF; not built on Android.",
                "sdl3": "USE_SDL=OFF; SDL3_TARGET is 3rdparty_dummy_lib; not built on Android.",
                "opencv": "USE_SYSTEM_OPENCV=OFF selects the else() branch that builds nothing.",
                "discord-rpc": "USE_DISCORD_RPC=OFF and BUILD_DESKTOP_FRONTEND=OFF; not built on Android. "
                               "App-side Discord Social SDK is a separate proprietary optional bundle.",
                "feralinteractive": "CMAKE_SYSTEM_NAME=Android does not match the Linux branch; INTERFACE only.",
                "7zip": "On Android 3rdparty/7zip/CMakeLists creates an INTERFACE target; no 7zip sources "
                        "compiled, submodule unused.",
            }.get(key, "")
            add(key, name, "UNKNOWN", "UNKNOWN_SUBMODULE_UNINITIALIZED", [],
                notes=(off_note + " " + reason).strip(), required_notice=False)
            continue

        # Fallback for any matrix key not explicitly handled above.
        reason, sub, st = sub_unknown_reason(key)
        add(key, name, "UNKNOWN", "UNKNOWN", [],
            notes=reason, required_notice=False)

    # Child dependencies whose sources are bundled or fetched by a parent entry.
    def add_child(key, component, label, status, sources, notes, json_name=None,
                  json_claim=None, required_notice=True):
        claim = json_claim
        if json_name and json_name in json_components:
            claim = json_components[json_name].get("license")
        rec = {
            "key": key,
            "component": component,
            "license": label,
            "status": status,
            "required_notice": required_notice,
            "submodule": None,
            "submodule_state": None,
            "json_claims": [{"name": json_name or component, "license": claim}] if claim else [],
            "sources": dedupe_evidence(sources),
            "notes": notes,
        }
        licenses.append(rec)
        return rec

    abseil_pin = repo.first("3rdparty/protobuf/CMakeLists.txt",
                            r"GIT_TAG\s+76bb24329e8bf5f39704eb10d21b9a80befa7c81")
    abseil_decl = repo.first("3rdparty/protobuf/CMakeLists.txt", r"FetchContent_Declare\s*\(\s*absl\b")
    add_child("abseil", "Abseil",
              "Apache-2.0 (open_source_licenses.json claim; Abseil fetched at configure time at "
              "pinned commit 76bb24329e8bf5f39704eb10d21b9a80befa7c81)",
              "JSON_ONLY_CLAIM", [abseil_decl, abseil_pin],
              "Source not present in the repo tree; protobuf CMake FetchContents abseil-cpp. "
              "Apache-2.0/GPLv2 compatibility is subject to legal review.",
              json_name="Abseil")
    add_child("utf8_range", "utf8_range",
              "MIT (open_source_licenses.json claim; bundled with protobuf)",
              "JSON_ONLY_CLAIM", [],
              "Source/licence text not inspected locally; JSON lists MIT.", json_name="utf8_range")
    add_child("speex", "Speex resampler",
              "BSD-3-Clause (open_source_licenses.json claim; bundled in cubeb subprojects/speex)",
              "JSON_ONLY_CLAIM",
              [first_file_line(repo, "3rdparty/cubeb/cubeb/subprojects/speex/speex_resampler.h")],
              "No standalone licence file in the speex subdir was inspected; JSON lists BSD-3-Clause. "
              "cubeb's CMake uses BUNDLE_SPEEX=TRUE.",
              json_name="Speex resampler")
    lzma_lic = "3rdparty/libchdr/deps/lzma-26.02/LICENSE"
    if repo.exists(lzma_lic):
        add_child("lzma-sdk", "LZMA SDK",
                  "Public domain (LZMA SDK LICENSE file observed)",
                  "OBSERVED_FILE", [first_file_line(repo, lzma_lic)],
                  "Bundled in libchdr deps/lzma-26.02 for CHD LZMA decoding.",
                  json_name="LZMA SDK")
    miniz_lic = "3rdparty/libchdr/deps/miniz-3.1.2/miniz.c"
    if repo.exists(miniz_lic):
        add_child("miniz", "miniz",
                  "MIT (copyright/licence header in miniz.c observed; JSON lists MIT)",
                  "OBSERVED_HEADER",
                  [first_file_line(repo, miniz_lic, r"Copyright 2013-2014 RAD Game Tools"),
                   repo.first(miniz_lic, r"Permission is hereby granted, free of charge")],
                  "Bundled in libchdr deps/miniz-3.1.2.", json_name="miniz")
    else:
        add_child("miniz", "miniz", "MIT (open_source_licenses.json claim)",
                  "JSON_ONLY_CLAIM", [],
                  "Source/licence file not inspected locally; JSON lists MIT.", json_name="miniz")

    # ------------------------------------------------------------------
    # open_source_licenses.json comparison
    # ------------------------------------------------------------------
    expected = {}
    for key in MATRIX_ORDER:
        if key in ("vulkan", "remote-play", "zerofg"):
            continue
        e = by_key.get(key, {})
        if e.get("state") in ("ON", "ON_SYSTEM"):
            for n in JSON_NAME_MAP.get(key, []):
                expected[n] = key
    extra_core_files = {
        "sse2neon": "rpcs3/Emu/CPU/sse2neon.h",
        "unordered_dense": "3rdparty/unordered_dense/include/unordered_dense.h",
        "stb": "3rdparty/stblib/stb/stb_image.h",
        "Vulkan Memory Allocator": "3rdparty/GPUOpen/VulkanMemoryAllocator/LICENSE.txt",
        "AMD FidelityFX Super Resolution 1": "rpcs3/Emu/RSX/VK/upscalers/fsr1/fsr_pass.cpp",
        "Snapdragon Game Super Resolution": "rpcs3/Emu/RSX/VK/upscalers/sgsr/sgsr_pass.cpp",
        "lsfg-vk": "rpcs3/Emu/RSX/VK/FrameGen/FrameGen.cpp",
        "DXVK (DXBC translation)": "3rdparty/dxbc/CMakeLists.txt",
    }
    for n, rel in extra_core_files.items():
        if repo.exists(rel):
            expected[n] = "vendored/in-tree"
    missing_in_json = []
    for n, key in expected.items():
        if n not in json_components:
            missing_in_json.append({
                "name": n, "matrix_key": key,
                "reason": "expected core component absent from open_source_licenses.json components",
            })
    zlib_missing = ("zlib (NDK sysroot)" if by_key.get("zlib", {}).get("state") == "ON_SYSTEM"
                    and "zlib" not in json_components else None)
    if zlib_missing:
        missing_in_json.append({
            "name": zlib_missing, "matrix_key": "zlib",
            "reason": "USE_SYSTEM_ZLIB=ON links NDK sysroot libz.a; JSON has no zlib component",
        })
    extra_in_json = []
    for c in json_list:
        n = c.get("name")
        if n in expected:
            continue
        if n == "ARMSX3":
            cat = "project"
        elif n in CORE_OPTIONAL_OFF_JSON_NAMES:
            cat = "core_optional_off_default"
        elif n in APP_SIDE_UI_NAMES:
            cat = "app_side_ui"
        elif n in APP_SIDE_NATIVE_NAMES:
            cat = "app_side_native"
        else:
            cat = "other"
        extra_in_json.append({"name": n, "license": c.get("license"), "category": cat})

    basis_candidates = {
        "tools/deps/manifests/deps.json": repo.exists("tools/deps/manifests/deps.json"),
        "tools/deps/manifests/LICENSES.md": repo.exists("tools/deps/manifests/LICENSES.md"),
        "3rdparty/BUILD": repo.exists("3rdparty/BUILD"),
    }
    if basis_candidates["tools/deps/manifests/deps.json"]:
        basis = "tools/deps/manifests/deps.json"
    elif basis_candidates["3rdparty/BUILD"]:
        basis = "3rdparty/BUILD"
    else:
        basis = ("3rdparty/CMakeLists.txt dependency set + .gitmodules (3rdparty/BUILD and "
                 "tools/deps/manifests/deps.json absent)")

    gen_path = "android/tools/gen_open_source_licenses.py"
    gen_refs = []
    for i, raw in enumerate(repo.lines(gen_path), 1):
        for m in re.finditer(r'read\("([^"]+)"\)', raw):
            p = m.group(1)
            gen_refs.append({"file": gen_path, "line": i, "ref": p, "exists": repo.exists(p)})
    gen_missing = [r for r in gen_refs if not r["exists"]]

    json_comparison = {
        "json_path": json_path,
        "json_exists": json_exists,
        "json_sha256": repo.sha(json_path),
        "component_count": len(json_list),
        "basis": basis,
        "basis_files": basis_candidates,
        "expected_core_components": sorted(expected),
        "missing_from_json": missing_in_json,
        "extra_in_json": extra_in_json,
        "gen_script_text_sources": gen_refs,
        "gen_script_missing_sources": gen_missing,
        "error": json_error,
    }

    # ------------------------------------------------------------------
    # Risk table
    # ------------------------------------------------------------------
    risks = []

    def risk(rid, component, severity, status, observed, issue, evidence, action, extra=None):
        rec = {
            "id": rid, "component": component, "severity": severity, "status": status,
            "observed": observed, "issue": issue, "evidence": dedupe_evidence(evidence),
            "action": action,
        }
        if extra:
            rec.update(extra)
        risks.append(rec)

    w_sha = (sm.get("3rdparty/wolfssl/wolfssl") or {}).get("git_sha") or "unknown"
    w_lic_lines = repo.lines("3rdparty/wolfssl/wolfssl/LICENSING")
    w_quote = " ".join(x.strip() for x in w_lic_lines[:6] if x.strip())
    risk("RISK-WOLFSSL", "wolfSSL", "MEDIUM", "DOCUMENTED_BASIS_RESIDUAL_LEGAL_RISK",
         "wolfSSL submodule commit {}. LICENSING verbatim (lines 1-6): \"{}\" "
         "COPYING is the GPLv3 text (COPYING:1-2); src/ssl.c headers are GPLv3-or-later "
         "(src/ssl.c:7-10). LICENSING Exception Software list includes RPCS3 (LICENSING:22): "
         "when combined with RPCS3 the licensee may elect GPLv2; commercial license offered "
         "(LICENSING:29), not obtained. Old app open_source_licenses.json says GPL-3.0-or-later "
         "only, which is erroneous/incomplete.".format(w_sha, w_quote),
         "ARMSX3 is a declared RPCS3 derivative work (README: 'Based on RPCS3'), which is the "
         "documented basis for the GPLv2 election when combined with RPCS3 under the LICENSING "
         "exception. Residual risk (NOT an established conflict): whether the derivative-work "
         "scope is covered by the literal 'RPCS3' entry, and final legal review. Shell has moved "
         "to THIRD_PARTY_NOTICES.txt, which must include the actual wolfSSL COPYING (GPLv3 text) "
         "and LICENSING exception text when the parent fills it in.",
         [repo.first("3rdparty/wolfssl/wolfssl/COPYING", r"Version 3, 29 June 2007", comment_prefixes=()),
          repo.first("3rdparty/wolfssl/wolfssl/LICENSING", r"made available under the GNU General Public License version 3", comment_prefixes=()),
          repo.first("3rdparty/wolfssl/wolfssl/LICENSING", r"instead of GPLv3", comment_prefixes=()),
          repo.first("3rdparty/wolfssl/wolfssl/LICENSING", r"^RPCS3$", comment_prefixes=()),
          repo.first("3rdparty/wolfssl/wolfssl/LICENSING", r"commercial license", comment_prefixes=()),
          repo.first("3rdparty/wolfssl/wolfssl/src/ssl.c", r"either version 3 of the License", comment_prefixes=()),
          repo.first("README.md", r"Based on RPCS3", comment_prefixes=()),
          repo.first(json_path, r'"name":\s*"wolfSSL"', comment_prefixes=())],
         "Documented basis: ARMSX3 as declared RPCS3 derivative elects GPLv2 under the LICENSING "
         "exception; legal review of derivative coverage remains a residual risk. Update "
         "THIRD_PARTY_NOTICES with verbatim COPYING (GPLv3) + LICENSING text; no commercial "
         "license obtained.",
         extra={"submodule_commit": w_sha, "verbatim_quote": w_quote})

    risk("RISK-APACHE2-GPLV2", "LLVM, SPIRV-Cross, Oboe, Abseil (and app-side Apache-2.0 libs)",
         "UNKNOWN", "LEGAL_REVIEW_REQUIRED",
         "LLVM: Apache-2.0 WITH LLVM-exception; SPIRV-Cross: Apache-2.0; Oboe: Apache-2.0; "
         "Abseil (pinned 76bb24329e8bf5f39704eb10d21b9a80befa7c81): Apache-2.0.",
         "FSF considers Apache-2.0 incompatible with GPLv2; it is disputed/cleared for GPLv2 via "
         "exceptions (LLVM exception) but plain Apache-2.0 (SPIRV-Cross, Oboe, Abseil) would need "
         "legal review for combination with GPL-2.0-only.",
         [first_file_line(repo, "3rdparty/llvm/llvm/LICENSE.TXT"),
          first_file_line(repo, "3rdparty/spirv-cross/SPIRV-Cross/LICENSE"),
          first_file_line(repo, "3rdparty/oboe/oboe/LICENSE"),
          repo.first("3rdparty/protobuf/CMakeLists.txt", r"GIT_TAG\s+76bb24329e8bf5f39704eb10d21b9a80befa7c81")],
         "Legal review; retain exact licence texts and attribution in THIRD_PARTY_NOTICES.")

    risk("RISK-MPL-LIBRASHADER", "librashader", "MEDIUM", "LEGAL_REVIEW_REQUIRED",
         "External checkout LICENSE.md is MPL-2.0 (LICENSE-GPL.md also offers GPLv3); the only "
         "header compiled into rpcs3_emu is librashader_ld.h, whose own header says "
         "SPDX-License-Identifier: MIT. librashader.so is a separate dlopen()ed runtime artifact.",
         "If librashader.so ships in the APK, MPL-2.0 source/notice obligations apply to that "
         "separate work; nothing MPL-licensed is linked into libarmsx3-core.so. JSON entry says "
         "only 'MPL-2.0', not the MIT header.",
         [repo.first("3rdparty/librashader/LICENSE.md", r"Mozilla Public License Version 2\.0", comment_prefixes=()),
          repo.first("3rdparty/librashader/include/librashader_ld.h", r"SPDX-License-Identifier:\s*MIT", comment_prefixes=()),
          repo.first("3rdparty/librashader/LICENSE-GPL.md", r"Version 3, 29 June 2007", comment_prefixes=())],
         "Keep librashader.so external, ship its MPL-2.0 source notice if distributed, and record "
         "the MIT header in notices if desired.")

    risk("RISK-LGPL-STATIC", "FFmpeg, libusb, SoundTouch", "MEDIUM", "COMPLIANCE_OBLIGATIONS",
         "FFmpeg: built static from 8.1.1 tarball (JSON claims LGPL-2.1-or-later; no --enable-gpl/"
         "--enable-nonfree in android/build-ffmpeg.sh). libusb: LGPL-2.1 (COPYING; JSON says "
         "LGPL-2.1-or-later). SoundTouch: LGPL-2.1 (COPYING.TXT).",
         "LGPL-2.1 static linking into libarmsx3-core.so triggers relinking/source-provision "
         "obligations (LGPL-2.1 section 6): provide corresponding source and a relinking path "
         "(e.g. object files or documented static archive + relink). No legal conclusion here.",
         [repo.first("android/build-ffmpeg.sh", r"^VERSION=8\.1\.1"),
          repo.first("3rdparty/libusb/libusb/COPYING", r"GNU LESSER GENERAL PUBLIC LICENSE", comment_prefixes=()),
          repo.first("3rdparty/SoundTouch/soundtouch/COPYING.TXT", r"GNU LESSER GENERAL PUBLIC LICENSE", comment_prefixes=()),
          repo.first("android/tools/gen_open_source_licenses.py",
                     r'"lgpl-2\.1":\s*read\("3rdparty/ffmpeg/copyright"\)')],
         "Ship LGPL texts and written offer / source availability; legal review of LGPL static "
         "compliance; obtain FFmpeg's actual COPYING.LGPLv2.1 from the 8.1.1 tarball.")

    risk("RISK-ZEROFG", "ZeroFG / {fmt} / Xenia", "INFO", "NOT_BUILT_DEFAULT",
         "ARMSX3_ENABLE_ZEROFG=OFF default + configure override; only no-op adapter compiled. "
         "JSON lists ZeroFG (GPL-2.0-or-later; dual Apache-2.0 OR GPL-2.0-or-later), Xenia "
         "(BSD-3-Clause) and {fmt} (MIT) even though off by default.",
         "No licence obligation from these sources in the default build; enabling FetchContents "
         "ZeroFG and {fmt} from GitHub at configure time and adds GPL-2.0-or-later code.",
         [repo.first("android/CMakeLists.txt", r'option\s*\(\s*ARMSX3_ENABLE_ZEROFG\b'),
          repo.first("android/CMakeLists.txt", r"dual-licensed Apache-2\.0 OR GPL-2\.0-or-later"),
          repo.first("android/CMakeLists.txt", r"FetchContent_Declare\s*\(\s*zerofg\b")],
         "Keep OFF by default; if enabled, add notices and document network fetch/pin.")

    risk("RISK-REMOTEPLAY", "remote-play / WebRTC", "MEDIUM", "CONFIG_AND_LICENCE_REVIEW",
         "ARMSX3_ENABLE_REMOTE_PLAY=OFF default + configure override (new switch); current lead "
         "tree excludes remote_play.cpp/upnp.cpp in OFF path, but android/src/armsx3-core.cpp "
         "still calls remote_play_on_run() unguarded; app build.gradle still includes "
         "libs.streamWebrtc and app JNI still dlsym()s _armsx3_remotePlay* entry points.",
         "OFF switch incomplete in android/src/armsx3-core.cpp (build/runtime failure risk); app "
         "still bundles WebRTC (BSD-3-Clause + third-party stack) even when core remote play is "
         "off. JSON lists WebRTC and its bundled libraries for remote play.",
         [repo.first("android/CMakeLists.txt", r"^\s*if\s*\(\s*ARMSX3_ENABLE_REMOTE_PLAY\s*\)"),
          repo.first("android/src/armsx3-core.cpp", r"remote_play_on_run"),
          repo.first("3rdparty/miniupnp/miniupnp/miniupnpc/LICENSE", r"BSD 3-Clause", comment_prefixes=()),
          repo.first("android/armsx3-ui/app/build.gradle.kts", r"streamWebrtc")],
         "Guard remote_play_on_run() in android/src/armsx3-core.cpp (cross-scope) or enable remote "
         "play; decide whether WebRTC/UPnP app-side code should be removed/stubbed when disabled.")

    risk("RISK-DISCORD-SDK", "Discord Social SDK (app-side)", "MEDIUM", "PROPRIETARY_OPTIONAL",
         "JSON lists Discord Social SDK as Proprietary; README says not redistributed; build.gradle "
         "adds app/libs/discord_partner_sdk.aar only if the file exists. Core USE_DISCORD_RPC=OFF.",
         "Proprietary SDK cannot be relicensed under GPL-2.0-only; must remain optional/downloaded "
         "by user if used; not part of core build.",
         [repo.first(json_path, r'"name":\s*"Discord Social SDK"', comment_prefixes=()),
          repo.first("android/armsx3-ui/app/build.gradle.kts", r"discord_partner_sdk\.aar"),
          repo.first("README.md", r"Discord Social SDK is proprietary", comment_prefixes=())],
         "Keep out of FOSS source/distribution; document optional download.")

    risk("RISK-ZLIB-JSON", "zlib (NDK sysroot)", "LOW", "DISCLOSURE_GAP",
         "USE_SYSTEM_ZLIB=ON links NDK sysroot libz.a into the core; open_source_licenses.json has "
         "no zlib component (only miniz).",
         "zlib-licensed code is compiled into libarmsx3-core.so; its notice should appear in "
         "third-party notices.",
         [repo.first("3rdparty/zlib/CMakeLists.txt", r"find_package\s*\(\s*ZLIB\b"),
          first_file_line(repo, json_path)],
         "Add zlib notice (zlib license) to THIRD_PARTY_NOTICES.")

    risk("RISK-FFMPEG-SUBMODULE", "FFmpeg / 3rdparty/ffmpeg", "MEDIUM", "UNKNOWN_LOCAL_LICENSE",
         "3rdparty/ffmpeg submodule state={}; Android FFmpeg comes from tarball 8.1.1 with SHA512; "
         "gen_open_source_licenses.py expects 3rdparty/ffmpeg/copyright.".format(
             (sm.get("3rdparty/ffmpeg") or {}).get("state", "unknown")),
         "Cannot reproduce or verify LGPL text from the tree without initialising the submodule "
         "or reading the tarball; licence generator fails on missing 3rdparty/ffmpeg/copyright.",
         [repo.first("android/tools/gen_open_source_licenses.py",
                     r'"lgpl-2\.1":\s*read\("3rdparty/ffmpeg/copyright"\)'),
          repo.first("android/build-ffmpeg.sh", r"^VERSION=8\.1\.1"),
          repo.first("android/build-ffmpeg.sh", r"^SHA512=")],
         "Obtain COPYING.LGPLv2.1 from FFmpeg 8.1.1 tarball for notices; fix or document license "
         "generator dependency on 3rdparty/ffmpeg/copyright.")

    risk("RISK-7ZIP", "7zip SDK", "INFO", "UNKNOWN_SUBMODULE_UNINITIALIZED",
         "3rdparty/7zip/7zip submodule state={}; on Android 3rdparty/7zip/CMakeLists only creates "
         "an INTERFACE target (no sources compiled).".format(
             submodule_state(sm, "3rdparty/7zip/7zip")),
         "Unknown licence locally; does not affect the Android core build because no 7zip source "
         "is compiled on Android.",
         [repo.first("3rdparty/7zip/CMakeLists.txt", r"add_library\s*\(\s*3rdparty_7zip\s+INTERFACE\s*\)")],
         "If ever built (Windows/macOS), initialise submodule and verify 7zip SDK licence.")

    risk("RISK-ABSL-FETCH", "Abseil (configure-time FetchContent)", "MEDIUM", "SUPPLY_CHAIN_AND_LICENSE",
         "3rdparty/protobuf/CMakeLists.txt declares FetchContent absl pinned at "
         "76bb24329e8bf5f39704eb10d21b9a80befa7c81 when no target absl::strings exists and "
         "USE_SYSTEM_PROTOBUF=OFF; LICENSE JSON lists Abseil Apache-2.0.",
         "Configure performs a network fetch from GitHub unless -DFETCHCONTENT_SOURCE_DIR_ABSL is "
         "supplied; README documents the pinned commit and the offline override. The commit "
         "pin fixes provenance but Apache-2.0/GPLv2 compatibility remains in RISK-APACHE2-GPLV2.",
         [repo.first("3rdparty/protobuf/CMakeLists.txt", r"FetchContent_Declare\s*\(\s*absl\b"),
          repo.first("3rdparty/protobuf/CMakeLists.txt", r"GIT_TAG\s+76bb24329e8bf5f39704eb10d21b9a80befa7c81"),
          repo.first("README.md", r"76bb24329e8bf5f39704eb10d21b9a80befa7c81", comment_prefixes=()),
          repo.first("README.md", r"FETCHCONTENT_SOURCE_DIR_ABSL", comment_prefixes=())],
         "Pin via FETCHCONTENT_SOURCE_DIR_ABSL or bundle; update README wording; add Abseil source "
         "licence text to notices.")

    # ------------------------------------------------------------------
    # Shell branch notice state + required NOTICE input checklist
    # ------------------------------------------------------------------
    required_notice_entries = [
        {"key": e["key"], "component": e["component"], "license": e["license"],
         "status": e["status"], "required_notice": e["required_notice"]}
        for e in licenses if e.get("required_notice")
    ]
    shell_info = analyze_shell_notices(repo, shell_root, required_notice_entries)

    return licenses, risks, json_comparison, shell_info, required_notice_entries


# ---------------------------------------------------------------------------
# Closure and report assembly
# ---------------------------------------------------------------------------

def build_closure(repo, matrix, sm, remote_play, so_artifacts):
    by_key = {e["key"]: e for e in matrix}
    required_keys = [
        "vulkan", "glslang", "spirv-cross", "llvm", "asmjit", "cubeb", "oboe",
        "soundtouch", "hidapi", "libusb", "fusion", "miniupnpc", "wolfssl",
        "protobuf", "pugixml", "yaml-cpp", "zlib", "zstd", "libchdr", "libpng",
        "rtmidi", "librashader", "ffmpeg", "mimalloc",
    ]
    must_keep = []
    for key in required_keys:
        e = by_key.get(key, {})
        must_keep.append({
            "key": key, "name": e.get("name"), "state": e.get("state"),
            "reason": "required backend/dependency invariant or mandatory core component",
            "evidence": e.get("evidence", [])[:2],
        })
    closed = []
    for key in ("faudio", "sdl3", "openal", "curl", "opencv", "discord-rpc",
                "feralinteractive", "7zip", "zerofg", "remote-play"):
        e = by_key.get(key, {})
        closed.append({
            "key": key, "name": e.get("name"), "state": e.get("state"),
            "effective": e.get("effective"),
            "reason": e.get("notes", ""),
        })
    sub_to_key = {}
    for e in matrix:
        if e.get("required_submodule"):
            sub_to_key.setdefault(e["required_submodule"], []).append(e["key"])
    uninit = []
    for path, info in sorted(sm.items()):
        if info["state"] in ("uninitialized", "missing", "initialized_empty"):
            keys = sub_to_key.get(path, [])
            # ON_SYSTEM deps (e.g. zlib from the NDK sysroot) do not need the submodule.
            needed = any(by_key.get(k, {}).get("state") == "ON" for k in keys)
            uninit.append({
                "path": path,
                "state": info["state"],
                "matrix_keys": keys,
                "needed_by_android_core": needed,
                "declared_in_gitmodules": info.get("declared_submodule"),
            })
    return {
        "must_keep": must_keep,
        "closed_or_removable": closed,
        "uninitialized_submodules": uninit,
        "cross_scope_blockers": remote_play.get("cross_scope_blockers", []),
        "so_artifacts": so_artifacts,
    }


def gather_meta(repo, option_files):
    rc, head, _ = git_run(repo.root, ["rev-parse", "HEAD"])
    _, branch, _ = git_run(repo.root, ["branch", "--show-current"])
    _, status, _ = git_run(repo.root, ["status", "--porcelain"])
    tracked = [
        "CMakeLists.txt", "android/configure.sh", "android/CMakeLists.txt",
        "android/ffmpeg.cmake", "android/build-ffmpeg.sh", "android/build-variants.sh",
        "3rdparty/CMakeLists.txt", "rpcs3/Emu/CMakeLists.txt", "rpcs3/CMakeLists.txt",
        "README.md", ".gitmodules",
        "android/armsx3-ui/app/src/main/assets/licenses/open_source_licenses.json",
        "android/armsx3-ui/app/build.gradle.kts",
        "android/tools/gen_open_source_licenses.py",
    ]
    hashes = {}
    for rel in tracked:
        if repo.exists(rel):
            hashes[rel] = repo.sha(rel)
    return {
        "root": str(repo.root),
        "generated_at": utc_now(),
        "git_head": head if rc == 0 and head else None,
        "git_branch": branch or None,
        "git_dirty": bool(status),
        "option_files": option_files,
        "input_sha256": hashes,
    }


def build_report(root, shell_root=None):
    repo = Repo(root)
    option_files = collect_option_files(repo)
    meta = gather_meta(repo, option_files)
    cfg = parse_configure(repo)
    options, option_order = parse_cmake_options(repo, option_files)
    eff = build_effective_options(repo, cfg, options)
    sm = build_submodule_index(repo)
    remote_play = build_remote_play(repo, cfg, eff, sm)
    matrix = build_matrix(repo, cfg, eff, sm, remote_play)
    invariants = build_invariants(repo, cfg, eff, sm, matrix, remote_play)
    backend_gate = parse_backend_gate(repo)
    licenses, risks, json_cmp, shell_info, notice_entries = build_licenses(
        repo, cfg, eff, matrix, sm, shell_root)

    so_artifacts = {}
    for rel in ("build-android/android/libarmsx3-core.so",
                "android/armsx3-ui/app/src/main/jniLibs/arm64-v8a/libarmsx3-core.so"):
        p = repo.path(rel)
        so_artifacts[rel] = {
            "exists": p.is_file(),
            "size_bytes": p.stat().st_size if p.is_file() else None,
        }

    closure = build_closure(repo, matrix, sm, remote_play, so_artifacts)

    by_key = {e["key"]: e for e in matrix}
    # Effective option summary (requested matrix inputs plus key switches).
    key_opts = [
        "ANDROID", "ANDROID_API", "ANDROID_PLATFORM", "NDK_VERSION", "CMAKE_VERSION",
        "USE_VULKAN", "WITH_LLVM", "BUILD_LLVM", "STATIC_LINK_LLVM",
        "USE_FAUDIO", "USE_SDL", "USE_SYSTEM_SDL", "USE_DISCORD_RPC", "USE_GAMEMODE",
        "USE_NATIVE_INSTRUCTIONS", "USE_LTO", "ARMSX3_ENABLE_ZEROFG",
        "ARMSX3_ENABLE_REMOTE_PLAY",
    ] + sorted(k for k in eff if k.startswith("USE_SYSTEM_"))
    option_summary = {}
    for k in key_opts:
        if k in eff:
            option_summary[k] = {
                "value": eff[k]["value"],
                "source": "{}:{}".format(eff[k]["file"], eff[k]["line"])
                if eff[k].get("file") else eff[k].get("note"),
                "configured_in_configure_sh": eff[k]["configured"],
            }

    unknowns = []
    blocked = []
    for lic in licenses:
        if lic["status"].startswith("UNKNOWN") or lic["status"] in (
                "DECLARED_ONLY_NOT_BUILT", "JSON_ONLY_CLAIM"):
            unknowns.append({
                "kind": "license",
                "component": lic["component"],
                "status": lic["status"],
                "detail": lic["notes"],
            })
    for e in matrix:
        if e.get("submodule_state") in ("uninitialized", "initialized_empty", "missing"):
            unknowns.append({
                "kind": "submodule",
                "component": e["name"],
                "status": e["submodule_state"],
                "detail": "{} (matrix state={}; {})".format(
                    e["required_submodule"], e["state"], e.get("notes", "")[:160]),
            })
    # The minimal shell removed the legacy generated JSON in favour of the
    # verified THIRD_PARTY_NOTICES pipeline. Only apply the legacy manifest
    # completeness check when that manifest is actually present.
    legacy_basis = {
        k: v for k, v in json_cmp.get("basis_files", {}).items()
        if k != "3rdparty/BUILD"
    }
    if json_cmp.get("json_exists") and (
            json_cmp.get("gen_script_missing_sources")
            or any(not v for v in legacy_basis.values())):
        blocked.append({
            "kind": "license_manifest",
            "detail": "license manifest paths missing or absent",
            "basis_files": legacy_basis,
            "gen_script_missing_sources": json_cmp.get("gen_script_missing_sources", []),
        })
    if not any(v.get("exists") for v in so_artifacts.values()):
        blocked.append({
            "kind": "so_artifact",
            "detail": "libarmsx3-core.so not built in tree; so_audit.sh will report BLOCKED",
            "searched": list(so_artifacts.keys()),
        })
    if remote_play.get("cross_scope_blockers"):
        blocked.append({
            "kind": "remote_play_cross_scope",
            "detail": remote_play.get("verdict"),
            "locations": [
                {"file": b["file"], "line": b["line"]}
                for b in remote_play["cross_scope_blockers"]
            ],
        })
    if shell_info.get("available") and shell_info.get("pending_integration"):
        blocked.append({
            "kind": "shell_notice_pending",
            "detail": "shell THIRD_PARTY_NOTICES.txt still contains PENDING placeholder",
            "locations": [
                {"file": p["file"], "line": p["line"]}
                for p in shell_info.get("pending_markers", [])
            ],
        })

    strict_errors = [i["id"] for i in invariants
                     if i["severity"] == "error" and not i["ok"]]
    warnings = [i["id"] for i in invariants
                if i["severity"] != "error" and not i["ok"]]
    state_counts = {}
    for e in matrix:
        state_counts[e["state"]] = state_counts.get(e["state"], 0) + 1
    lic_status_counts = {}
    for l in licenses:
        lic_status_counts[l["status"]] = lic_status_counts.get(l["status"], 0) + 1

    report = {
        "schema": AUDIT_SCHEMA,
        "meta": meta,
        "summary": {
            "invariants_total": len(invariants),
            "invariants_failed_errors": strict_errors,
            "invariant_warnings": warnings,
            "matrix_state_counts": state_counts,
            "license_status_counts": lic_status_counts,
            "unknowns_count": len(unknowns),
            "blocked_count": len(blocked),
            "risk_count": len(risks),
        },
        "effective_options": option_summary,
        "effective_option_sources": {
            k: {kk: vv for kk, vv in eff[k].items()} for k in sorted(eff)
        },
        "matrix": matrix,
        "invariants": invariants,
        "backend_gate": backend_gate,
        "remote_play": remote_play,
        "licenses": licenses,
        "risk_table": risks,
        "license_json_comparison": json_cmp,
        "shell_notices": shell_info,
        "notice_inputs": notice_entries,
        "closure": closure,
        "unknowns": unknowns,
        "blocked": blocked,
    }
    return report, strict_errors


def fmt_ev(e):
    if not e:
        return "-"
    return "{}:{}".format(e.get("file"), e.get("line"))


def render_summary(report):
    out = []
    meta = report["meta"]
    s = report["summary"]
    out.append("ARMSX3 core dependency / invariant / remote-play / licence audit")
    out.append("=" * 72)
    out.append("root: {}".format(meta["root"]))
    out.append("git:  {} ({}) dirty={}".format(meta["git_head"], meta["git_branch"], meta["git_dirty"]))
    out.append("time: {}".format(meta["generated_at"]))
    out.append("")
    out.append("Dependency matrix ({} entries): {}".format(
        len(report["matrix"]),
        ", ".join("{}={}".format(k, v) for k, v in sorted(s["matrix_state_counts"].items()))))
    out.append("-" * 72)
    for e in report["matrix"]:
        ev = e["evidence"][0] if e["evidence"] else None
        out.append("[{:<5}] {:<18} {:<10} sub={:<10} ev={}".format(
            e["state"], e["key"], "ON" if e["effective"] else "off",
            e.get("submodule_state") or "-", fmt_ev(ev)))
    out.append("")
    out.append("Invariants ({} errors failed, {} warnings):".format(
        len(s["invariants_failed_errors"]), len(s["invariant_warnings"])))
    out.append("-" * 72)
    for inv in report["invariants"]:
        tag = "PASS" if inv["ok"] else ("FAIL" if inv["severity"] == "error" else "WARN")
        out.append("[{}] {}: {}".format(tag, inv["id"], inv["title"]))
        out.append("     {}".format(inv["detail"]))
        if not inv["ok"]:
            for ev in inv["evidence"][:8]:
                out.append("     ev {}: {}".format(fmt_ev(ev), ev.get("text", "")[:120]))
    out.append("")
    bg = report.get("backend_gate", {})
    out.append("Required-backend gate (android/CMakeLists.txt:{}): targets={} missing_expected={} fatal_guard={}".format(
        bg.get("line"), len(bg.get("targets", [])), bg.get("missing_expected"),
        bool(bg.get("fatal_error_guard"))))
    out.append("")
    rp = report["remote_play"]
    out.append("Remote play (cross-scope audit):")
    out.append("-" * 72)
    out.append("option={} default={} configure={} effective={} consistent={}".format(
        rp["option"], rp["option_default"], rp["configure_value"], rp["effective"],
        rp["consistent"]))
    out.append("base add_library includes remote_play.cpp={} remote_play_upnp.cpp={}".format(
        rp["base_add_library_includes_remote_play_cpp"],
        rp["base_add_library_includes_remote_play_upnp_cpp"]))
    out.append("ON-branch sources: {}".format(
        ", ".join("{}:{}".format(x["file"], x["line"]) for x in rp["conditional_on_sources"]) or "-"))
    out.append("OFF macro lines: {}".format(
        ", ".join("{}:{}".format(x["file"], x["line"]) for x in rp["off_compile_definitions"]) or "-"))
    out.append("unguarded references: {}".format(len(rp["unguarded_references"])))
    for ref in rp["unguarded_references"][:20]:
        out.append("  {}:{} {}".format(ref["file"], ref["line"], ref.get("text", "")[:120]))
    out.append("guarded references: {}".format(rp["guarded_reference_count"]))
    out.append("dlsym UPnP entry points: {}".format(", ".join(
        "{}:{}".format(x["file"], x["line"]) for x in rp["dlsym_references"]) or "-"))
    out.append("verdict: {}".format(rp["verdict"]))
    out.append("")
    out.append("Licences ({}): {}".format(
        len(report["licenses"]),
        ", ".join("{}={}".format(k, v) for k, v in sorted(s["license_status_counts"].items()))))
    out.append("-" * 72)
    for lic in report["licenses"]:
        src = lic["sources"][0] if lic["sources"] else None
        out.append("[{:<26}] {:<26} {} (src={})".format(
            lic["status"], lic["component"], lic["license"][:90], fmt_ev(src)))
        if lic.get("json_discrepancy"):
            out.append("     JSON DISCREPANCY: {}".format(lic["json_discrepancy"]))
    out.append("")
    out.append("Risk table:")
    out.append("-" * 72)
    for r in report["risk_table"]:
        out.append("[{}] {} ({}) - {}".format(
            r["severity"], r["id"], r["status"], r["component"]))
        out.append("     observed: {}".format(r["observed"]))
        out.append("     issue:    {}".format(r["issue"]))
    out.append("")
    jc = report["license_json_comparison"]
    out.append("open_source_licenses.json comparison:")
    out.append("-" * 72)
    out.append("path={} exists={} components={} sha256={}".format(
        jc["json_path"], jc["json_exists"], jc["component_count"],
        (jc["json_sha256"] or "-")[:16]))
    out.append("basis: {}".format(jc["basis"]))
    out.append("basis files: {}".format(jc["basis_files"]))
    out.append("missing from JSON ({}): {}".format(
        len(jc["missing_from_json"]),
        ", ".join(x["name"] for x in jc["missing_from_json"]) or "none"))
    out.append("gen script missing text sources: {}".format(
        ", ".join("{}:{} {}".format(x["file"], x["line"], x["ref"])
                  for x in jc["gen_script_missing_sources"]) or "none"))
    cats = {}
    for x in jc["extra_in_json"]:
        cats.setdefault(x["category"], []).append(x["name"])
    for cat in sorted(cats):
        out.append("JSON extra [{}] ({}): {}".format(cat, len(cats[cat]), ", ".join(cats[cat])))
    out.append("")
    sh = report["shell_notices"]
    out.append("Shell branch THIRD_PARTY_NOTICES status:")
    out.append("-" * 72)
    if not sh.get("available"):
        out.append("unavailable: {}".format(sh.get("reason")))
    else:
        out.append("root={} head={} branch={}".format(sh["root"], sh["head"], sh["branch"]))
        out.append("files={}".format(sh["files"]))
        out.append("GPL-2.0.txt matches repo LICENSE: {}".format(sh["gpl_matches_repo_license"]))
        out.append("pending markers: {}".format(
            ", ".join("{}:{}".format(p["file"], p["line"]) for p in sh["pending_markers"]) or "none"))
        out.append("present core entries: {}".format(
            ", ".join(sh["present_core_notice_entries"]) or "none"))
        out.append("missing core entries ({}): {}".format(
            len(sh["missing_core_notice_entries"]),
            ", ".join(sh["missing_core_notice_entries"]) or "none"))
    out.append("")
    cl = report["closure"]
    out.append("Closure: must_keep={} closed_or_removable={} uninitialized_submodules={}".format(
        len(cl["must_keep"]), len(cl["closed_or_removable"]),
        len(cl["uninitialized_submodules"])))
    for u in cl["uninitialized_submodules"]:
        out.append("  submodule {}: state={} needed_by_android_core={} keys={}".format(
            u["path"], u["state"], u["needed_by_android_core"], u["matrix_keys"]))
    out.append("")
    out.append("UNKNOWN ({}):".format(len(report["unknowns"])))
    for u in report["unknowns"]:
        out.append("  - [{}] {}: {}".format(u["kind"], u["component"], u["status"]))
    out.append("")
    out.append("BLOCKED ({}):".format(len(report["blocked"])))
    for b in report["blocked"]:
        out.append("  - [{}] {}".format(b["kind"], b.get("detail")))
    out.append("")
    if s["invariants_failed_errors"]:
        out.append("STRICT FAILURES: {}".format(", ".join(s["invariants_failed_errors"])))
    else:
        out.append("All error-severity invariants pass.")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def find_default_root(script_path):
    cand = Path(script_path).resolve().parent
    for p in [cand] + list(cand.parents):
        if (p / "CMakeLists.txt").is_file() and (p / "android" / "configure.sh").is_file():
            return p
    cur = Path.cwd().resolve()
    for p in [cur] + list(cur.parents):
        if (p / "CMakeLists.txt").is_file() and (p / "android" / "configure.sh").is_file():
            return p
    return None


def main(argv=None):
    ap = StrictArgumentParser(
        description="Static audit of the ARMSX3 Android arm64 core configuration.")
    ap.add_argument("--root", default=None,
                    help="repository root to audit (default: auto-detect from script/cwd)")
    ap.add_argument("--json", dest="json_path", default=None,
                    help="write machine-readable JSON to PATH ('-' = stdout)")
    ap.add_argument("--shell-root", default=None,
                    help="optional shell worktree root for THIRD_PARTY_NOTICES state "
                         "(default: the audited root, which contains the shell)")
    ap.add_argument("--strict", action="store_true",
                    help="exit non-zero if any error-severity invariant fails")
    ap.add_argument("--quiet", action="store_true", help="suppress human summary on stdout")
    ap.add_argument("--summary", action="store_true",
                    help="also print human summary when --json - is used")
    ap.add_argument("--check", metavar="PATH", default=None,
                    help="only report which inputs of the JSON report at PATH have changed; "
                         "exit 1 if any")
    args = ap.parse_args(argv)

    if args.check:
        try:
            stale = check_snapshot(Path(args.check))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print("error: cannot read audit report {}: {!r}".format(args.check, exc), file=sys.stderr)
            return 2
        for item in stale:
            print("stale audit input: " + item)
        if not stale:
            print("audit report is current: " + args.check)
        return 1 if stale else 0

    if args.root:
        root = Path(args.root).resolve()
        if not root.is_dir():
            print("error: --root is not a directory: {}".format(root), file=sys.stderr)
            return 2
    else:
        root = find_default_root(__file__)
        if root is None:
            print("error: cannot auto-detect repo root; pass --root", file=sys.stderr)
            return 2

    if not (root / "CMakeLists.txt").is_file() or not (root / "android" / "configure.sh").is_file():
        print("error: {} does not look like an ARMSX3 repo root "
              "(missing CMakeLists.txt or android/configure.sh)".format(root), file=sys.stderr)
        return 2

    report, strict_errors = build_report(root, args.shell_root)

    if args.json_path == "-":
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if args.summary and not args.quiet:
            print(render_summary(report), file=sys.stderr)
    else:
        if args.json_path:
            out_path = Path(args.json_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            for section in (report["meta"], report["shell_notices"]):
                if section.get("root"):
                    section["root"] = portable_root(Path(section["root"]), out_path)
            write_atomic(out_path, json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        if not args.quiet:
            print(render_summary(report))

    if args.strict and strict_errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
