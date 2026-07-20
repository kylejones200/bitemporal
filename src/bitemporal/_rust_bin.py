"""
Locate and invoke the native Rust ``bitemporal`` binary.

Production audit logic lives in the Rust crate (``rust/``). Python is a thin
compatibility surface during migration — see ``docs/rust-port/migration.md``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from bitemporal._paths import REPO_ROOT


def find_rust_binary() -> Path | None:
    """Return the first existing Rust ``bitemporal`` binary, or None."""
    if env := os.environ.get("BITEMPORAL_BIN"):
        p = Path(env)
        if p.is_file():
            return p

    candidates = [
        REPO_ROOT / "rust" / "target" / "release" / "bitemporal",
        REPO_ROOT / "rust" / "target" / "debug" / "bitemporal",
    ]
    for c in candidates:
        if c.is_file():
            return c

    which = shutil.which("bitemporal")
    if which:
        # Prefer a PATH binary only when it is not this Python entry point.
        p = Path(which).resolve()
        # Avoid infinite recursion if PATH points at the setuptools wrapper.
        try:
            if p != Path(sys.argv[0]).resolve():
                # Heuristic: native binary is typically not a .py script.
                if p.suffix not in {".py", ""} or "target" in str(p):
                    return p
                # On Unix the setuptools script has no suffix; skip if it is
                # the same file as argv[0] (already handled) or looks like a
                # Python console script (contains "EASY-INSTALL" / pkg_resources).
                head = p.read_text(encoding="utf-8", errors="ignore")[:200]
                if "bitemporal.cli" not in head and "pkg_resources" not in head:
                    return p
        except OSError:
            pass
    return None


def run_rust_audit(argv: list[str]) -> int | None:
    """Run ``bitemporal audit …`` via the Rust binary.

    Returns the exit code, or ``None`` if no Rust binary is available (caller
    may fall back to the Python oracle when ``BITEMPORAL_PYTHON_AUDIT=1``).
    """
    binary = find_rust_binary()
    if binary is None:
        return None
    # argv is the full argv after the program name, starting with "audit".
    cmd = [str(binary), *argv]
    return int(subprocess.call(cmd))
