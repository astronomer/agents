"""Tests for Airflow API adapters."""

import pytest

from astro_airflow_mcp.adapter_manager import AdapterManager
from astro_airflow_mcp.adapters import (
    AirflowV2Adapter,
    AirflowV3Adapter,
    NotFoundError,
    create_adapter,
    detect_version,
)
from astro_airflow_mcp.auth import TokenManager


class TestNotFoundError:
    """Tests for NotFoundError exception."""

    def test_notfounderror_message(self):
        """Test NotFoundError includes endpoint in message."""
        error = NotFoundError("dagStats")
        assert error.endpoint == "dagStats"
        assert "dagStats" in str(error)


class TestAirflowV2Adapter:
    """Tests for AirflowV2Adapter."""

    def test_api_base_path(self):
        """Test V2 adapter uses /api/v1 path."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )
        assert adapter.api_base_path == "/api/v1"

    def test_constructor_normalizes_airflow_url(self):
        """A query string on the stored URL must not corrupt API URLs.
        Existing configs with ?orgId=… should keep working without re-discovery."""
        adapter = AirflowV2Adapter(
            "https://host.example.com/dep?orgId=org_abc",
            "2.9.0",
        )
        assert adapter.airflow_url == "https://host.example.com/dep"

    def test_setup_auth_with_token_getter(self):
        """Test auth setup with token getter."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
            token_getter=lambda: "test_token",
        )
        headers, auth = adapter._setup_auth()
        assert headers["Authorization"] == "Bearer test_token"
        assert auth is None

    def test_setup_auth_none(self):
        """Test auth setup with no token getter."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )
        headers, auth = adapter._setup_auth()
        assert headers == {}
        assert auth is None

    def test_setup_auth_token_getter_returns_none(self):
        """Test auth setup when token getter returns None."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
            token_getter=lambda: None,
        )
        headers, auth = adapter._setup_auth()
        assert headers == {}
        assert auth is None

    def test_setup_auth_handler_takes_precedence(self):
        """When auth_handler is set, it shadows token_getter and returns no headers."""
        import httpx

        class _Handler(httpx.Auth):
            def auth_flow(self, request):
                request.headers["Authorization"] = "Bearer from-handler"
                yield request

        handler = _Handler()
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
            token_getter=lambda: "ignored-token",
            auth_handler=handler,
        )
        headers, auth = adapter._setup_auth()
        assert headers == {}
        assert auth is handler

    def test_get_dag_stats_call_with_dag_ids(self, mocker):
        """Test V2 adapter calls dagStats endpoint correctly with specific dag_ids."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "dags": [
                {
                    "dag_id": "example_dag",
                    "stats": [{"state": "success", "count": 5}],
                }
            ],
            "total_entries": 1,
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.get_dag_stats(dag_ids=["example_dag"])

        assert result["total_entries"] == 1
        mock_client.get.assert_called_once()
        call_args = mock_client.get.call_args
        assert "/api/v1/dagStats" in call_args[0][0]
        assert call_args[1]["params"]["dag_ids"] == "example_dag"

    def test_get_dag_stats_call_without_dag_ids(self, mocker):
        """Test V2 adapter fetches all DAGs first when dag_ids not provided."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )

        # Mock list_dags response
        dags_response = mocker.Mock()
        dags_response.json.return_value = {
            "dags": [
                {"dag_id": "dag1"},
                {"dag_id": "dag2"},
            ],
            "total_entries": 2,
        }
        dags_response.status_code = 200
        dags_response.raise_for_status = mocker.Mock()

        # Mock dagStats response
        stats_response = mocker.Mock()
        stats_response.json.return_value = {
            "dags": [
                {"dag_id": "dag1", "stats": [{"state": "success", "count": 3}]},
                {"dag_id": "dag2", "stats": [{"state": "failed", "count": 1}]},
            ],
            "total_entries": 2,
        }
        stats_response.status_code = 200
        stats_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        # First call returns dags, second call returns stats
        mock_client.get.side_effect = [dags_response, stats_response]
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.get_dag_stats(dag_ids=None)

        assert result["total_entries"] == 2
        assert mock_client.get.call_count == 2

        # First call should be to list_dags
        first_call = mock_client.get.call_args_list[0]
        assert "/api/v1/dags" in first_call[0][0]

        # Second call should be to dagStats with all dag_ids
        second_call = mock_client.get.call_args_list[1]
        assert "/api/v1/dagStats" in second_call[0][0]
        assert second_call[1]["params"]["dag_ids"] == "dag1,dag2"

    def test_list_dags_call(self, mocker):
        """Test list_dags makes correct API call."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
            token_getter=lambda: "test_token",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {"dags": [], "total_entries": 0}
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.list_dags(limit=50, offset=0)

        assert result == {"dags": [], "total_entries": 0}
        mock_client.get.assert_called_once()
        call_args = mock_client.get.call_args
        assert "/api/v1/dags" in call_args[0][0]

    def test_list_assets_normalizes_field_names(self, mocker):
        """Test V2 adapter normalizes datasets to assets."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "datasets": [
                {
                    "id": 1,
                    "uri": "s3://bucket/path",
                    "consuming_dags": [{"dag_id": "consumer"}],
                }
            ],
            "total_entries": 1,
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.list_assets()

        # Check normalization
        assert "assets" in result
        assert "datasets" not in result
        assert result["assets"][0]["scheduled_dags"] == [{"dag_id": "consumer"}]
        assert "consuming_dags" not in result["assets"][0]

    def test_list_asset_events_normalizes_field_names(self, mocker):
        """Test V2 adapter normalizes dataset_events to asset_events."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "dataset_events": [
                {
                    "dataset_uri": "s3://bucket/path",
                    "source_dag_id": "producer_dag",
                    "source_run_id": "run_123",
                    "timestamp": "2024-01-01T00:00:00Z",
                }
            ],
            "total_entries": 1,
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.list_asset_events(source_dag_id="producer_dag")

        # Check normalization
        assert "asset_events" in result
        assert "dataset_events" not in result
        assert "uri" in result["asset_events"][0]
        assert "dataset_uri" not in result["asset_events"][0]
        assert result["asset_events"][0]["source_dag_id"] == "producer_dag"

        # Verify endpoint and params
        call_args = mock_client.get.call_args
        assert "/api/v1/datasets/events" in call_args[0][0]
        assert call_args[1]["params"]["source_dag_id"] == "producer_dag"

    def test_get_dag_run_upstream_asset_events_normalizes_field_names(self, mocker):
        """Test V2 adapter normalizes dataset_events to asset_events for upstream events."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "dataset_events": [
                {
                    "dataset_uri": "s3://bucket/input",
                    "source_dag_id": "upstream_dag",
                    "source_run_id": "upstream_run",
                }
            ],
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.get_dag_run_upstream_asset_events("consumer_dag", "run_123")

        # Check normalization
        assert "asset_events" in result
        assert "dataset_events" not in result
        assert "uri" in result["asset_events"][0]
        assert "dataset_uri" not in result["asset_events"][0]
        assert result["asset_events"][0]["source_dag_id"] == "upstream_dag"

        # Verify endpoint
        call_args = mock_client.get.call_args
        assert "/api/v1/dags/consumer_dag/dagRuns/run_123/upstreamDatasetEvents" in call_args[0][0]


