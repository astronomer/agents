"""Base adapter interface for Airflow API clients."""

import os
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

import httpx

from astro_airflow_mcp.constants import DEFAULT_LIMIT, DEFAULT_OFFSET, READ_ONLY_ENV_VAR
from astro_airflow_mcp.utils import normalize_airflow_url


class ReadOnlyError(Exception):
    """Raised when a write operation is attempted in read-only mode."""

    def __init__(self, operation: str):
        super().__init__(
            f"Operation '{operation}' is blocked: running in read-only mode "
            f"(${READ_ONLY_ENV_VAR}=true). Only read operations are allowed."
        )


def _assert_writable(operation: str) -> None:
    """Raise ReadOnlyError if AF_READ_ONLY is set to 'true' (case-insensitive)."""
    if os.environ.get(READ_ONLY_ENV_VAR, "").strip().lower() == "true":
        raise ReadOnlyError(operation)


class NotFoundError(Exception):
    """Raised when an API endpoint returns 404."""

    def __init__(self, endpoint: str):
        self.endpoint = endpoint
        super().__init__(f"Endpoint not found: {endpoint}")


class AuditLogVersionError(ValueError):
    """Raised when the Airflow version is invalid or does not support audit log operations."""


class AirflowAdapter(ABC):
    """Abstract base class for Airflow API adapters.

    Adapters wrap version-specific API calls and provide a consistent
    interface for the MCP server tools.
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
        """Initialize adapter with connection details.

        Args:
            airflow_url: Base URL of Airflow webserver
            version: Full version string (e.g., "3.1.3")
            token_getter: Callable that returns current auth token (or None)
            basic_auth_getter: Callable that returns (username, password) tuple or None
                             Used as fallback for Airflow 2.x which doesn't support token auth
            auth_handler: Optional ``httpx.Auth`` instance. When set, all HTTP
                calls go through this handler (eg ``AstroPATAuth``), which
                attaches the bearer and handles 401-retry. Takes precedence
                over ``token_getter`` and ``basic_auth_getter``.
            verify: SSL verification setting. True (default) enables verification,
                    False disables it, or a string path to a CA bundle file.
        """
        self.airflow_url = normalize_airflow_url(airflow_url)
        self.version = version
        self._token_getter = token_getter
        self._basic_auth_getter = basic_auth_getter
        self._auth_handler = auth_handler
        self._verify: bool | str = verify

    @property
    @abstractmethod
    def api_base_path(self) -> str:
        """API base path for this version (e.g., '/api/v1' or '/api/v2')."""

    def _setup_auth(self) -> tuple[dict[str, str], tuple[str, str] | httpx.Auth | None]:
        """Pick auth for an outgoing request.

        Precedence: ``auth_handler`` (eg ``AstroPATAuth``) > token > basic.
        Returns ``(headers, auth)`` where ``auth`` is whatever httpx accepts
        under its ``auth=`` parameter (Auth instance, ``(user, pass)`` tuple,
        or ``None``).
        """
        headers: dict[str, str] = {}
        if self._auth_handler is not None:
            return headers, self._auth_handler
        if self._token_getter:
            token = self._token_getter()
            if token:
                headers["Authorization"] = f"Bearer {token}"
                return headers, None
        if self._basic_auth_getter:
            return headers, self._basic_auth_getter()
        return headers, None

    def _call(
        self,
        endpoint: str,
        params: dict[str, Any] | None = None,
        **extra_params: Any,
    ) -> dict[str, Any]:
        """Make HTTP call to Airflow API.

        Args:
            endpoint: API endpoint path (without base path)
            params: Query parameters
            **extra_params: Additional query parameters (pass-through)

        Returns:
            Parsed JSON response

        Raises:
            NotFoundError: If endpoint returns 404
            Exception: For other HTTP errors
        """
        headers, auth = self._setup_auth()
        headers["Accept"] = "application/json"
        url = f"{self.airflow_url}{self.api_base_path}/{endpoint}"

        # Merge params with extra_params for forward compatibility
        all_params = {**(params or {}), **extra_params}
        # Remove None values
        all_params = {k: v for k, v in all_params.items() if v is not None}

        with httpx.Client(timeout=30.0, verify=self._verify) as client:
            response = client.get(url, params=all_params, headers=headers, auth=auth)
            if response.status_code == 404:
                raise NotFoundError(endpoint)
            response.raise_for_status()
            return response.json()

    def _post(
        self,
        endpoint: str,
        json_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Make HTTP POST call to Airflow API.

        Args:
            endpoint: API endpoint path (without base path)
            json_data: JSON body to send

        Returns:
            Parsed JSON response

        Raises:
            NotFoundError: If endpoint returns 404
            ReadOnlyError: If AF_READ_ONLY is set
            Exception: For other HTTP errors
        """
        _assert_writable(f"POST {endpoint}")
        headers, auth = self._setup_auth()
        headers["Accept"] = "application/json"
        headers["Content-Type"] = "application/json"
        url = f"{self.airflow_url}{self.api_base_path}/{endpoint}"

        with httpx.Client(timeout=30.0, verify=self._verify) as client:
            response = client.post(url, json=json_data, headers=headers, auth=auth)
            if response.status_code == 404:
                raise NotFoundError(endpoint)

            response.raise_for_status()
            return response.json()

    def _patch(
        self,
        endpoint: str,
        json_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Make HTTP PATCH call to Airflow API.

        Args:
            endpoint: API endpoint path (without base path)
            json_data: JSON body to send

        Returns:
            Parsed JSON response

        Raises:
            NotFoundError: If endpoint returns 404
            ReadOnlyError: If AF_READ_ONLY is set
            Exception: For other HTTP errors
        """
        _assert_writable(f"PATCH {endpoint}")
        headers, auth = self._setup_auth()
        headers["Accept"] = "application/json"
        headers["Content-Type"] = "application/json"
        url = f"{self.airflow_url}{self.api_base_path}/{endpoint}"

        with httpx.Client(timeout=30.0, verify=self._verify) as client:
            response = client.patch(url, json=json_data, headers=headers, auth=auth)

            if response.status_code == 404:
                raise NotFoundError(endpoint)

            response.raise_for_status()
            return response.json()

    def _delete(
        self,
        endpoint: str,
    ) -> dict[str, Any]:
        """Make HTTP DELETE call to Airflow API.

        Args:
            endpoint: API endpoint path (without base path)

        Returns:
            Parsed JSON response (or empty dict if no content)

        Raises:
            NotFoundError: If endpoint returns 404
            ReadOnlyError: If AF_READ_ONLY is set
            Exception: For other HTTP errors
        """
        _assert_writable(f"DELETE {endpoint}")
        headers, auth = self._setup_auth()
        headers["Accept"] = "application/json"
        url = f"{self.airflow_url}{self.api_base_path}/{endpoint}"

        with httpx.Client(timeout=30.0, verify=self._verify) as client:
            response = client.delete(url, headers=headers, auth=auth)

            if response.status_code == 404:
                raise NotFoundError(endpoint)

            response.raise_for_status()
            # DELETE often returns 204 No Content
            if response.status_code == 204 or not response.text:
                return {}
            return response.json()

    def raw_request(
        self,
        method: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
        json_data: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        raw_endpoint: bool = False,
    ) -> dict[str, Any]:
        """Make raw HTTP request to Airflow API.

        This method provides direct access to any Airflow REST API endpoint,
        similar to `gh api` for GitHub. It automatically handles authentication
        and API version prefixes based on the Airflow version.

        Args:
            method: HTTP method (GET, POST, PATCH, PUT, DELETE)
            endpoint: API endpoint path (e.g., "dags" or "/dags")
            params: Query parameters
            json_data: JSON body for POST/PATCH/PUT requests
            headers: Additional headers to include
            raw_endpoint: If True, use endpoint path as-is without API version prefix.
                         Useful for endpoints like /health that don't have version prefix.

        Returns:
            Dict with 'status_code', 'headers', 'body' keys containing the raw response.

        Example:
            # GET /api/v1/dags (AF2) or /api/v2/dags (AF3)
            adapter.raw_request("GET", "dags")

            # GET /health (no version prefix)
            adapter.raw_request("GET", "health", raw_endpoint=True)

            # POST with JSON body
            adapter.raw_request("POST", "variables", json_data={"key": "x", "value": "y"})
        """
        if method.upper() != "GET":
            _assert_writable(f"{method.upper()} {endpoint}")

        auth_headers, auth = self._setup_auth()
        all_headers = {**auth_headers, **(headers or {})}

        # Build URL: with or without version prefix
        endpoint = endpoint.lstrip("/")
        if raw_endpoint:
            url = f"{self.airflow_url}/{endpoint}"
        else:
            url = f"{self.airflow_url}{self.api_base_path}/{endpoint}"

        with httpx.Client(timeout=30.0, verify=self._verify) as client:
            response = client.request(
                method=method.upper(),
                url=url,
                params=params,
                json=json_data,
                headers=all_headers,
                auth=auth,
            )

        # Parse body - handle empty responses and non-JSON
        body: Any = None
        if response.text:
            try:
                body = response.json()
            except ValueError:
                # Not JSON, return as text
                body = response.text

        return {
            "status_code": response.status_code,
            "headers": dict(response.headers),
            "body": body,
        }

    def _handle_not_found(self, endpoint: str, alternative: str | None = None) -> dict[str, Any]:
        """Create a structured response for unavailable endpoints.

        Args:
            endpoint: The endpoint that was not found
            alternative: Suggested alternative approach

        Returns:
            Dict with availability info and alternative
        """
        result: dict[str, Any] = {
            "available": False,
            "note": f"Endpoint '{endpoint}' not available in Airflow {self.version}",
        }
        if alternative:
            result["alternative"] = alternative
        return result

    def _filter_passwords(self, data: dict[str, Any]) -> dict[str, Any]:
        """Filter password fields from connection data for security.

        Args:
            data: Dict containing connection data

        Returns:
            Dict with passwords filtered out
        """
        if "connections" in data:
            for conn in data["connections"]:
                if "password" in conn:
                    conn["password"] = "***FILTERED***"  # nosec B105
        return data

    # DAG Operations
    @abstractmethod
    def list_dags(self, limit: int = 100, offset: int = 0, **kwargs: Any) -> dict[str, Any]:
        """List all DAGs."""

    @abstractmethod
    def get_dag(self, dag_id: str) -> dict[str, Any]:
        """Get details of a specific DAG."""

    @abstractmethod
    def get_dag_source(self, dag_id: str) -> dict[str, Any]:
        """Get source code of a DAG."""

    @abstractmethod
    def pause_dag(self, dag_id: str) -> dict[str, Any]:
        """Pause a DAG to prevent new runs from being scheduled.

        Args:
            dag_id: The ID of the DAG to pause

        Returns:
            Updated DAG details with is_paused=True
        """

    @abstractmethod
    def unpause_dag(self, dag_id: str) -> dict[str, Any]:
        """Unpause a DAG to allow new runs to be scheduled.

        Args:
            dag_id: The ID of the DAG to unpause

        Returns:
            Updated DAG details with is_paused=False
        """

    # DAG Run Operations
    @abstractmethod
    def list_dag_runs(
        self, dag_id: str | None = None, limit: int = 100, offset: int = 0, **kwargs: Any
    ) -> dict[str, Any]:
        """List DAG runs."""

    @abstractmethod
    def get_dag_run(self, dag_id: str, dag_run_id: str) -> dict[str, Any]:
        """Get details of a specific DAG run."""

    @abstractmethod
    def trigger_dag_run(
        self, dag_id: str, logical_date: str | None = None, conf: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Trigger a new DAG run.

        Args:
            dag_id: The ID of the DAG to trigger
            logical_date: Optional logical/execution date for the run
            conf: Optional configuration dictionary to pass to the DAG run

        Returns:
            Details of the triggered DAG run
        """

    # Task Operations
    @abstractmethod
    def list_tasks(self, dag_id: str) -> dict[str, Any]:
        """List all tasks in a DAG."""

    @abstractmethod
    def get_task(self, dag_id: str, task_id: str) -> dict[str, Any]:
        """Get details of a specific task."""

    @abstractmethod
    def get_task_instance(self, dag_id: str, dag_run_id: str, task_id: str) -> dict[str, Any]:
        """Get details of a task instance."""

    @abstractmethod
    def get_task_instances(
        self, dag_id: str, dag_run_id: str, limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        """List all task instances for a DAG run.

        Args:
            dag_id: DAG ID
            dag_run_id: DAG run ID
            limit: Maximum number of task instances to return
            offset: Offset for pagination
        """

    def get_all_task_instances(
        self, dag_id: str, dag_run_id: str, page_size: int = 100, max_pages: int = 1000
    ) -> dict[str, Any]:
        """Return every task instance, or raise if the listing is incomplete.

        Follow ``total_entries`` because Airflow may clamp the requested page
        size. ``max_pages`` bounds requests for very large runs. Missing or
        invalid totals are errors, since completeness cannot be established.
        Duplicate identities are errors because page boundaries may shift
        between requests; pagination does not provide an atomic snapshot.
        Missing endpoints and interrupted pagination must not look like a
        complete listing with no failures. Works with both Airflow 2 and 3.
        """
        if page_size < 1 or max_pages < 1:
            raise ValueError("page_size and max_pages must be positive")
        merged: list[dict[str, Any]] = []
        seen: set[tuple[str, int]] = set()
        for _ in range(max_pages):
            page = self.get_task_instances(dag_id, dag_run_id, limit=page_size, offset=len(merged))
            batch = page.get("task_instances")
            if page.get("available") is False or not isinstance(batch, list):
                raise RuntimeError("Task instance listing unavailable or missing task_instances")
            total = page.get("total_entries")
            if type(total) is not int or total < 0:
                raise ValueError("Invalid total_entries in task instance response")
            for task in batch:
                identity = (task["task_id"], task.get("map_index", -1))
                if identity in seen:
                    raise RuntimeError(
                        f"Incomplete task instance listing: duplicate task instance {identity}"
                    )
                seen.add(identity)
            merged.extend(batch)
            if len(merged) == total:
                return {"task_instances": merged, "total_entries": total}
            if not batch or len(merged) > total:
                raise RuntimeError(
                    f"Incomplete task instance listing: received {len(merged)} of {total}"
                )
        raise RuntimeError(f"Incomplete task instance listing: exceeded {max_pages} pages")

    @abstractmethod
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
        """

    # Asset/Dataset Operations
    @abstractmethod
    def list_assets(self, limit: int = 100, offset: int = 0, **kwargs: Any) -> dict[str, Any]:
        """List assets/datasets."""

    @abstractmethod
    def list_asset_events(
        self,
        limit: int = 100,
        offset: int = 0,
        source_dag_id: str | None = None,
        source_run_id: str | None = None,
        source_task_id: str | None = None,
    ) -> dict[str, Any]:
        """List asset/dataset events with optional filters.

        Args:
            limit: Maximum number of events to return
            offset: Offset for pagination
            source_dag_id: Filter by DAG that produced the event
            source_run_id: Filter by DAG run that produced the event
            source_task_id: Filter by task that produced the event

        Returns:
            Dict with 'asset_events' list (normalized key for both Airflow 2/3)
        """

    @abstractmethod
    def get_dag_run_upstream_asset_events(
        self,
        dag_id: str,
        dag_run_id: str,
    ) -> dict[str, Any]:
        """Get asset events that triggered a specific DAG run.

        This is used to verify causation - which asset events caused this
        DAG run to be scheduled (data-aware scheduling).

        Args:
            dag_id: The DAG ID
            dag_run_id: The DAG run ID

        Returns:
            Dict with 'asset_events' list showing which events triggered this run
        """

    # Event Log Operations
    @abstractmethod
    def list_event_logs(
        self,
        limit: int = DEFAULT_LIMIT,
        offset: int = DEFAULT_OFFSET,
        dag_id: str | None = None,
        dag_run_id: str | None = None,
        task_id: str | None = None,
        owner: str | None = None,
        event: str | None = None,
        after: str | None = None,
        before: str | None = None,
    ) -> dict[str, Any]:
        """List Airflow audit records in descending event log ID order.

        Args:
            limit: Maximum number of records to return (default: 100)
            offset: Offset for pagination (default: 0)
            dag_id: Filter by DAG ID
            dag_run_id: Filter by DAG run ID
            task_id: Filter by task ID
            owner: Filter by the account that performed the action
            event: Filter by the exact Airflow event name
            after: Only include actions after this ISO 8601 timestamp with timezone
            before: Only include actions before this ISO 8601 timestamp with timezone

        Returns:
            Dict with event_logs and total_entries
        """

    @abstractmethod
    def get_event_log(self, event_log_id: int) -> dict[str, Any]:
        """Get a single audit record by ID.

        Args:
            event_log_id: ID of the event log entry

        Returns:
            Dict with the event log entry, including extra
        """

    # Variable Operations
    @abstractmethod
    def list_variables(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List Airflow variables."""

    @abstractmethod
    def get_variable(self, variable_key: str) -> dict[str, Any]:
        """Get a specific variable."""

    # Connection Operations
    @abstractmethod
    def list_connections(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List Airflow connections (passwords filtered)."""

    # Pool Operations
    @abstractmethod
    def list_pools(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List Airflow pools."""

    @abstractmethod
    def get_pool(self, pool_name: str) -> dict[str, Any]:
        """Get details of a specific pool."""

    # DAG Statistics and Warnings
    @abstractmethod
    def get_dag_stats(self, dag_ids: list[str] | None = None) -> dict[str, Any]:
        """Get DAG run statistics by state.

        Args:
            dag_ids: Optional list of DAG IDs to get stats for.
        """

    @abstractmethod
    def list_dag_warnings(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List DAG warnings."""

    @abstractmethod
    def list_import_errors(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List import errors from DAG files."""

    # Plugin and Provider Operations
    @abstractmethod
    def list_plugins(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """List installed Airflow plugins."""

    @abstractmethod
    def list_providers(self) -> dict[str, Any]:
        """List installed Airflow provider packages."""

    # System Operations
    @abstractmethod
    def get_version(self) -> dict[str, Any]:
        """Get Airflow version info."""

    @abstractmethod
    def get_config(self) -> dict[str, Any]:
        """Get Airflow configuration."""

    @abstractmethod
    def get_openapi_spec(self) -> dict[str, Any]:
        """Get the OpenAPI specification for the Airflow API.

        Returns:
            Parsed OpenAPI spec as a dict with 'openapi', 'paths', etc.
        """

    # DAG Run Mutation Operations
    @abstractmethod
    def delete_dag_run(self, dag_id: str, dag_run_id: str) -> dict[str, Any]:
        """Delete a specific DAG run.

        Args:
            dag_id: The ID of the DAG
            dag_run_id: The ID of the DAG run to delete

        Returns:
            Empty dict on success (HTTP 204)
        """

    @abstractmethod
    def clear_dag_run(
        self,
        dag_id: str,
        dag_run_id: str,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Clear a DAG run to allow re-execution of all its tasks.

        This resets the DAG run and its task instances so they can be
        re-executed by the scheduler.

        Args:
            dag_id: The ID of the DAG
            dag_run_id: The ID of the DAG run to clear
            dry_run: If True, return what would be cleared without clearing

        Returns:
            Dict with list of task instances that were (or would be) cleared
        """

    # Task Instance Operations
    @abstractmethod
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
        """
