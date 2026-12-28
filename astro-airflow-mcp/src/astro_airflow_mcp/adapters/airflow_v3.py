"""Adapter for Airflow 3.x API."""

from collections.abc import Callable
from typing import Any

import httpx

from astro_airflow_mcp.adapters.base import AirflowAdapter, NotFoundError
from astro_airflow_mcp.utils import normalize_airflow_url


class AirflowV3Adapter(AirflowAdapter):
    """Adapter for Airflow 3.x API (/api/v2).

    Authentication is handled via JWT token. If basic_auth_getter is provided
    instead of token_getter, this adapter will automatically exchange the
    credentials for a JWT token via the /auth/token endpoint.

    See: https://github.com/apache/airflow-client-python
    """

    def __init__(
        self,
        airflow_url: str,
        version: str,
        token_getter: Callable[[], str | None] | None = None,
        basic_auth_getter: Callable[[], tuple[str, str] | None] | None = None,
        auth_handler: httpx.Auth | None = None,
        verify: bool | str = True,
    ):
        """Initialize V3 adapter, exchanging basic auth for JWT if needed."""
        # If an auth_handler is provided (eg AstroPATAuth), it takes
        # precedence — don't try to swap basic auth for a JWT.
        if auth_handler is None and basic_auth_getter and not token_getter:
            creds = basic_auth_getter()
            if creds:
                jwt_token = self._exchange_for_token(airflow_url, creds[0], creds[1], verify=verify)
                if jwt_token:
                    # Create a token getter that returns the JWT
                    token_getter = self._make_token_getter(jwt_token)
                    basic_auth_getter = None  # Don't use basic auth

        super().__init__(
            airflow_url,
            version,
            token_getter,
            basic_auth_getter,
            auth_handler=auth_handler,
            verify=verify,
        )

    @staticmethod
    def _make_token_getter(token: str) -> Callable[[], str | None]:
        """Create a token getter function that returns the given token."""

        def getter() -> str | None:
            return token

        return getter

    @staticmethod
    def _exchange_for_token(
        airflow_url: str,
        username: str,
        password: str,
        verify: bool | str = True,
    ) -> str | None:
        """Exchange username/password for JWT token via OAuth2 flow.

        Airflow 3.x uses /auth/token endpoint for OAuth2 password grant.
        """
        try:
            with httpx.Client(timeout=10.0, verify=verify) as client:
                response = client.post(
                    f"{normalize_airflow_url(airflow_url)}/auth/token",
                    data={"username": username, "password": password},
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                if response.status_code in (200, 201):
                    data = response.json()
                    return data.get("access_token")
        except Exception:  # nosec B110 - silent fallback when token exchange fails
            pass
        return None

    @property
    def api_base_path(self) -> str:
        """API base path for Airflow 3.x."""
        return "/api/v2"

    def list_dags(self, limit: int = 100, offset: int = 0, **kwargs: Any) -> dict[str, Any]:
        """List all DAGs with optional filters.

        Args:
            limit: Maximum number of DAGs to return
            offset: Offset for pagination
            **kwargs: Additional filters (e.g., tags, paused, only_active)
                      Passed through to Airflow API for forward compatibility.
        """
        return self._call("dags", params={"limit": limit, "offset": offset}, **kwargs)

    def get_dag(self, dag_id: str) -> dict[str, Any]:
        """Get details of a specific DAG."""
        return self._call(f"dags/{dag_id}")

    def get_dag_source(self, dag_id: str) -> dict[str, Any]:
        """Get source code of a DAG.

        Note: Airflow 3 directly uses dag_id for source lookup.
        """
        return self._call(f"dagSources/{dag_id}")

    def pause_dag(self, dag_id: str) -> dict[str, Any]:
        """Pause a DAG to prevent new runs from being scheduled.

        Args:
            dag_id: The ID of the DAG to pause

        Returns:
            Updated DAG details with is_paused=True
        """
        return self._patch(f"dags/{dag_id}", json_data={"is_paused": True})

    def unpause_dag(self, dag_id: str) -> dict[str, Any]:
        """Unpause a DAG to allow new runs to be scheduled.

        Args:
            dag_id: The ID of the DAG to unpause

        Returns:
            Updated DAG details with is_paused=False
        """
        return self._patch(f"dags/{dag_id}", json_data={"is_paused": False})

    def list_dag_runs(
        self, dag_id: str | None = None, limit: int = 100, offset: int = 0, **kwargs: Any
    ) -> dict[str, Any]:
        """List DAG runs.

        Args:
            dag_id: Optional DAG ID. Use '~' or None for all DAGs.
            limit: Maximum number of runs to return
            offset: Offset for pagination
            **kwargs: Additional filters (e.g., state, start_date_gte)
        """
        dag_id_param = dag_id if dag_id else "~"
        return self._call(
            f"dags/{dag_id_param}/dagRuns",
            params={"limit": limit, "offset": offset},
            **kwargs,
        )

    def get_dag_run(self, dag_id: str, dag_run_id: str) -> dict[str, Any]:
        """Get details of a specific DAG run."""
        return self._call(f"dags/{dag_id}/dagRuns/{dag_run_id}")

    def trigger_dag_run(
        self, dag_id: str, logical_date: str | None = None, conf: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Trigger a new DAG run.

        Args:
            dag_id: The ID of the DAG to trigger
            logical_date: Optional logical date for the run (can be null in Airflow 3)
            conf: Optional configuration dictionary to pass to the DAG run

        Returns:
            Details of the triggered DAG run
        """
        json_body: dict[str, Any] = {"logical_date": logical_date}
        if conf:
            json_body["conf"] = conf

        return self._post(f"dags/{dag_id}/dagRuns", json_data=json_body)

    def list_tasks(self, dag_id: str) -> dict[str, Any]:
        """List all tasks in a DAG."""
        return self._call(f"dags/{dag_id}/tasks")

    def get_task(self, dag_id: str, task_id: str) -> dict[str, Any]:
        """Get details of a specific task."""
        return self._call(f"dags/{dag_id}/tasks/{task_id}")

    def get_task_instance(self, dag_id: str, dag_run_id: str, task_id: str) -> dict[str, Any]:
        """Get details of a task instance."""
        return self._call(f"dags/{dag_id}/dagRuns/{dag_run_id}/taskInstances/{task_id}")

    def list_assets(self, limit: int = 100, offset: int = 0, **kwargs: Any) -> dict[str, Any]:
        """List assets (renamed from 'datasets' in Airflow 3)."""
        try:
            return self._call("assets", params={"limit": limit, "offset": offset}, **kwargs)
        except NotFoundError:
            return self._handle_not_found(
                "assets", alternative="Try 'datasets' endpoint if using older Airflow 3.x"
            )

    def list_asset_events(
        self,
        limit: int = 100,
        offset: int = 0,
        source_dag_id: str | None = None,
        source_run_id: str | None = None,
        source_task_id: str | None = None,
    ) -> dict[str, Any]:
        """List asset events (Airflow 3.x).

        Normalizes field names for consistency:
        - 'asset_uri' -> 'uri'
        """
        try:
            params: dict[str, Any] = {"limit": limit, "offset": offset}
            if source_dag_id:
                params["source_dag_id"] = source_dag_id
            if source_run_id:
                params["source_run_id"] = source_run_id
            if source_task_id:
                params["source_task_id"] = source_task_id

            data = self._call("assets/events", params=params)

            # Normalize field names
            if "asset_events" in data:
                for event in data.get("asset_events", []):
                    if "asset_uri" in event:
                        event["uri"] = event.pop("asset_uri")

            return data
        except NotFoundError:
            return self._handle_not_found(
                "assets/events",
                alternative="Asset events require Airflow 3.0+",
            )

    def get_dag_run_upstream_asset_events(
        self,
        dag_id: str,
        dag_run_id: str,
    ) -> dict[str, Any]:
        """Get upstream asset events that triggered a DAG run (Airflow 3.x).

        Normalizes field names for consistency:
        - 'asset_uri' -> 'uri'
        """
        try:
            data = self._call(f"dags/{dag_id}/dagRuns/{dag_run_id}/upstreamAssetEvents")

            # Normalize field names
            if "asset_events" in data:
                for event in data.get("asset_events", []):
                    if "asset_uri" in event:
                        event["uri"] = event.pop("asset_uri")

            return data
        except NotFoundError:
            return self._handle_not_found(
                "upstreamAssetEvents",
                alternative="This endpoint requires an asset-triggered DAG run",
            )

    def list_variables(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List Airflow variables."""
        return self._call("variables", params={"limit": limit, "offset": offset})

    def get_variable(self, variable_key: str) -> dict[str, Any]:
        """Get a specific variable."""
        return self._call(f"variables/{variable_key}")

    def list_connections(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List Airflow connections (passwords filtered)."""
        data = self._call("connections", params={"limit": limit, "offset": offset})
        return self._filter_passwords(data)

    def list_pools(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List Airflow pools."""
        return self._call("pools", params={"limit": limit, "offset": offset})

    def get_pool(self, pool_name: str) -> dict[str, Any]:
        """Get details of a specific pool."""
        return self._call(f"pools/{pool_name}")

    def get_dag_stats(self, dag_ids: list[str] | None = None) -> dict[str, Any]:
        """Get DAG run statistics by state.

        Args:
            dag_ids: Optional list of DAG IDs to get stats for.
                     If None, returns stats for all DAGs.

        Note:
            Airflow 3.2.0 has bugs where:
            1. Calling without dag_ids causes a 500 error
            2. Multiple dag_ids in one call causes a 500 error
            3. DAGs with dag_display_name=None cause a 500 error

            We work around these by calling once per DAG and handling errors.

        Available in Airflow 3.0+. Returns counts by DAG and state.
        """
        try:
            # Workaround for Airflow 3.2.0 bugs
            if dag_ids:
                # Call once per DAG to avoid multiple dag_ids bug
                all_results: dict[str, Any] = {"dags": [], "total_entries": 0, "errors": []}
                for dag_id in dag_ids:
                    try:
                        result = self._call("dagStats", params={"dag_ids": dag_id})
                        all_results["dags"].extend(result.get("dags", []))
                        all_results["total_entries"] += result.get("total_entries", 0)
                    except Exception as e:
                        # Some DAGs may fail due to dag_display_name=None bug
                        all_results["errors"].append(
                            {
                                "dag_id": dag_id,
                                "error": str(e),
                                "note": "Airflow 3.2.0 bug: dag_display_name may be None",
                            }
                        )
                if not all_results["errors"]:
                    del all_results["errors"]
                return all_results
            # Pass empty dag_ids to avoid 500 error
            return self._call("dagStats", params={"dag_ids": ""})
        except NotFoundError:
            return self._handle_not_found(
                "dagStats", alternative="Use list_dag_runs to compute statistics"
            )

    def list_dag_warnings(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List DAG warnings."""
        return self._call("dagWarnings", params={"limit": limit, "offset": offset})

    def list_import_errors(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List import errors from DAG files."""
        return self._call("importErrors", params={"limit": limit, "offset": offset})

    def list_plugins(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List installed Airflow plugins."""
        return self._call("plugins", params={"limit": limit, "offset": offset})

    def list_providers(self) -> dict[str, Any]:
        """List installed Airflow provider packages."""
        return self._call("providers")

    def get_version(self) -> dict[str, Any]:
        """Get Airflow version info."""
        return self._call("version")

    def get_config(self) -> dict[str, Any]:
        """Get Airflow configuration."""
        return self._call("config")

    def get_openapi_spec(self) -> dict[str, Any]:
        """Get the OpenAPI specification for the Airflow 3.x API.

        Airflow 3.x serves the spec as JSON at /openapi.json (no version prefix).
        """
        result = self.raw_request("GET", "openapi.json", raw_endpoint=True)
        if result["status_code"] >= 400:
            raise Exception(f"HTTP {result['status_code']}: {result.get('body', 'Unknown error')}")
        return result["body"]

    # Airflow 3.x specific features

    def get_task_instances(
        self, dag_id: str, dag_run_id: str, limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        """List all task instances for a DAG run.

        Args:
            dag_id: DAG ID
            dag_run_id: DAG run ID
            limit: Maximum number of task instances to return
            offset: Offset for pagination

        Available in Airflow 3.0+.
        """
        try:
            return self._call(
                f"dags/{dag_id}/dagRuns/{dag_run_id}/taskInstances",
                params={"limit": limit, "offset": offset},
            )
        except NotFoundError:
            return self._handle_not_found(f"dags/{dag_id}/dagRuns/{dag_run_id}/taskInstances")

    def list_task_instances(
        self,
        dag_id: str | None = None,
        dag_run_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """List task instances across DAGs/runs with optional wildcards and filters.

        Args:
            dag_id: Optional DAG ID. Use '~' or None for all DAGs.
            dag_run_id: Optional DAG run ID. Use '~' or None for all DAG runs.
            limit: Maximum number of task instances to return
            offset: Offset for pagination
            **kwargs: Additional filters (e.g., state, try_number, pool,
                      operator, start_date_gte, duration_gte, order_by)

        Available in Airflow 3.0+.
        """
        dag_id_param = dag_id if dag_id else "~"
        dag_run_id_param = dag_run_id if dag_run_id else "~"
        endpoint = f"dags/{dag_id_param}/dagRuns/{dag_run_id_param}/taskInstances"
        try:
            return self._call(
                endpoint,
                params={"limit": limit, "offset": offset},
                **kwargs,
            )
        except NotFoundError:
            return self._handle_not_found(endpoint)

    def get_task_logs(
        self,
        dag_id: str,
        dag_run_id: str,
        task_id: str,
        try_number: int = 1,
        map_index: int = -1,
        full_content: bool = True,
    ) -> dict[str, Any]:
        """Get logs for a specific task instance.

        Args:
            dag_id: DAG ID
            dag_run_id: DAG run ID
            task_id: Task ID
            try_number: Task try number (1-indexed, default 1)
            map_index: Map index for mapped tasks (-1 for unmapped, default -1)
            full_content: Whether to return full log content (default True)

        Available in Airflow 3.0+.
        """
        endpoint = f"dags/{dag_id}/dagRuns/{dag_run_id}/taskInstances/{task_id}/logs/{try_number}"
        params: dict[str, Any] = {"full_content": full_content}
        if map_index != -1:
            params["map_index"] = map_index

        try:
            return self._call(endpoint, params=params)
        except NotFoundError:
            return self._handle_not_found(
                "task logs", alternative="Check if the task instance exists and has been executed"
            )

    def delete_dag_run(self, dag_id: str, dag_run_id: str) -> dict[str, Any]:
        """Delete a specific DAG run.

        Args:
            dag_id: The ID of the DAG
            dag_run_id: The ID of the DAG run to delete

        Returns:
            Empty dict on success (HTTP 204)
        """
        return self._delete(f"dags/{dag_id}/dagRuns/{dag_run_id}")

    def clear_dag_run(
        self,
        dag_id: str,
        dag_run_id: str,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Clear a DAG run to allow re-execution of all its tasks.

        Args:
            dag_id: The ID of the DAG
            dag_run_id: The ID of the DAG run to clear
            dry_run: If True, return what would be cleared without clearing

        Returns:
            Dict with list of task instances that were (or would be) cleared
        """
        json_body: dict[str, Any] = {
            "dry_run": dry_run,
        }
        return self._post(f"dags/{dag_id}/dagRuns/{dag_run_id}/clear", json_data=json_body)

    def clear_task_instances(
        self,
        dag_id: str,
        dag_run_id: str,
        task_ids: list[str],
        dry_run: bool = True,
        only_failed: bool = False,
        include_downstream: bool = False,
        include_upstream: bool = False,
        reset_dag_runs: bool = True,
    ) -> dict[str, Any]:
        """Clear task instances to allow re-execution.

        Args:
            dag_id: The ID of the DAG
            dag_run_id: The ID of the DAG run
            task_ids: List of task IDs to clear
            dry_run: If True, return what would be cleared without clearing
            only_failed: Only clear failed task instances
            include_downstream: Also clear downstream tasks
            include_upstream: Also clear upstream tasks
            reset_dag_runs: Reset the DAG run state to 'queued'

        Returns:
            Dict with list of cleared task instances

        Available in Airflow 3.0+.
        """
        json_body: dict[str, Any] = {
            "dag_run_id": dag_run_id,
            "task_ids": task_ids,
            "dry_run": dry_run,
            "only_failed": only_failed,
            "include_downstream": include_downstream,
            "include_upstream": include_upstream,
            "reset_dag_runs": reset_dag_runs,
        }

        try:
            return self._post(f"dags/{dag_id}/clearTaskInstances", json_data=json_body)
        except NotFoundError:
            return self._handle_not_found(
                "clearTaskInstances",
                alternative="Use the Airflow UI to clear task instances",
            )
