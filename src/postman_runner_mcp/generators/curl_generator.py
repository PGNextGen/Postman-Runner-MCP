"""cURL command generator.

Converts Postman collection requests into executable cURL commands.
Useful for debugging, sharing with team members, and scripting.
"""

from __future__ import annotations

import json
import shlex
from typing import Any

from ..runner.models import ParsedRequest
from ..runner.variables import VariableStore


class CurlGenerator:
    """Generates cURL commands from Postman request definitions.

    Handles headers, body (raw, form-encoded, form-data),
    authentication, and query parameters.
    """

    def __init__(self, variable_store: VariableStore | None = None) -> None:
        """Initialize the generator.

        Args:
            variable_store: Optional variable store for substitution.
                           If None, placeholders remain unresolved.
        """
        self._store = variable_store or VariableStore()

    def generate(self, request: ParsedRequest, resolve_variables: bool = True) -> str:
        """Generate a cURL command from a parsed request.

        Args:
            request: ParsedRequest object to convert.
            resolve_variables: If True, substitute {{variables}} with values.

        Returns:
            Complete cURL command string.
        """
        parts: list[str] = ["curl"]

        # Method
        method = request.method.upper()
        if method != "GET":
            parts.append(f"-X {method}")

        # URL
        url = self._resolve_url(request.url, resolve_variables)
        parts.append(shlex.quote(url))

        # Headers
        headers = self._build_headers(request, resolve_variables)
        for key, value in headers.items():
            parts.append(f"-H {shlex.quote(f'{key}: {value}')}")

        # Auth
        auth_header = self._build_auth(request.auth, resolve_variables)
        if auth_header:
            parts.append(f"-H {shlex.quote(auth_header)}")

        # Body
        body = self._build_body(request, resolve_variables)
        if body:
            parts.append(f"-d {shlex.quote(body)}")

        # Formatting
        return " \\\n  ".join(parts)

    def generate_all(
        self,
        requests: list[ParsedRequest],
        resolve_variables: bool = True,
    ) -> str:
        """Generate cURL commands for multiple requests.

        Args:
            requests: List of ParsedRequest objects.
            resolve_variables: If True, substitute variables.

        Returns:
            Multi-line string with all cURL commands separated by blank lines.
        """
        commands: list[str] = []
        for i, req in enumerate(requests, 1):
            header = f"# {i}. {req.name} [{req.method}]"
            curl = self.generate(req, resolve_variables)
            commands.append(f"{header}\n{curl}")
        return "\n\n".join(commands)

    def _resolve_url(self, url_obj: dict[str, Any] | str, resolve: bool) -> str:
        """Resolve URL object to string."""
        if isinstance(url_obj, str):
            return self._sub(url_obj, resolve)

        raw = url_obj.get("raw", "")
        resolved = self._sub(raw, resolve)

        # Path variables
        for var in url_obj.get("variable", []):
            key = var.get("key", "")
            value = self._sub(var.get("value", ""), resolve)
            resolved = resolved.replace(f":{key}", value)

        return resolved

    def _build_headers(self, request: ParsedRequest, resolve: bool) -> dict[str, str]:
        """Build headers dict."""
        headers: dict[str, str] = {}
        for h in request.headers:
            if not h.get("disabled", False):
                key = h.get("key", "")
                value = self._sub(h.get("value", ""), resolve)
                if key:
                    headers[key] = value

        # Content-Type from body mode
        body = request.body
        mode = body.get("mode", "")
        if mode == "raw":
            lang = body.get("options", {}).get("raw", {}).get("language", "")
            if lang == "json":
                headers.setdefault("Content-Type", "application/json")
        elif mode == "urlencoded":
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

        return headers

    def _build_auth(self, auth: dict[str, Any], resolve: bool) -> str:
        """Build auth header string."""
        auth_type = auth.get("type", "noauth")

        if auth_type == "bearer":
            for item in auth.get("bearer", []):
                if item.get("key") == "token":
                    token = self._sub(item.get("value", ""), resolve)
                    return f"Authorization: Bearer {token}"
        elif auth_type == "basic":
            username = password = ""
            for item in auth.get("basic", []):
                if item.get("key") == "username":
                    username = self._sub(item.get("value", ""), resolve)
                elif item.get("key") == "password":
                    password = self._sub(item.get("value", ""), resolve)
            if username:
                return f"Authorization: Basic (base64: {username}:{password})"

        return ""

    def _build_body(self, request: ParsedRequest, resolve: bool) -> str:
        """Build request body."""
        body = request.body
        mode = body.get("mode")

        if mode == "raw":
            raw = body.get("raw", "")
            return self._sub(raw, resolve)
        elif mode == "urlencoded":
            params = body.get("urlencoded", [])
            pairs = [
                f"{p['key']}={self._sub(p.get('value', ''), resolve)}"
                for p in params
                if not p.get("disabled", False) and p.get("key")
            ]
            return "&".join(pairs)
        elif mode == "formdata":
            params = body.get("formdata", [])
            pairs = [
                f"{p['key']}={self._sub(p.get('value', ''), resolve)}"
                for p in params
                if p.get("type") == "text" and not p.get("disabled", False)
            ]
            return "&".join(pairs)

        return ""

    def _sub(self, text: str, resolve: bool) -> str:
        """Substitute variables if requested."""
        if resolve:
            return self._store.substitute(text)
        return text
