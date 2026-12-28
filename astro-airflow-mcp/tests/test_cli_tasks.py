"""Tests for `af tasks instances` CLI command and adapter `list_task_instances`."""

import json
from unittest.mock import MagicMock

import httpx
import pytest
from typer.testing import CliRunner

from astro_airflow_mcp.adapters import AirflowV2Adapter, AirflowV3Adapter
from astro_airflow_mcp.cli.main import app

runner = CliRunner()


class TestAdapterListTaskInstances:
    """Tests for AirflowV2Adapter and AirflowV3Adapter list_task_instances()."""

    @pytest.mark.parametrize(
        ("adapter_cls", "version", "prefix"),
        [
            (AirflowV2Adapter, "2.9.0", "/api/v1"),
            (AirflowV3Adapter, "3.1.0", "/api/v2"),
        ],
    )
    def test_defaults_to_cross_dag_wildcards(self, mocker, adapter_cls, version, prefix):
        """Omitting dag_id and dag_run_id queries dags/~/dagRuns/~/taskInstances."""
        captured_urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_urls.append(str(request.url))
            return httpx.Response(200, json={"task_instances": [], "total_entries": 0})

        transport = httpx.MockTransport(handler)
        real_client = httpx.Client
        mocker.patch(
            "httpx.Client",
            side_effect=lambda *a, **kw: real_client(*a, transport=transport, **kw),
        )

        adapter = adapter_cls("http://localhost:8080", version)
        data = adapter.list_task_instances()

        assert data == {"task_instances": [], "total_entries": 0}
        assert captured_urls == [
            f"http://localhost:8080{prefix}/dags/~/dagRuns/~/taskInstances?limit=100&offset=0"
        ]

    @pytest.mark.parametrize(
        ("adapter_cls", "version", "prefix"),
        [
            (AirflowV2Adapter, "2.9.0", "/api/v1"),
            (AirflowV3Adapter, "3.1.0", "/api/v2"),
        ],
    )
    def test_forwards_scoped_ids_and_repeated_filter_kwargs(
        self, mocker, adapter_cls, version, prefix
    ):
        """Explicit dag_id/dag_run_id and array/scalar filter kwargs serialize cleanly."""
        captured_urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured_urls.append(str(request.url))
            return httpx.Response(
                200,
                json={"task_instances": [{"task_id": "t1", "state": "failed"}], "total_entries": 1},
            )

        transport = httpx.MockTransport(handler)
        real_client = httpx.Client
        mocker.patch(
            "httpx.Client",
            side_effect=lambda *a, **kw: real_client(*a, transport=transport, **kw),
        )

        adapter = adapter_cls("http://localhost:8080", version)
        data = adapter.list_task_instances(
            dag_id="my_dag",
            dag_run_id="run_1",
            limit=25,
            offset=50,
            state=["failed", "up_for_retry"],
            try_number=[2, 3],
            duration_gte=0.0,
            order_by="-duration",
        )

        assert data["total_entries"] == 1
        assert captured_urls == [
            f"http://localhost:8080{prefix}/dags/my_dag/dagRuns/run_1/taskInstances"
            "?limit=25&offset=50&state=failed&state=up_for_retry"
            "&try_number=2&try_number=3&duration_gte=0.0&order_by=-duration"
        ]

    def test_v3_handles_not_found_gracefully(self, mocker):
        """AirflowV3Adapter returns structured not-found metadata on 404."""
        transport = httpx.MockTransport(lambda _req: httpx.Response(404))
        real_client = httpx.Client
        mocker.patch(
            "httpx.Client",
            side_effect=lambda *a, **kw: real_client(*a, transport=transport, **kw),
        )

        adapter = AirflowV3Adapter("http://localhost:8080", "3.1.0")
        result = adapter.list_task_instances(dag_id="missing_dag")

        assert result["available"] is False