class TestAirflowV3Adapter:
    """Tests for AirflowV3Adapter."""

    def test_api_base_path(self):
        """Test V3 adapter uses /api/v2 path."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )
        assert adapter.api_base_path == "/api/v2"

    def test_get_dag_stats_call(self, mocker):
        """Test V3 adapter calls dagStats endpoint."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {"dags": []}
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.get_dag_stats()

        assert result == {"dags": []}
        call_args = mock_client.get.call_args
        assert "/api/v2/dagStats" in call_args[0][0]

    def test_passthrough_params(self, mocker):
        """Test kwargs are passed through to API call."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {"dags": []}
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        # Pass additional filter params
        adapter.list_dags(limit=10, offset=0, tags=["production"], only_active=True)

        call_kwargs = mock_client.get.call_args[1]
        assert call_kwargs["params"]["tags"] == ["production"]
        assert call_kwargs["params"]["only_active"] is True

    def test_list_asset_events_normalizes_field_names(self, mocker):
        """Test V3 adapter normalizes asset_uri to uri."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "asset_events": [
                {
                    "asset_uri": "s3://bucket/path",
                    "source_dag_id": "producer_dag",
                    "source_run_id": "run_123",
                    "timestamp": "2024-01-01T00:00:00Z",
                }
            ],
            "total_entries": 1,
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.list_asset_events(
            source_dag_id="producer_dag",
            source_run_id="run_123",
        )

        # Check normalization
        assert "asset_events" in result
        assert "uri" in result["asset_events"][0]
        assert "asset_uri" not in result["asset_events"][0]
        assert result["asset_events"][0]["source_dag_id"] == "producer_dag"

        # Verify endpoint and params
        call_args = mock_client.get.call_args
        assert "/api/v2/assets/events" in call_args[0][0]
        assert call_args[1]["params"]["source_dag_id"] == "producer_dag"
        assert call_args[1]["params"]["source_run_id"] == "run_123"

    def test_get_dag_run_upstream_asset_events_normalizes_field_names(self, mocker):
        """Test V3 adapter normalizes asset_uri to uri for upstream events."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "asset_events": [
                {
                    "asset_uri": "s3://bucket/input",
                    "source_dag_id": "upstream_dag",
                    "source_run_id": "upstream_run",
                }
            ],
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.get_dag_run_upstream_asset_events("consumer_dag", "run_123")

        # Check normalization
        assert "asset_events" in result
        assert "uri" in result["asset_events"][0]
        assert "asset_uri" not in result["asset_events"][0]
        assert result["asset_events"][0]["source_dag_id"] == "upstream_dag"

        # Verify endpoint
        call_args = mock_client.get.call_args
        assert "/api/v2/dags/consumer_dag/dagRuns/run_123/upstreamAssetEvents" in call_args[0][0]


class TestVersionDetection:
    """Tests for version detection logic."""

    def test_detect_version_v3(self, mocker):
        """Test version detection for Airflow 3.x."""
        mock_response = mocker.Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"version": "3.0.0"}

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        major, full = detect_version("http://localhost:8080")

        assert major == 3
        assert full == "3.0.0"

    def test_detect_version_v2(self, mocker):
        """Test version detection for Airflow 2.x."""
        # First call to /api/v2/version fails (not Airflow 3)
        fail_response = mocker.Mock()
        fail_response.status_code = 404

        # Second call to /api/v1/version succeeds
        success_response = mocker.Mock()
        success_response.status_code = 200
        success_response.json.return_value = {"version": "2.9.0"}

        mock_client = mocker.Mock()
        mock_client.get.side_effect = [fail_response, success_response]
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        major, full = detect_version("http://localhost:8080")

        assert major == 2
        assert full == "2.9.0"

    def test_detect_version_with_token_getter(self, mocker):
        """Test version detection uses token getter for auth."""
        mock_response = mocker.Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"version": "3.0.0"}

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        major, full = detect_version(
            "http://localhost:8080",
            token_getter=lambda: "test_token",
        )

        assert major == 3
        assert full == "3.0.0"
        # Verify token was used in the request
        call_kwargs = mock_client.get.call_args[1]
        assert call_kwargs["headers"]["Authorization"] == "Bearer test_token"

    def test_detect_version_strips_query_string_from_base_url(self, mocker):
        """A stored URL with ?orgId=… (eg from Astro discovery) must not
        corrupt the probe path. See bug recreated against an Astro deployment
        where the saved URL had ?orgId=org_… appended."""
        mock_response = mocker.Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"version": "3.2.1"}

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        major, full = detect_version("https://host.example.com/dep?orgId=org_abc")

        assert (major, full) == (3, "3.2.1")
        called_url = mock_client.get.call_args[0][0]
        assert called_url == "https://host.example.com/dep/api/v2/version"

    def test_detect_version_failure_includes_probe_detail(self, mocker):
        """RuntimeError must surface the actual probe failure (status code or
        exception) so users don't get a black-box 'Failed to detect' error."""
        bad_v2 = mocker.Mock(status_code=404)
        bad_v1 = mocker.Mock(status_code=502)

        mock_client = mocker.Mock()
        mock_client.get.side_effect = [bad_v2, bad_v1]
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        with pytest.raises(RuntimeError) as exc_info:
            detect_version("http://localhost:8080")

        msg = str(exc_info.value)
        assert "/api/v2: HTTP 404" in msg
        assert "/api/v1: HTTP 502" in msg


