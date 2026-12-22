"""Polling deadlines for the CLI and MCP trigger-and-wait entry points."""

import json

import pytest
from typer.testing import CliRunner

from astro_airflow_mcp.cli.main import app
from astro_airflow_mcp.tools import dag_run


@pytest.fixture(params=["cli", "mcp"])
def trigger_wait(request, mocker):
    """Advance a simulated clock during sleeps and status requests."""
    now = 0.0

    def advance(seconds):
        nonlocal now
        now += seconds

    mocker.patch("time.time", side_effect=lambda: now)
    mocker.patch("time.monotonic", side_effect=lambda: now)
    mocker.patch("time.sleep", side_effect=advance)
    adapter = mocker.Mock()
    adapter.get_dag.return_value = {"is_paused": False}
    adapter.trigger_dag_run.return_value = {"dag_run_id": "run", "state": "queued"}
    mocker.patch("astro_airflow_mcp.cli.main.init_context")
    mocker.patch("astro_airflow_mcp.cli.runs.get_adapter", return_value=adapter)
    mocker.patch.object(dag_run, "_get_adapter", return_value=adapter)

    def invoke(timeout, responses):
        def poll(*args, **kwargs):
            delay, state = next(statuses)
            advance(delay)
            return {"state": state}

        statuses = iter(responses)
        adapter.get_dag_run.side_effect = poll
        if request.param == "cli":
            args = [
                "runs",
                "trigger-wait",
                "dag",
                "--timeout",
                str(timeout),
                "--poll-interval",
                "2",
            ]
            result = CliRunner().invoke(app, args)
            assert result.exit_code == 0, result.output
            return json.loads(result.output)
        tool = dag_run.trigger_dag_and_wait
        return json.loads(getattr(tool, "fn", tool)("dag", timeout=timeout))

    return invoke, adapter


@pytest.mark.parametrize("timeout", [0, 1, 2])
def test_no_poll_at_or_after_deadline(trigger_wait, timeout):
    invoke, adapter = trigger_wait
    result = invoke(timeout, [(0, "success")])
    assert result["timed_out"] is True
    assert result["elapsed_seconds"] == timeout
    assert result["state"] == "queued"
    adapter.get_dag_run.assert_not_called()


def test_last_sleep_only_uses_remaining_time(trigger_wait):
    invoke, adapter = trigger_wait
    result = invoke(3, [(0.5, "running"), (0, "success")])
    assert result["timed_out"] is True
    assert result["elapsed_seconds"] == 3
    assert result["state"] == "running"
    adapter.get_dag_run.assert_called_once()


def test_late_response_cannot_turn_timeout_into_success(trigger_wait):
    invoke, adapter = trigger_wait
    result = invoke(3, [(1.5, "success")])
    assert result["timed_out"] is True
    assert result["elapsed_seconds"] == 3.5
    adapter.get_dag_run.assert_called_once()


def test_completion_before_deadline(trigger_wait):
    invoke, adapter = trigger_wait
    result = invoke(5, [(0, "running"), (0.5, "success")])
    assert result == {"dag_run": {"state": "success"}, "timed_out": False, "elapsed_seconds": 4.5}
    assert adapter.get_dag_run.call_count == 2
