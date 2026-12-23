"""Lint as tests, so `uv run pytest` alone catches them (CI also runs ruff and actionlint).

- Python: ruff with the project's rules.
- SQL: the shared transforms must stay in the subset both DuckDB and Spark run.
- Config: the workflows and the Databricks bundle keep the properties the specs rely on.
"""

from __future__ import annotations

import re
import subprocess
import sys

import pytest
import yaml
from axis_pipeline.paths import repo_root
from axis_pipeline.transforms.runner import SQL_DIR

ROOT = repo_root()
SQL_FILES = sorted(SQL_DIR.glob("*.sql"))


def test_ruff_is_clean():
    out = subprocess.run([sys.executable, "-m", "ruff", "check", "--no-cache", "."],
                         cwd=ROOT / "pipeline", capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr


# -- shared SQL -----------------------------------------------------------------------------

# Constructs one engine runs and the other does not (or reads differently).
NOT_SHARED = {
    r"::": "a `::` cast (DuckDB); use CAST(x AS type)",
    r"\bQUALIFY\b": "QUALIFY (not in Spark 4); filter a ROW_NUMBER() in an outer query",
    r"\bEXCLUDE\s*\(": "SELECT * EXCLUDE (DuckDB); list the columns",
    r"\bread_(parquet|csv|json)\w*\s*\(": "a file reader (DuckDB); read staged views only",
    r"\b(list|struct)_\w+\s*\(": "a DuckDB list/struct function",
    r"\bstrftime\s*\(": "strftime (DuckDB); use date_format-free arithmetic or CAST",
    r"\bregexp_matches\s*\(": "regexp_matches (DuckDB); use RLIKE / regexp_like",
    r"\$\d+|\?": "a bind parameter: the files are run as-is",
}


def _code(sql: str) -> str:
    """The SQL without comments and string literals (they may mention anything)."""
    sql = re.sub(r"--[^\n]*", "", sql)
    sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.S)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


def test_sql_files_exist():
    assert len(SQL_FILES) >= 10


@pytest.mark.parametrize("path", SQL_FILES, ids=lambda p: p.name)
def test_sql_file_is_one_portable_select(path):
    text = path.read_text()
    assert text.startswith("-- "), "start with a comment saying what the query builds"
    code = _code(text).strip()
    assert re.match(r"(?is)^(WITH|SELECT)\b", code), "a single SELECT (or WITH ... SELECT)"
    assert ";" not in code, "one statement per file, no trailing semicolon"
    found = [why for pattern, why in NOT_SHARED.items() if re.search(pattern, code, re.I)]
    assert not found, f"{path.name}: {'; '.join(found)}"


def test_every_sql_file_is_used_by_both_runners():
    for runner in ("runner.py", "spark_runner.py"):
        code = (SQL_DIR.parent / runner).read_text()
        unused = [p.stem for p in SQL_FILES if f'"{p.stem}"' not in code and f"'{p.stem}'" not in code]
        assert not unused, f"SQL files {runner} never reads: {unused}"


# -- workflows and bundle -------------------------------------------------------------------


def _yaml(path):
    return yaml.safe_load(path.read_text())


def test_ci_runs_lint_tests_parity_and_repo_checks():
    ci = _yaml(ROOT / ".github" / "workflows" / "ci.yml")
    assert ci["permissions"] == {"contents": "read"}
    runs = {job: " ".join(s.get("run", "") for s in body["steps"]) for job, body in ci["jobs"].items()}
    assert "ruff check" in runs["pipeline"] and 'pytest -m "not spark"' in runs["pipeline"]
    assert "pytest -m spark" in runs["parity"]
    assert "openspec" in runs["repo"] and any(
        "actionlint" in str(s.get("uses", "")) + s.get("run", "") for s in ci["jobs"]["repo"]["steps"])


def test_workflows_never_echo_secrets():
    for path in (ROOT / ".github" / "workflows").glob("*.yml"):
        for line in path.read_text().splitlines():
            if "secrets." in line:
                assert not re.search(r"\b(echo|printf|cat)\b", line), f"{path.name}: {line.strip()}"


def test_bundle_job_matches_the_spec():
    bundle = _yaml(ROOT / "databricks.yml")
    assert "host" not in (bundle.get("workspace") or {})  # host and token come from the environment
    for target in bundle["targets"].values():
        assert "host" not in (target.get("workspace") or {})
    assert not re.search(r"dapi[0-9a-f]{8,}", (ROOT / "databricks.yml").read_text())  # no token
    job = bundle["resources"]["jobs"]["axis_trade_build"]
    assert job["name"] == "axis-trade-build"
    assert "schedule" not in job and "trigger" not in job  # the workflow starts it
    [task] = job["tasks"]
    wheel = task["python_wheel_task"]
    assert wheel["entry_point"] == "axis-pipeline-spark"
    assert wheel["parameters"] == ["build", "--lake", "/Volumes/axis/bronze/raw", "--catalog", "axis"]
    [env] = job["environments"]
    assert env["spec"]["environment_version"] == "4"  # Python 3.12; v2 cannot install the wheel
    for target in bundle["targets"].values():
        assert target.get("mode") != "development"  # keeps the plain job name the sync looks up


def test_setup_sql_creates_what_the_job_uses():
    sql = (ROOT / "databricks" / "setup.sql").read_text()
    for thing in ("CATALOG IF NOT EXISTS axis", "SCHEMA IF NOT EXISTS axis.bronze",
                  "SCHEMA IF NOT EXISTS axis.silver", "SCHEMA IF NOT EXISTS axis.gold",
                  "VOLUME IF NOT EXISTS axis.bronze.raw"):
        assert thing in sql


def test_trade_ingest_workflow_matches_the_spec():
    path = ROOT / ".github" / "workflows" / "trade-ingest.yml"
    wf = _yaml(path)
    on = wf[True]  # YAML 1.1 reads the bare key `on` as True
    assert on["schedule"] == [{"cron": "0 3 5 * *"}]
    inputs = on["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"periods", "release"} and not any(i["required"] for i in inputs.values())
    assert wf["permissions"] == {"contents": "read"}
    assert wf["concurrency"]["cancel-in-progress"] is False
    [job] = wf["jobs"].values()
    assert job["defaults"]["run"]["shell"] == "bash"  # -eo pipefail: `| tee` keeps the exit code
    [step] = [s for s in job["steps"] if "axis-pipeline" in s.get("run", "")]
    assert "sync --lake" in step["run"]
    env = step["env"]
    for name in ("DATABRICKS_HOST", "DATABRICKS_TOKEN", "COMTRADE_API_KEY"):
        assert env[name] == f"${{{{ secrets.{name} }}}}"
    # inputs reach the script only through the environment (no script injection)
    assert "${{" not in step["run"]
    assert env["PERIODS"] == "${{ inputs.periods }}" and env["RELEASE"] == "${{ inputs.release }}"
