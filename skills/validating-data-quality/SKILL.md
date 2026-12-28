---
name: validating-data-quality
description: Design and wire enforceable data quality checks into Apache Airflow DAGs. Use when the user asks to add data quality checks, validate tables produced by a pipeline, enforce null/uniqueness/row-count/freshness/range/referential-integrity assertions, or gate downstream DAG tasks on table quality. For one-off exploratory table statistics use profiling-tables; for ad-hoc freshness checks use checking-freshness.
---

# Data Quality Validation Skill

Inspect a target table, propose concrete pass/fail assertions, and wire enforceable data quality gates into an Apache Airflow DAG.

> **Cross-references**: Use `profiling-tables` for exploratory statistics, `checking-freshness` for ad-hoc freshness checks, `analyzing-data` to run warehouse SQL during discovery, `airflow` for `af config` / `af registry` commands, and `testing-dags` to validate and run the updated DAG.

---

## Workflow Overview

```
1. INSPECT   -> Inspect target table schema/sample data & Airflow environment
2. PROPOSE   -> Recommend concrete check rules & thresholds (get user approval)
3. DISCOVER  -> Look up current SQL check operator signatures via `af registry`
4. IMPLEMENT -> Wire quality check tasks into the DAG downstream of the load
5. VALIDATE  -> Verify import errors, warnings, and test run (via `testing-dags`)
```

---

## Step 1 — Inspect the Target Table and Airflow Environment

### Inspect the Table

Before proposing checks, inspect the table's schema, row volume, null rates, key uniqueness, and timestamp columns using your warehouse connection (via `analyzing-data` / `run_sql`, or `profiling-tables` for a full profile):

- **Columns & types**: Query `INFORMATION_SCHEMA.COLUMNS` (or warehouse metadata) to identify primary keys, foreign keys, timestamps, and nullable vs. required fields.
- **Volume & distribution**: Check row count, distinct counts on key columns, min/max bounds on numeric/date columns, and top categorical values so proposed thresholds reflect real data.
- **Partition / incremental column**: Identify the date or load-timestamp column so checks can be scoped to the current logical interval instead of scanning full history on every run.

### Check the Airflow Environment

Verify what Airflow version, connections, and providers are installed rather than assuming them:

```bash
af config version
af config connections
af config providers | jq '.providers[] | select(.package_name | test("sql|expect|soda|dbt")) | {package_name, version}'
```

Default to native SQL check operators from `apache-airflow-providers-common-sql` (zero external DQ infrastructure). Only propose third-party frameworks (e.g., Great Expectations) if the user asks for them or already has the provider installed.

---

## Step 2 — Choose Check Capabilities and Propose Rules

Map the table's failure modes to enforceable check categories:

| Quality dimension | Typical assertion | Operator (verify in Step 3) |
|---|---|---|
| Column completeness, uniqueness, min/max, distinct count | `null_check == 0`, `unique_check == 0`, numeric/date bounds | `SQLColumnCheckOperator` |
| Table-level row count, cross-column invariants, freshness, referential integrity | `COUNT(*) >= threshold`, `end_at >= start_at`, zero orphan keys | `SQLTableCheckOperator` |
| Custom boolean SQL assertion | Single query returning truthy row | `SQLCheckOperator` |
| Exact or tolerance-bounded metric match | Query result equals expected value within tolerance | `SQLValueCheckOperator` |
| Metric within `[min, max]` bounds | Query result between lower and upper thresholds | `SQLThresholdCheckOperator` |
| Historical rolling-window drift | Current metric ratio vs. lookback window | `SQLIntervalCheckOperator` |

This is the only place operator class names are listed as a decision table. Fetch current constructor signatures in Step 3 before writing code.

**Before editing any DAG, present a short validation plan for user approval:**
1. Target table(s) and `conn_id`
2. Exact checks and thresholds (citing observed values from Step 1)
3. Scope (full table vs. partition/incremental filter such as `ds`)
4. Failure policy: **hard gate** (fail task, block downstream tasks) vs. **soft alert** (notify via callback/notifier without blocking)

---

## Step 3 — Discover Live Signatures via the Airflow Registry

Always check the installed provider version and fetch live constructor parameters before writing code (see the `airflow` skill for the full `af registry` reference):

```bash
# Discover SQL check modules in the common-sql provider
af registry modules common-sql \
  | jq '.modules[] | select(.import_path | test("sql")) | {name, type, import_path, short_description, docs_url}'

# Inspect constructor signatures (name, type, default, required, description)
af registry parameters common-sql \
  | jq '.classes | to_entries[] | select(.key | test("CheckOperator$")) | {fqn: .key, parameters: .value.parameters}'

# Pin to the exact installed provider version
af config providers \
  | jq -r '.providers[] | select(.package_name == "apache-airflow-providers-common-sql") | .version'
# then: af registry parameters common-sql --version <VERSION>
```

