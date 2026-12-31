"""Audit tool contracts, permission boundaries and error handling."""

import asyncio
import json

import httpx
import pytest
from fastmcp import Client, FastMCP

from astro_airflow_mcp.adapters import AirflowV2Adapter, NotFoundError
from astro_airflow_mcp.server import mcp
from astro_airflow_mcp.tool_policy import apply_tool_allowlist
from astro_airflow_mcp.tools.event_log import _get_event_log_impl, _get_event_logs_impl


@pytest.fixture
def get_adapter(mocker):
    """Mock adapter lookup so invalid requests can be checked before connecting."""
    return mocker.patch("astro_airflow_mcp.tools.event_log._get_adapter")


class TestGetEventLogs:
    """Tests for listing Airflow audit records."""

    @pytest.mark.parametrize(
        "filters",
        [
            {"dag_id": "sales"},
            {"dag_run_id": "manual__2026-01-01T10:00:00+00:00"},
            {"task_id": "load"},
            {"owner": "operator"},
            {"event": "ui.failed"},
            {"after": "2026-01-01T00:00:00Z"},
            {"before": "2026-01-01T01:02:03.123456+02:00"},
        ],
    )
    def test_single_filter_and_empty_page(self, get_adapter, filters):
        """Should forward each filter and return an empty page with pagination counts."""
        adapter = get_adapter.return_value
        adapter.list_event_logs.return_value = {"event_logs": [], "total_entries": 0}
        assert json.loads(_get_event_logs_impl(**filters)) == {
            "event_logs": [],
            "returned_count": 0,
            "total_event_logs": 0,
        }
        adapter.list_event_logs.assert_called_once_with(
            limit=100,
            offset=0,
            dag_id=filters.get("dag_id"),
            dag_run_id=filters.get("dag_run_id"),
            task_id=filters.get("task_id"),
            owner=filters.get("owner"),
            event=filters.get("event"),
            after=filters.get("after"),
            before=filters.get("before"),
        )

    @pytest.mark.parametrize(
        "filters",
        [
            {"limit": 0},
            {"limit": 101},
            {"offset": -1},
            {"owner": "  "},
            {"event": ""},
            {"after": "2026-01-01T00:00:00"},
            {"before": "yesterday"},
            {"after": "2026-01-01T00:00:00Z", "before": "2026-01-01T01:00:00+01:00"},
            {"after": "2026-01-01T10:00:00Z", "before": "2026-01-01T11:00:00+02:00"},
        ],
    )
    def test_invalid_filters(self, get_adapter, filters):
        """Should reject invalid filters and pagination before contacting Airflow."""
        assert json.loads(_get_event_logs_impl(**filters))["error_type"] == "ValueError"
        get_adapter.assert_not_called()

    def test_list_response(self, get_adapter):
        """Should return only common fields and omit sensitive request metadata."""
        adapter = get_adapter.return_value
        record = {
            "event_log_id": 1,
            "when": "2026-03-01T10:00:00Z",
            "event": "patch_task_instance",
            "logical_date": "2026-01-01T00:00:00Z",
            "map_index": 0,
            "extra": "sensitive metadata",
            "private": "hidden",
        }
        adapter.list_event_logs.return_value = {"event_logs": [record], "total_entries": 3}
        item = {
            "event_log_id": 1,
            "when": record["when"],
            "event": record["event"],
            "logical_date": record["logical_date"],
            "map_index": 0,
            "try_number": None,
            "owner": None,
            "dag_id": None,
            "task_id": None,
            "run_id": None,
        }

        result = json.loads(
            _get_event_logs_impl(dag_run_id="manual__a+b", owner="operator", limit=1)
        )
        assert result == {
            "total_event_logs": 3,
            "returned_count": 1,
            "event_logs": [item],
        }
        filters = adapter.list_event_logs.call_args.kwargs
        assert filters["dag_run_id"] == "manual__a+b"
        assert filters["owner"] == "operator"
        assert filters["limit"] == 1

    def test_version_error(self, get_adapter):
        """Should explain the minimum version for audit log queries."""
        get_adapter.return_value = AirflowV2Adapter("http://localhost", "2.8.4")
        error = json.loads(_get_event_logs_impl())
        assert "2.8.4" in error["error"]
        assert "2.9.0" in error["error"]
        assert not error["retryable"]


