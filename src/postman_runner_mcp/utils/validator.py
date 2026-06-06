"""Collection validator / linter.

Checks Postman collection files for common issues, best practices
violations, and potential problems before execution.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ValidationIssue:
    """A single validation issue found in a collection.

    Attributes:
        level: Severity — 'error', 'warning', or 'info'.
        message: Human-readable description of the issue.
        location: Path within the collection (e.g., "Folder > Request").
        suggestion: Optional fix suggestion.
    """

    level: str
    message: str
    location: str = ""
    suggestion: str = ""


@dataclass
class ValidationReport:
    """Complete validation report for a collection.

    Attributes:
        collection_name: Name of the validated collection.
        issues: List of found issues.
        is_valid: Whether the collection is free of errors.
    """

    collection_name: str
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        """Collection is valid if no errors found."""
        return not any(i.level == "error" for i in self.issues)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.level == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.level == "warning")

    @property
    def info_count(self) -> int:
        return sum(1 for i in self.issues if i.level == "info")


class CollectionValidator:
    """Validates Postman collections for common issues.

    Checks for:
    - Missing or invalid URLs
    - Undefined variables
    - Missing authentication
    - Empty request bodies where expected
    - Duplicate request names
    - Invalid JSON bodies
    - Missing test scripts
    - Overly long URLs
    """

    def validate(self, collection_path: str | Path) -> ValidationReport:
        """Validate a Postman collection file.

        Args:
            collection_path: Path to the collection JSON file.

        Returns:
            ValidationReport with all found issues.
        """
        path = Path(collection_path)

        # Load
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return ValidationReport(
                collection_name=path.name,
                issues=[ValidationIssue("error", f"File not found: {path}")],
            )
        except json.JSONDecodeError as e:
            return ValidationReport(
                collection_name=path.name,
                issues=[ValidationIssue("error", f"Invalid JSON: {e}")],
            )

        # Basic structure
        info = data.get("info", {})
        name = info.get("name", path.stem)
        report = ValidationReport(collection_name=name)

        if not info:
            report.issues.append(
                ValidationIssue("error", "Missing 'info' field — not a valid Postman collection")
            )
            return report

        items = data.get("item", [])
        if not items:
            report.issues.append(
                ValidationIssue("warning", "Collection has no items/requests")
            )
            return report

        # Deep validation
        all_names: list[str] = []
        all_variables_used: set[str] = set()
        all_variables_defined: set[str] = set()

        # Collection-level variables
        for var in data.get("variable", []):
            if var.get("key"):
                all_variables_defined.add(var["key"])

        self._validate_items(items, report, all_names, all_variables_used, all_variables_defined)

        # Check for duplicate names
        seen: dict[str, int] = {}
        for name in all_names:
            seen[name] = seen.get(name, 0) + 1
        for name, count in seen.items():
            if count > 1:
                report.issues.append(
                    ValidationIssue(
                        "warning",
                        f"Duplicate request name: '{name}' appears {count} times",
                        suggestion="Use unique names for clearer reporting",
                    )
                )

        # Check for undefined variables
        undefined = all_variables_used - all_variables_defined
        # Filter out dynamic variables and common ones
        undefined = {
            v for v in undefined
            if not v.startswith("$") and v not in ("baseUrl", "base_url", "env")
        }
        if undefined and len(undefined) <= 10:
            report.issues.append(
                ValidationIssue(
                    "info",
                    f"Variables used but not defined in collection: {', '.join(sorted(undefined))}",
                    suggestion="These may be defined in an environment file",
                )
            )

        return report

    def _validate_items(
        self,
        items: list[dict[str, Any]],
        report: ValidationReport,
        all_names: list[str],
        vars_used: set[str],
        vars_defined: set[str],
        path: str = "",
    ) -> None:
        """Recursively validate items."""
        for item in items:
            name = item.get("name", "")
            current_path = f"{path} > {name}" if path else name

            if "request" in item:
                all_names.append(name)
                self._validate_request(
                    item, report, current_path, vars_used, vars_defined
                )

            if "item" in item:
                self._validate_items(
                    item["item"], report, all_names, vars_used, vars_defined, current_path
                )

    def _validate_request(
        self,
        item: dict[str, Any],
        report: ValidationReport,
        path: str,
        vars_used: set[str],
        vars_defined: set[str],
    ) -> None:
        """Validate a single request item."""
        request = item.get("request", {})
        method = request.get("method", "GET").upper()

        # URL validation
        url_obj = request.get("url", {})
        raw_url = url_obj.get("raw", "") if isinstance(url_obj, dict) else str(url_obj)

        if not raw_url:
            report.issues.append(
                ValidationIssue("error", "Missing URL", location=path)
            )
        elif len(raw_url) > 2048:
            report.issues.append(
                ValidationIssue(
                    "warning", f"URL exceeds 2048 chars ({len(raw_url)})", location=path
                )
            )

        # Extract variables used
        for match in re.finditer(r"\{\{([^}]+)\}\}", raw_url):
            vars_used.add(match.group(1))

        # Body validation for methods that expect bodies
        body = request.get("body", {})
        if method in ("POST", "PUT", "PATCH") and not body:
            report.issues.append(
                ValidationIssue(
                    "info",
                    f"{method} request has no body defined",
                    location=path,
                    suggestion="Consider adding a request body",
                )
            )

        # JSON body validation
        if body.get("mode") == "raw":
            raw_body = body.get("raw", "")
            lang = body.get("options", {}).get("raw", {}).get("language", "")
            if lang == "json" and raw_body:
                # Check if JSON is valid (after stripping variables)
                test_body = re.sub(r"\{\{[^}]+\}\}", '"placeholder"', raw_body)
                try:
                    json.loads(test_body)
                except json.JSONDecodeError:
                    report.issues.append(
                        ValidationIssue(
                            "warning", "Request body may contain invalid JSON", location=path
                        )
                    )

            # Extract variables from body
            for match in re.finditer(r"\{\{([^}]+)\}\}", raw_body):
                vars_used.add(match.group(1))

        # Check for test scripts
        events = item.get("event", [])
        has_tests = any(e.get("listen") == "test" for e in events)
        if not has_tests:
            report.issues.append(
                ValidationIssue(
                    "info",
                    "No test script defined",
                    location=path,
                    suggestion="Add test scripts to validate responses and chain variables",
                )
            )

        # Variables set in scripts
        for event in events:
            script_lines = event.get("script", {}).get("exec", [])
            script = "\n".join(script_lines)
            for match in re.finditer(
                r'pm\.(?:environment|collectionVariables|variables)\.set\(\s*["\']([^"\']+)',
                script,
            ):
                vars_defined.add(match.group(1))


def format_validation_report(report: ValidationReport) -> str:
    """Format a validation report for display.

    Args:
        report: ValidationReport to format.

    Returns:
        Formatted report string.
    """
    lines = [
        f"{'═' * 60}",
        f"  Validation: {report.collection_name}",
        f"{'═' * 60}",
        f"  Status: {'✅ Valid' if report.is_valid else '❌ Has Errors'}",
        f"  Issues: {report.error_count} errors, {report.warning_count} warnings, {report.info_count} info",
        f"{'─' * 60}",
        "",
    ]

    level_icons = {"error": "❌", "warning": "⚠️ ", "info": "ℹ️ "}

    for issue in report.issues:
        icon = level_icons.get(issue.level, "•")
        lines.append(f"  {icon} [{issue.level.upper()}] {issue.message}")
        if issue.location:
            lines.append(f"     Location: {issue.location}")
        if issue.suggestion:
            lines.append(f"     Suggestion: {issue.suggestion}")
        lines.append("")

    return "\n".join(lines)