class TestAdapterFactory:
    """Tests for adapter factory."""

    def test_create_adapter_v3(self, mocker):
        """Test factory creates V3 adapter for Airflow 3.x."""
        mocker.patch(
            "astro_airflow_mcp.adapters.detect_version",
            return_value=(3, "3.0.0"),
        )

        adapter = create_adapter("http://localhost:8080")

        assert isinstance(adapter, AirflowV3Adapter)
        assert adapter.version == "3.0.0"

    def test_create_adapter_v2(self, mocker):
        """Test factory creates V2 adapter for Airflow 2.x."""
        mocker.patch(
            "astro_airflow_mcp.adapters.detect_version",
            return_value=(2, "2.9.0"),
        )

        adapter = create_adapter("http://localhost:8080")

        assert isinstance(adapter, AirflowV2Adapter)
        assert adapter.version == "2.9.0"

    def test_create_adapter_with_token_getter(self, mocker):
        """Test factory passes token getter to adapter."""
        mocker.patch(
            "astro_airflow_mcp.adapters.detect_version",
            return_value=(3, "3.0.0"),
        )

        token_getter = lambda: "test_token"  # noqa: E731
        adapter = create_adapter("http://localhost:8080", token_getter=token_getter)

        assert isinstance(adapter, AirflowV3Adapter)
        assert adapter._token_getter is token_getter

    def test_create_adapter_unsupported_version(self, mocker):
        """Test factory raises error for unsupported version."""
        mocker.patch(
            "astro_airflow_mcp.adapters.detect_version",
            return_value=(1, "1.10.0"),
        )

        with pytest.raises(RuntimeError) as exc_info:
            create_adapter("http://localhost:8080")

        assert "Unsupported Airflow version" in str(exc_info.value)


class TestFeatureDetection:
    """Tests for runtime feature detection."""

    def test_v2_adapter_notfound_handling(self, mocker):
        """Test V2 adapter handles 404 gracefully for missing endpoints."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.6.0",
        )

        mock_response = mocker.Mock()
        mock_response.status_code = 404

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        # list_assets should handle 404 gracefully for old Airflow versions
        result = adapter.list_assets()

        assert result["available"] is False
        assert "alternative" in result

    def test_handle_not_found_method(self):
        """Test _handle_not_found returns structured response."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )

        result = adapter._handle_not_found("testEndpoint", alternative="Use alternative")

        assert result["available"] is False
        assert "testEndpoint" in result["note"]
        assert result["alternative"] == "Use alternative"


