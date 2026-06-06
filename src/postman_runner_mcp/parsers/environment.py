"""Postman Environment file parser.

Handles loading and validating Postman environment exports
(.postman_environment.json files).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class EnvironmentParser:
    """Parser for Postman environment export files.

    Validates the environment structure and extracts variables
    with their enabled/disabled state.
    """

    @staticmethod
    def load(environment_path: str | Path) -> dict[str, Any]:
        """Load and validate a Postman environment file.

        Args:
            environment_path: Path to the environment JSON file.

        Returns:
            Parsed environment dictionary.

        Raises:
            FileNotFoundError: If the file doesn't exist.
            ValueError: If the file is not a valid Postman environment.
        """
        path = Path(environment_path)
        if not path.exists():
            raise FileNotFoundError(f"Environment file not found: {path}")

        with open(path, "r", encoding="utf-8") as f:
            try:
                data = json.load(f)
            except json.JSONDecodeError as e:
                raise ValueError(f"Invalid JSON in {path.name}: {e}") from e

        # Validate — environment files have 'values' array
        if "values" not in data:
            # Check if it's a simple key-value dict (alternative format)
            if isinstance(data, dict) and not any(k in data for k in ("info", "item")):
                # Convert flat dict to environment format
                return {
                    "name": path.stem,
                    "values": [
                        {"key": k, "value": str(v), "enabled": True}
                        for k, v in data.items()
                    ],
                }
            raise ValueError(
                f"Missing 'values' field — not a Postman environment: {path.name}"
            )

        return data

    @staticmethod
    def extract_variables(data: dict[str, Any]) -> dict[str, str]:
        """Extract enabled variables as a flat dictionary.

        Args:
            data: Parsed environment dictionary.

        Returns:
            Dictionary of enabled variable key-value pairs.
        """
        variables: dict[str, str] = {}
        for item in data.get("values", []):
            if item.get("enabled", True):
                key = item.get("key", "")
                value = item.get("value", "")
                if key:
                    variables[key] = str(value)
        return variables

    @staticmethod
    def get_info(data: dict[str, Any]) -> dict[str, Any]:
        """Extract environment metadata.

        Args:
            data: Parsed environment dictionary.

        Returns:
            Dict with 'name', 'id', 'total_variables', 'enabled_variables'.
        """
        values = data.get("values", [])
        enabled = sum(1 for v in values if v.get("enabled", True))
        return {
            "name": data.get("name", "Unknown Environment"),
            "id": data.get("id", ""),
            "total_variables": len(values),
            "enabled_variables": enabled,
        }
