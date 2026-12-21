#!/usr/bin/env python3
"""Deterministic stdlib-only metric collector for tools/evolve leanness axes.

Reads explicit evidence paths (APK, core ELF, dependency audit JSON, gate
verdict JSON, cold-start evidence) and writes one leanness metrics JSON file.
No discovery, subprocess, network, or wall-clock access.
"""

import hashlib
import json
import math
import re
import statistics
import struct
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ps3apk_cli import StrictArgumentParser, write_atomic  # noqa: E402

AXIS_ID = "apk_size"
AUDIT_SCHEMA = "armsx3-deps-audit/1"
VERDICT_SCHEMA = "ps3apk.gate.verdict.v1"
CORE_ENTRY = "lib/arm64-v8a/libarmsx3-core.so"
DISPLAYED_RE = re.compile(r"Displayed com\.armsx3/\.?MainActivity.*\+(\d+)ms")
METRIC_NAMES = (
    "apk_bytes",
    "core_bytes",
    "exported_symbols",
    "armsx3_api_symbols",
    "third_party_components",
    "dependency_audit_errors",
    "cold_start_ms",
    "gate_rungs_passed",
    "gate_release_eligible",
)


class CollectorError(Exception):
    """Missing or invalid evidence; reported as exit code 2."""


def fail(message):
    raise CollectorError(message)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path, what: str):
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except OSError as exc:
        fail(f"cannot read {what} {path}: {exc}")
    except ValueError as exc:
        fail(f"invalid JSON in {what} {path}: {exc}")


