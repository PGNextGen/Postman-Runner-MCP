"""Script interpreter for Postman pre-request and test scripts.

Supports:
- pm.environment.set / pm.collectionVariables.set / pm.variables.set
- pm.globals.get / pm.globals.set
- pm.response.json() property access
- pm.response.headers.get("Header-Name")
- pm.test() assertions with pm.response.to.have.status()
- String concatenation, Date.now()
- if/else conditionals (simple patterns)
- Number() type casting and arithmetic
- Location header extraction patterns
"""

from __future__ import annotations

import json
import random
import re
import time
from typing import Any

from .variables import VariableStore


class ScriptInterpreter:
    """Interprets Postman JavaScript scripts."""

    def __init__(self, variable_store: VariableStore) -> None:
        self._store = variable_store
        self._last_response_headers: dict[str, str] = {}
        self._last_status_code: int = 0

    @property
    def response_headers(self) -> dict[str, str]:
        return self._last_response_headers

    @response_headers.setter
    def response_headers(self, headers: dict[str, str]) -> None:
        self._last_response_headers = headers

    def run_prerequest(self, events: list[dict[str, Any]]) -> None:
        """Execute pre-request script events."""
        for event in events:
            if event.get("listen") != "prerequest":
                continue
            script_lines = event.get("script", {}).get("exec", [])
            script = "\n".join(script_lines)
            if script.strip():
                self._interpret(script, response_body=None, response_json=None)

    def run_test(
        self,
        events: list[dict[str, Any]],
        response_body: str,
        response_headers: dict[str, str],
        status_code: int = 0,
    ) -> dict[str, str]:
        """Execute test script events and return extracted variables."""
        self._last_response_headers = response_headers
        self._last_status_code = status_code
        vars_set: dict[str, str] = {}

        response_json: Any = None
        if response_body:
            try:
                response_json = json.loads(response_body)
            except (json.JSONDecodeError, ValueError):
                pass

        for event in events:
            if event.get("listen") != "test":
                continue
            script_lines = event.get("script", {}).get("exec", [])
            script = "\n".join(script_lines)
            if script.strip():
                new_vars = self._interpret(script, response_body, response_json)
                vars_set.update(new_vars)

        return vars_set

    def evaluate_assertions(
        self, events: list[dict[str, Any]], status_code: int
    ) -> list[dict[str, Any]]:
        """Evaluate pm.test() assertions and return results.

        Args:
            events: List of Postman event objects.
            status_code: Actual HTTP status code from the response.

        Returns:
            List of assertion results: [{"name": ..., "passed": bool, ...}]
        """
        results: list[dict[str, Any]] = []

        for event in events:
            if event.get("listen") != "test":
                continue
            script_lines = event.get("script", {}).get("exec", [])
            script = "\n".join(script_lines)
            if not script.strip():
                continue

            # Pattern: pm.test("Name", function() { ... })
            test_pattern = re.compile(
                r'pm\.test\(\s*["\']([^"\']+)["\']\s*,\s*function',
                re.MULTILINE,
            )
            for match in test_pattern.finditer(script):
                test_name = match.group(1)
                # Find the body of this test function (rough extraction)
                start = match.end()
                # Look for status assertion
                status_match = re.search(
                    r'pm\.response\.to\.have\.status\((\d+)\)', script[start:]
                )
                if status_match:
                    expected = int(status_match.group(1))
                    results.append({
                        "name": test_name,
                        "passed": status_code == expected,
                        "type": "status",
                        "expected": expected,
                        "actual": status_code,
                    })
                else:
                    # Generic assertion — can't evaluate, mark as unknown
                    results.append({
                        "name": test_name,
                        "passed": None,  # Unknown — can't evaluate
                        "type": "unknown",
                    })

            # Standalone status assertion (not wrapped in pm.test)
            standalone = re.findall(
                r'pm\.response\.to\.have\.status\((\d+)\)', script
            )
            if standalone and not results:
                for expected_str in standalone:
                    expected = int(expected_str)
                    results.append({
                        "name": f"Status code is {expected}",
                        "passed": status_code == expected,
                        "type": "status",
                        "expected": expected,
                        "actual": status_code,
                    })

        return results

    # ── Core interpreter ─────────────────────────────────────────────────────

    def _interpret(
        self,
        script: str,
        response_body: str | None,
        response_json: Any,
    ) -> dict[str, str]:
        """Interpret a Postman script."""
        vars_set: dict[str, str] = {}

        # Handle pm.globals patterns first (counter logic)
        self._handle_globals(script)

        # Handle Location header extraction
        location_vars = self._handle_location_header(script)
        vars_set.update(location_vars)

        # Handle conditional pm.environment.set patterns
        conditional_vars = self._handle_conditional_set(script, response_json)
        vars_set.update(conditional_vars)

        # Find all pm.environment.set / pm.collectionVariables.set calls
        set_pattern = re.compile(
            r'pm\.(?:environment|collectionVariables|variables)\.set\('
            r'\s*["\']([^"\']+)["\']\s*,\s*(.+?)\s*\);?',
            re.MULTILINE,
        )

        for match in set_pattern.finditer(script):
            var_name = match.group(1)
            value_expr = match.group(2).strip().rstrip(";")

            # Skip if already handled by conditional logic
            if var_name in conditional_vars:
                continue

            resolved = self._resolve_expression(value_expr, response_json, script)
            if resolved is not None:
                was_set = self._store.set(var_name, str(resolved))
                if was_set:
                    vars_set[var_name] = str(resolved)

        return vars_set

    # ── pm.globals support ───────────────────────────────────────────────────

    def _handle_globals(self, script: str) -> None:
        """Handle pm.globals.get/set patterns including counter logic.

        Handles patterns like:
            let c = pm.globals.get("count");
            pm.globals.set("count", Number(c) + 1);
            if (c == 100) { pm.globals.set("count", 1); }
        """
        # Find pm.globals.get calls
        get_pattern = re.compile(
            r'(?:let|var|const)\s+(\w+)\s*=\s*pm\.globals\.get\(\s*["\']([^"\']+)["\']\s*\)'
        )

        for match in get_pattern.finditer(script):
            local_var = match.group(1)
            global_key = match.group(2)
            current_val = self._store.get_global(global_key, "0")

            # Check for reset condition: if (var == N) { pm.globals.set("key", 1) }
            reset_pattern = re.compile(
                rf'{re.escape(local_var)}\s*==\s*(\d+)'
            )
            reset_match = reset_pattern.search(script)

            # Check for increment: pm.globals.set("key", Number(var) + N)
            increment_pattern = re.compile(
                rf'pm\.globals\.set\(\s*["\']' + re.escape(global_key)
                + rf'["\']\s*,\s*Number\(\s*{re.escape(local_var)}\s*\)\s*\+\s*(\d+)'
            )
            increment_match = increment_pattern.search(script)

            if increment_match:
                increment = int(increment_match.group(1))
                try:
                    current_int = int(current_val)
                except ValueError:
                    current_int = 0

                # Apply reset logic
                if reset_match:
                    reset_at = int(reset_match.group(1))
                    if current_int >= reset_at:
                        self._store.set_global(global_key, "1")
                    else:
                        self._store.set_global(global_key, str(current_int + increment))
                else:
                    self._store.set_global(global_key, str(current_int + increment))

        # Simple pm.globals.set without get
        simple_set = re.compile(
            r'pm\.globals\.set\(\s*["\']([^"\']+)["\']\s*,\s*(.+?)\s*\);?',
            re.MULTILINE,
        )
        for match in simple_set.finditer(script):
            key = match.group(1)
            value_expr = match.group(2).strip()
            # Only handle if not already processed by counter logic
            if not get_pattern.search(script):
                if re.match(r'^\d+$', value_expr):
                    self._store.set_global(key, value_expr)

    # ── Conditional set handling ─────────────────────────────────────────────

    def _handle_conditional_set(
        self, script: str, response_json: Any
    ) -> dict[str, str]:
        """Handle pm.environment.set inside or alongside if/else blocks.

        Specifically handles the pattern:
            let c = pm.globals.get("count");
            pm.environment.set("randomEmail", "prefix" + c + "@domain.com");
        """
        vars_set: dict[str, str] = {}

        # Pattern: pm.environment.set("key", "string" + varName + "string")
        concat_pattern = re.compile(
            r'pm\.(?:environment|collectionVariables|variables)\.set\(\s*'
            r'["\']([^"\']+)["\']\s*,\s*'
            r'["\']([^"\']*?)["\']\s*\+\s*(\w+)\s*\+?\s*["\']?([^"\']*?)["\']?\s*\)',
        )

        for match in concat_pattern.finditer(script):
            var_name = match.group(1)
            prefix = match.group(2)
            ref_var = match.group(3)
            suffix = match.group(4)

            # Resolve the referenced variable
            ref_val = self._store.get_global(ref_var)
            if not ref_val:
                ref_val = self._store.get(ref_var)
            if not ref_val:
                # Generate a fallback
                ref_val = str(random.randint(1, 100))

            result = f"{prefix}{ref_val}{suffix}"
            was_set = self._store.set(var_name, result)
            if was_set:
                vars_set[var_name] = result

        return vars_set

    # ── Location header extraction ───────────────────────────────────────────

    def _handle_location_header(self, script: str) -> dict[str, str]:
        """Handle Location header extraction patterns."""
        vars_set: dict[str, str] = {}

        if "pm.response.headers.get" not in script:
            return vars_set
        if "Location" not in script and "location" not in script:
            return vars_set

        location = self._last_response_headers.get(
            "Location", self._last_response_headers.get("location", "")
        )
        if not location:
            return vars_set

        # Pattern: searchString = "/path/"; extracted = loc.substring(...)
        search_match = re.search(r'searchString\s*=\s*["\']([^"\']+)["\']', script)
        if search_match:
            search_str = search_match.group(1)
            idx = location.find(search_str)
            if idx >= 0:
                extracted = location[idx + len(search_str):]
                set_match = re.search(
                    r'pm\.(?:environment|collectionVariables|variables)\.set\(\s*'
                    r'["\']([^"\']+)["\']\s*,\s*\w*[Ee]xtracted\w*',
                    script,
                )
                if set_match:
                    var_name = set_match.group(1)
                    self._store.set(var_name, extracted)
                    vars_set[var_name] = extracted

        # UUID regex extraction pattern
        elif "match" in script and "uuid" in script.lower():
            import re as re_mod
            uuid_match = re_mod.search(
                r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}',
                location,
            )
            if uuid_match:
                extracted = uuid_match.group(0)
                set_match = re.search(
                    r'pm\.(?:environment|collectionVariables|variables)\.set\(\s*'
                    r'["\']([^"\']+)["\']',
                    script,
                )
                if set_match:
                    var_name = set_match.group(1)
                    self._store.set(var_name, extracted)
                    vars_set[var_name] = extracted

        # split("/").pop() pattern
        elif "split" in script or "pop" in script:
            parts = location.rstrip("/").split("/")
            if parts:
                extracted = parts[-1]
                set_match = re.search(
                    r'pm\.(?:environment|collectionVariables|variables)\.set\(\s*'
                    r'["\']([^"\']+)["\']',
                    script,
                )
                if set_match:
                    var_name = set_match.group(1)
                    self._store.set(var_name, extracted)
                    vars_set[var_name] = extracted

        return vars_set

    # ── Expression resolver ──────────────────────────────────────────────────

    def _resolve_expression(
        self, expr: str, response_json: Any, full_script: str
    ) -> str | None:
        """Resolve a JavaScript expression to a Python value."""
        expr = expr.strip()

        # String literal
        str_match = re.match(r'^["\'](.+?)["\']$', expr)
        if str_match:
            return str_match.group(1)

        # Numeric literal
        if re.match(r'^\d+(\.\d+)?$', expr):
            return expr

        # Boolean
        if expr in ("true", "false"):
            return expr

        # Date.now()
        if expr == "Date.now()":
            return str(int(time.time() * 1000))

        # String + Date.now()
        concat_date = re.match(r'^["\'](.+?)["\']\s*\+\s*Date\.now\(\)', expr)
        if concat_date:
            return f"{concat_date.group(1)}{int(time.time() * 1000)}"

        # String + variable
        str_var = re.match(r'^["\'](.+?)["\']\s*\+\s*(\w+)', expr)
        if str_var:
            prefix = str_var.group(1)
            var_ref = str_var.group(2)
            var_val = self._store.get(var_ref) or self._store.get_global(var_ref)
            if var_val:
                return f"{prefix}{var_val}"
            return f"{prefix}{int(time.time() * 1000) % 10000000000}"

        # Property access on response
        prop_match = re.match(r'^(\w+)((?:\.\w+|\[\d+\]|\["[^"]+"\])+)', expr)
        if prop_match and response_json is not None:
            var_name = prop_match.group(1)
            accessor = prop_match.group(2)
            if self._is_response_var(var_name, full_script):
                value = self._access_property(response_json, accessor)
                if value is not None:
                    return str(value)

        # .toString() call on property access
        tostring_match = re.match(
            r'^(\w+)((?:\.\w+|\[\d+\])+)\.toString\(\)', expr
        )
        if tostring_match and response_json is not None:
            var_name = tostring_match.group(1)
            accessor = tostring_match.group(2)
            if self._is_response_var(var_name, full_script):
                value = self._access_property(response_json, accessor)
                if value is not None:
                    return str(value)

        # Template literal
        template_match = re.match(r'^`(.+)`$', expr)
        if template_match:
            inner = template_match.group(1)
            resolved = re.sub(
                r'\$\{([^}]+)\}',
                lambda m: self._store.get(m.group(1), m.group(0)),
                inner,
            )
            return resolved

        # Simple variable reference
        if re.match(r'^\w+$', expr):
            val = self._store.get(expr) or self._store.get_global(expr)
            if val:
                return val

        return None

    def _is_response_var(self, var_name: str, script: str) -> bool:
        """Check if a variable was assigned from the response."""
        patterns = [
            rf'(?:const|var|let)\s+{re.escape(var_name)}\s*=\s*pm\.response\.json\(\)',
            rf'(?:const|var|let)\s+{re.escape(var_name)}\s*=\s*JSON\.parse\(responseBody\)',
            rf'{re.escape(var_name)}\s*=\s*pm\.response\.json\(\)',
            rf'{re.escape(var_name)}\s*=\s*JSON\.parse\(responseBody\)',
        ]
        return any(re.search(p, script) for p in patterns)

    def _access_property(self, obj: Any, accessor: str) -> Any:
        """Access nested properties: .field, [0], ["key"]."""
        parts = re.findall(
            r'\.(\w+)|\[(\d+)\]|\["([^"]+)"\]|\[\'([^\']+)\'\]',
            accessor,
        )
        current = obj
        for dot_key, index, bracket_key, bracket_key2 in parts:
            key = dot_key or bracket_key or bracket_key2
            if key and isinstance(current, dict):
                current = current.get(key)
            elif index and isinstance(current, (list, tuple)):
                idx = int(index)
                current = current[idx] if idx < len(current) else None
            else:
                return None
            if current is None:
                return None
        return current
