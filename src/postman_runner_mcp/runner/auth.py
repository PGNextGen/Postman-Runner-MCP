"""Authentication handler for Postman collections.

Supports multiple auth strategies: Bearer Token, Basic Auth, API Key,
and OAuth2 (client credentials and password grant).
"""

from __future__ import annotations

import base64
from typing import Any

from .variables import VariableStore


class AuthHandler:
    """Resolves authentication configuration into HTTP headers or query params.

    Reads Postman auth definitions and produces the appropriate
    Authorization header or query parameter for each request.
    """

    def __init__(self, variable_store: VariableStore) -> None:
        """Initialize with a reference to the variable store.

        Args:
            variable_store: Shared variable store for resolving auth values.
        """
        self._store = variable_store

    def resolve_auth(
        self,
        auth: dict[str, Any],
        headers: dict[str, str],
        query_params: dict[str, str],
    ) -> None:
        """Apply authentication to headers or query params in-place.

        Args:
            auth: Postman auth configuration object.
            headers: Mutable headers dict to update.
            query_params: Mutable query params dict to update.
        """
        auth_type = auth.get("type", "noauth")

        match auth_type:
            case "bearer":
                self._apply_bearer(auth, headers)
            case "basic":
                self._apply_basic(auth, headers)
            case "apikey":
                self._apply_apikey(auth, headers, query_params)
            case "oauth2":
                self._apply_oauth2(auth, headers)
            case "noauth" | _:
                pass

    def _apply_bearer(self, auth: dict[str, Any], headers: dict[str, str]) -> None:
        """Apply Bearer token authentication."""
        bearer_items = auth.get("bearer", [])
        for item in bearer_items:
            if item.get("key") == "token":
                token = self._store.substitute(item.get("value", ""))
                if token:
                    headers["Authorization"] = f"Bearer {token}"
                break

    def _apply_basic(self, auth: dict[str, Any], headers: dict[str, str]) -> None:
        """Apply Basic authentication (Base64 encoded username:password)."""
        basic_items = auth.get("basic", [])
        username = ""
        password = ""

        for item in basic_items:
            key = item.get("key", "")
            value = self._store.substitute(item.get("value", ""))
            if key == "username":
                username = value
            elif key == "password":
                password = value

        if username or password:
            credentials = base64.b64encode(f"{username}:{password}".encode()).decode()
            headers["Authorization"] = f"Basic {credentials}"

    def _apply_apikey(
        self,
        auth: dict[str, Any],
        headers: dict[str, str],
        query_params: dict[str, str],
    ) -> None:
        """Apply API Key authentication (header or query param)."""
        apikey_items = auth.get("apikey", [])
        key_name = ""
        key_value = ""
        add_to = "header"

        for item in apikey_items:
            item_key = item.get("key", "")
            if item_key == "key":
                key_name = self._store.substitute(item.get("value", ""))
            elif item_key == "value":
                key_value = self._store.substitute(item.get("value", ""))
            elif item_key == "in":
                add_to = item.get("value", "header")

        if key_name and key_value:
            if add_to == "header":
                headers[key_name] = key_value
            else:
                query_params[key_name] = key_value

    def _apply_oauth2(self, auth: dict[str, Any], headers: dict[str, str]) -> None:
        """Apply OAuth2 token (uses stored access token)."""
        oauth2_items = auth.get("oauth2", [])
        for item in oauth2_items:
            if item.get("key") == "accessToken":
                token = self._store.substitute(item.get("value", ""))
                if token:
                    headers["Authorization"] = f"Bearer {token}"
                break
