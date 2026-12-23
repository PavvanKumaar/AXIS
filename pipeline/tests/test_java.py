"""Finding a Java that Spark 4 supports for local sessions (no Spark needed)."""

import os

import pytest
from axis_pipeline.cli import spark_main
from axis_pipeline.transforms import java


def fake_java_home(tmp_path, version: str):
    home = tmp_path / f"jdk-{version}"
    (home / "bin").mkdir(parents=True)
    script = home / "bin" / "java"
    script.write_text(f"#!/bin/sh\necho 'openjdk version \"{version}\" 2026-10-20' >&2\n")
    script.chmod(0o755)
    return str(home)


@pytest.fixture
def homes(monkeypatch):
    """Set the candidate list find_java walks, with a fresh cache."""
    def use(*paths):
        monkeypatch.setattr(java, "candidates", lambda: list(paths))
        java.find_java.cache_clear()
    yield use
    java.find_java.cache_clear()


def test_the_newest_java_is_passed_over_for_17(tmp_path, homes):
    j27, j17 = fake_java_home(tmp_path, "27.0.1"), fake_java_home(tmp_path, "17.0.13")
    homes(j27, j17)
    assert java.find_java() == (j17, f"Java 17 at {j17}")


def test_21_is_accepted(tmp_path, homes):
    j21 = fake_java_home(tmp_path, "21.0.5")
    homes(j21)
    assert java.find_java()[0] == j21


def test_no_supported_java_names_what_was_found_and_the_fix(tmp_path, homes):
    j27 = fake_java_home(tmp_path, "27.0.1")
    homes(j27, str(tmp_path / "missing"))
    home, message = java.find_java()
    assert home is None
    assert f"Java 27 at {j27}" in message and "17 or 21" in message
    assert "brew install openjdk@17" in message and "AXIS_SPARK_JAVA_HOME" in message
    with pytest.raises(java.UnsupportedJavaError):
        java.use_supported_java()


def test_use_supported_java_sets_java_home(tmp_path, homes, monkeypatch):
    j27, j17 = fake_java_home(tmp_path, "27.0.1"), fake_java_home(tmp_path, "17.0.13")
    monkeypatch.setenv("JAVA_HOME", j27)
    homes(j27, j17)
    assert java.use_supported_java() == j17
    assert os.environ["JAVA_HOME"] == j17


def test_axis_spark_java_home_comes_first(tmp_path, monkeypatch):
    j21 = fake_java_home(tmp_path, "21.0.5")
    monkeypatch.setenv("AXIS_SPARK_JAVA_HOME", j21)
    assert java.candidates()[0] == j21


def test_spark_command_without_a_supported_java_fails_cleanly(tmp_path, homes, capsys):
    homes(fake_java_home(tmp_path, "27.0.1"))
    assert spark_main(["build", "--lake", str(tmp_path / "lake")]) == 1
    err = capsys.readouterr().err
    assert err.startswith("FAILED: no supported Java for Spark 4") and "Traceback" not in err
