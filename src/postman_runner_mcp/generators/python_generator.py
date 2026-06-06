"""Python code generator.

Converts Postman collection requests into standalone Python code using
the `requests` library. Allows developers to "eject" from Postman and
work with native Python HTTP code.
"""

from __future__ import annotations

import json
from typing import Any

from ..runner.models import ParsedRequest
from ..runner.variables import VariableStore


class PythonCodeGenerator:
    """Generates Python `requests` code from Postman request definitions.

    Produces clean, executable Python code that can be used as:
    - Standalone scripts
    - Integration test bases
    - SDK examples
    """

    def __init__(self, variable_store: VariableStore | None = None) -> None:
        """Initialize the generator.

        Args:
            variable_store: Optional variable store for resolving variables.
        """
        self._store = variable_store or VariableStore()

    def generate(self, request: ParsedRequest, resolve_variables: bool = True) -> str:
        """Generate Python code for a single request.

        Args:
            request: ParsedRequest object to convert.
            resolve_variables: If True, substitute {{variables}}.

        Returns:
            Python source code string.
        """
        method = request.method.lower()
        url = self._resolve_url(request.url, resolve_variables)
        headers = self._build_headers(request, resolve_variables)
        body_code = self._build_body_code(request, resolve_variables)
        auth_code = self._build_auth_code(request.auth, resolve_variables)

        lines: list[str] = [
            "import requests",
            "",
            f'# {request.name}',
            f'url = "{url}"',
            "",
        ]

        # Headers
        if headers:
            lines.append("headers = {")
            for k, v in headers.items():
                lines.append(f'    "{k}": "{v}",')
            lines.append("}")
            lines.append("")

        # Auth
        if auth_code:
            lines.append(auth_code)
            lines.append("")

        # Body
        if body_code:
            lines.append(body_code)
            lines.append("")

        # Request call
        args = ["url"]
        if headers:
            args.append("headers=headers")
        if auth_code:
            args.append("auth=auth")
        if body_code:
            body_mode = request.body.get("mode", "")
            if body_mode == "raw":
                lang = request.body.get("options", {}).get("raw", {}).get("language", "")
                if lang == "json":
                    args.append("json=payload")
                else:
                    args.append("data=payload")
            elif body_mode == "urlencoded":
                args.append("data=data")
            elif body_mode == "formdata":
                args.append("data=form_data")

        args_str = ", ".join(args)
        lines.append(f"response = requests.{method}({args_str})")
        lines.append("")
        lines.append("# Response")
        lines.append("print(f'Status: {response.status_code}')")
        lines.append("print(f'Body: {response.text[:500]}')")

        return "\n".join(lines)

    def generate_all(
        self,
        requests: list[ParsedRequest],
        resolve_variables: bool = True,
        as_functions: bool = True,
    ) -> str:
        """Generate Python code for all requests in a collection.

        Args:
            requests: List of ParsedRequest objects.
            resolve_variables: If True, substitute variables.
            as_functions: If True, wrap each request in a function.

        Returns:
            Complete Python script.
        """
        if not as_functions:
            scripts = [self.generate(req, resolve_variables) for req in requests]
            return "\n\n" + "\n\n".join(scripts)

        lines: list[str] = [
            '"""Auto-generated from Postman collection."""',
            "",
            "import requests",
            "",
            "",
        ]

        for req in requests:
            func_name = self._to_function_name(req.name)
            method = req.method.lower()
            url = self._resolve_url(req.url, resolve_variables)
            headers = self._build_headers(req, resolve_variables)
            body_code = self._build_body_code(req, resolve_variables)

            lines.append(f"def {func_name}():")
            lines.append(f'    """Execute: {req.name}"""')
            lines.append(f'    url = "{url}"')

            if headers:
                lines.append("    headers = {")
                for k, v in headers.items():
                    lines.append(f'        "{k}": "{v}",')
                lines.append("    }")

            if body_code:
                # Indent body code
                for body_line in body_code.split("\n"):
                    lines.append(f"    {body_line}")

            # Build request call
            args = ["url"]
            if headers:
                args.append("headers=headers")
            if body_code:
                body_mode = req.body.get("mode", "")
                if body_mode == "raw":
                    lang = req.body.get("options", {}).get("raw", {}).get("language", "")
                    args.append("json=payload" if lang == "json" else "data=payload")
                elif body_mode == "urlencoded":
                    args.append("data=data")

            args_str = ", ".join(args)
            lines.append(f"    response = requests.{method}({args_str})")
            lines.append("    response.raise_for_status()")
            lines.append("    return response")
            lines.append("")
            lines.append("")

        # Main block
        lines.append('if __name__ == "__main__":')
        for req in requests:
            func_name = self._to_function_name(req.name)
            lines.append(f"    print(f'Running: {req.name}...')")
            lines.append(f"    resp = {func_name}()")
            lines.append(f"    print(f'  → {{resp.status_code}}')")
            lines.append("")

        return "\n".join(lines)

    def _resolve_url(self, url_obj: dict[str, Any] | str, resolve: bool) -> str:
        """Resolve URL to string."""
        if isinstance(url_obj, str):
            return self._sub(url_obj, resolve)
        raw = url_obj.get("raw", "")
        resolved = self._sub(raw, resolve)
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
        return headers

    def _build_body_code(self, request: ParsedRequest, resolve: bool) -> str:
        """Generate body variable code."""
        body = request.body
        mode = body.get("mode")

        if mode == "raw":
            raw = self._sub(body.get("raw", ""), resolve)
            lang = body.get("options", {}).get("raw", {}).get("language", "")
            if lang == "json":
                try:
                    parsed = json.loads(raw)
                    formatted = json.dumps(parsed, indent=4)
                    return f"payload = {formatted}"
                except json.JSONDecodeError:
                    return f'payload = """{raw}"""'
            return f'payload = """{raw}"""'

        elif mode == "urlencoded":
            params = body.get("urlencoded", [])
            pairs = {
                p["key"]: self._sub(p.get("value", ""), resolve)
                for p in params
                if not p.get("disabled", False) and p.get("key")
            }
            return f"data = {json.dumps(pairs, indent=4)}"

        elif mode == "formdata":
            params = body.get("formdata", [])
            pairs = {
                p["key"]: self._sub(p.get("value", ""), resolve)
                for p in params
                if p.get("type") == "text" and not p.get("disabled", False)
            }
            return f"form_data = {json.dumps(pairs, indent=4)}"

        return ""

    def _build_auth_code(self, auth: dict[str, Any], resolve: bool) -> str:
        """Generate auth code."""
        auth_type = auth.get("type", "noauth")

        if auth_type == "basic":
            username = password = ""
            for item in auth.get("basic", []):
                if item.get("key") == "username":
                    username = self._sub(item.get("value", ""), resolve)
                elif item.get("key") == "password":
                    password = self._sub(item.get("value", ""), resolve)
            return f'auth = ("{username}", "{password}")'

        return ""

    def _to_function_name(self, name: str) -> str:
        """Convert a request name to a valid Python function name."""
        import re
        # Remove non-alphanumeric, replace spaces with underscore
        clean = re.sub(r"[^a-zA-Z0-9_\s]", "", name)
        clean = re.sub(r"\s+", "_", clean.strip())
        clean = clean.lower()
        # Ensure it starts with a letter
        if clean and not clean[0].isalpha():
            clean = f"request_{clean}"
        return clean or "unnamed_request"

    def _sub(self, text: str, resolve: bool) -> str:
        """Substitute variables if requested."""
        if resolve:
            return self._store.substitute(text)
        return text
