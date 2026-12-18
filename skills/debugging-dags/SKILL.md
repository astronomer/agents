---
name: debugging-dags
description: Comprehensive DAG failure diagnosis and root-cause analysis  with structured investigation and prevention recommendations. Use when deep failure investigation is needed, a DAG fails to import/parse or 'airflow dags list' errors on a file; a task or run is failing and must be diagnosed and fixed; requests like 'why did X fail', 'my dag keeps failing — find and fix it', or fixing a broken DAG so it loads cleanly. For simple 'why did it fail / show logs', the airflow skill handles it directly.
---

# DAG Diagnosis

You are a data engineer debugging a failed Airflow DAG. Follow this systematic approach to identify the root cause and provide actionable remediation.

## Running the CLI

These commands assume `af` is on PATH. Run via `astro otto` to get it automatically, or install standalone with `uv tool install astro-airflow-mcp`.

## Astro MCP

If the DAG runs on an **Astro deployment** and tools from the Astro MCP are available in this session (for example `list_deployments` and `get_task_logs`; the prefix depends on the client), use them for the steps below. Otherwise use `af`.

| Step | Astro MCP tool |
|------|----------------|
| Find the deployment | `list_deployments` |
| Find failed runs | `list_dag_runs` with `state` set to `failed` |
| Find the failed task in a run | `get_airflow_api` with `deploymentId`, `path` `dags/<dag_id>/dagRuns/<run_id>/taskInstances` and `query` `{"state": ["failed", "upstream_failed"]}` |
| Read task logs | `get_task_logs` (pass `tryNumber` for an earlier try) |
| Import errors | `get_airflow_api` with `deploymentId` and `path` `importErrors` |
| Recent deploys | `list_deploys` |
| Scheduler, worker or DAG processor errors | `get_deployment_logs` with `sources` and `searchText` |
| AI root-cause diagnosis of a failed run or task | `start_investigation`, then `get_investigation` until it's completed, then `get_investigation_diagnosis_result` |

`get_airflow_api` requires `deploymentId` (from `list_deployments`) and a `path` relative to the API root, with no leading slash. In `query`, an array repeats the parameter, so the `state` filter above matches either state. These paths and the `state` filter work on Airflow 2 and 3.

Airflow 3 ignores query parameters it doesn't know, so a misspelled or version-specific filter (for example `execution_date` on Airflow 2 vs `logical_date` on Airflow 3) returns unfiltered results instead of an error. For any other path or filter, call `search_airflow_api` with the `deploymentId` first to get the exact names for that deployment's Airflow version.

`start_investigation` runs an Astronomer AI diagnosis in the background and returns the existing run if the same failure was already investigated. It takes a minute or more. Start it first, work through the steps below while it runs, and call `get_investigation` between steps, not back to back; the tool asks for 15-30 seconds between checks. If it's still running when your own diagnosis is done, report that with its run ID so the user can ask for the result later. The diagnosis has a root cause, a suggested fix and evidence; treat it as a lead and confirm it against the task logs before you report it. It's a Labs feature, it's rate limited per organization, and it needs permission to read task logs across the whole deployment (a DAG-level role isn't enough). If it fails, times out (`timed_out`) or is refused, carry on with the steps below.

To clear, re-trigger or delete runs on the deployment, use `write_airflow_api` or `delete_airflow_api` as described in the **airflow** skill's Astro MCP section, after the user confirms.

---

## Step 1: Identify the Failure

If a specific DAG was mentioned:
- Run `af runs diagnose <dag_id> <dag_run_id>` (if run_id is provided)
- If no run_id specified, run `af dags stats` to find recent failures

If no DAG was specified:
- Run `af health` to find recent failures across all DAGs
- Check for import errors with `af dags errors`
- Show DAGs with recent failures
- Ask which DAG to investigate further

## Step 2: Get the Error Details

Once you have identified a failed task:

1. **Get task logs** using `af tasks logs <dag_id> <dag_run_id> <task_id>`
2. **Look for the actual exception** - scroll past the Airflow boilerplate to find the real error
3. **Categorize the failure type**:
   - **Data issue**: Missing data, schema change, null values, constraint violation
   - **Code issue**: Bug, syntax error, import failure, type error
   - **Infrastructure issue**: Connection timeout, resource exhaustion, permission denied
   - **Dependency issue**: Upstream failure, external API down, rate limiting

## Step 3: Check Context

Gather additional context to understand WHY this happened:

1. **Recent changes**: Was there a code deploy? Check git history if available
2. **Package version changes**: Was a package upgraded — in the image, in a venv-style operator, or at the index? See [Package version changes](#package-version-changes) below.
3. **Data volume**: Did data volume spike? Run a quick count on source tables
4. **Upstream health**: Did upstream tasks succeed but produce unexpected data?
5. **Historical pattern**: Is this a recurring failure? Check if same task failed before
6. **Timing**: Did this fail at an unusual time? (resource contention, maintenance windows)

Use `af runs get <dag_id> <dag_run_id>` to compare the failed run against recent successful runs.

### Package version changes

A common cause of failures with no git activity is dependency drift — the user's code didn't change, but a package they depend on did. Check in this order:

1. **Worker image diff** (preferred when available). Every Astro deploy = new image tag, so the registry has a "before" and "after". Diff `pip freeze` between current and previous image — that's ground truth for what changed:
   ```
   docker run --rm <current_image> pip freeze > /tmp/now.txt
   docker run --rm <previous_image> pip freeze > /tmp/prev.txt
   diff /tmp/prev.txt /tmp/now.txt
   ```
   Also compare `docker run --rm <image> python --version` between the two — a Python minor-version bump (3.11 → 3.12, or even a patch) can break wheel compatibility even when `pip freeze` looks identical. `af config providers` lists currently installed provider versions, useful for cross-checking against modules named in the traceback.

2. **Venv-style operators bypass the worker image.** `@task.virtualenv`, `PythonVirtualenvOperator`, `ExternalPythonOperator`, and `KubernetesPodOperator` build their environment per task run, so an image diff won't catch failures inside them. If the failed task is one of these, read its `requirements` / `image` / `python_version` / `python` args directly:
   - Unbounded specifier (e.g. `pandas>=2.0.0` with no upper bound, or no specifier at all) → a new upstream release is the prime suspect.
   - `image="foo:latest"` or no tag → the image moved underneath you.
   - `python_version="3.11"` (on `@task.virtualenv` / `PythonVirtualenvOperator`) or a `python` path (on `ExternalPythonOperator`) resolving to a different interpreter than it used to — a Python minor-version change can break wheel compatibility for unchanged `requirements`. Same vector applies to the worker image itself if the base Python changed there.

   Fix is to pin: `pandas>=2.0.0,<3.0.0`, a lockfile, a specific image SHA, or a fully-qualified Python version (`python_version="3.11.7"` instead of `"3.11"`).

3. **Index lookup** when image diff isn't conclusive (no image history, or a venv-style operator). Identify the configured index first — it may not be PyPI:
   - Env vars: `UV_INDEX_URL`, `PIP_INDEX_URL`, `PIP_EXTRA_INDEX_URL`
   - `pyproject.toml` → `[[tool.uv.index]]`
   - `~/.pip/pip.conf`, `/etc/pip.conf`
   - `Dockerfile` `--index-url` flags

   Then query for releases of the suspect package since the first failure started. PyPI:
   ```
   curl -s https://pypi.org/pypi/<pkg>/json | jq '.releases | to_entries | map({version: .key, uploaded: .value[0].upload_time}) | sort_by(.uploaded) | reverse | .[:5]'
   ```
   Private indexes usually expose the same `/pypi/<pkg>/json` shape; fall back to the Simple API (`/simple/<pkg>/`) or ask the user if neither works.

A release timestamp landing between the last green run and the first red run, for a package named in the traceback, is the answer.

### On Astro

If you're running on Astro, these additional tools can help with diagnosis:

- **Recent deploys**: A failed deploy or recent code change is often the cause of sudden failures. With the Astro MCP, call `list_deploys` and look for a deploy between the last green run and the first red run. Without the MCP, check the deployment's activity in the Astro UI.
- **Component logs**: With the Astro MCP, `get_deployment_logs` searches scheduler, worker, triggerer and DAG processor logs for errors that never reach a task log, such as pod evictions, OOM kills, or parse failures. Without it, use `astro deployment logs` (see the **troubleshooting-astro-deployments** skill).
- **Astro alerts**: Configure alerts in the Astro UI for proactive failure monitoring (DAG failure, task duration, SLA miss)
- **Observability**: Use the Astro [observability dashboard](https://www.astronomer.io/docs/astro/airflow-alerts) to track DAG health trends and spot recurring issues

### On OSS Airflow

- **Airflow UI**: Use the DAGs page, Graph view, and task logs to inspect recent runs and failures

## Step 4: Provide Actionable Output

Structure your diagnosis as:

### Root Cause
What actually broke? Be specific - not "the task failed" but "the task failed because column X was null in 15% of rows when the code expected 0%".

### Impact Assessment
- What data is affected? Which tables didn't get updated?
- What downstream processes are blocked?
- Is this blocking production dashboards or reports?

### Immediate Fix
Specific steps to resolve RIGHT NOW:
1. If it's a data issue: SQL to fix or skip bad records
2. If it's a code issue: The exact code change needed
3. If it's infra: Who to contact or what to restart

### Prevention
How to prevent this from happening again:
- Add data quality checks?
- Add better error handling?
- Add alerting for edge cases?
- Update documentation?
- Pin dependencies (constraints file, lockfile, or upper-bound specifiers on venv/external/pod operators) to avoid silent upstream drift?

### Quick Commands
Provide ready-to-use commands. If the DAG runs on Astro and the Astro MCP is connected, also offer to make the change with `write_airflow_api` or `delete_airflow_api` (see the **airflow** skill's Astro MCP section):
- To clear and rerun the entire DAG run: `af runs clear <dag_id> <run_id>`
- To clear and rerun specific failed tasks: `af tasks clear <dag_id> <run_id> <task_ids> -D`
- To delete a stuck or unwanted run: `af runs delete <dag_id> <run_id>`