class TestTasksInstancesCommand:
    """Tests for `af tasks instances` CLI command."""

    def test_defaults_cross_dag_wildcard(self, mocker):
        """Calling `af tasks instances` with no options lists across all DAGs and runs."""
        mock_adapter = MagicMock()
        mock_adapter.list_task_instances.return_value = {
            "task_instances": [
                {"dag_id": "dag_a", "dag_run_id": "run_1", "task_id": "t1", "state": "failed"}
            ],
            "total_entries": 1,
        }
        mocker.patch("astro_airflow_mcp.cli.tasks.get_adapter", return_value=mock_adapter)

        result = runner.invoke(app, ["tasks", "instances"])

        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["total_task_instances"] == 1
        assert payload["returned_count"] == 1
        assert payload["task_instances"][0]["task_id"] == "t1"
        mock_adapter.list_task_instances.assert_called_once_with(
            dag_id=None,
            dag_run_id=None,
            limit=100,
            offset=0,
        )

    def test_forwards_all_triage_filters(self, mocker):
        """All triage flags (including repeatable flags and 0.0 durations) are forwarded."""
        mock_adapter = MagicMock()
        mock_adapter.list_task_instances.return_value = {
            "task_instances": [],
            "total_entries": 0,
        }
        mocker.patch("astro_airflow_mcp.cli.tasks.get_adapter", return_value=mock_adapter)

        result = runner.invoke(
            app,
            [
                "tasks",
                "instances",
                "-d",
                "etl_dag",
                "-r",
                "run_42",
                "-t",
                "load_step",
                "-s",
                "failed",
                "-s",
                "up_for_retry",
                "--try",
                "2",
                "--try",
                "3",
                "--pool",
                "default_pool",
                "--pool",
                "gpu_pool",
                "--operator",
                "PythonOperator",
                "--start-date-gte",
                "2026-06-01T00:00:00Z",
                "--start-date-lte",
                "2026-06-02T00:00:00Z",
                "--end-date-gte",
                "2026-06-01T01:00:00Z",
                "--end-date-lte",
                "2026-06-02T01:00:00Z",
                "--duration-gte",
                "0.0",
                "--duration-lte",
                "120.5",
                "--order-by",
                "-duration",
                "-l",
                "25",
                "-o",
                "10",
            ],
        )

        assert result.exit_code == 0, result.output
        mock_adapter.list_task_instances.assert_called_once_with(
            dag_id="etl_dag",
            dag_run_id="run_42",
            limit=25,
            offset=10,
            task_id="load_step",
            state=["failed", "up_for_retry"],
            try_number=[2, 3],
            pool=["default_pool", "gpu_pool"],
            operator=["PythonOperator"],
            start_date_gte="2026-06-01T00:00:00Z",
            start_date_lte="2026-06-02T00:00:00Z",
            end_date_gte="2026-06-01T01:00:00Z",
            end_date_lte="2026-06-02T01:00:00Z",
            duration_gte=0.0,
            duration_lte=120.5,
            order_by="-duration",
        )

    def test_handles_non_standard_response(self, mocker):
        """Falls back cleanly when adapter response has no task_instances key."""
        mock_adapter = MagicMock()
        mock_adapter.list_task_instances.return_value = {"available": False}
        mocker.patch("astro_airflow_mcp.cli.tasks.get_adapter", return_value=mock_adapter)

        result = runner.invoke(app, ["tasks", "instances"])

        assert result.exit_code == 0
        payload = json.loads(result.output)
        assert payload["message"] == "No task instances found"
        assert payload["response"] == {"available": False}

    def test_surfaces_adapter_error(self, mocker):
        """Adapter errors exit non-zero with structured error JSON."""
        mock_adapter = MagicMock()
        mock_adapter.list_task_instances.side_effect = RuntimeError("API failure")
        mocker.patch("astro_airflow_mcp.cli.tasks.get_adapter", return_value=mock_adapter)

        result = runner.invoke(app, ["tasks", "instances"])

        assert result.exit_code == 1
        assert "API failure" in result.output
