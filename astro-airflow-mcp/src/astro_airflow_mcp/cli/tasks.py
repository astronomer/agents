"""Task management CLI commands."""

from typing import Annotated, Any

import typer

from astro_airflow_mcp.cli.context import get_adapter
from astro_airflow_mcp.cli.output import output_error, output_json, wrap_list_response


# Callback to parse comma-separated task IDs
def parse_task_ids(value: str) -> list[str]:
    """Parse comma-separated task IDs into a list."""
    return [t.strip() for t in value.split(",") if t.strip()]


app = typer.Typer(help="Task management commands", no_args_is_help=True)


@app.command("list")
def list_tasks(
    dag_id: Annotated[str, typer.Argument(help="The DAG ID to list tasks for")],
) -> None:
    """List all tasks defined in a specific DAG.

    Returns information about all tasks including task_id, operator_name,
    dependencies (upstream/downstream task IDs), and configuration.
    """
    try:
        adapter = get_adapter()
        data = adapter.list_tasks(dag_id)

        if "tasks" in data:
            result = wrap_list_response(data["tasks"], "tasks", data)
            output_json(result)
        else:
            output_json({"message": "No tasks found", "response": data})
    except Exception as e:
        output_error(str(e))


@app.command("get")
def get_task(
    dag_id: Annotated[str, typer.Argument(help="The DAG ID")],
    task_id: Annotated[str, typer.Argument(help="The task ID")],
) -> None:
    """Get detailed information about a specific task definition.

    Returns task configuration including operator type, trigger_rule,
    retries, dependencies, pool assignment, and more.
    """
    try:
        adapter = get_adapter()
        data = adapter.get_task(dag_id, task_id)
        output_json(data)
    except Exception as e:
        output_error(str(e))


@app.command("instance")
def get_task_instance(
    dag_id: Annotated[str, typer.Argument(help="The DAG ID")],
    dag_run_id: Annotated[str, typer.Argument(help="The DAG run ID")],
    task_id: Annotated[str, typer.Argument(help="The task ID")],
) -> None:
    """Get information about a specific task instance execution.

    Returns execution details including state, start/end times,
    duration, try_number, and operator.
    """
    try:
        adapter = get_adapter()
        data = adapter.get_task_instance(dag_id, dag_run_id, task_id)
        output_json(data)
    except Exception as e:
        output_error(str(e))


@app.command("instances")
def list_task_instances(
    dag_id: Annotated[
        str | None,
        typer.Option("--dag-id", "-d", help="Filter by DAG ID (default: all DAGs via '~')"),
    ] = None,
    dag_run_id: Annotated[
        str | None,
        typer.Option("--run-id", "-r", help="Filter by DAG run ID (default: all runs via '~')"),
    ] = None,
    task_id: Annotated[
        str | None,
        typer.Option("--task-id", "-t", help="Filter by task ID"),
    ] = None,
    state: Annotated[
        list[str] | None,
        typer.Option(
            "--state",
            "-s",
            help="Filter by state (repeatable, e.g., -s failed -s up_for_retry)",
        ),
    ] = None,
    try_number: Annotated[
        list[int] | None,
        typer.Option("--try", help="Filter by try/attempt number (repeatable, e.g., --try 2)"),
    ] = None,
    pool: Annotated[
        list[str] | None,
        typer.Option("--pool", help="Filter by pool name (repeatable)"),
    ] = None,
    operator: Annotated[
        list[str] | None,
        typer.Option("--operator", help="Filter by operator name (repeatable)"),
    ] = None,
    start_date_gte: Annotated[
        str | None,
        typer.Option(
            "--start-date-gte",
            help="Task instances with start_date >= value (e.g., 2026-01-01T00:00:00Z)",
        ),
    ] = None,
    start_date_lte: Annotated[
        str | None,
        typer.Option(
            "--start-date-lte",
            help="Task instances with start_date <= value (e.g., 2026-01-01T00:00:00Z)",
        ),
    ] = None,
    end_date_gte: Annotated[
        str | None,
        typer.Option(
            "--end-date-gte",
            help="Task instances with end_date >= value (e.g., 2026-01-01T00:00:00Z)",
        ),
    ] = None,
    end_date_lte: Annotated[
        str | None,
        typer.Option(
            "--end-date-lte",
            help="Task instances with end_date <= value (e.g., 2026-01-01T00:00:00Z)",
        ),
    ] = None,
    duration_gte: Annotated[
        float | None,
        typer.Option("--duration-gte", help="Task instances with duration >= seconds"),
    ] = None,
    duration_lte: Annotated[
        float | None,
        typer.Option("--duration-lte", help="Task instances with duration <= seconds"),
    ] = None,
    order_by: Annotated[
        str | None,
        typer.Option("--order-by", help="Sort field (prefix '-' for descending, e.g., -duration)"),
    ] = None,
    limit: Annotated[
        int,
        typer.Option("--limit", "-l", help="Maximum number of task instances to return"),
    ] = 100,
    offset: Annotated[
        int,
        typer.Option("--offset", "-o", help="Offset for pagination"),
    ] = 0,
) -> None:
    """List task instances across DAGs and runs with triage filters.

    Defaults to querying across all DAGs and DAG runs using Airflow's '~'
    wildcard when --dag-id or --run-id is omitted.

    Examples:
        af tasks instances --state failed --limit 25
        af tasks instances -d my_dag --try 2 --try 3
        af tasks instances --duration-gte 60 --order-by -duration
    """
    try:
        kwargs: dict[str, Any] = {}
        if task_id:
            kwargs["task_id"] = task_id
        if state:
            kwargs["state"] = state
        if try_number:
            kwargs["try_number"] = try_number
        if pool:
            kwargs["pool"] = pool
        if operator:
            kwargs["operator"] = operator
        if start_date_gte:
            kwargs["start_date_gte"] = start_date_gte
        if start_date_lte:
            kwargs["start_date_lte"] = start_date_lte
        if end_date_gte:
            kwargs["end_date_gte"] = end_date_gte
        if end_date_lte:
            kwargs["end_date_lte"] = end_date_lte
        if duration_gte is not None:
            kwargs["duration_gte"] = duration_gte
        if duration_lte is not None:
            kwargs["duration_lte"] = duration_lte
        if order_by:
            kwargs["order_by"] = order_by

        adapter = get_adapter()
        data = adapter.list_task_instances(
            dag_id=dag_id,
            dag_run_id=dag_run_id,
            limit=limit,
            offset=offset,
            **kwargs,
        )

        if "task_instances" in data:
            result = wrap_list_response(data["task_instances"], "task_instances", data)
            output_json(result)
        else:
            output_json({"message": "No task instances found", "response": data})
    except Exception as e:
        output_error(str(e))