class TestPatchMethod:
    """Tests for _patch HTTP method."""

    def test_patch_method_v2(self, mocker):
        """Test V2 adapter _patch makes correct API call."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
            token_getter=lambda: "test_token",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {"dag_id": "test_dag", "is_paused": True}
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.patch.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter._patch("dags/test_dag", json_data={"is_paused": True})

        assert result["is_paused"] is True
        mock_client.patch.assert_called_once()
        call_args = mock_client.patch.call_args
        assert "/api/v1/dags/test_dag" in call_args[0][0]
        assert call_args[1]["json"] == {"is_paused": True}

    def test_patch_method_v3(self, mocker):
        """Test V3 adapter _patch makes correct API call."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
            token_getter=lambda: "test_token",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {"dag_id": "test_dag", "is_paused": False}
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.patch.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter._patch("dags/test_dag", json_data={"is_paused": False})

        assert result["is_paused"] is False
        mock_client.patch.assert_called_once()
        call_args = mock_client.patch.call_args
        assert "/api/v2/dags/test_dag" in call_args[0][0]

    def test_patch_method_handles_404(self, mocker):
        """Test _patch raises NotFoundError on 404."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )

        mock_response = mocker.Mock()
        mock_response.status_code = 404

        mock_client = mocker.Mock()
        mock_client.patch.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        with pytest.raises(NotFoundError) as exc_info:
            adapter._patch("dags/nonexistent_dag", json_data={"is_paused": True})

        assert "nonexistent_dag" in str(exc_info.value)


class TestPauseDag:
    """Tests for pause_dag and unpause_dag methods."""

    def test_pause_dag_v2(self, mocker):
        """Test V2 adapter pause_dag calls correct endpoint."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "dag_id": "example_dag",
            "is_paused": True,
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.patch.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.pause_dag("example_dag")

        assert result["is_paused"] is True
        call_args = mock_client.patch.call_args
        assert "/api/v1/dags/example_dag" in call_args[0][0]
        assert call_args[1]["json"] == {"is_paused": True}

    def test_unpause_dag_v2(self, mocker):
        """Test V2 adapter unpause_dag calls correct endpoint."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "dag_id": "example_dag",
            "is_paused": False,
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.patch.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.unpause_dag("example_dag")

        assert result["is_paused"] is False
        call_args = mock_client.patch.call_args
        assert "/api/v1/dags/example_dag" in call_args[0][0]
        assert call_args[1]["json"] == {"is_paused": False}

    def test_pause_dag_v3(self, mocker):
        """Test V3 adapter pause_dag calls correct endpoint."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "dag_id": "example_dag",
            "is_paused": True,
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.patch.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.pause_dag("example_dag")

        assert result["is_paused"] is True
        call_args = mock_client.patch.call_args
        assert "/api/v2/dags/example_dag" in call_args[0][0]

    def test_unpause_dag_v3(self, mocker):
        """Test V3 adapter unpause_dag calls correct endpoint."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "dag_id": "example_dag",
            "is_paused": False,
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.patch.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.unpause_dag("example_dag")

        assert result["is_paused"] is False
        call_args = mock_client.patch.call_args
        assert "/api/v2/dags/example_dag" in call_args[0][0]


class TestClearTaskInstances:
    """Tests for clear_task_instances method."""

    def test_clear_task_instances_v2(self, mocker):
        """Test V2 adapter clear_task_instances calls correct endpoint."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "task_instances": [
                {
                    "dag_id": "example_dag",
                    "dag_run_id": "manual__2024-01-01",
                    "task_id": "my_task",
                    "state": "cleared",
                }
            ]
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.clear_task_instances(
            dag_id="example_dag",
            dag_run_id="manual__2024-01-01",
            task_ids=["my_task"],
            dry_run=False,
        )

        assert "task_instances" in result
        assert result["task_instances"][0]["task_id"] == "my_task"
        call_args = mock_client.post.call_args
        assert "/api/v1/dags/example_dag/clearTaskInstances" in call_args[0][0]
        assert call_args[1]["json"]["task_ids"] == ["my_task"]
        assert call_args[1]["json"]["dag_run_id"] == "manual__2024-01-01"
        assert call_args[1]["json"]["dry_run"] is False

    def test_clear_task_instances_v2_dry_run(self, mocker):
        """Test V2 adapter clear_task_instances dry_run mode."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "task_instances": [
                {"task_id": "task1", "state": "failed"},
                {"task_id": "task2", "state": "success"},
            ]
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.clear_task_instances(
            dag_id="example_dag",
            dag_run_id="run_123",
            task_ids=["task1", "task2"],
            dry_run=True,
            only_failed=True,
        )

        assert len(result["task_instances"]) == 2
        call_args = mock_client.post.call_args
        assert call_args[1]["json"]["dry_run"] is True
        assert call_args[1]["json"]["only_failed"] is True

    def test_clear_task_instances_v2_handles_404(self, mocker):
        """Test V2 adapter handles 404 for clear_task_instances gracefully."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.0.0",  # Old version without clearTaskInstances
        )

        mock_response = mocker.Mock()
        mock_response.status_code = 404

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.clear_task_instances(
            dag_id="example_dag",
            dag_run_id="run_123",
            task_ids=["task1"],
        )

        assert result["available"] is False
        assert "alternative" in result
        assert "2.1" in result["alternative"]

    def test_clear_task_instances_v3(self, mocker):
        """Test V3 adapter clear_task_instances calls correct endpoint."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "task_instances": [
                {
                    "dag_id": "example_dag",
                    "dag_run_id": "manual__2024-01-01",
                    "task_id": "extract",
                    "state": "cleared",
                }
            ]
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.clear_task_instances(
            dag_id="example_dag",
            dag_run_id="manual__2024-01-01",
            task_ids=["extract"],
            include_downstream=True,
        )

        assert "task_instances" in result
        call_args = mock_client.post.call_args
        assert "/api/v2/dags/example_dag/clearTaskInstances" in call_args[0][0]
        assert call_args[1]["json"]["include_downstream"] is True

    def test_clear_task_instances_v3_handles_404(self, mocker):
        """Test V3 adapter handles 404 for clear_task_instances gracefully."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )

        mock_response = mocker.Mock()
        mock_response.status_code = 404

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.clear_task_instances(
            dag_id="nonexistent_dag",
            dag_run_id="run_123",
            task_ids=["task1"],
        )

        assert result["available"] is False
        assert "alternative" in result


