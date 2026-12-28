"""Shared utility functions for CLI and MCP server."""

from collections import Counter
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from astro_airflow_mcp.constants import DEFAULT_LIMIT, FAILED_TASK_STATES


def quote_path_segment(value: str) -> str:
    """Percent-encode a single Airflow REST API URL path segment.

    Encodes reserved characters such as ``/``, ``?``, ``#``, ``+``, and ``%``
    so identifiers containing them remain within a single path segment instead
    of breaking routing or enabling path traversal. Dot-segments (``.`` and
    ``..``) are also percent-encoded so HTTP clients never collapse them during
    URL normalization, while RFC 3986 unreserved characters (including ``~``
    used as Airflow's wildcard) are preserved.

    Raises:
        ValueError: If ``value`` is empty.
    """
    if not value:
        raise ValueError("Path segment must not be empty")
    if value == ".":
        return "%2E"
    if value == "..":
        return "%2E%2E"
    return quote(value, safe="")


def normalize_airflow_url(url: str) -> str:
    """Strip query string, fragment, and trailing slash from an Airflow base URL.

    API URLs are built by concatenation (eg ``f"{airflow_url}/api/v2/version"``),
    so a stored URL like ``https://host/dep?orgId=foo`` produces the malformed
    ``https://host/dep?orgId=foo/api/v2/version`` — the path stays at ``/dep``
    and ``/api/...`` ends up inside the query string. Normalizing once at the
    boundary keeps every downstream call safe.

    Any userinfo (``user:password@``) is also dropped: credentials are supplied
    separately via the token/basic-auth getters, and the normalized URL can end
    up in logs and in structured tool errors surfaced to the model.
    """
    if not url:
        return url
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    # Strip any ``user:password@`` userinfo while preserving host[:port] (and
    # IPv6 brackets) verbatim.
    netloc = parts.netloc.rsplit("@", 1)[-1]
    return urlunsplit((parts.scheme, netloc, path, "", ""))


def filter_connection_passwords(connections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter sensitive fields from connections.

    Returns connection metadata with passwords excluded for security.

    Args:
        connections: List of connection dicts from the Airflow API

    Returns:
        List of connections with only safe fields included
    """
    return [
        {
            "connection_id": conn.get("connection_id"),
            "conn_type": conn.get("conn_type"),
            "description": conn.get("description"),
            "host": conn.get("host"),
            "port": conn.get("port"),
            "schema": conn.get("schema"),
            "login": conn.get("login"),
            "extra": conn.get("extra"),
        }
        for conn in connections
    ]


def extract_failed_tasks(task_instances: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract failed task info from task instances.

    Args:
        task_instances: List of task instance dicts from the Airflow API

    Returns:
        List of failed task details with relevant fields
    """
    return [
        {
            "task_id": task.get("task_id"),
            "map_index": task.get("map_index"),
            "state": task.get("state"),
            "try_number": task.get("try_number"),
            "start_date": task.get("start_date"),
            "end_date": task.get("end_date"),
        }
        for task in task_instances
        if task.get("state") in FAILED_TASK_STATES
    ]


def summarize_task_instances(task_instances: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize every instance, retaining only a bounded sample of full details.

    Counts and compact failed-task details cover the complete listing. The
    sample prioritizes failed, then upstream_failed instances before other
    states. MCP and CLI diagnostics share this format.
    """
    state_order = {"failed": 0, "upstream_failed": 1}
    sample = sorted(task_instances, key=lambda task: state_order.get(task.get("state"), 2))[
        :DEFAULT_LIMIT
    ]
    return {
        "task_instances": sample,
        "task_instances_returned": len(sample),
        "task_instances_truncated": len(sample) < len(task_instances),
        "summary": {
            "total_tasks": len(task_instances),
            "state_counts": dict(
                Counter(task.get("state") or "unknown" for task in task_instances)
            ),
            "failed_tasks": extract_failed_tasks(task_instances),
        },
    }


def wrap_list_response(
    items: list[dict[str, Any]], key_name: str, data: dict[str, Any]
) -> dict[str, Any]:
    """Wrap API list response with pagination metadata.

    Args:
        items: List of items from the API
        key_name: Name for the items key in response (e.g., 'dags', 'dag_runs')
        data: Original API response data (for total_entries)

    Returns:
        Dict with pagination metadata
    """
    total_entries = data.get("total_entries", len(items))
    return {
        f"total_{key_name}": total_entries,
        "returned_count": len(items),
        key_name: items,
    }