class TestGetEventLog:
    """Tests for retrieving a single audit record."""

    def test_ordinary_failure(self, get_adapter):
        """Should report a lifecycle failure without inferring a manual state change."""
        get_adapter.return_value.get_event_log.return_value = {
            "event_log_id": 2,
            "when": "2026-01-01T00:00:00Z",
            "event": "failed",
        }
        result = json.loads(_get_event_log_impl(2))
        assert result["event"] == "failed"
        assert result["owner"] is None
        assert result["extra"] is None

    @pytest.mark.parametrize("extra", [None, "plain text"])
    def test_optional_fields(self, get_adapter, extra):
        """Should preserve unmapped task indices and optional request metadata."""
        get_adapter.return_value.get_event_log.return_value = {
            "event_log_id": 1,
            "when": "2026-01-01T00:00:00Z",
            "event": "failed",
            "map_index": -1,
            "extra": extra,
        }
        result = json.loads(_get_event_log_impl(1))
        assert result["map_index"] == -1
        assert result["event"] == "failed"
        assert result["extra"] == extra

    def test_detail_response(self, get_adapter):
        """Should include the original request metadata and omit unknown fields."""
        record = {
            "event_log_id": 42,
            "when": "2026-03-01T10:00:00Z",
            "event": "api.patch_task_instance",
            "owner": "operator",
            "dag_id": "sales",
            "run_id": "manual__a+b",
            "task_id": "load",
            "logical_date": "2026-01-01T00:00:00Z",
            "map_index": 0,
            "try_number": 1,
            "extra": '{"new_state":"failed","dry_run":false}',
        }
        get_adapter.return_value.get_event_log.return_value = {**record, "private": "hidden"}
        assert json.loads(_get_event_log_impl(42)) == record

    def test_invalid_id(self, get_adapter):
        """Should reject a nonpositive event log ID before contacting Airflow."""
        assert json.loads(_get_event_log_impl(0))["error_type"] == "ValueError"
        get_adapter.assert_not_called()

    def test_bad_response_is_not_echoed(self, get_adapter):
        """Should keep unexpected upstream response data out of the error message."""
        get_adapter.return_value.get_event_log.side_effect = ValueError("private data")
        result = _get_event_log_impl(1)
        assert "error" in json.loads(result)
        assert "private data" not in result


class TestEventLogErrors:
    """Tests for audit log API errors."""

    def test_adapter_initialization_failure(self, get_adapter):
        """Should explain failed version probes without exposing connection details."""
        get_adapter.side_effect = RuntimeError("Failed to detect version at private URL: HTTP 403")
        page = json.loads(_get_event_logs_impl())
        detail = json.loads(_get_event_log_impl(42))
        for error in (page, detail):
            assert error["error_type"] == "RuntimeError"
            assert "API URL" in error["hint"]
            assert "credentials" in error["hint"]
            assert "private URL" not in str(error)
            assert not error["retryable"]
        assert detail["event_log_id"] == 42

    @pytest.mark.parametrize(
        ("status", "hint"),
        [
            (400, "invalid"),
            (422, "invalid"),
            (401, "credentials"),
            (403, "permission"),
            (500, "server error"),
        ],
    )
    def test_http_errors(self, get_adapter, status, hint):
        """Should explain HTTP failures without returning private request or response data."""
        response = httpx.Response(
            status, request=httpx.Request("GET", "http://localhost/eventLogs"), text="private data"
        )
        get_adapter.return_value.list_event_logs.side_effect = httpx.HTTPStatusError(
            "private data", request=response.request, response=response
        )
        result = json.loads(_get_event_logs_impl())
        assert hint in result["hint"]
        assert "private data" not in str(result)

    def test_missing_endpoint_and_record(self, get_adapter):
        """Should distinguish a missing endpoint from a missing audit record."""
        adapter = get_adapter.return_value
        adapter.list_event_logs.side_effect = NotFoundError("eventLogs")
        adapter.get_event_log.side_effect = NotFoundError("eventLogs/42")
        assert "endpoint" in json.loads(_get_event_logs_impl())["hint"]
        error = json.loads(_get_event_log_impl(42))
        assert error["event_log_id"] == 42
        assert "get_event_logs" in error["hint"]


class TestEventLogPermissions:
    """Tests for read-only mode and tool selection."""

    @pytest.mark.parametrize(
        "allowed", ["get_event_logs,get_event_log", "get_event_logs", "get_event_log", "list_dags"]
    )
    def test_read_only_and_allowlist(self, get_adapter, monkeypatch, allowed):
        """Should allow read-only access only to tools selected by the allowlist."""
        monkeypatch.setenv("AF_READ_ONLY", "true")
        adapter = get_adapter.return_value
        adapter.list_event_logs.return_value = {"event_logs": [], "total_entries": 0}
        adapter.get_event_log.return_value = {
            "event_log_id": 1,
            "when": "2026-03-01T10:00:00Z",
            "event": "patch_task_instance",
        }

        async def run():
            # Reuse the registered tools without changing policy on the shared server.
            server = FastMCP("Audit test")
            calls = {
                "get_event_logs": {"dag_run_id": "manual__a+b", "owner": "operator", "limit": 1},
                "get_event_log": {"event_log_id": 1},
            }
            for name in [*calls, "list_dags"]:
                server.add_tool(await mcp.get_tool(name))
            await apply_tool_allowlist(server, allowed)
            async with Client(server) as client:
                tools = {tool.name: tool for tool in await client.list_tools()}
                assert set(tools) == set(allowed.split(","))
                for name, args in calls.items():
                    get_adapter.reset_mock()
                    result = await client.call_tool(name, args, raise_on_error=False)
                    if name not in tools:
                        assert result.is_error
                        get_adapter.assert_not_called()
                        continue
                    assert tools[name].annotations.readOnlyHint
                    assert not result.is_error
                    assert "error" not in json.loads(result.content[0].text)
                    if name == "get_event_logs":
                        adapter.list_event_logs.assert_called_once()
                    else:
                        adapter.get_event_log.assert_called_once_with(1)

        asyncio.run(run())
