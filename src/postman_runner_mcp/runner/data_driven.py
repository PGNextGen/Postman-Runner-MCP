"""Data-driven iteration support for collection runs.

Enables running a collection multiple times with different data sets,
similar to Postman's Collection Runner "iteration data" feature.
Supports CSV and JSON data files.
"""

from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class DataFileLoader:
    """Loads iteration data from CSV or JSON files.

    Supports:
    - CSV files: each row is one iteration, headers become variable names
    - JSON files: array of objects, each object is one iteration
    - JSON Lines: each line is a separate JSON object
    """

    @staticmethod
    def load(file_path: str | Path) -> list[dict[str, str]]:
        """Load iteration data from a file.

        Auto-detects format based on file extension.

        Args:
            file_path: Path to the data file (.csv, .json, or .jsonl).

        Returns:
            List of dictionaries, each representing one iteration's variables.

        Raises:
            FileNotFoundError: If the file doesn't exist.
            ValueError: If the file format is unsupported or invalid.
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Data file not found: {path}")

        suffix = path.suffix.lower()

        if suffix == ".csv":
            return DataFileLoader._load_csv(path)
        elif suffix == ".json":
            return DataFileLoader._load_json(path)
        elif suffix == ".jsonl":
            return DataFileLoader._load_jsonl(path)
        else:
            raise ValueError(
                f"Unsupported data file format: '{suffix}'. "
                f"Supported: .csv, .json, .jsonl"
            )

    @staticmethod
    def _load_csv(path: Path) -> list[dict[str, str]]:
        """Load data from a CSV file."""
        rows: list[dict[str, str]] = []
        with open(path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                # Convert all values to strings
                rows.append({k: str(v) for k, v in row.items() if k})
        logger.info("Loaded %d iterations from CSV: %s", len(rows), path.name)
        return rows

    @staticmethod
    def _load_json(path: Path) -> list[dict[str, str]]:
        """Load data from a JSON file (array of objects)."""
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        if isinstance(data, list):
            rows = [{k: str(v) for k, v in item.items()} for item in data if isinstance(item, dict)]
        elif isinstance(data, dict):
            # Single object = single iteration
            rows = [{k: str(v) for k, v in data.items()}]
        else:
            raise ValueError(f"Expected JSON array or object, got: {type(data).__name__}")

        logger.info("Loaded %d iterations from JSON: %s", len(rows), path.name)
        return rows

    @staticmethod
    def _load_jsonl(path: Path) -> list[dict[str, str]]:
        """Load data from a JSON Lines file."""
        rows: list[dict[str, str]] = []
        with open(path, "r", encoding="utf-8") as f:
            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        rows.append({k: str(v) for k, v in obj.items()})
                except json.JSONDecodeError as e:
                    logger.warning("Skipping invalid JSON on line %d: %s", line_num, e)

        logger.info("Loaded %d iterations from JSONL: %s", len(rows), path.name)
        return rows

    @staticmethod
    def from_dict_list(data: list[dict[str, Any]]) -> list[dict[str, str]]:
        """Convert a list of dictionaries to iteration data.

        Args:
            data: List of dictionaries with any value types.

        Returns:
            Normalized list with all values as strings.
        """
        return [{k: str(v) for k, v in item.items()} for item in data]
