"""OAuth2 auto-token acquisition and refresh.

Supports Client Credentials and Password grant types for automatic
token fetching before collection execution. Detects token expiry
and refreshes mid-run when needed.
"""

from __future__ import annotations

import http.client
import json
import logging
import ssl
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class OAuth2Config:
    """OAuth2 configuration for automatic token management.

    Attributes:
        token_url: Token endpoint URL (e.g., https://auth.example.com/oauth/token).
        client_id: OAuth2 client identifier.
        client_secret: OAuth2 client secret.
        grant_type: One of 'client_credentials' or 'password'.
        username: Username (required for password grant).
        password: Password (required for password grant).
        scope: Space-separated list of scopes.
        audience: API audience/resource identifier.
        extra_params: Additional parameters to include in the token request.
        variable_name: Variable name to store the access token (default: 'access_token').
        verify_ssl: Whether to verify SSL on the token endpoint.
    """

    token_url: str
    client_id: str
    client_secret: str
    grant_type: str = "client_credentials"
    username: str = ""
    password: str = ""
    scope: str = ""
    audience: str = ""
    extra_params: dict[str, str] | None = None
    variable_name: str = "access_token"
    verify_ssl: bool = False


@dataclass
class TokenResponse:
    """Parsed OAuth2 token response.

    Attributes:
        access_token: The access token string.
        token_type: Token type (usually 'Bearer').
        expires_in: Token lifetime in seconds.
        refresh_token: Optional refresh token.
        scope: Granted scopes.
        fetched_at: Timestamp when the token was fetched.
    """

    access_token: str
    token_type: str = "Bearer"
    expires_in: int = 3600
    refresh_token: str = ""
    scope: str = ""
    fetched_at: float = 0.0

    @property
    def is_expired(self) -> bool:
        """Check if the token is expired (with 60s buffer)."""
        if self.fetched_at == 0:
            return True
        elapsed = time.time() - self.fetched_at
        return elapsed >= (self.expires_in - 60)  # 60s safety buffer


class OAuth2Client:
    """Handles OAuth2 token acquisition and refresh.

    Automatically fetches tokens before collection runs and can
    detect expiry to refresh mid-run.
    """

    def __init__(self, config: OAuth2Config) -> None:
        """Initialize with OAuth2 configuration.

        Args:
            config: OAuth2 configuration with credentials and endpoints.
        """
        self._config = config
        self._token: TokenResponse | None = None

    @property
    def current_token(self) -> TokenResponse | None:
        """Get the current token (may be expired)."""
        return self._token

    @property
    def has_valid_token(self) -> bool:
        """Check if we have a non-expired token."""
        return self._token is not None and not self._token.is_expired

    def fetch_token(self) -> TokenResponse:
        """Fetch a new access token from the token endpoint.

        Returns:
            TokenResponse with the new access token.

        Raises:
            RuntimeError: If token fetch fails.
        """
        params: dict[str, str] = {
            "grant_type": self._config.grant_type,
            "client_id": self._config.client_id,
            "client_secret": self._config.client_secret,
        }

        if self._config.grant_type == "password":
            params["username"] = self._config.username
            params["password"] = self._config.password

        if self._config.scope:
            params["scope"] = self._config.scope

        if self._config.audience:
            params["audience"] = self._config.audience

        if self._config.extra_params:
            params.update(self._config.extra_params)

        # Make the token request
        body = urllib.parse.urlencode(params)
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        }

        parsed_url = urllib.parse.urlparse(self._config.token_url)
        host = parsed_url.hostname or ""
        port = parsed_url.port
        path = parsed_url.path or "/"
        if parsed_url.query:
            path += f"?{parsed_url.query}"

        try:
            ctx = ssl.create_default_context()
            if not self._config.verify_ssl:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE

            if parsed_url.scheme == "https":
                conn = http.client.HTTPSConnection(host, port=port, context=ctx, timeout=15)
            else:
                conn = http.client.HTTPConnection(host, port=port, timeout=15)

            conn.request("POST", path, body=body, headers=headers)
            response = conn.getresponse()
            response_body = response.read().decode("utf-8")
            conn.close()

            if response.status != 200:
                raise RuntimeError(
                    f"OAuth2 token fetch failed [{response.status}]: {response_body[:200]}"
                )

            data = json.loads(response_body)
            self._token = TokenResponse(
                access_token=data.get("access_token", ""),
                token_type=data.get("token_type", "Bearer"),
                expires_in=data.get("expires_in", 3600),
                refresh_token=data.get("refresh_token", ""),
                scope=data.get("scope", ""),
                fetched_at=time.time(),
            )

            logger.info(
                "OAuth2 token fetched (expires in %ds, type: %s)",
                self._token.expires_in,
                self._token.token_type,
            )
            return self._token

        except json.JSONDecodeError as e:
            raise RuntimeError(f"Invalid JSON in token response: {e}") from e
        except Exception as e:
            if isinstance(e, RuntimeError):
                raise
            raise RuntimeError(f"OAuth2 token fetch failed: {e}") from e

    def get_token(self) -> str:
        """Get a valid access token, fetching/refreshing if needed.

        Returns:
            Access token string.

        Raises:
            RuntimeError: If unable to obtain a valid token.
        """
        if self.has_valid_token:
            return self._token.access_token  # type: ignore[union-attr]

        token = self.fetch_token()
        return token.access_token

    def refresh_if_needed(self) -> bool:
        """Refresh the token if it's expired.

        Returns:
            True if token was refreshed, False if still valid.
        """
        if self.has_valid_token:
            return False

        self.fetch_token()
        return True
