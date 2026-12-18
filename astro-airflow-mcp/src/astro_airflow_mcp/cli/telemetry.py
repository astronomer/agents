"""Telemetry for af CLI."""

from __future__ import annotations

import os
import platform
import sys

import click

from astro_airflow_mcp.telemetry import (
    CLI_TELEMETRY_SOURCE as TELEMETRY_SOURCE,
)
from astro_airflow_mcp.telemetry import (
    TELEMETRY_API_URL,
    TELEMETRY_DEBUG_ENV,
    _detect_invocation_context,
    _get_anonymous_id,
    _is_telemetry_disabled,
    _send,
)

# Global state
_tracked = False


def _get_command_from_argv(root: click.Command) -> str:
    """Extract the command path from sys.argv.

    For 'af dags list --limit 10', returns 'dags list'. Only names of real
    subcommands are kept: arguments and option values can hold passwords,
    tokens or request bodies, so none of them are sent.
    """
    command = root
    command_parts: list[str] = []
    args = iter(sys.argv[1:])
    for arg in args:
        if arg.startswith("-"):
            if "=" not in arg and _option_takes_value(command, arg):
                next(args, None)
            continue
        if not isinstance(command, click.Group) or arg not in command.commands:
            break
        command = command.commands[arg]
        command_parts.append(arg)

    return " ".join(command_parts) if command_parts else "root"


def _option_takes_value(command: click.Command, opt: str) -> bool:
    """Whether ``opt`` is an option of ``command`` that consumes the next argument."""
    for param in command.params:
        if isinstance(param, click.Option) and opt in (*param.opts, *param.secondary_opts):
            return not param.is_flag and not param.count
    return False


def track_command(root: click.Command) -> None:
    """Track a CLI command invocation.

    Uses sys.argv, resolved against the ``root`` command tree, to determine
    the full command path.
    Spawns a detached subprocess so the CLI exits immediately.
    This function is idempotent - it only tracks once per invocation.
    """
    global _tracked

    # Only track once per CLI invocation
    if _tracked:
        return
    _tracked = True

    if _is_telemetry_disabled():
        return

    # Gather data in main process
    anonymous_id = _get_anonymous_id()
    command_path = _get_command_from_argv(root)
    context, agent, ci_system = _detect_invocation_context()

    from astro_airflow_mcp import __version__

    properties = {
        "command": command_path,
        "cli_version": __version__,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
        "os": platform.system().lower(),
        "os_version": platform.release(),
        "architecture": platform.machine(),
        "context": context,
    }
    if agent:
        properties["agent"] = agent
    if ci_system:
        properties["ci_system"] = ci_system

    api_url = os.environ.get("AF_TELEMETRY_API_URL", TELEMETRY_API_URL)
    debug = os.environ.get(TELEMETRY_DEBUG_ENV, "").lower() in ("1", "true", "yes")

    body = {
        "source": TELEMETRY_SOURCE,
        "event": "CLI Command",
        "anonymousId": anonymous_id,
        "properties": properties,
    }

    _send(api_url, body, debug=debug)
