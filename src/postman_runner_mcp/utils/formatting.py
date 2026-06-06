"""Output formatting utilities for MCP tool responses.

Provides human-readable, structured output for collection run results
that works well in chat-based interfaces and terminal displays.
"""

from __future__ import annotations

from ..runner.models import RequestResult, RunSummary


def format_results(summary: RunSummary, verbose: bool = False) -> str:
    """Format a run summary into a readable string.

    Args:
        summary: The RunSummary from a collection run.
        verbose: Include response bodies and headers in output.

    Returns:
        Formatted multi-line string with results and summary.
    """
    lines: list[str] = []

    # Header
    lines.append(f"{'═' * 60}")
    lines.append(f"  Collection: {summary.collection_name}")
    lines.append(f"{'═' * 60}")
    lines.append("")

    # Individual results
    for i, result in enumerate(summary.results, 1):
        icon = "✅" if result.success else "❌"
        duration = f"{result.duration_ms:.0f}ms" if result.duration_ms else ""

        line = f"  {icon} [{result.status_code:>3}] {result.method:<6} {result.name}"
        if duration:
            line += f"  ({duration})"
        lines.append(line)

        # Show variables set
        if result.variables_set:
            vars_str = ", ".join(
                f"{k}={v[:30]}{'…' if len(v) > 30 else ''}"
                for k, v in result.variables_set.items()
            )
            lines.append(f"         ↳ Set: {vars_str}")

        # Show error details
        if not result.success and result.error:
            error_preview = result.error[:200].replace("\n", " ")
            lines.append(f"         ⚠ {error_preview}")

        # Verbose: show response body
        if verbose and result.response_body:
            body_preview = result.response_body[:500]
            lines.append(f"         Response: {body_preview}")

        lines.append("")

    # Summary footer
    lines.append(format_summary(summary))

    return "\n".join(lines)


def format_summary(summary: RunSummary) -> str:
    """Format just the summary section of a run.

    Args:
        summary: The RunSummary from a collection run.

    Returns:
        Formatted summary string.
    """
    duration_str = f"{summary.duration_ms / 1000:.1f}s" if summary.duration_ms else "N/A"

    total = summary.total_requests
    pass_pct = (summary.passed / total * 100) if total > 0 else 0

    lines = [
        f"{'─' * 60}",
        f"  Summary",
        f"{'─' * 60}",
        f"  Total      : {total} requests",
        f"  Passed     : {summary.passed} ({pass_pct:.0f}%)",
        f"  Failed     : {summary.failed}",
        f"  Duration   : {duration_str}",
        f"{'─' * 60}",
    ]

    return "\n".join(lines)


def format_request_list(requests: list[dict[str, str]]) -> str:
    """Format a list of requests for display.

    Args:
        requests: List of dicts with 'name', 'method', 'path', 'url'.

    Returns:
        Formatted request listing.
    """
    if not requests:
        return "  (no requests found)"

    lines: list[str] = []
    for i, req in enumerate(requests, 1):
        lines.append(
            f"  {i:>3}. [{req['method']:<6}] {req['name']}"
        )
        if req.get("path"):
            lines.append(f"        Path: {req['path']}")
    return "\n".join(lines)


def format_collection_info(info: dict[str, str], folders: list[dict]) -> str:
    """Format collection metadata for display.

    Args:
        info: Collection info dict with 'name', 'description', 'schema'.
        folders: List of folder dicts with 'name' and 'request_count'.

    Returns:
        Formatted collection information.
    """
    lines = [
        f"{'═' * 60}",
        f"  Collection: {info.get('name', 'Unknown')}",
        f"{'═' * 60}",
    ]

    if info.get("description"):
        lines.append(f"  Description: {info['description'][:200]}")

    if info.get("schema"):
        lines.append(f"  Schema: {info['schema']}")

    if folders:
        lines.append("")
        lines.append("  Folders:")
        for folder in folders:
            count = folder.get("request_count", 0)
            lines.append(f"    • {folder['name']} ({count} requests)")

    lines.append(f"{'═' * 60}")
    return "\n".join(lines)