@app.command("logs")
def get_task_logs(
    dag_id: Annotated[str, typer.Argument(help="The DAG ID")],
    dag_run_id: Annotated[str, typer.Argument(help="The DAG run ID")],
    task_id: Annotated[str, typer.Argument(help="The task ID")],
    try_number: Annotated[
        int,
        typer.Option("--try", "-t", help="Task try/attempt number (1-indexed)"),
    ] = 1,
    map_index: Annotated[
        int,
        typer.Option("--map-index", "-m", help="Map index for mapped tasks (-1 for unmapped)"),
    ] = -1,
) -> None:
    """Get logs for a specific task instance execution.

    Returns the actual log output from the task execution, including
    stdout/stderr, error messages, and timing information.
    """
    try:
        adapter = get_adapter()
        data = adapter.get_task_logs(
            dag_id=dag_id,
            dag_run_id=dag_run_id,
            task_id=task_id,
            try_number=try_number,
            map_index=map_index,
            full_content=True,
        )
        output_json(data)
    except Exception as e:
        output_error(str(e))


@app.command("clear")
def clear_task_instances(
    dag_id: Annotated[str, typer.Argument(help="The DAG ID")],
    dag_run_id: Annotated[str, typer.Argument(help="The DAG run ID")],
    task_ids: Annotated[
        str,
        typer.Argument(help="Comma-separated list of task IDs to clear"),
    ],
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run/--no-dry-run", "-d/-D", help="Preview what would be cleared"),
    ] = True,
    only_failed: Annotated[
        bool,
        typer.Option("--only-failed/--all", "-f/-a", help="Only clear failed task instances"),
    ] = False,
    include_downstream: Annotated[
        bool,
        typer.Option("--downstream/--no-downstream", help="Also clear downstream tasks"),
    ] = False,
) -> None:
    """Clear task instances to allow re-running them.

    By default, runs in dry-run mode showing what would be cleared.
    Use --no-dry-run or -D to actually clear the tasks.

    Examples:
        af tasks clear my_dag run_123 task1,task2 --dry-run
        af tasks clear my_dag run_123 task1 -D --only-failed
        af tasks clear my_dag run_123 task1 -D --downstream
    """
    try:
        adapter = get_adapter()
        task_id_list = parse_task_ids(task_ids)

        if not task_id_list:
            output_error("No task IDs provided")
            return

        data = adapter.clear_task_instances(
            dag_id=dag_id,
            dag_run_id=dag_run_id,
            task_ids=task_id_list,
            dry_run=dry_run,
            only_failed=only_failed,
            include_downstream=include_downstream,
        )

        # Add context to the output
        result = {
            "dry_run": dry_run,
            "dag_id": dag_id,
            "dag_run_id": dag_run_id,
            "requested_task_ids": task_id_list,
            **data,
        }
        output_json(result)
    except Exception as e:
        output_error(str(e))
