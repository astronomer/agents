"""Environment variable interpolation for config values."""

from __future__ import annotations

import os
import re


def interpolate_env_vars(value: str, allowed_prefixes: tuple[str, ...] | None = None) -> str:
    """Replace ${VAR} patterns with environment variable values.

    Args:
        value: String that may contain ${VAR} patterns
        allowed_prefixes: When set, only variables whose names start with one
            of these prefixes may be read

    Returns:
        String with environment variables expanded

    Raises:
        ValueError: If an environment variable is not set or not allowed
    """
    pattern = re.compile(r"\$\{([^}]+)\}")

    def replace_var(match: re.Match[str]) -> str:
        var_name = match.group(1)
        if allowed_prefixes is not None and not var_name.startswith(allowed_prefixes):
            raise ValueError(
                f"Environment variable '{var_name}' cannot be read from a project config "
                f"file; rename it to start with {' or '.join(allowed_prefixes)}"
            )
        env_value = os.environ.get(var_name)
        if env_value is None:
            raise ValueError(f"Environment variable '{var_name}' is not set")
        return env_value

    return pattern.sub(replace_var, value)


def interpolate_config_value(
    value: str | None, allowed_prefixes: tuple[str, ...] | None = None
) -> str | None:
    """Interpolate environment variables in a config value if present.

    Args:
        value: Optional string that may contain ${VAR} patterns
        allowed_prefixes: Passed to ``interpolate_env_vars``

    Returns:
        Interpolated string or None if input is None
    """
    if value is None:
        return None
    return interpolate_env_vars(value, allowed_prefixes)
