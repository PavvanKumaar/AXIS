"""Whether the `spark` tests can run here: PySpark installed and a Java Spark 4 supports."""

from __future__ import annotations

from functools import cache

from axis_pipeline.transforms.java import find_java


@cache
def supported_java() -> tuple[str | None, str]:
    """(JAVA_HOME to use, or None, and a message for the skip)."""
    try:
        import pyspark  # noqa: F401
    except ImportError:
        return None, "pyspark is not installed (uv sync installs it as a dev dependency)"
    home, message = find_java()
    if home is None:
        return None, message + " Or rely on the CI parity job."
    return home, message