class TestDeleteDagRun:
    """Tests for delete_dag_run method."""

    def test_delete_dag_run_v2(self, mocker):
        """Test V2 adapter delete_dag_run calls correct endpoint."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
            token_getter=lambda: "test_token",
        )

        mock_response = mocker.Mock()
        mock_response.status_code = 204
        mock_response.text = ""
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.delete.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.delete_dag_run("example_dag", "manual__2024-01-01")

        assert result == {}
        mock_client.delete.assert_called_once()
        call_args = mock_client.delete.call_args
        assert "/api/v1/dags/example_dag/dagRuns/manual__2024-01-01" in call_args[0][0]

    def test_delete_dag_run_v3(self, mocker):
        """Test V3 adapter delete_dag_run calls correct endpoint."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
            token_getter=lambda: "test_token",
        )

        mock_response = mocker.Mock()
        mock_response.status_code = 204
        mock_response.text = ""
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.delete.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.delete_dag_run("example_dag", "manual__2024-01-01")

        assert result == {}
        mock_client.delete.assert_called_once()
        call_args = mock_client.delete.call_args
        assert "/api/v2/dags/example_dag/dagRuns/manual__2024-01-01" in call_args[0][0]

    def test_delete_dag_run_handles_404(self, mocker):
        """Test delete_dag_run raises NotFoundError on 404."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
            token_getter=lambda: "test_token",
        )

        mock_response = mocker.Mock()
        mock_response.status_code = 404

        mock_client = mocker.Mock()
        mock_client.delete.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        with pytest.raises(NotFoundError):
            adapter.delete_dag_run("nonexistent_dag", "run_123")


class TestClearDagRun:
    """Tests for clear_dag_run method."""

    def test_clear_dag_run_v2(self, mocker):
        """Test V2 adapter clear_dag_run calls correct endpoint."""
        adapter = AirflowV2Adapter(
            "http://localhost:8080",
            "2.9.0",
            token_getter=lambda: "test_token",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "task_instances": [
                {"task_id": "task1", "state": "cleared"},
                {"task_id": "task2", "state": "cleared"},
            ]
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.clear_dag_run("example_dag", "manual__2024-01-01", dry_run=False)

        assert "task_instances" in result
        assert len(result["task_instances"]) == 2
        call_args = mock_client.post.call_args
        assert "/api/v1/dags/example_dag/dagRuns/manual__2024-01-01/clear" in call_args[0][0]
        assert call_args[1]["json"] == {"dry_run": False}

    def test_clear_dag_run_v3(self, mocker):
        """Test V3 adapter clear_dag_run calls correct endpoint."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
            token_getter=lambda: "test_token",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {
            "task_instances": [
                {"task_id": "task1", "state": "cleared"},
            ]
        }
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        result = adapter.clear_dag_run("example_dag", "manual__2024-01-01", dry_run=True)

        assert "task_instances" in result
        call_args = mock_client.post.call_args
        assert "/api/v2/dags/example_dag/dagRuns/manual__2024-01-01/clear" in call_args[0][0]
        assert call_args[1]["json"] == {"dry_run": True}

    def test_clear_dag_run_dry_run_default(self, mocker):
        """Test clear_dag_run defaults to dry_run=True."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {"task_instances": []}
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mocker.patch("httpx.Client", return_value=mock_client)

        adapter.clear_dag_run("example_dag", "run_123")

        call_args = mock_client.post.call_args
        assert call_args[1]["json"]["dry_run"] is True


class TestSSLVerification:
    """Tests for SSL verification parameter threading."""

    def test_base_adapter_stores_verify(self):
        """Test base adapter stores verify parameter."""
        adapter = AirflowV2Adapter("http://localhost:8080", "2.9.0", verify=False)
        assert adapter._verify is False

        adapter2 = AirflowV2Adapter("http://localhost:8080", "2.9.0", verify="/path/to/ca.pem")
        assert adapter2._verify == "/path/to/ca.pem"

    def test_v3_adapter_passes_verify(self):
        """Test V3 adapter passes verify to base."""
        adapter = AirflowV3Adapter("http://localhost:8080", "3.0.0", verify=False)
        assert adapter._verify is False

    def test_adapter_passes_verify_to_httpx(self, mocker):
        """Test adapter passes verify to httpx.Client on GET."""
        adapter = AirflowV2Adapter("http://localhost:8080", "2.9.0", verify=False)

        mock_response = mocker.Mock()
        mock_response.json.return_value = {"dags": []}
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mock_httpx = mocker.patch("httpx.Client", return_value=mock_client)

        adapter.list_dags()

        mock_httpx.assert_called_once_with(timeout=30.0, verify=False)

    def test_adapter_passes_verify_to_httpx_post(self, mocker):
        """Test adapter passes verify to httpx.Client on POST."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
            token_getter=lambda: "tok",
            verify="/path/to/ca.pem",
        )

        mock_response = mocker.Mock()
        mock_response.json.return_value = {"dag_run_id": "run1"}
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mock_httpx = mocker.patch("httpx.Client", return_value=mock_client)

        adapter.trigger_dag_run("test_dag")

        mock_httpx.assert_called_once_with(timeout=30.0, verify="/path/to/ca.pem")

    def test_adapter_passes_verify_to_httpx_patch(self, mocker):
        """Test adapter passes verify to httpx.Client on PATCH."""
        adapter = AirflowV2Adapter("http://localhost:8080", "2.9.0", verify=False)

        mock_response = mocker.Mock()
        mock_response.json.return_value = {"dag_id": "d", "is_paused": True}
        mock_response.status_code = 200
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.patch.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mock_httpx = mocker.patch("httpx.Client", return_value=mock_client)

        adapter.pause_dag("d")

        mock_httpx.assert_called_once_with(timeout=30.0, verify=False)

    def test_adapter_passes_verify_to_httpx_delete(self, mocker):
        """Test adapter passes verify to httpx.Client on DELETE."""
        adapter = AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
            token_getter=lambda: "tok",
            verify="/ca.pem",
        )

        mock_response = mocker.Mock()
        mock_response.status_code = 204
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.delete.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mock_httpx = mocker.patch("httpx.Client", return_value=mock_client)

        adapter._delete("dags/test_dag")

        mock_httpx.assert_called_once_with(timeout=30.0, verify="/ca.pem")

    def test_adapter_passes_verify_to_httpx_raw_request(self, mocker):
        """Test adapter passes verify to httpx.Client on raw_request."""
        adapter = AirflowV2Adapter("http://localhost:8080", "2.9.0", verify=False)

        mock_response = mocker.Mock()
        mock_response.status_code = 200
        mock_response.text = "openapi: 3.0.0"
        mock_response.headers = {"content-type": "text/yaml"}

        mock_client = mocker.Mock()
        mock_client.request.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mock_httpx = mocker.patch("httpx.Client", return_value=mock_client)

        adapter.raw_request("GET", "openapi.yaml")

        mock_httpx.assert_called_once_with(timeout=30.0, verify=False)

    def test_v3_exchange_for_token_passes_verify(self, mocker):
        """Test V3 _exchange_for_token passes verify to httpx.Client."""
        mock_response = mocker.Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"access_token": "jwt123"}

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mock_httpx = mocker.patch("httpx.Client", return_value=mock_client)

        # Create V3 adapter with basic_auth_getter - triggers _exchange_for_token
        AirflowV3Adapter(
            "http://localhost:8080",
            "3.0.0",
            basic_auth_getter=lambda: ("admin", "admin"),
            verify=False,
        )

        mock_httpx.assert_called_once_with(timeout=10.0, verify=False)

    def test_adapter_default_verify_true(self):
        """Test adapter defaults verify to True."""
        adapter = AirflowV2Adapter("http://localhost:8080", "2.9.0")
        assert adapter._verify is True

    def test_detect_version_passes_verify(self, mocker):
        """Test detect_version passes verify to httpx.Client."""
        mock_response = mocker.Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"version": "3.0.0"}

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mock_httpx = mocker.patch("httpx.Client", return_value=mock_client)

        detect_version("http://localhost:8080", verify=False)

        mock_httpx.assert_called_with(timeout=10.0, verify=False)

    def test_create_adapter_passes_verify(self, mocker):
        """Test create_adapter passes verify to adapter."""
        mocker.patch(
            "astro_airflow_mcp.adapters.detect_version",
            return_value=(3, "3.0.0"),
        )

        adapter = create_adapter("http://localhost:8080", verify=False)

        assert isinstance(adapter, AirflowV3Adapter)
        assert adapter._verify is False

    def test_create_adapter_v2_passes_verify(self, mocker):
        """Test create_adapter passes verify to V2 adapter."""
        mocker.patch(
            "astro_airflow_mcp.adapters.detect_version",
            return_value=(2, "2.9.0"),
        )

        adapter = create_adapter("http://localhost:8080", verify="/ca.pem")

        assert isinstance(adapter, AirflowV2Adapter)
        assert adapter._verify == "/ca.pem"


