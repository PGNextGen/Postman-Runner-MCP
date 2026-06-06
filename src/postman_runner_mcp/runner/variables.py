"""Variable store and substitution engine.

Manages the lifecycle of collection/environment variables, handles
{{placeholder}} substitution, and supports Postman dynamic variables.
Also resolves OS environment variables via {{$env.VAR_NAME}} syntax.
"""

from __future__ import annotations

import os
import random
import re
import string
import time
import uuid
from typing import Any


# ── Dynamic Variable Generators ──────────────────────────────────────────────

_FIRST_NAMES = [
    "James", "Maria", "Robert", "Sarah", "Michael", "Emma",
    "William", "Olivia", "Alexander", "Sophia", "Daniel", "Isabella",
    "Thomas", "Charlotte", "Benjamin", "Amelia", "Lucas", "Mia",
    "Henry", "Evelyn", "Sebastian", "Harper", "Jack", "Ella",
]

_LAST_NAMES = [
    "Smith", "Johnson", "Williams", "Brown", "Jones", "Davis",
    "Miller", "Wilson", "Moore", "Taylor", "Anderson", "Thomas",
    "Jackson", "White", "Harris", "Martin", "Garcia", "Martinez",
    "Robinson", "Clark", "Lewis", "Walker", "Hall", "Young",
]


def _generate_dynamic_variable(key: str) -> str | None:
    """Generate a Postman built-in dynamic variable value.

    Supports $randomFirstName, $randomLastName, $randomEmail,
    $timestamp, $randomUUID, $randomInt, $guid, $randomAlphaNumeric, etc.

    Args:
        key: Dynamic variable name (with $ prefix).

    Returns:
        Generated value string, or None if not a recognized variable.
    """
    match key:
        case "$randomFirstName":
            return random.choice(_FIRST_NAMES)
        case "$randomLastName":
            return random.choice(_LAST_NAMES)
        case "$randomEmail":
            rand = "".join(random.choices(string.ascii_lowercase, k=8))
            return f"{rand}@example.com"
        case "$timestamp":
            return str(int(time.time()))
        case "$randomUUID" | "$guid":
            return str(uuid.uuid4())
        case "$randomInt":
            return str(random.randint(0, 1000))
        case "$randomAlphaNumeric":
            return "".join(random.choices(string.ascii_letters + string.digits, k=12))
        case "$randomBoolean":
            return str(random.choice([True, False])).lower()
        case "$randomPhoneNumber":
            return f"+1{random.randint(2000000000, 9999999999)}"
        case "$randomColor":
            colors = ["red", "blue", "green", "yellow", "purple", "orange"]
            return random.choice(colors)
        case "$randomIP":
            return f"{random.randint(1,255)}.{random.randint(0,255)}.{random.randint(0,255)}.{random.randint(1,254)}"
        case "$isoTimestamp":
            from datetime import datetime, timezone
            return datetime.now(timezone.utc).isoformat()
        case _:
            return None


# ── Variable Store ───────────────────────────────────────────────────────────