def finite_float(value):
    """Return float(value) iff value is a finite JSON number (never bool)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def require_file(path: Path, what: str) -> None:
    try:
        if not path.is_file():
            fail(f"{what} file not found: {path}")
    except OSError as exc:
        fail(f"cannot access {what} {path}: {exc}")


def metric_apk_bytes(apk_path: Path, verdict: dict) -> int:
    try:
        apk_bytes = apk_path.stat().st_size
    except OSError as exc:
        fail(f"cannot stat APK {apk_path}: {exc}")
    identity = verdict.get("identity")
    expected = None
    if isinstance(identity, dict):
        value = identity.get("apk_sha256")
        if isinstance(value, str):
            if value:
                expected = value
        elif value is not None:
            fail("verdict.identity.apk_sha256 must be a string or null")
    if expected is not None:
        try:
            actual = sha256_file(apk_path)
        except OSError as exc:
            fail(f"cannot read APK {apk_path}: {exc}")
        if actual.lower() != expected.lower():
            fail(
                f"APK sha256 mismatch for {apk_path}: "
                f"expected {expected}, got {actual}"
            )
    return apk_bytes


def metric_core_bytes(apk_path: Path, core_path: Path) -> int:
    try:
        core_size = core_path.stat().st_size
    except OSError as exc:
        fail(f"cannot stat core {core_path}: {exc}")
    try:
        with zipfile.ZipFile(apk_path) as zf:
            try:
                info = zf.getinfo(CORE_ENTRY)
            except KeyError:
                fail(f"APK {apk_path} has no entry {CORE_ENTRY}")
            if info.compress_type != 0:
                fail(
                    f"APK entry {CORE_ENTRY} is compressed "
                    f"(compress_type={info.compress_type}); expected ZIP_STORED"
                )
            zip_size = info.file_size
    except zipfile.BadZipFile as exc:
        fail(f"invalid APK zip {apk_path}: {exc}")
    except OSError as exc:
        fail(f"cannot read APK {apk_path}: {exc}")
    if zip_size != core_size:
        fail(
            f"APK entry {CORE_ENTRY} size {zip_size} != core file size {core_size}"
        )
    return core_size


def _read_slice(fh, offset: int, size: int, file_size: int, what: str) -> bytes:
    if offset < 0 or size < 0 or offset + size > file_size:
        fail(f"{what} out of bounds in ELF core")
    fh.seek(offset)
    data = fh.read(size)
    if len(data) != size:
        fail(f"{what} truncated in ELF core")
    return data


def _cstring(data: bytes, offset: int, what: str) -> bytes:
    if offset < 0 or offset >= len(data):
        fail(f"{what} offset {offset} out of bounds")
    end = data.find(b"\x00", offset)
    if end < 0:
        fail(f"{what} is not NUL-terminated")
    return data[offset:end]


def metric_symbols(core_path: Path, core_size: int):
    try:
        fh = core_path.open("rb")
    except OSError as exc:
        fail(f"cannot read core {core_path}: {exc}")
    with fh:
        try:
            header = fh.read(64)
        except OSError as exc:
            fail(f"cannot read core {core_path}: {exc}")
        if len(header) < 64:
            fail("core ELF header is truncated")
        if header[:4] != b"\x7fELF":
            fail("core is not an ELF file")
        if header[4] != 2:
            fail("core is not a 64-bit ELF (EI_CLASS != 2)")
        if header[5] != 1:
            fail("core is not a little-endian ELF (EI_DATA != 1)")
        e_shoff = struct.unpack_from("<Q", header, 40)[0]
        e_shentsize = struct.unpack_from("<H", header, 58)[0]
        e_shnum = struct.unpack_from("<H", header, 60)[0]
        e_shstrndx = struct.unpack_from("<H", header, 62)[0]
        if e_shoff == 0 or e_shnum == 0:
            fail("core ELF has no section headers")
        if e_shentsize < 64:
            fail(f"core ELF section header size {e_shentsize} < 64")
        try:
            sh_table = _read_slice(
                fh,
                e_shoff,
                e_shentsize * e_shnum,
                core_size,
                "section headers",
            )
        except OSError as exc:
            fail(f"cannot read core {core_path}: {exc}")
        sections = []
        for index in range(e_shnum):
            (
                sh_name,
                sh_type,
                _sh_flags,
                _sh_addr,
                sh_offset,
                sh_size,
                sh_link,
                _sh_info,
                _sh_addralign,
                sh_entsize,
            ) = struct.unpack_from("<IIQQQQIIQQ", sh_table, index * e_shentsize)
            sections.append(
                {
                    "sh_name": sh_name,
                    "sh_type": sh_type,
                    "sh_offset": sh_offset,
                    "sh_size": sh_size,
                    "sh_link": sh_link,
                    "sh_entsize": sh_entsize,
                }
            )
        dynsym = next((sec for sec in sections if sec["sh_type"] == 11), None)
        if dynsym is None:
            if e_shstrndx == 0 or e_shstrndx >= e_shnum:
                fail("core ELF has no SHT_DYNSYM/.dynsym section")
            shstr_sec = sections[e_shstrndx]
            try:
                shstr = _read_slice(
                    fh,
                    shstr_sec["sh_offset"],
                    shstr_sec["sh_size"],
                    core_size,
                    "shstrtab",
                )
            except OSError as exc:
                fail(f"cannot read core {core_path}: {exc}")
            for sec in sections:
                name = _cstring(shstr, sec["sh_name"], "section name")
                if name == b".dynsym":
                    dynsym = sec
                    break
        if dynsym is None:
            fail("core ELF has no SHT_DYNSYM/.dynsym section")
        entsize = dynsym["sh_entsize"]
        if entsize < 24:
            fail(f"core .dynsym entry size {entsize} < 24")
        if dynsym["sh_size"] % entsize != 0:
            fail("core .dynsym size is not a multiple of sh_entsize")
        link = dynsym["sh_link"]
        if link == 0 or link >= len(sections):
            fail("core .dynsym has no linked .dynstr section")
        dynstr_sec = sections[link]
        if dynstr_sec["sh_size"] == 0:
            fail("core .dynstr section is empty")
        try:
            dynsym_data = _read_slice(
                fh,
                dynsym["sh_offset"],
                dynsym["sh_size"],
                core_size,
                ".dynsym",
            )
            dynstr = _read_slice(
                fh,
                dynstr_sec["sh_offset"],
                dynstr_sec["sh_size"],
                core_size,
                ".dynstr",
            )
        except OSError as exc:
            fail(f"cannot read core {core_path}: {exc}")

    exported = 0
    armsx3_api = 0
    for offset in range(0, len(dynsym_data), entsize):
        st_name, st_info, _st_other, st_shndx, _st_value, _st_size = (
            struct.unpack_from("<IBBHQQ", dynsym_data, offset)
        )
        if st_shndx == 0:
            continue
        if (st_info >> 4) not in (1, 2):
            continue
        exported += 1
        name = _cstring(dynstr, st_name, ".dynsym symbol name")
        if name.startswith(b"_armsx3_"):
            armsx3_api += 1
    return exported, armsx3_api


def load_audit(audit_path: Path):
    audit = load_json(audit_path, "audit")
    if not isinstance(audit, dict):
        fail(f"audit JSON {audit_path} must be an object")
    if audit.get("schema") != AUDIT_SCHEMA:
        fail(
            f"audit schema must be {AUDIT_SCHEMA!r}, "
            f"got {audit.get('schema')!r}"
        )
    matrix = audit.get("matrix")
    if not isinstance(matrix, list):
        fail("audit.matrix must be a list")
    summary = audit.get("summary")
    if not isinstance(summary, dict):
        fail("audit.summary must be an object")
    meta = audit.get("meta")
    if not isinstance(meta, dict):
        fail("audit.meta must be an object")
    root = meta.get("root")
    if not isinstance(root, str) or not root:
        fail("audit.meta.root must be a non-empty string")
    input_sha256 = meta.get("input_sha256")
    if not isinstance(input_sha256, dict) or not input_sha256:
        fail("audit.meta.input_sha256 must be a non-empty object")
    # A relative root is relative to the report, so a committed report fits any checkout.
    root_path = audit_path.resolve().parent / root
    for rel in sorted(input_sha256):
        want = input_sha256[rel]
        if not isinstance(rel, str) or not isinstance(want, str) or not want:
            fail(f"audit.meta.input_sha256 has invalid entry {rel!r}")
        input_path = root_path / rel
        if not input_path.is_file():
            fail(f"stale audit input missing: {rel} (audited root {root})")
        try:
            actual = sha256_file(input_path)
        except OSError as exc:
            fail(f"stale audit input unreadable: {rel}: {exc}")
        if actual.lower() != want.lower():
            fail(
                f"stale audit input hash mismatch: {rel} "
                f"(expected {want}, got {actual})"
            )
    components = 0
    for index, entry in enumerate(matrix):
        if not isinstance(entry, dict):
            fail(f"audit.matrix[{index}] must be an object")
        if entry.get("effective") is True:
            components += 1
    errors_list = summary.get("invariants_failed_errors")
    if not isinstance(errors_list, list):
        fail("audit.summary.invariants_failed_errors must be a list")
    blocked = summary.get("blocked_count")
    if not isinstance(blocked, int) or isinstance(blocked, bool) or blocked < 0:
        fail("audit.summary.blocked_count must be a non-negative integer")
    return components, len(errors_list) + blocked


def load_verdict(verdict_path: Path):
    verdict = load_json(verdict_path, "verdict")
    if not isinstance(verdict, dict):
        fail(f"verdict JSON {verdict_path} must be an object")
    if verdict.get("schema") != VERDICT_SCHEMA:
        fail(
            f"verdict schema must be {VERDICT_SCHEMA!r}, "
            f"got {verdict.get('schema')!r}"
        )
    rungs = verdict.get("rungs")
    if not isinstance(rungs, dict):
        fail("verdict.rungs must be an object")
    passed = 0
    for group_name, group in rungs.items():
        if not isinstance(group, dict):
            fail(f"verdict.rungs[{group_name!r}] must be an object")
        for rung_name, result in group.items():
            if not isinstance(result, dict):
                fail(
                    f"verdict.rungs[{group_name!r}][{rung_name!r}] "
                    "must be an object"
                )
            status = result.get("status")
            if not isinstance(status, str):
                fail(
                    f"verdict.rungs[{group_name!r}][{rung_name!r}].status "
                    "must be a string"
                )
            if status == "PASS":
                passed += 1
    release_eligible = verdict.get("release_eligible")
    if not isinstance(release_eligible, bool):
        fail("verdict.release_eligible must be a boolean")
    return verdict, passed, (1 if release_eligible else 0)


def _is_logcat(path: Path) -> bool:
    name = path.name
    return name == "logcat.txt" or (
        name.startswith("logcat") and name.endswith(".txt")
    )


def _scan_sorted(root: Path, predicate):
    found = []
    try:
        if root.is_file():
            if predicate(root):
                found.append(root)
        else:
            try:
                next(root.iterdir(), None)
            except OSError as exc:
                fail(f"cannot read evidence directory {root}: {exc}")
            for path in root.rglob("*"):
                try:
                    is_file = path.is_file()
                except OSError:
                    is_file = False
                if is_file and predicate(path):
                    found.append(path)
    except OSError as exc:
        fail(f"cannot scan evidence {root}: {exc}")
    found.sort(key=lambda path: path.as_posix())
    return found


def metric_cold_start_ms(evidence_path: Path) -> float:
    try:
        if not evidence_path.exists():
            fail(f"evidence path not found: {evidence_path}")
        if not evidence_path.is_file() and not evidence_path.is_dir():
            fail(f"evidence path is not a file or directory: {evidence_path}")
    except OSError as exc:
        fail(f"cannot access evidence {evidence_path}: {exc}")

    if evidence_path.is_file():
        coldstart_files = (
            [evidence_path] if evidence_path.name == "coldstart.json" else []
        )
    else:
        coldstart_files = _scan_sorted(
            evidence_path, lambda path: path.name == "coldstart.json"
        )

    if coldstart_files:
        samples = []
        for path in coldstart_files:
            data = load_json(path, "coldstart evidence")
            if not isinstance(data, dict):
                fail(f"coldstart evidence {path} must be a JSON object")
            values = data.get("samples_ms")
            if not isinstance(values, list) or not values:
                fail(
                    f"coldstart evidence {path} must have a non-empty "
                    "samples_ms list"
                )
            for index, value in enumerate(values):
                number = finite_float(value)
                if number is None:
                    fail(
                        f"coldstart evidence {path} samples_ms[{index}] "
                        "must be a finite number"
                    )
                samples.append(number)
        return float(statistics.median(samples))

    if evidence_path.is_file():
        logcat_files = [evidence_path]
    else:
        logcat_files = _scan_sorted(evidence_path, _is_logcat)
    if not logcat_files:
        fail(f"no coldstart.json or logcat evidence found under {evidence_path}")

    seen = set()
    samples = []
    for path in logcat_files:
        try:
            fh = path.open("r", encoding="utf-8", errors="replace")
        except OSError as exc:
            fail(f"cannot read evidence {path}: {exc}")
        with fh:
            for raw_line in fh:
                match = DISPLAYED_RE.search(raw_line)
                if match is None:
                    continue
                line = raw_line.rstrip("\r\n")
                if line in seen:
                    continue
                seen.add(line)
                samples.append(int(match.group(1)))
    if not samples:
        fail(f"no cold-start samples found in evidence {evidence_path}")
    return float(statistics.median(samples))


def validate_metrics(payload: dict, axis_id: str = AXIS_ID) -> None:
    if set(payload) != {"axis", "metrics"} or payload.get("axis") != axis_id:
        fail("internal error: invalid payload shape")
    metrics = payload["metrics"]
    if not isinstance(metrics, dict) or set(metrics) != set(METRIC_NAMES):
        fail("internal error: metric names mismatch")
    for name in METRIC_NAMES:
        value = metrics[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            fail(f"metric {name} must be an int or float")
        if finite_float(value) is None:
            fail(f"metric {name} must be finite")


AXIS_IDS = (
    "apk_size",
    "core_size",
    "symbol_surface",
    "dependency_surface",
    "dependency_audit",
    "cold_start",
)


def collect(args) -> dict:
    apk_path = Path(args.apk)
    core_path = Path(args.core)
    audit_path = Path(args.audit)
    verdict_path = Path(args.verdict)
    evidence_path = Path(args.evidence)

    require_file(apk_path, "APK")
    require_file(core_path, "core")
    require_file(audit_path, "audit")
    require_file(verdict_path, "verdict")

    verdict, gate_rungs_passed, gate_release_eligible = load_verdict(verdict_path)
    apk_bytes = metric_apk_bytes(apk_path, verdict)
    core_bytes = metric_core_bytes(apk_path, core_path)
    exported_symbols, armsx3_api_symbols = metric_symbols(core_path, core_bytes)
    third_party_components, dependency_audit_errors = load_audit(audit_path)
    cold_start_ms = metric_cold_start_ms(evidence_path)

    axis_id = getattr(args, "axis", None) or AXIS_ID
    payload = {
        "axis": axis_id,
        "metrics": {
            "apk_bytes": apk_bytes,
            "core_bytes": core_bytes,
            "exported_symbols": exported_symbols,
            "armsx3_api_symbols": armsx3_api_symbols,
            "third_party_components": third_party_components,
            "dependency_audit_errors": dependency_audit_errors,
            "cold_start_ms": cold_start_ms,
            "gate_rungs_passed": gate_rungs_passed,
            "gate_release_eligible": gate_release_eligible,
        },
    }
    validate_metrics(payload, axis_id)
    return payload


def write_output(out_path: Path, payload: dict) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n"
    try:
        write_atomic(out_path, text)
    except OSError as exc:
        fail(f"cannot write output {out_path}: {exc}")


def parse_args(argv):
    parser = StrictArgumentParser(
        description=(
            "Collect deterministic PS3APK leanness metrics from explicit "
            "evidence paths."
        )
    )
    parser.add_argument("--apk", required=True, help="APK file path")
    parser.add_argument("--core", required=True, help="libarmsx3-core.so path")
    parser.add_argument("--audit", required=True, help="dependency audit JSON path")
    parser.add_argument("--verdict", required=True, help="gate verdict JSON path")
    parser.add_argument(
        "--evidence", required=True, help="cold-start evidence file or directory"
    )
    parser.add_argument("--out", required=True, help="output metrics JSON path")
    parser.add_argument(
        "--axis",
        default=AXIS_ID,
        choices=AXIS_IDS,
        help=(
            "registry axis this snapshot is judged on (all nine metrics are always "
            "collected; the axis names the single target being evaluated)"
        ),
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        payload = collect(args)
        write_output(Path(args.out), payload)
    except CollectorError as exc:
        print(f"collect_metrics: {exc}", file=sys.stderr)
        return 2
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        OverflowError,
        struct.error,
        zipfile.BadZipFile,
    ) as exc:
        print(f"collect_metrics: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