class TestTokenManagerSSL:
    """Tests for TokenManager SSL verification."""

    def test_token_manager_stores_verify(self):
        """Test TokenManager stores verify parameter."""
        tm = TokenManager("http://localhost:8080", verify=False)
        assert tm._verify is False

    def test_token_manager_default_verify(self):
        """Test TokenManager defaults verify to True."""
        tm = TokenManager("http://localhost:8080")
        assert tm._verify is True

    def test_token_manager_passes_verify_to_httpx(self, mocker):
        """Test TokenManager passes verify to httpx.Client during fetch."""
        tm = TokenManager(
            "http://localhost:8080",
            username="admin",
            password="admin",
            verify=False,
        )

        mock_response = mocker.Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"access_token": "jwt123"}
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.post.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mock_httpx = mocker.patch("httpx.Client", return_value=mock_client)

        tm.get_token()

        mock_httpx.assert_called_once_with(timeout=30.0, verify=False)

    def test_token_manager_with_ca_cert(self, mocker):
        """Test TokenManager passes CA cert path to httpx.Client."""
        tm = TokenManager(
            "http://localhost:8080",
            verify="/path/to/ca.pem",
        )

        mock_response = mocker.Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"access_token": "jwt123"}
        mock_response.raise_for_status = mocker.Mock()

        mock_client = mocker.Mock()
        mock_client.get.return_value = mock_response
        mock_client.__enter__ = mocker.Mock(return_value=mock_client)
        mock_client.__exit__ = mocker.Mock(return_value=False)

        mock_httpx = mocker.patch("httpx.Client", return_value=mock_client)

        tm.get_token()

        mock_httpx.assert_called_once_with(timeout=30.0, verify="/path/to/ca.pem")


class TestAdapterManagerSSL:
    """Tests for AdapterManager SSL verification."""

    def test_adapter_manager_passes_verify(self, mocker):
        """Test AdapterManager passes verify to create_adapter."""
        mock_create = mocker.patch(
            "astro_airflow_mcp.adapter_manager.create_adapter",
            return_value=mocker.Mock(version="3.0.0"),
        )

        mgr = AdapterManager()
        mgr.configure(url="http://localhost:8080", verify=False)
        mgr.get_adapter()

        mock_create.assert_called_once()
        assert mock_create.call_args[1]["verify"] is False

    def test_adapter_manager_passes_verify_to_token_manager(self):
        """Test AdapterManager passes verify to TokenManager."""
        mgr = AdapterManager()
        mgr.configure(
            url="http://localhost:8080",
            username="admin",
            password="admin",
            verify="/ca.pem",
        )
        assert mgr._token_manager._verify == "/ca.pem"

    def test_adapter_manager_default_verify(self, mocker):
        """Test AdapterManager defaults verify to True."""
        mock_create = mocker.patch(
            "astro_airflow_mcp.adapter_manager.create_adapter",
            return_value=mocker.Mock(version="3.0.0"),
        )

        mgr = AdapterManager()
        mgr.configure(url="http://localhost:8080")
        mgr.get_adapter()

        assert mock_create.call_args[1]["verify"] is True


