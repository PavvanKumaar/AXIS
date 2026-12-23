# Databricks Free Edition trial run (Phase 2 task 4.1)

Run on 22 December 2026 against the user's Free Edition workspace, from a local shell with
Databricks CLI v1.33.0 and `databricks-sdk` 0.180.0, authenticated by `DATABRICKS_HOST` and
`DATABRICKS_TOKEN` from the gitignored `.env`. The point was to check, before writing any
bundle or upload code, three things the Free Edition limitations page does not document.

## Results

| Check | Result |
| --- | --- |
| Deploy an Asset Bundle with one serverless Python task | **Works.** `databricks bundle validate` and `deploy` created the job (target `dev`, development mode). |
| Upload to a Unity Catalog volume with the Files API (`databricks-sdk`) | **Works.** A managed volume was created with `w.volumes.create`, a file uploaded with `w.files.upload` (about 3 s), read back byte for byte and listed. |
| Trigger a job and wait through the Jobs API from a local shell | **Works.** `w.jobs.run_now(job_id).result()` returned `TERMINATED / SUCCESS` after 37 s (5 s setup, 28 s run); `w.jobs.get_run_output` returned the task's stdout. |
| The job reads files from the volume | **Works.** The task listed and read the uploaded file under `/Volumes/...` with plain Python file calls. |
| PyPI dependencies on serverless | **Works.** `duckdb>=1.1` declared in the environment spec installed as 2.0.1. |
| Permission to create the `axis` catalog | The user holds `CREATE_CATALOG` on the metastore (checked with `w.grants.get_effective`; nothing was created). |

## Runtime

| Serverless environment version | Spark | Python |
| --- | --- | --- |
| 2 | 4.2.0 | 3.11.10 |
| 3 | 4.2.0 | 3.12.3 |
| 4 | 4.2.0 | 3.12.3 |

The pipeline package requires Python 3.12, so the job must use **environment version 4**
(or 3); version 2 would refuse to install the wheel. PySpark is pinned to **4.2.x** to match
(design §8). Spark 4 needs Java 17 or 21: the parity tests run on Java 17 in CI and skip on
an unsupported local Java.

## What the trial run used

The bundle (kept out of the repo; the real one is task 4.3):

```yaml
bundle:
  name: axis-spike
targets:
  dev:
    mode: development
    default: true
resources:
  jobs:
    axis_spike:
      name: axis-spike
      tasks:
        - task_key: spark_version
          spark_python_task:
            python_file: ./spark_version.py
          environment_key: default
      environments:
        - environment_key: default
          spec:
            dependencies:
              - duckdb>=1.1
            environment_version: "4"
```

`spark_version.py` printed `spark.version`, the Python version, ran `SELECT 1 + 1`, tried
`import duckdb`, and listed and read the uploaded file in the volume.

## Left in the workspace

- Job `[dev] axis-spike` (bundle `axis-spike`, target `dev`). Remove with `databricks bundle destroy` from the bundle folder, or delete the job in the Jobs UI.
- Volume `workspace.default.axis_spike` holding one 38-byte test file. Delete it in Catalog Explorer, or with `w.volumes.delete("workspace.default.axis_spike")`.

Neither is used by the real pipeline, which uses catalog `axis` and volume `axis.bronze.raw` (task 4.3).

## Effect on the design

No change to the approach in design §9. Two details are now fixed: the job's environment
version (4) and the PySpark pin (4.2.x). Both are recorded in design §8 and §9.