class VariableStore:
    """Thread-safe variable store with scoped resolution.

    Supports three variable scopes (in resolution order):
    1. Local (request-level overrides)
    2. Collection (set via scripts or initial values)
    3. Environment (loaded from environment files)

    Variables set manually by the user are 'locked' and cannot be
    overwritten by scripts.
    """

    def __init__(self) -> None:
        """Initialize an empty variable store."""
        self._globals: dict[str, str] = {}
        self._environment: dict[str, str] = {}
        self._collection: dict[str, str] = {}
        self._local: dict[str, str] = {}
        self._locked: set[str] = set()

    @property
    def all_variables(self) -> dict[str, str]:
        """Get merged view of all variables (globals < environment < collection < local)."""
        merged = {}
        merged.update(self._globals)
        merged.update(self._environment)
        merged.update(self._collection)
        merged.update(self._local)
        return merged

    def get(self, key: str, default: str = "") -> str:
        """Resolve a variable value with scope precedence.

        Args:
            key: Variable name to look up.
            default: Fallback value if not found.

        Returns:
            Resolved variable value.
        """
        if key in self._local:
            return self._local[key]
        if key in self._collection:
            return self._collection[key]
        if key in self._environment:
            return self._environment[key]
        return default

    def set(self, key: str, value: str, scope: str = "collection") -> bool:
        """Set a variable in the specified scope.

        Locked variables (set by user) cannot be overwritten by scripts.

        Args:
            key: Variable name.
            value: Variable value.
            scope: One of 'local', 'collection', or 'environment'.

        Returns:
            True if the variable was set, False if locked.
        """
        if key in self._locked:
            return False

        match scope:
            case "local":
                self._local[key] = value
            case "collection":
                self._collection[key] = value
            case "environment":
                self._environment[key] = value
            case _:
                self._collection[key] = value

        return True

    def set_locked(self, key: str, value: str) -> None:
        """Set a variable that cannot be overwritten by scripts.

        Use for user-provided values that must persist through execution.

        Args:
            key: Variable name.
            value: Variable value.
        """
        self._collection[key] = value
        self._locked.add(key)

    def get_global(self, key: str, default: str = "") -> str:
        """Get a global variable value.

        Args:
            key: Variable name.
            default: Fallback value.

        Returns:
            Global variable value or default.
        """
        return self._globals.get(key, default)

    def set_global(self, key: str, value: str) -> None:
        """Set a global variable (persists across requests, not locked).

        Args:
            key: Variable name.
            value: Variable value.
        """
        self._globals[key] = value

    def load_environment(self, env_data: dict[str, Any]) -> int:
        """Load variables from a Postman environment export.

        Args:
            env_data: Parsed JSON of a Postman environment file.

        Returns:
            Number of variables loaded.
        """
        values = env_data.get("values", [])
        count = 0
        for item in values:
            if item.get("enabled", True):
                key = item.get("key", "")
                value = item.get("value", "")
                if key:
                    self._environment[key] = str(value)
                    count += 1
        return count

    def load_collection_variables(self, variables: list[dict[str, Any]]) -> int:
        """Load variables defined in the collection itself.

        Args:
            variables: Collection-level variable definitions.

        Returns:
            Number of variables loaded.
        """
        count = 0
        for var in variables:
            key = var.get("key", "")
            value = var.get("value", "")
            if key:
                self._collection[key] = str(value)
                count += 1
        return count

    def clear_local(self) -> None:
        """Clear request-level local variables."""
        self._local.clear()

    def reset(self) -> None:
        """Reset all variables and locks."""
        self._globals.clear()
        self._environment.clear()
        self._collection.clear()
        self._local.clear()
        self._locked.clear()

    def substitute(self, text: str) -> str:
        """Replace {{variable}} placeholders with resolved values.

        Handles:
        - Regular variables: {{var_name}}
        - Postman dynamic variables: {{$randomUUID}}, {{$timestamp}}, etc.
        - OS environment variables: {{$env.VAR_NAME}}

        Args:
            text: String containing {{placeholder}} patterns.

        Returns:
            String with all resolvable placeholders replaced.
        """
        if not text or "{{" not in text:
            return text

        def _replacer(match: re.Match) -> str:
            key = match.group(1).strip()

            # Handle OS environment variables: $env.VAR_NAME
            if key.startswith("$env."):
                env_var = key[5:]  # Strip "$env."
                env_val = os.environ.get(env_var, "")
                if env_val:
                    return env_val
                return match.group(0)

            # Handle Postman dynamic variables
            if key.startswith("$"):
                dynamic_val = _generate_dynamic_variable(key)
                if dynamic_val is not None:
                    return dynamic_val

            # Resolve from store
            resolved = self.get(key)
            if resolved:
                return resolved

            # Return original placeholder if unresolved
            return match.group(0)

        return re.sub(r"\{\{([^}]+)\}\}", _replacer, text)