class TestGetAllTaskInstances:
    """Tests for AirflowAdapter.get_all_task_instances pagination helper."""

    def _adapter(self):
        return AirflowV3Adapter("http://localhost:8080", "3.1.0")

    def test_pages_through_all_results(self, mocker):
        """It walks every page and merges results past the first page.

        Regression for the bug where a failed instance at a high map_index
        (beyond page 1) was silently dropped because only one page was read.
        """
        adapter = self._adapter()
        page1 = {
            "task_instances": [
                {"task_id": "t", "map_index": 0, "state": "success"},
                {"task_id": "t", "map_index": 1, "state": "success"},
            ],
            "total_entries": 3,
        }
        page2 = {
            "task_instances": [
                {"task_id": "t", "map_index": 14, "state": "failed"},
            ],
            "total_entries": 3,
        }
        mock_get = mocker.patch.object(adapter, "get_task_instances", side_effect=[page1, page2])

        result = adapter.get_all_task_instances("dag", "run", page_size=2)

        assert mock_get.call_count == 2
        assert mock_get.call_args_list[0][1] == {"limit": 2, "offset": 0}
        assert mock_get.call_args_list[1][1] == {"limit": 2, "offset": 2}
        assert result["total_entries"] == 3
        states = [(ti["map_index"], ti["state"]) for ti in result["task_instances"]]
        assert (14, "failed") in states

    def test_single_short_page_stops_immediately(self, mocker):
        """A first page shorter than page_size needs no further requests."""
        adapter = self._adapter()
        page = {
            "task_instances": [{"task_id": "t", "map_index": -1, "state": "success"}],
            "total_entries": 1,
        }
        mock_get = mocker.patch.object(adapter, "get_task_instances", side_effect=[page])

        result = adapter.get_all_task_instances("dag", "run", page_size=100)

        assert mock_get.call_count == 1
        assert result == {"task_instances": page["task_instances"], "total_entries": 1}

    def test_unavailable_endpoint_raises(self, mocker):
        """An unavailable listing must not masquerade as a run with zero tasks."""
        adapter = self._adapter()
        not_found = {"available": False, "note": "Endpoint not available"}
        mock_get = mocker.patch.object(adapter, "get_task_instances", side_effect=[not_found])

        with pytest.raises(RuntimeError, match="listing unavailable"):
            adapter.get_all_task_instances("dag", "run")

        assert mock_get.call_count == 1

    @pytest.mark.parametrize("total", [0, 100, 200])
    def test_stops_at_reported_total(self, mocker, total):
        """Empty runs and exact page multiples do not need an extra request."""
        adapter = self._adapter()
        mock_get = mocker.patch.object(
            adapter,
            "get_task_instances",
            side_effect=lambda _dag_id, _dag_run_id, limit, offset: {
                "task_instances": [
                    {"task_id": str(i)} for i in range(offset, min(offset + limit, total))
                ],
                "total_entries": total,
            },
        )

        result = adapter.get_all_task_instances("dag", "run")

        assert result["total_entries"] == total
        assert len(result["task_instances"]) == total
        assert mock_get.call_count == max(1, total // 100)

    def test_empty_page_before_total_raises(self, mocker):
        adapter = self._adapter()
        mocker.patch.object(
            adapter, "get_task_instances", return_value={"task_instances": [], "total_entries": 1}
        )
        with pytest.raises(RuntimeError, match="received 0 of 1"):
            adapter.get_all_task_instances("dag", "run")

    @pytest.mark.parametrize("total", [None, -1, "100", True])
    def test_invalid_total_raises(self, mocker, total):
        adapter = self._adapter()
        mocker.patch.object(
            adapter,
            "get_task_instances",
            return_value={"task_instances": [], "total_entries": total},
        )
        with pytest.raises(ValueError, match="Invalid total_entries"):
            adapter.get_all_task_instances("dag", "run")

    @pytest.mark.parametrize("map_index", [-1, 0])
    def test_duplicate_within_page_raises(self, mocker, map_index):
        adapter = self._adapter()
        mocker.patch.object(
            adapter,
            "get_task_instances",
            return_value={
                "task_instances": [
                    {"task_id": "t", "map_index": map_index, "state": "running"},
                    {"task_id": "t", "map_index": map_index, "state": "success"},
                ],
                "total_entries": 2,
            },
        )
        with pytest.raises(RuntimeError, match="duplicate task instance"):
            adapter.get_all_task_instances("dag", "run")

    def test_page_limit_raises_instead_of_returning_partial_results(self, mocker):
        adapter = self._adapter()
        mock_get = mocker.patch.object(
            adapter,
            "get_task_instances",
            side_effect=[
                {"task_instances": [{"task_id": str(i)}], "total_entries": 3} for i in range(2)
            ],
        )
        with pytest.raises(RuntimeError, match="exceeded 2 pages"):
            adapter.get_all_task_instances("dag", "run", max_pages=2)
        assert mock_get.call_count == 2

    @pytest.mark.parametrize("kwargs", [{"page_size": 0}, {"max_pages": 0}])
    def test_invalid_limits_do_not_make_requests(self, mocker, kwargs):
        adapter = self._adapter()
        mock_get = mocker.patch.object(adapter, "get_task_instances")
        with pytest.raises(ValueError, match="must be positive"):
            adapter.get_all_task_instances("dag", "run", **kwargs)
        mock_get.assert_not_called()


class TestPathSegmentEncoding:
    """Path identifiers must be percent-encoded to prevent path breaks and traversal."""

    @staticmethod
    def _capture_transport(captured: list[bytes]):
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request.url.raw_path)
            return httpx.Response(200, json={})

        return httpx.MockTransport(handler)

    @pytest.mark.parametrize(
        ("adapter_cls", "version", "prefix"),
        [
            (AirflowV2Adapter, "2.9.0", "/api/v1"),
            (AirflowV3Adapter, "3.1.0", "/api/v2"),
        ],
    )
    def test_variable_slash_hash_query_and_traversal_encoded(
        self, mocker, adapter_cls, version, prefix
    ):
        import httpx

        captured: list[bytes] = []
        transport = self._capture_transport(captured)
        real_client = httpx.Client
        mocker.patch(
            "httpx.Client",
            side_effect=lambda *a, **kw: real_client(*a, transport=transport, **kw),
        )
        adapter = adapter_cls("http://localhost:8080", version)

        adapter.get_variable("s3/data_bucket")
        adapter.get_variable("../connections")
        adapter.get_variable("..")
        adapter.get_variable(".")
        adapter.get_variable("my#var?x=1")

        assert captured == [
            f"{prefix}/variables/s3%2Fdata_bucket".encode(),
            f"{prefix}/variables/..%2Fconnections".encode(),
            f"{prefix}/variables/%2E%2E".encode(),
            f"{prefix}/variables/%2E".encode(),
            f"{prefix}/variables/my%23var%3Fx%3D1".encode(),
        ]

    @pytest.mark.parametrize(
        ("adapter_cls", "version", "prefix"),
        [
            (AirflowV2Adapter, "2.9.0", "/api/v1"),
            (AirflowV3Adapter, "3.1.0", "/api/v2"),
        ],
    )
    def test_dag_run_task_pool_and_mutations_encoded(self, mocker, adapter_cls, version, prefix):
        import httpx

        captured: list[bytes] = []
        transport = self._capture_transport(captured)
        real_client = httpx.Client
        mocker.patch(
            "httpx.Client",
            side_effect=lambda *a, **kw: real_client(*a, transport=transport, **kw),
        )
        adapter = adapter_cls("http://localhost:8080", version)

        adapter.get_dag("team/etl")
        adapter.get_dag_run("team/etl", "manual__2026-01-01T00:00:00+00:00")
        adapter.trigger_dag_run("team/etl")
        adapter.list_tasks("team/etl")
        adapter.get_task("team/etl", "task#a")
        adapter.get_task_instance("team/etl", "run/1", "task#a")
        adapter.get_task_instances("team/etl", "run/1")
        adapter.get_task_logs("team/etl", "run/1", "task#a", try_number=2)
        adapter.get_dag_run_upstream_asset_events("team/etl", "run/1")
        adapter.get_pool("team/gpu")
        adapter.pause_dag("team/etl")
        adapter.unpause_dag("team/etl")
        adapter.delete_dag_run("team/etl", "../../variables/prod")
        adapter.clear_dag_run("team/etl", "run/1")
        adapter.clear_task_instances("team/etl", "run/1", ["t1"])
        adapter.list_dag_runs(None)
        adapter.list_dag_runs("team/etl")

        upstream_suffix = "upstreamDatasetEvents" if prefix == "/api/v1" else "upstreamAssetEvents"
        assert captured == [
            f"{prefix}/dags/team%2Fetl".encode(),
            f"{prefix}/dags/team%2Fetl/dagRuns/manual__2026-01-01T00%3A00%3A00%2B00%3A00".encode(),
            f"{prefix}/dags/team%2Fetl/dagRuns".encode(),
            f"{prefix}/dags/team%2Fetl/tasks".encode(),
            f"{prefix}/dags/team%2Fetl/tasks/task%23a".encode(),
            f"{prefix}/dags/team%2Fetl/dagRuns/run%2F1/taskInstances/task%23a".encode(),
            f"{prefix}/dags/team%2Fetl/dagRuns/run%2F1/taskInstances?limit=100&offset=0".encode(),
            f"{prefix}/dags/team%2Fetl/dagRuns/run%2F1/taskInstances/task%23a/logs/2?full_content=true".encode(),
            f"{prefix}/dags/team%2Fetl/dagRuns/run%2F1/{upstream_suffix}".encode(),
            f"{prefix}/pools/team%2Fgpu".encode(),
            f"{prefix}/dags/team%2Fetl".encode(),
            f"{prefix}/dags/team%2Fetl".encode(),
            f"{prefix}/dags/team%2Fetl/dagRuns/..%2F..%2Fvariables%2Fprod".encode(),
            f"{prefix}/dags/team%2Fetl/dagRuns/run%2F1/clear".encode(),
            f"{prefix}/dags/team%2Fetl/clearTaskInstances".encode(),
            f"{prefix}/dags/~/dagRuns?limit=100&offset=0".encode(),
            f"{prefix}/dags/team%2Fetl/dagRuns?limit=100&offset=0".encode(),
        ]

    def test_v3_dag_source_encodes_dag_id(self, mocker):
        import httpx

        captured: list[bytes] = []
        transport = self._capture_transport(captured)
        real_client = httpx.Client
        mocker.patch(
            "httpx.Client",
            side_effect=lambda *a, **kw: real_client(*a, transport=transport, **kw),
        )
        adapter = AirflowV3Adapter("http://localhost:8080", "3.1.0")
        adapter.get_dag_source("team/etl?x=1")

        assert captured == [b"/api/v2/dagSources/team%2Fetl%3Fx%3D1"]

    def test_v2_dag_source_encodes_file_token(self, mocker):
        import httpx

        captured: list[bytes] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request.url.raw_path)
            if request.url.path.endswith("/dags/my_dag"):
                return httpx.Response(200, json={"file_token": "tok/with/slash?x=1"})
            return httpx.Response(200, json={"content": "print(1)"})

        transport = httpx.MockTransport(handler)
        real_client = httpx.Client
        mocker.patch(
            "httpx.Client",
            side_effect=lambda *a, **kw: real_client(*a, transport=transport, **kw),
        )
        adapter = AirflowV2Adapter("http://localhost:8080", "2.9.0")
        adapter.get_dag_source("my_dag")

        assert captured == [
            b"/api/v1/dags/my_dag",
            b"/api/v1/dagSources/tok%2Fwith%2Fslash%3Fx%3D1",
        ]

    @pytest.mark.parametrize(
        ("adapter_cls", "version"),
        [(AirflowV2Adapter, "2.9.0"), (AirflowV3Adapter, "3.1.0")],
    )
    def test_empty_identifier_raises_value_error(self, adapter_cls, version):
        adapter = adapter_cls("http://localhost:8080", version)
        with pytest.raises(ValueError, match="must not be empty"):
            adapter.get_variable("")
        with pytest.raises(ValueError, match="must not be empty"):
            adapter.get_dag("")
