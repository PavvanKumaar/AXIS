"""Find a Java that Spark 4 supports (17 or 21) for the `spark` tests, or say why they skip."""

from __future__ import annotations

import os
import re
import subprocess
from functools import cache
from pathlib import Path

SUPPORTED = (17, 21)


def _major(java_home: str) -> int | None:
    java = Path(java_home) / "bin" / "java"
    if not java.exists():
        return None
    try:
        out = subprocess.run([str(java), "-version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r'version "(\d+)', out.stderr + out.stdout)
    return int(match.group(1)) if match else None


def _candidates() -> list[str]:
    homes = [os.environ.get("AXIS_SPARK_JAVA_HOME"), os.environ.get("JAVA_HOME")]
    homes += [os.environ.get(f"JAVA_HOME_{v}_X64") for v in SUPPORTED]  # GitHub runners
    for version in SUPPORTED:
        try:
            out = subprocess.run(["/usr/libexec/java_home", "-v", str(version)],
                                 capture_output=True, text=True, timeout=30)
            if out.returncode == 0:
                homes.append(out.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
        homes += [f"/opt/homebrew/opt/openjdk@{version}", f"/usr/local/opt/openjdk@{version}",
                  f"/usr/lib/jvm/java-{version}-openjdk-amd64", f"/usr/lib/jvm/temurin-{version}-jdk-amd64"]
    return [h for h in homes if h]


@cache
def supported_java() -> tuple[str | None, str]:
    """(JAVA_HOME to use, or None, and a message for the skip)."""
    try:
        import pyspark  # noqa: F401
    except ImportError:
        return None, "pyspark is not installed (uv sync installs it as a dev dependency)"
    seen = []
    for home in _candidates():
        major = _major(home)
        if major in SUPPORTED:
            return home, f"Java {major} at {home}"
        if major is not None:
            seen.append(f"Java {major} at {home}")
    found = "; ".join(seen) or "no Java found"
    return None, (f"no supported Java for Spark 4 (needs 17 or 21; {found}). "
                  "Set AXIS_SPARK_JAVA_HOME, or rely on the CI parity job.")
