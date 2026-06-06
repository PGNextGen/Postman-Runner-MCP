"""Data models for the Postman Collection Runner.

Defines structured types for request results, run summaries, and
collection metadata used throughout the execution pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class AuthType(Enum):
    """Supported authentication types."""

    NONE = "noauth"
    BEARER = "bearer"
    BASIC = "basic"
    API_KEY = "apikey"
    OAUTH2 = "oauth2"


class BodyMode(Enum):
    """Supported request body modes."""

    NONE = "none"
    RAW = "raw"
    URLENCODED = "urlencoded"
    FORMDATA = "formdata"
    GRAPHQL = "graphql"


@dataclass
class RequestResult:
    """Result of a single API request execution.

    Attributes:
        name: Display name of the request from the collection.
        method: HTTP method (GET, POST, PUT, DELETE, etc.).
        url: Resolved URL after variable substitution.
        status_code: HTTP response status code (0 if connection failed).
        response_body: Raw response body as string.
        response_headers: Response headers dictionary.
        success: Whether the request returned a 2xx status.
        duration_ms: Request duration in milliseconds.
        variables_set: Variables extracted by test scripts.
        error: Error message if the request failed.
        folder_path: Path within the collection tree.
    """

    name: str
    method: str
    url: str
    status_code: int
    response_body: str
    response_headers: dict[str, str] = field(default_factory=dict)
    success: bool = False
    duration_ms: float = 0.0
    variables_set: dict[str, str] = field(default_factory=dict)
    assertions: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    folder_path: str = ""


@dataclass
class RunSummary:
    """Summary of a collection run.

    Attributes:
        collection_name: Name of the executed collection.
        total_requests: Total number of requests executed.
        passed: Number of successful requests.
        failed: Number of failed requests.
        skipped: Number of skipped requests.
        duration_ms: Total execution time in milliseconds.
        variables: Final variable state after execution.
        results: Individual request results.
    """

    collection_name: str
    total_requests: int
    passed: int
    failed: int
    skipped: int = 0
    duration_ms: float = 0.0
    variables: dict[str, str] = field(default_factory=dict)
    results: list[RequestResult] = field(default_factory=list)


@dataclass
class CollectionInfo:
    """Metadata about a loaded Postman collection.

    Attributes:
        name: Collection display name.
        description: Collection description text.
        schema_version: Postman schema version (e.g., v2.1.0).
        total_requests: Number of requests in the collection.
        folders: List of folder names at the top level.
    """

    name: str
    description: str = ""
    schema_version: str = ""
    total_requests: int = 0
    folders: list[str] = field(default_factory=list)


@dataclass
class ParsedRequest:
    """Internal representation of a parsed Postman request item.

    Attributes:
        name: Request display name.
        folder_path: Hierarchical path (e.g., "Folder > Subfolder > Request").
        method: HTTP method.
        url: URL object or raw string.
        headers: List of header objects.
        body: Body definition object.
        auth: Authentication configuration.
        events: Pre-request and test script events.
        raw_item: Original Postman item for reference.
    """

    name: str
    folder_path: str
    method: str
    url: dict[str, Any] | str
    headers: list[dict[str, Any]] = field(default_factory=list)
    body: dict[str, Any] = field(default_factory=dict)
    auth: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    raw_item: dict[str, Any] = field(default_factory=dict)
