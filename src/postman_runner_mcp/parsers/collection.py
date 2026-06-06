"""Postman Collection v2.1 parser.

Validates and extracts metadata from Postman collection JSON files.
Supports both exported files and Postman API responses.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Supported schema versions
SUPPORTED_SCHEMAS = [
    "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
    "https://schema.getpostman.com/json/collection/v2.0.0/collection.json",
]


class CollectionParser:
    """Parser for Postman Collection v2.1 JSON files.

    Validates the collection structure and provides utilities for
    extracting metadata, listing requests, and identifying folders.
    """

    @staticmethod
    def validate(collection_path: str | Path) -> dict[str, Any]:
        """Validate and load a Postman collection file.

        Args:
            collection_path: Path to the collection JSON file.

        Returns:
            Parsed collection dictionary.

        Raises:
            FileNotFoundError: If the file doesn't exist.
            ValueError: If the file is not a valid Postman collection.
        """
        path = Path(collection_path)
        if not path.exists():
            raise FileNotFoundError(f"Collection file not found: {path}")

        if not path.suffix == ".json":
            raise ValueError(f"Expected .json file, got: {path.suffix}")

        with open(path, "r", encoding="utf-8") as f:
            try:
                data = json.load(f)
            except json.JSONDecodeError as e:
                raise ValueError(f"Invalid JSON in {path.name}: {e}") from e

        # Validate required fields
        if "info" not in data:
            raise ValueError(f"Missing 'info' field — not a Postman collection: {path.name}")

        if "item" not in data:
            raise ValueError(f"Missing 'item' field — empty collection: {path.name}")

        # Validate schema version (warn only)
        schema = data.get("info", {}).get("schema", "")
        if schema and schema not in SUPPORTED_SCHEMAS:
            logger.warning(
                "Collection uses unsupported schema '%s'. Attempting to parse anyway.",
                schema,
            )

        return data

    @staticmethod
    def get_info(data: dict[str, Any]) -> dict[str, str]:
        """Extract collection metadata.

        Args:
            data: Parsed collection dictionary.

        Returns:
            Dict with 'name', 'description', 'schema', 'id' keys.
        """
        info = data.get("info", {})
        return {
            "name": info.get("name", "Untitled Collection"),
            "description": info.get("description", ""),
            "schema": info.get("schema", ""),
            "id": info.get("_postman_id", ""),
        }

    @staticmethod
    def list_folders(data: dict[str, Any]) -> list[dict[str, Any]]:
        """List top-level folders in the collection.

        Args:
            data: Parsed collection dictionary.

        Returns:
            List of dicts with 'name', 'description', and 'request_count'.
        """
        folders = []
        for item in data.get("item", []):
            if "item" in item:
                count = CollectionParser._count_requests(item.get("item", []))
                folders.append({
                    "name": item.get("name", ""),
                    "description": item.get("description", ""),
                    "request_count": count,
                })
        return folders

    @staticmethod
    def _count_requests(items: list[dict[str, Any]]) -> int:
        """Recursively count requests in an item tree."""
        count = 0
        for item in items:
            if "request" in item:
                count += 1
            if "item" in item:
                count += CollectionParser._count_requests(item["item"])
        return count
