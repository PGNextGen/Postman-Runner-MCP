"""Core execution engine for Postman collections.

Orchestrates the full lifecycle: parsing → variable resolution →
request execution → script interpretation → result aggregation.

Supports:
- Sequential and parallel execution
- Retry with exponential backoff
- Data-driven iterations (CSV/JSON)
- OAuth2 auto-token management
"""

from __future__ import annotations

import http.client
import json
import logging
import ssl
import time
import urllib.parse
from pathlib import Path
from typing import Any

from .auth import AuthHandler
from .data_driven import DataFileLoader
from .js_engine import JSEngine, HAS_JS_ENGINE
from .models import CollectionInfo, ParsedRequest, RequestResult, RunSummary
from .oauth2 import OAuth2Client, OAuth2Config
from .parallel import ParallelExecutor
from .retry import RetryConfig, execute_with_retry
from .scripts import ScriptInterpreter
from .variables import VariableStore

logger = logging.getLogger(__name__)


class CollectionRunner:
    """Generic Postman Collection v2.1 executor.

    Loads any Postman collection JSON, resolves variables, executes
    requests sequentially, and chains variables between requests via
    test scripts.

    Usage:
        runner = CollectionRunner()
        runner.load_collection("/path/to/collection.json")
        runner.load_environment("/path/to/environment.json")  # optional
        summary = runner.run()
    """

    def __init__(
        self,
        timeout: int = 30,
        verify_ssl: bool = False,
        follow_redirects: bool = False,
        retry_config: RetryConfig | None = None,
        oauth2_config: OAuth2Config | None = None,
    ) -> None:
        """Initialize the collection runner.

        Args:
            timeout: HTTP request timeout in seconds.
            verify_ssl: Whether to verify SSL certificates.
            follow_redirects: Whether to follow HTTP redirects.
            retry_config: Optional retry configuration for failed requests.
            oauth2_config: Optional OAuth2 config for auto-token management.
        """
        self._timeout = timeout
        self._verify_ssl = verify_ssl
        self._follow_redirects = follow_redirects
        self._retry_config = retry_config

        self._store = VariableStore()
        self._scripts = ScriptInterpreter(self._store)
        self._auth_handler = AuthHandler(self._store)

        # JS engine (V8) — primary script executor if available
        self._js_engine = JSEngine(self._store)
        if self._js_engine.available:
            logger.info("V8 JS engine available — using real JavaScript execution")
        else:
            logger.info("V8 not available — using regex-based script interpreter (fallback)")

        # OAuth2 client
        self._oauth2: OAuth2Client | None = None
        if oauth2_config:
            self._oauth2 = OAuth2Client(oauth2_config)
            self._oauth2_var_name = oauth2_config.variable_name

        self._collection: dict[str, Any] | None = None
        self._collection_info: CollectionInfo | None = None
        self._requests: list[ParsedRequest] = []

    @property
    def variables(self) -> VariableStore:
        """Access the variable store for manual overrides."""
        return self._store

    @property
    def collection_info(self) -> CollectionInfo | None:
        """Metadata about the currently loaded collection."""
        return self._collection_info

    def load_collection(self, collection_path: str | Path) -> CollectionInfo:
        """Load a Postman v2.1 collection JSON file.

        Args:
            collection_path: Absolute or relative path to collection file.

        Returns:
            CollectionInfo with metadata about the loaded collection.

        Raises:
            FileNotFoundError: If the collection file doesn't exist.
            ValueError: If the JSON is invalid or not a Postman collection.
        """
        path = Path(collection_path)
        if not path.exists():
            raise FileNotFoundError(f"Collection not found: {path}")

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        # Validate it's a Postman collection
        info = data.get("info", {})
        if not info:
            raise ValueError(f"Invalid Postman collection: missing 'info' field in {path.name}")

        self._collection = data
        self._collection_path = path

        # Load collection-level variables
        collection_vars = data.get("variable", [])
        self._store.load_collection_variables(collection_vars)

        # Parse requests
        self._requests = self._flatten_items(data.get("item", []))

        # Build metadata
        folders = [
            item["name"] for item in data.get("item", [])
            if "item" in item
        ]

        self._collection_info = CollectionInfo(
            name=info.get("name", path.stem),
            description=info.get("description", ""),
            schema_version=info.get("schema", ""),
            total_requests=len(self._requests),
            folders=folders,
        )

        logger.info(
            "Loaded collection '%s' with %d requests",
            self._collection_info.name,
            len(self._requests),
        )
        return self._collection_info

    def load_environment(self, environment_path: str | Path) -> int:
        """Load a Postman environment JSON file.

        Args:
            environment_path: Path to the environment export file.

        Returns:
            Number of variables loaded.

        Raises:
            FileNotFoundError: If the environment file doesn't exist.
        """
        path = Path(environment_path)
        if not path.exists():
            raise FileNotFoundError(f"Environment file not found: {path}")

        with open(path, "r", encoding="utf-8") as f:
            env_data = json.load(f)

        count = self._store.load_environment(env_data)
        logger.info("Loaded %d environment variables from '%s'", count, path.name)
        return count

    def load_environment_from_dict(self, variables: dict[str, str]) -> int:
        """Load environment variables from a plain dictionary.

        Args:
            variables: Key-value pairs to set as environment variables.

        Returns:
            Number of variables loaded.
        """
        for key, value in variables.items():
            self._store.set(key, str(value), scope="environment")
        return len(variables)

    def set_variable(self, key: str, value: str, locked: bool = True) -> None:
        """Set a single variable manually.

        Args:
            key: Variable name.
            value: Variable value.
            locked: If True, scripts cannot overwrite this value.
        """
        if locked:
            self._store.set_locked(key, value)
        else:
            self._store.set(key, value)

    def run(
        self,
        folder: str | None = None,
        stop_on_error: bool = False,
        dry_run: bool = False,
        request_delay_ms: int = 0,
    ) -> RunSummary:
        """Execute requests from the loaded collection.

        Args:
            folder: Filter to run only requests within this folder (substring match).
            stop_on_error: Stop execution on first non-2xx response.
            dry_run: Log requests without making HTTP calls.
            request_delay_ms: Delay between requests in milliseconds.

        Returns:
            RunSummary with all results and statistics.

        Raises:
            RuntimeError: If no collection is loaded.
        """
        if not self._requests:
            raise RuntimeError("No collection loaded. Call load_collection() first.")

        # Fetch OAuth2 token if configured
        if self._oauth2:
            try:
                token = self._oauth2.get_token()
                self._store.set(self._oauth2_var_name, token)
                logger.info("OAuth2 token set as variable '%s'", self._oauth2_var_name)
            except RuntimeError as e:
                logger.error("OAuth2 token fetch failed: %s", e)

        # Filter by folder
        targets = self._requests
        if folder:
            targets = [
                r for r in targets
                if folder.lower() in r.folder_path.lower()
            ]

        if not targets:
            return RunSummary(
                collection_name=self._collection_info.name if self._collection_info else "unknown",
                total_requests=0,
                passed=0,
                failed=0,
            )

        start_time = time.time()
        results: list[RequestResult] = []

        for i, parsed_req in enumerate(targets, 1):
            # Refresh OAuth2 token if expired
            if self._oauth2 and not self._oauth2.has_valid_token:
                try:
                    token = self._oauth2.get_token()
                    self._store.set(self._oauth2_var_name, token)
                except RuntimeError:
                    pass

            # Run pre-request scripts
            if self._js_engine.available:
                for event in parsed_req.events:
                    if event.get("listen") == "prerequest":
                        script = "\n".join(event.get("script", {}).get("exec", []))
                        if script.strip():
                            self._js_engine.execute_prerequest(script, parsed_req.name)
            else:
                self._scripts.run_prerequest(parsed_req.events)

            if dry_run:
                url = self._resolve_url(parsed_req.url)
                results.append(RequestResult(
                    name=parsed_req.name,
                    method=parsed_req.method,
                    url=url,
                    status_code=0,
                    response_body="(dry run)",
                    success=True,
                    folder_path=parsed_req.folder_path,
                ))
                continue

            # Execute request (with retry if configured)
            if self._retry_config:
                result = execute_with_retry(
                    lambda req=parsed_req: self._execute_request(req),
                    self._retry_config,
                )
            else:
                result = self._execute_request(parsed_req)

            results.append(result)

            # Run test scripts
            if result.response_body or result.success:
                if self._js_engine.available:
                    for event in parsed_req.events:
                        if event.get("listen") == "test":
                            script = "\n".join(event.get("script", {}).get("exec", []))
                            if script.strip():
                                vars_set = self._js_engine.execute_test(
                                    script,
                                    result.response_body,
                                    result.response_headers,
                                    result.status_code,
                                    parsed_req.name,
                                )
                                result.variables_set.update(vars_set)
                    # Get assertion results
                    result.assertions = self._js_engine.get_assertions()
                else:
                    vars_set = self._scripts.run_test(
                        parsed_req.events,
                        result.response_body,
                        result.response_headers,
                        status_code=result.status_code,
                    )
                    result.variables_set = vars_set
                    result.assertions = self._scripts.evaluate_assertions(
                        parsed_req.events, result.status_code
                    )

            # Stop on error
            if not result.success and stop_on_error:
                logger.warning("Stopping on error: %s", result.error)
                break

            # Delay between requests
            if request_delay_ms > 0 and i < len(targets):
                time.sleep(request_delay_ms / 1000.0)

        total_ms = (time.time() - start_time) * 1000
        passed = sum(1 for r in results if r.success)
        failed = sum(1 for r in results if not r.success)

        return RunSummary(
            collection_name=self._collection_info.name if self._collection_info else "unknown",
            total_requests=len(results),
            passed=passed,
            failed=failed,
            duration_ms=total_ms,
            variables=self._store.all_variables,
            results=results,
        )

    def run_parallel(
        self,
        folder: str | None = None,
        max_workers: int = 5,
    ) -> RunSummary:
        """Execute requests in parallel (no variable chaining).

        Use this when requests are independent of each other.
        Variable chaining between requests does NOT work in parallel mode.

        Args:
            folder: Optional folder filter.
            max_workers: Maximum concurrent requests.

        Returns:
            RunSummary with all results.
        """
        if not self._requests:
            raise RuntimeError("No collection loaded. Call load_collection() first.")

        targets = self._requests
        if folder:
            targets = [r for r in targets if folder.lower() in r.folder_path.lower()]

        executor = ParallelExecutor(max_workers=max_workers)
        start_time = time.time()

        results = executor.execute_batch(targets, self._execute_request)

        total_ms = (time.time() - start_time) * 1000
        passed = sum(1 for r in results if r.success)
        failed = sum(1 for r in results if not r.success)

        return RunSummary(
            collection_name=self._collection_info.name if self._collection_info else "unknown",
            total_requests=len(results),
            passed=passed,
            failed=failed,
            duration_ms=total_ms,
            variables=self._store.all_variables,
            results=results,
        )

    def run_iterations(
        self,
        data_file: str | Path | None = None,
        data: list[dict[str, str]] | None = None,
        folder: str | None = None,
        stop_on_error: bool = False,
    ) -> list[RunSummary]:
        """Run the collection multiple times with different data sets.

        Similar to Postman's "Iteration Data" feature. Each iteration
        loads a row of data as variables before executing the collection.

        Args:
            data_file: Path to CSV/JSON/JSONL data file.
            data: Direct list of variable dicts (alternative to file).
            folder: Optional folder filter.
            stop_on_error: Stop all iterations on first error.

        Returns:
            List of RunSummary, one per iteration.
        """
        if data_file:
            iterations = DataFileLoader.load(data_file)
        elif data:
            iterations = DataFileLoader.from_dict_list(data)
        else:
            raise ValueError("Provide either data_file or data parameter")

        summaries: list[RunSummary] = []

        for i, row in enumerate(iterations, 1):
            logger.info("Iteration %d/%d: %s", i, len(iterations), row)

            # Reset variable store to clean state for each iteration
            # but keep environment and locked variables
            for key, value in row.items():
                self._store.set(key, value, scope="local")

            summary = self.run(folder=folder, stop_on_error=stop_on_error)
            summaries.append(summary)

            # Clear local variables for next iteration
            self._store.clear_local()

            if stop_on_error and summary.failed > 0:
                logger.warning("Stopping iterations due to failure in iteration %d", i)
                break

        return summaries

    def list_requests(self, folder: str | None = None) -> list[dict[str, str]]:
        """List all requests in the collection.

        Args:
            folder: Optional folder filter (substring match).

        Returns:
            List of dicts with 'name', 'method', 'path', and 'url' keys.
        """
        targets = self._requests
        if folder:
            targets = [
                r for r in targets
                if folder.lower() in r.folder_path.lower()
            ]

        return [
            {
                "name": req.name,
                "method": req.method,
                "path": req.folder_path,
                "url": self._resolve_url(req.url),
            }
            for req in targets
        ]

    # ── Private: Request Execution ───────────────────────────────────────────

    def _execute_request(self, parsed: ParsedRequest) -> RequestResult:
        """Execute a single HTTP request.

        Args:
            parsed: Parsed request definition.

        Returns:
            RequestResult with response data.
        """
        method = parsed.method
        url = self._resolve_url(parsed.url)
        headers = self._build_headers(parsed)
        query_params: dict[str, str] = {}

        # Build body — check for multipart file upload first
        body: str | bytes | None
        content_type_override: str | None = None
        if self._has_file_upload(parsed):
            content_type_override, body = self._build_multipart_body(parsed)
        else:
            body = self._build_body(parsed)

        # Apply content-type override for multipart
        if content_type_override:
            headers["Content-Type"] = content_type_override

        # Apply authentication
        auth = parsed.auth
        if not auth and self._collection:
            auth = self._collection.get("auth", {})
        if auth:
            self._auth_handler.resolve_auth(auth, headers, query_params)

        # Append query params from auth
        if query_params:
            separator = "&" if "?" in url else "?"
            params_str = urllib.parse.urlencode(query_params)
            url = f"{url}{separator}{params_str}"

        start_time = time.time()

        try:
            parsed_url = urllib.parse.urlparse(url)
            host = parsed_url.hostname or ""
            port = parsed_url.port
            path = parsed_url.path or "/"
            if parsed_url.query:
                path += f"?{parsed_url.query}"

            # SSL context
            ctx = ssl.create_default_context()
            if not self._verify_ssl:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE

            # Create connection
            if parsed_url.scheme == "https":
                conn = http.client.HTTPSConnection(
                    host, port=port, context=ctx, timeout=self._timeout
                )
            else:
                conn = http.client.HTTPConnection(
                    host, port=port, timeout=self._timeout
                )

            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()

            status_code = response.status
            response_body = response.read().decode("utf-8", errors="replace")
            response_headers = {h[0]: h[1] for h in response.getheaders()}

            conn.close()

            duration_ms = (time.time() - start_time) * 1000
            success = 200 <= status_code < 300

            return RequestResult(
                name=parsed.name,
                method=method,
                url=url,
                status_code=status_code,
                response_body=response_body,
                response_headers=response_headers,
                success=success,
                duration_ms=duration_ms,
                error=None if success else response_body[:300],
                folder_path=parsed.folder_path,
            )

        except Exception as e:
            duration_ms = (time.time() - start_time) * 1000
            return RequestResult(
                name=parsed.name,
                method=method,
                url=url,
                status_code=0,
                response_body="",
                response_headers={},
                success=False,
                duration_ms=duration_ms,
                error=f"Connection error: {type(e).__name__}: {e}",
                folder_path=parsed.folder_path,
            )

    # ── Private: URL Resolution ──────────────────────────────────────────────

    def _resolve_url(self, url_obj: dict[str, Any] | str) -> str:
        """Resolve a Postman URL object to a full URL string."""
        if isinstance(url_obj, str):
            return self._store.substitute(url_obj)

        raw = url_obj.get("raw", "")
        resolved = self._store.substitute(raw)

        # Handle path variables (:var_name)
        variables = url_obj.get("variable", [])
        for var in variables:
            key = var.get("key", "")
            value = self._store.substitute(var.get("value", ""))
            resolved = resolved.replace(f":{key}", value)

        return resolved

    # ── Private: Headers ─────────────────────────────────────────────────────

    def _build_headers(self, parsed: ParsedRequest) -> dict[str, str]:
        """Build HTTP headers from request definition."""
        headers: dict[str, str] = {}

        for h in parsed.headers:
            if not h.get("disabled", False):
                key = h.get("key", "")
                value = self._store.substitute(h.get("value", ""))
                if key:
                    headers[key] = value

        # Set content-type based on body mode
        body = parsed.body
        mode = body.get("mode", "")
        if mode == "raw":
            options = body.get("options", {}).get("raw", {})
            lang = options.get("language", "")
            if lang == "json":
                headers.setdefault("Content-Type", "application/json")
            elif lang == "xml":
                headers.setdefault("Content-Type", "application/xml")
            elif lang == "text":
                headers.setdefault("Content-Type", "text/plain")
        elif mode == "urlencoded":
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

        return headers

    # ── Private: Body ────────────────────────────────────────────────────────

    def _build_body(self, parsed: ParsedRequest) -> str | None:
        """Build request body from definition."""
        body = parsed.body
        mode = body.get("mode")

        if mode == "raw":
            raw = body.get("raw", "")
            return self._store.substitute(raw)

        elif mode == "urlencoded":
            params = body.get("urlencoded", [])
            encoded = urllib.parse.urlencode({
                p["key"]: self._store.substitute(p.get("value", ""))
                for p in params
                if not p.get("disabled", False) and p.get("key")
            })
            return encoded

        elif mode == "formdata":
            params = body.get("formdata", [])
            encoded = urllib.parse.urlencode({
                p["key"]: self._store.substitute(p.get("value", ""))
                for p in params
                if p.get("type") == "text" and not p.get("disabled", False)
            })
            return encoded

        elif mode == "graphql":
            graphql = body.get("graphql", {})
            query = self._store.substitute(graphql.get("query", ""))
            variables_str = self._store.substitute(graphql.get("variables", "{}"))
            payload = {"query": query, "variables": json.loads(variables_str) if variables_str else {}}
            return json.dumps(payload)

        return None

    # ── Private: File Upload ─────────────────────────────────────────────────

    def _has_file_upload(self, parsed: ParsedRequest) -> bool:
        """Check if the request contains file upload fields."""
        body = parsed.body
        if body.get("mode") != "formdata":
            return False
        return any(
            field.get("type") == "file"
            for field in body.get("formdata", [])
            if not field.get("disabled", False)
        )

    def _build_multipart_body(self, parsed: ParsedRequest) -> tuple[str, bytes]:
        """Build multipart/form-data body supporting file uploads.

        Returns:
            Tuple of (content_type_header, body_bytes).
        """
        import mimetypes
        import uuid as uuid_mod

        boundary = f"----PostmanRunnerBoundary{uuid_mod.uuid4().hex[:16]}"
        parts: list[bytes] = []

        for field in parsed.body.get("formdata", []):
            if field.get("disabled", False):
                continue

            key = field["key"]

            if field.get("type") == "file":
                src = field.get("src", "")
                if isinstance(src, list):
                    src = src[0] if src else ""

                if src.startswith("postman-cloud://"):
                    # Cloud file — use file_map or generate placeholder
                    mapped_path = getattr(self, "_file_map", {}).get(src, "")
                    if mapped_path and Path(mapped_path).exists():
                        src = mapped_path
                    else:
                        # Generate minimal valid JPEG placeholder (1x1 px)
                        content_type = field.get("contentType", "application/octet-stream")
                        file_data = bytes([
                            0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x10, 0x4A, 0x46,
                            0x49, 0x46, 0x00, 0x01, 0x01, 0x00, 0x00, 0x01,
                            0x00, 0x01, 0x00, 0x00, 0xFF, 0xD9,
                        ])
                        parts.append(
                            f"--{boundary}\r\n"
                            f'Content-Disposition: form-data; name="{key}"; filename="{key}.jpg"\r\n'
                            f"Content-Type: {content_type}\r\n\r\n".encode()
                            + file_data + b"\r\n"
                        )
                        continue

                # Local file
                file_path = Path(self._store.substitute(src))
                if file_path.exists():
                    content_type = field.get(
                        "contentType",
                        mimetypes.guess_type(str(file_path))[0] or "application/octet-stream",
                    )
                    with open(file_path, "rb") as f:
                        file_data = f.read()
                    parts.append(
                        f"--{boundary}\r\n"
                        f'Content-Disposition: form-data; name="{key}"; filename="{file_path.name}"\r\n'
                        f"Content-Type: {content_type}\r\n\r\n".encode()
                        + file_data + b"\r\n"
                    )
                else:
                    # File not found — placeholder byte
                    content_type = field.get("contentType", "application/octet-stream")
                    parts.append(
                        f"--{boundary}\r\n"
                        f'Content-Disposition: form-data; name="{key}"; filename="{key}.bin"\r\n'
                        f"Content-Type: {content_type}\r\n\r\n".encode()
                        + b"\x00" + b"\r\n"
                    )
            else:
                # Text field
                value = self._store.substitute(field.get("value", ""))
                parts.append(
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
                    f"{value}\r\n".encode()
                )

        parts.append(f"--{boundary}--\r\n".encode())
        return f"multipart/form-data; boundary={boundary}", b"".join(parts)

    # ── Private: Collection Parsing ──────────────────────────────────────────

    def _flatten_items(
        self,
        items: list[dict[str, Any]],
        path: str = "",
    ) -> list[ParsedRequest]:
        """Recursively flatten collection tree into ordered request list.

        Args:
            items: List of Postman item objects.
            path: Current folder path for hierarchy tracking.

        Returns:
            Flat list of ParsedRequest objects in execution order.
        """
        results: list[ParsedRequest] = []

        for item in items:
            name = item.get("name", "")
            current_path = f"{path} > {name}" if path else name

            if "request" in item:
                request = item["request"]
                parsed = ParsedRequest(
                    name=name,
                    folder_path=current_path,
                    method=request.get("method", "GET"),
                    url=request.get("url", ""),
                    headers=request.get("header", []),
                    body=request.get("body", {}),
                    auth=request.get("auth", {}),
                    events=item.get("event", []),
                    raw_item=item,
                )
                results.append(parsed)

            if "item" in item:
                results.extend(self._flatten_items(item["item"], current_path))

        return results
