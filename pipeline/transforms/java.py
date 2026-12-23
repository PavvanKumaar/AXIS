"""Find a Java that Spark 4 supports (17 or 21) for local Spark sessions.

Spark 4 does not start on newer Java (for example 27: `ClassNotFoundException:
jdk.internal.ref.Cleaner`), and a Mac's default `java` is often the newest one installed.
Used by `axis-pipeline-spark build` and by the `spark` tests. The Databricks job never
needs it: the runtime brings its own Java.
"""

from __future__ import annotations

import os
import re
import subprocess
from functools import cache
from pathlib import Path

SUPPORTED = (17, 21)


class UnsupportedJavaError(RuntimeError):
    """No Java 17 or 21 was found for a local Spark session."""


def java_major(java_home: str) -> int | None:
    """The major version of `<java_home>/bin/java`, or None if there is no usable java."""
    java = Path(java_home) / "bin" / "java"
    if not java.exists():
        return None
    try:
        out = subprocess.run([str(java), "-version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r'version "(\d+)', out.stderr + out.stdout)
    return int(match.group(1)) if match else None


def candidates() -> list[str]:
    """Java homes to try, in order: AXIS_SPARK_JAVA_HOME, JAVA_HOME, GitHub runner variables,
    macOS java_home, then the usual Homebrew and Linux install paths."""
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
def find_java() -> tuple[str | None, str]:
    """(JAVA_HOME to use, or None, and a message saying what was found or why not)."""
    seen = []
    for home in candidates():
        major = java_major(home)
        if major in SUPPORTED:
            return home, f"Java {major} at {home}"
        if major is not None:
            seen.append(f"Java {major} at {home}")
    found = "; ".join(dict.fromkeys(seen)) or "no Java found"
    return None, (f"no supported Java for Spark 4 (needs 17 or 21; {found}). Install one, "
                  "for example `brew install openjdk@17`, or set AXIS_SPARK_JAVA_HOME.")


def use_supported_java() -> str:
    """Point JAVA_HOME at a supported Java for the JVM this process is about to start."""
    home, message = find_java()
    if home is None:
        raise UnsupportedJavaError(message)
    os.environ["JAVA_HOME"] = home
    return home