If the user requested another DQ provider (e.g., Great Expectations), discover it the same way with `af registry providers` and `af registry parameters <provider>`. Prefer registry output over memorized kwargs.

---

## Step 4 — Canonical Example (SQL Quality Gate in a DAG)

Starting pattern for gating downstream consumers on column- and table-level SQL assertions. Verify `conn_id`, check dictionary keys, and partition kwargs against Step 3 before finalizing.

```python
from pendulum import datetime

from airflow.providers.common.sql.operators.sql import (
    SQLColumnCheckOperator,
    SQLTableCheckOperator,
)
from airflow.sdk import chain, dag, task


@dag(start_date=datetime(2025, 1, 1), schedule="@daily", catchup=False)
def orders_pipeline_with_dq():
    @task
    def load_orders():
        # Populates analytics.orders for {{ ds }}
        ...

    column_checks = SQLColumnCheckOperator(
        task_id="check_orders_columns",
        conn_id="warehouse_default",
        table="analytics.orders",
        partition_clause="order_date = '{{ ds }}'",
        column_mapping={
            "order_id": {"null_check": {"equal_to": 0}, "unique_check": {"equal_to": 0}},
            "amount_usd": {"min": {"geq_to": 0}},
        },
    )

    table_checks = SQLTableCheckOperator(
        task_id="check_orders_table",
        conn_id="warehouse_default",
        table="analytics.orders",
        partition_clause="order_date = '{{ ds }}'",
        checks={
            "row_count_nonzero": {"check_statement": "COUNT(*) > 0"},
            "valid_timestamps": {
                "check_statement": "SUM(CASE WHEN updated_at < created_at THEN 1 ELSE 0 END) = 0"
            },
            "no_orphan_customers": {
                "check_statement": (
                    "NOT EXISTS ("
                    "SELECT 1 FROM analytics.orders o "
                    "LEFT JOIN analytics.customers c ON o.customer_id = c.customer_id "
                    "WHERE o.order_date = '{{ ds }}' AND c.customer_id IS NULL)"
                )
            },
        },
    )

    @task
    def publish_downstream():
        # Runs only if all quality checks pass
        ...

    chain(load_orders(), [column_checks, table_checks], publish_downstream())


orders_pipeline_with_dq()
```

---

## Step 5 — Production Best Practices (Stable Across Versions)

- **Scope checks to the active partition**: Use partition filtering (e.g., `partition_clause` verified in Step 3) on large tables so daily runs stay fast and cheap.
- **Place checks between load and publish/consumers**: Wire check tasks directly after the table-writing task and upstream of downstream consumers or asset emission so bad data is quarantined before propagation.
- **Keep checks read-only and idempotent**: Quality tasks must never mutate data so clearing and retrying a failed check after fixing upstream data is always safe.
- **Separate hard gates from soft warnings**: Use blocking check tasks for schema/PK/null invariants; attach `on_failure_callback` or notifiers (and/or isolated non-blocking tasks) for advisory anomaly thresholds.
- **Avoid SQL injection in templated filters**: Only template trusted Airflow context macros (like `{{ ds }}`) or validated `Param` values into SQL statements.

---

## Step 6 — Validate and Test

After updating the DAG:

1. Check for parse errors and warnings with `af dags errors` and `af dags warnings` (verify `apache-airflow-providers-common-sql` is in `requirements.txt` if missing).
2. Follow the **testing-dags** skill to trigger a test run (with user consent) and inspect check task logs.
3. If a check fails, inspect the failed assertion details in task logs via **debugging-dags** before adjusting thresholds or fixing upstream SQL.

---

## Safety Checklist

- [ ] Target table inspected against live metadata/data before setting thresholds.
- [ ] Operator import paths and kwargs verified against `af registry parameters` for the installed provider version.
- [ ] `conn_id` exists in `af config connections` (or creation steps documented).
- [ ] Large tables use partition/incremental scoping rather than unbounded full-table scans.
- [ ] Check tasks sit downstream of the load task and upstream of downstream consumers.
- [ ] DAG passes `af dags errors` and `af dags warnings` with zero import errors.

## Related Skills

- **airflow** — `af config`, `af registry`, and `af dags` command reference.
- **profiling-tables** — Deep exploratory profiling before defining quality thresholds.
- **checking-freshness** — Ad-hoc table currency and staleness checks.
- **authoring-dags** — General Airflow DAG authoring patterns.
- **testing-dags** — Local validation, triggering, and iterative test cycles.
- **debugging-dags** — Diagnosing failed quality gate runs and upstream task errors.
