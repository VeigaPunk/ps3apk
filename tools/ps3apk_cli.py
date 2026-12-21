"""Conventions shared by the repository's command-line tools (standard library only).

Import from a script with::

    sys.path.insert(0, str(Path(__file__).resolve().parents[N]))  # <repo>/tools
    from ps3apk_cli import StrictArgumentParser, scratch_dir, write_atomic
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


class StrictArgumentParser(argparse.ArgumentParser):
    """argparse, but a repeated or abbreviated option is a usage error (exit 2).

    Plain argparse silently keeps the last of two values, so ``--action release
    --action remote`` would run something other than what half the line says.
    Options that are meant to repeat are named in ``repeatable``.
    """

    def __init__(self, *args, repeatable: tuple[str, ...] = (), **kwargs) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)
        self.repeatable = frozenset(repeatable)

    def parse_known_args(self, args=None, namespace=None):
        args = sys.argv[1:] if args is None else list(args)
        seen: set[str] = set()
        for token in args:
            if token == "--":
                break
            option = token.split("=", 1)[0]
            if not option.startswith("--") or option in self.repeatable:
                continue
            if option in seen:
                self.error(f"option {option} given more than once")
            seen.add(option)
        return super().parse_known_args(args, namespace)


def scratch_dir(name: str) -> Path:
    """Directory for generated files: ``$TMPDIR/<name>``, else ``<repo>/build/<name>``.

    Never falls back to the host's /tmp. ``build/`` is ignored by git.
    """
    path = Path(os.environ.get("TMPDIR") or REPO_ROOT / "build") / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_atomic(path: Path, data: str | bytes) -> None:
    """Replace ``path`` with ``data`` in one step; a crash leaves the old file intact."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        # mkstemp creates 0600; keep the mode of the file being replaced, else 0644.
        os.chmod(tmp_name, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(tmp_name, path)
    except BaseException:
        os.unlink(tmp_name)
        raise
