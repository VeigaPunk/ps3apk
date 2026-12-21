#!/usr/bin/env python3
"""Deterministic, local-only network lab runner.

Only starts loopback fixtures, compiles standalone policy/protocol tests, runs
Python fixture/title unittests, and drives local title conformance probes. It
never talks to official game/PSN/RPCN endpoints, never creates accounts, and
never touches adb/emulator instances. All scratch state stays under the
configured scratch directory (--scratch-root; default $PS3APK_NETLAB_SCRATCH,
else $TMPDIR/netlab or <repo>/build/netlab).
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ps3apk_cli import StrictArgumentParser, scratch_dir, write_atomic  # noqa: E402

ALLOWED_EVENTS = {
    "session_start",
    "boot",
    "fixture_state",
    "input",
    "frame",
    "audio",
    "net",
    "save",
    "pause",
    "resume",
    "exit",
}

FORBIDDEN_FIELD_PARTS = (
    "password",
    "token",
    "secret",
    "credential",
    "console_id",
    "consoleid",
    "idps",
    "psid",
    "account",
    "authorization",
    "cookie",
)


def now_ns() -> int:
    return time.monotonic_ns()


def check_safe_fields(value: Any, path: str = "fields") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = str(key).lower()
            for part in FORBIDDEN_FIELD_PARTS:
                if part in lowered:
                    raise ValueError(f"refusing to log sensitive field {path}.{key}")
            check_safe_fields(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            check_safe_fields(item, f"{path}[{index}]")
    elif isinstance(value, str):
        if len(value) > 4096:
            raise ValueError(f"refusing to log oversized field {path}")


class GateEvents:
    def __init__(self, path: Path, session_id: str, client_id: str):
        self.path = path
        self.session_id = session_id
        self.client_id = client_id
        self.count = 0
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")

    def emit(self, event: str, **fields: Any) -> None:
        if event not in ALLOWED_EVENTS:
            raise ValueError(f"unsupported telemetry event: {event}")
        check_safe_fields(fields)
        record = {
            "t_mono_ns": now_ns(),
            "session_id": self.session_id,
            "client_id": self.client_id,
            "event": event,
            "fields": fields,
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
        self.count += 1


class Result:
    def __init__(self, name: str, cmd: list[str], returncode: int, output: str, duration_ms: int):
        self.name = name
        self.cmd = cmd
        self.returncode = returncode
        self.output = output
        self.duration_ms = duration_ms

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def run_command(
    name: str,
    cmd: list[str],
    cwd: Path,
    log_dir: Path,
    timeout: float = 60.0,
    env: dict[str, str] | None = None,
) -> Result:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{name}.log"
    start = now_ns()
    shown = " ".join(shlex.quote(part) for part in cmd)
    print(f"== {name}: {shown}", flush=True)
    combined = [f"$ {shown}\n"]
    process = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        output, _ = process.communicate(timeout=timeout)
        returncode = process.returncode
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        output, _ = process.communicate()
        returncode = 124
        combined.append(f"[timeout after {timeout}s]\n")
    duration_ms = (now_ns() - start) // 1_000_000
    combined.append(output)
    log_path.write_text("".join(combined), encoding="utf-8")
    if output:
        sys.stdout.write(output)
        if not output.endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()
    print(f"-- {name}: rc={returncode} ({duration_ms} ms)", flush=True)
    return Result(name, cmd, returncode, output, duration_ms)


def python_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    # Make accidental external egress fail fast in local tests that use requests.
    env["NETLAB_OFFLINE"] = "1"
    return env


def discover_cpp_tests(repo_root: Path, skip_np: bool) -> list[Path]:
    tests = [repo_root / "tools/netlab/runner/test_sys_net_policy.cpp"]
    np_dir = repo_root / "rpcs3/Emu/NP/tests"
    np_tests = sorted(np_dir.glob("test_*.cpp")) if np_dir.is_dir() else []
    if skip_np:
        return tests
    if not np_tests:
        raise FileNotFoundError(f"no NP standalone tests found under {np_dir}")
    tests.extend(np_tests)
    return tests


def run_cpp_tests(
    repo_root: Path,
    run_dir: Path,
    events: GateEvents,
    skip_np: bool,
    failures: list[str],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    try:
        tests = discover_cpp_tests(repo_root, skip_np)
    except FileNotFoundError as exc:
        failures.append(str(exc))
        events.emit("net", scope="local_fixture", kind="cpp_test", status="fail", error=str(exc))
        return results

    cxx = shutil.which("g++") or shutil.which("clang++")
    if not cxx:
        failures.append("no C++ compiler found")
        return results

    for index, source in enumerate(tests):
        name = source.stem
        binary = run_dir / f"{name}.bin"
        compile_cmd = [
            cxx,
            "-std=c++20",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            str(repo_root / "rpcs3"),
            "-I",
            str(repo_root),
            str(source),
            "-o",
            str(binary),
        ]
        compile_res = run_command(f"compile_{name}", compile_cmd, repo_root, run_dir, timeout=60, env=python_env())
        passed = compile_res.ok
        run_res = None
        if passed:
            run_res = run_command(f"test_{name}", [str(binary)], repo_root, run_dir, timeout=30, env=python_env())
            passed = run_res.ok
        if not passed:
            failures.append(f"C++ test {name} failed")
        results.append(
            {
                "name": name,
                "source": str(source.relative_to(repo_root)),
                "status": "pass" if passed else "fail",
                "compile_ms": compile_res.duration_ms,
                "run_ms": run_res.duration_ms if run_res else None,
            }
        )
        events.emit(
            "net",
            scope="local_fixture",
            kind="cpp_test",
            test=name,
            status="pass" if passed else "fail",
            duration_ms=compile_res.duration_ms + (run_res.duration_ms if run_res else 0),
        )
    return results


def run_python_unittests(
    repo_root: Path,
    run_dir: Path,
    events: GateEvents,
    failures: list[str],
    skip_fixtures: bool,
    skip_titles: bool,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    suites = [("runner", repo_root / "tools/netlab/runner")]
    if not skip_fixtures:
        suites.append(("fixtures", repo_root / "tools/netlab/fixtures"))
    if not skip_titles:
        suites.append(("titles", repo_root / "tools/netlab/titles"))

    for name, directory in suites:
        test_files = sorted(directory.glob("test_*.py")) if directory.is_dir() else []
        if not test_files:
            failures.append(f"no Python tests found under {directory}")
            events.emit("net", scope="local_fixture", kind="unittest", suite=name, status="fail", error="missing tests")
            continue
        cmd = [sys.executable, "-m", "unittest", "discover", "-s", str(directory), "-p", "test_*.py", "-v"]
        res = run_command(f"unittest_{name}", cmd, repo_root, run_dir, timeout=120, env=python_env())
        if not res.ok:
            failures.append(f"Python {name} unittests failed")
        results.append(
            {
                "name": f"unittest_{name}",
                "status": "pass" if res.ok else "fail",
                "duration_ms": res.duration_ms,
            }
        )
        events.emit(
            "net",
            scope="local_fixture",
            kind="unittest",
            suite=name,
            status="pass" if res.ok else "fail",
            duration_ms=res.duration_ms,
        )
    return results


def wait_for_file(path: Path, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            try:
                json.loads(path.read_text(encoding="utf-8"))
                return True
            except (OSError, json.JSONDecodeError):
                pass
        time.sleep(0.02)
    return False


def validate_conformance(data: dict[str, Any], title: str) -> list[str]:
    errors: list[str] = []
    if data.get("title") != title:
        errors.append(f"title mismatch: {data.get('title')!r}")
    if data.get("official_backend_contacted") is not False:
        errors.append("official_backend_contacted must be false")
    if data.get("live_claim") is not False:
        errors.append("live_claim must be false")
    if data.get("rcpn_compatible") is not False:
        errors.append("rcpn_compatible must be false")

    stages = data.get("stages")
    if not isinstance(stages, dict):
        errors.append("missing stages object")
        return errors
    for stage in ("auth_login", "lobby", "matchmaking", "joined_match", "peer_play"):
        status = stages.get(stage)
        if status != "not_tested":
            errors.append(f"stage {stage} must remain not_tested, got {status!r}")
    transport = stages.get("transport")
    if transport not in ("pass", "fail"):
        errors.append(f"transport must be pass/fail, got {transport!r}")
    reach = stages.get("endpoint_reachability")
    if reach not in ("local_fixture_only", "not_tested"):
        errors.append(f"endpoint_reachability must be local_fixture_only/not_tested, got {reach!r}")

    replacement = data.get("replacement_server_evidence")
    expected = "source_only" if title == "mw2" else "not_available"
    if replacement != expected:
        errors.append(f"replacement_server_evidence must be {expected!r}, got {replacement!r}")
    return errors


def run_fixture_end_to_end(
    repo_root: Path,
    run_dir: Path,
    events: GateEvents,
    failures: list[str],
    skip_fixtures: bool,
    skip_titles: bool,
    fixture_duration: float,
) -> dict[str, Any] | None:
    fixture_script = repo_root / "tools/netlab/fixtures/local_fixture.py"
    conformance_script = repo_root / "tools/netlab/titles/conformance.py"
    if skip_fixtures and skip_titles:
        return None
    if not fixture_script.is_file():
        failures.append(f"missing fixture script: {fixture_script}")
        return None
    if not conformance_script.is_file() and not skip_titles:
        failures.append(f"missing conformance script: {conformance_script}")
        return None

    ready_file = run_dir / "fixture_ready.json"
    fixture_log = run_dir / "fixture.jsonl"
    fixture_stdout = run_dir / "fixture_stdout.log"
    for stale in (ready_file, fixture_log, fixture_stdout):
        try:
            stale.unlink()
        except FileNotFoundError:
            pass

    cmd = [
        sys.executable,
        "-u",
        str(fixture_script),
        "--host",
        "127.0.0.1",
        "--tcp-port",
        "0",
        "--udp-port",
        "0",
        "--dns-port",
        "0",
        "--answer",
        "ps3test.invalid=127.0.0.1",
        "--ready-file",
        str(ready_file),
        "--log",
        str(fixture_log),
        "--duration",
        str(fixture_duration),
    ]
    print(f"== fixture: {' '.join(shlex.quote(part) for part in cmd)}", flush=True)
    out_handle = fixture_stdout.open("w", encoding="utf-8")
    process = subprocess.Popen(
        cmd,
        cwd=str(repo_root),
        env=python_env(),
        stdout=out_handle,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    summary: dict[str, Any] = {"fixture": "local_fixture", "conformance": {}}
    try:
        if not wait_for_file(ready_file, 10.0):
            failures.append("fixture did not become ready")
            events.emit("fixture_state", scope="local_fixture", fixture="local_fixture", status="not_ready")
            return summary

        ready = json.loads(ready_file.read_text(encoding="utf-8"))
        ports = {key: ready.get(key) for key in ("tcp_port", "udp_port", "dns_port")}
        summary["ports"] = ports
        events.emit("fixture_state", scope="local_fixture", fixture="local_fixture", status="ready", ports=ports)
        print(f"-- fixture ready ports={ports}", flush=True)

        if not skip_titles:
            for title in ("mw2", "bo1"):
                out_file = run_dir / f"conformance_{title}.json"
                try:
                    out_file.unlink()
                except FileNotFoundError:
                    pass
                probe_cmd = [
                    sys.executable,
                    str(conformance_script),
                    "--title",
                    title,
                    "--endpoints",
                    str(ready_file),
                    "--out",
                    str(out_file),
                ]
                res = run_command(f"conformance_{title}", probe_cmd, repo_root, run_dir, timeout=60, env=python_env())
                passed = res.ok
                report: dict[str, Any] = {}
                if passed and out_file.is_file():
                    try:
                        report = json.loads(out_file.read_text(encoding="utf-8"))
                    except json.JSONDecodeError as exc:
                        passed = False
                        failures.append(f"{title} conformance output is not JSON: {exc}")
                elif res.ok:
                    passed = False
                    failures.append(f"{title} conformance did not write {out_file}")
                if passed:
                    errors = validate_conformance(report, title)
                    if errors:
                        passed = False
                        failures.extend(f"{title}: {err}" for err in errors)
                elif not res.ok:
                    failures.append(f"{title} local conformance failed")
                summary["conformance"][title] = {
                    "status": "pass" if passed else "fail",
                    "report": str(out_file),
                }
                events.emit(
                    "net",
                    scope="local_fixture",
                    kind="title_conformance",
                    title=title,
                    status="pass" if passed else "fail",
                    transport=(report.get("stages") or {}).get("transport") if report else None,
                    endpoint_reachability=(report.get("stages") or {}).get("endpoint_reachability") if report else None,
                    official_backend_contacted=report.get("official_backend_contacted") if report else None,
                    live_claim=report.get("live_claim") if report else None,
                )
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=5.0)
                failures.append("fixture did not stop on SIGTERM")
        out_handle.close()
        rc = process.returncode
        summary["fixture_returncode"] = rc
        if rc != 0 and not any("fixture did not stop" in item for item in failures):
            failures.append(f"fixture exited with rc={rc}")
        events.emit("fixture_state", scope="local_fixture", fixture="local_fixture", status="stopped", returncode=rc)
        print(f"-- fixture stopped rc={rc}", flush=True)

        if fixture_log.is_file():
            records = 0
            for line in fixture_log.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    json.loads(line)
                except json.JSONDecodeError:
                    failures.append("fixture JSONL contains invalid JSON")
                    break
                records += 1
            summary["fixture_log_records"] = records

    return summary


def scratch_root(args) -> Path:
    if args.scratch_root is not None:
        return args.scratch_root
    if os.environ.get("PS3APK_NETLAB_SCRATCH"):
        return Path(os.environ["PS3APK_NETLAB_SCRATCH"])
    return scratch_dir("netlab")


def run(args) -> dict[str, Any]:
    repo_root = args.repo_root.resolve()
    run_dir = scratch_root(args).resolve() / "run"
    run_dir.mkdir(parents=True, exist_ok=True)

    events_path = run_dir / "gate_events.jsonl"
    events = GateEvents(events_path, args.session_id, args.client_id)
    failures: list[str] = []
    started = now_ns()

    events.emit(
        "session_start",
        scope="local_fixture",
        runner="tools/netlab/runner/run_netlab.py",
        python=sys.version.split()[0],
        repo_root=str(repo_root),
    )

    cpp_results = run_cpp_tests(repo_root, run_dir, events, args.skip_np, failures)
    py_results = run_python_unittests(
        repo_root,
        run_dir,
        events,
        failures,
        args.skip_fixtures,
        args.skip_titles,
    )
    fixture_summary = run_fixture_end_to_end(
        repo_root,
        run_dir,
        events,
        failures,
        args.skip_fixtures,
        args.skip_titles,
        args.fixture_duration,
    )

    duration_ms = (now_ns() - started) // 1_000_000
    status = "pass" if not failures else "fail"
    summary = {
        "scope": "local_fixture",
        "status": status,
        "failures": failures,
        "cpp_tests": cpp_results,
        "python_unittests": py_results,
        "fixture": fixture_summary,
        "duration_ms": duration_ms,
        "events": str(events_path),
        "official_backend_contacted": False,
        "live_claim": False,
    }
    write_atomic(run_dir / "summary.json", json.dumps(summary, indent=2, sort_keys=True) + "\n")
    events.emit("exit", scope="local_fixture", status=status, failures=len(failures), duration_ms=duration_ms)

    print(f"== netlab summary: {status} ({duration_ms} ms)", flush=True)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", flush=True)
    print(f"events: {events_path}", flush=True)
    print(f"summary: {run_dir / 'summary.json'}", flush=True)
    return summary


def main() -> int:
    parser = StrictArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument(
        "--scratch-root",
        type=Path,
        default=None,
        help="scratch root (default: $PS3APK_NETLAB_SCRATCH, else $TMPDIR/netlab or <repo>/build/netlab)",
    )
    parser.add_argument("--session-id", default="netlab-local")
    parser.add_argument("--client-id", default="local-runner")
    parser.add_argument("--skip-np", action="store_true", help="skip rpcs3/Emu/NP/tests standalone tests")
    parser.add_argument("--skip-fixtures", action="store_true")
    parser.add_argument("--skip-titles", action="store_true")
    parser.add_argument("--fixture-duration", type=float, default=30.0)
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit only the summary JSON on stdout; human-readable lines go to stderr",
    )
    args = parser.parse_args()

    if not args.json:
        return 0 if run(args)["status"] == "pass" else 1
    with contextlib.redirect_stdout(sys.stderr):
        summary = run(args)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
