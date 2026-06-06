"""Postman Runner MCP Server — tool registration and entry point.

Exposes MCP tools that enforce a strict execution pipeline:
    1. Validate collection structure
    2. Scan required variables
    3. Generate config file for user to fill
    4. Validate user-provided config
    5. Execute the collection

The server NEVER guesses variable values — it always asks the user.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from .orchestrator import Orchestrator, PipelineStage
from .parsers import CollectionParser, EnvironmentParser
from .runner import CollectionRunner
from .runner.preflight import PreflightAnalyzer, format_analysis
from .runner.retry import RetryConfig
from .utils.formatting import (
    format_collection_info,
    format_request_list,
    format_results,
)
from .utils.validator import CollectionValidator, format_validation_report

# ── Logging ──────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ── MCP Server Bootstrap ─────────────────────────────────────────────────────

mcp = FastMCP(
    "postman-runner",
    instructions=(
        "This MCP server executes Postman collections with a strict pipeline:\n"
        "1. validate_collection → checks structure\n"
        "2. prepare_collection → scans variables, generates config file\n"
        "3. run_collection → validates config then executes\n\n"
        "ALWAYS call prepare_collection first. If variables are required, "
        "ask the user to fill the generated config file before running."
    ),
)

# Shared orchestrator instance
_orchestrator = Orchestrator(config_format="json")


# ══════════════════════════════════════════════════════════════════════════════
# TOOL: prepare_collection (Steps 1-3: Validate + Scan + Generate Config)
# ══════════════════════════════════════════════════════════════════════════════


@mcp.tool()
def prepare_collection(
    collection_path: str,
    config_format: str = "json",
) -> str:
    """Validate a collection and identify required variables.

    This is the FIRST tool to call. It:
    1. Validates the collection structure (schema, URLs, bodies)
    2. Scans ALL variables and identifies which ones the user must provide
    3. Generates a config file template for the user to fill

    The generated config file will list every variable the user needs
    to provide with helpful hints about what each one is.

    IMPORTANT: Call this before run_collection. If variables are required,
    tell the user to fill the generated config file first.

    Args:
        collection_path: Absolute path to the Postman collection JSON file.
        config_format: Format for the generated config: 'json', 'env', or 'yaml'.
                       Default: 'json' (easiest to fill programmatically).

    Returns:
        - If no variables needed: "Ready to execute" message
        - If variables needed: config file path + list of what user must provide
        - If validation fails: error details
    """
    try:
        result = _orchestrator.prepare(collection_path, config_format=config_format)

        # Build response
        lines: list[str] = []

        # Always show validation info
        if result.validation_report:
            vr = result.validation_report
            lines.append(f"{'═' * 60}")
            lines.append(f"  Collection: {result.collection_name}")
            lines.append(f"{'═' * 60}")
            lines.append("")
            lines.append(f"  Step 1 — Validation: {'✅ PASS' if vr.is_valid else '❌ FAIL'}")
            if vr.warning_count:
                lines.append(f"    Warnings: {vr.warning_count}")
            if vr.info_count:
                lines.append(f"    Info: {vr.info_count}")
            lines.append("")

        if result.stage == PipelineStage.FAILED:
            lines.append("  ❌ BLOCKED — Cannot proceed:")
            for err in result.errors:
                lines.append(f"    • {err}")
            return "\n".join(lines)

        # Show variable analysis
        if result.variable_analysis:
            analysis = result.variable_analysis
            lines.append(f"  Step 2 — Variable Scan:")
            lines.append(f"    Total variables: {len(analysis.total_used)}")
            lines.append(f"    Auto-resolved:   {len(analysis.auto_resolved)} (set by scripts)")
            lines.append(f"    Dynamic:         {len(analysis.dynamic)} (auto-generated)")
            lines.append(f"    Required:        {len(analysis.required)} (YOU must provide)")
            lines.append("")

        # If ready (no config needed)
        if result.stage == PipelineStage.CONFIG_VALIDATED:
            lines.append("  ✅ Ready to execute! No user variables needed.")
            lines.append("")
            lines.append("  Next: call run_collection with this collection_path.")
            return "\n".join(lines)

        # Config generated — user must fill it
        if result.stage == PipelineStage.CONFIG_GENERATED:
            lines.append(f"  Step 3 — Config File Generated:")
            lines.append(f"    📄 {result.config_path}")
            lines.append("")
            lines.append("  ⚠️  REQUIRED VARIABLES — fill these before running:")
            lines.append(f"  {'─' * 50}")
            for var in result.variable_analysis.required:  # type: ignore
                lines.append(f"    • {var['key']}")
                lines.append(f"      Hint: {var['hint']}")
            lines.append("")
            lines.append("  👉 Next steps:")
            lines.append(f"    1. Fill in the config file: {result.config_path}")
            lines.append(f"    2. Call run_collection with:")
            lines.append(f"       collection_path=\"{collection_path}\"")
            lines.append(f"       config_path=\"{result.config_path}\"")

        return "\n".join(lines)

    except Exception as e:
        logger.exception("Error in prepare_collection")
        return f"❌ Error: {type(e).__name__}: {e}"


# ══════════════════════════════════════════════════════════════════════════════
# TOOL: run_collection (Steps 4-5: Validate Config + Execute)
# ══════════════════════════════════════════════════════════════════════════════


@mcp.tool()
def run_collection(
    collection_path: str,
    config_path: str | None = None,
    variables: str | None = None,
    folder: str | None = None,
    stop_on_error: bool = False,
    timeout: int = 30,
    verbose: bool = False,
    request_delay_ms: int = 0,
    verify_ssl: bool = False,
) -> str:
    """Execute a Postman collection after validating all requirements.

    This tool enforces the FULL pipeline:
    1. Validates the collection structure
    2. Scans required variables
    3. Validates the user-provided config has ALL required values
    4. Executes the collection

    If any step fails, execution is BLOCKED and the user is told
    exactly what's needed.

    IMPORTANT: Call prepare_collection first to generate the config file.
    Then have the user fill it. Then call this tool.

    Args:
        collection_path: Absolute path to the Postman collection JSON file.
        config_path: Path to the filled config file (from prepare_collection).
                     The runner WILL NOT execute without this if variables are needed.
        variables: JSON string of variables as alternative to config file.
                   Example: '{"env": "prod.example.com", "api_key": "xxx"}'
        folder: Run only requests within this folder (substring match).
        stop_on_error: Stop execution on first non-2xx response.
        timeout: HTTP request timeout in seconds (default: 30).
        verbose: Include response bodies in the output.
        request_delay_ms: Delay between requests in milliseconds.
        verify_ssl: Verify SSL certificates (default: False).

    Returns:
        Execution results OR a message explaining what's missing.
    """
    try:
        # Parse variables JSON if provided
        var_dict: dict[str, str] | None = None
        if variables:
            try:
                var_dict = json.loads(variables)
            except json.JSONDecodeError:
                return "❌ Invalid 'variables' JSON. Expected: {\"key\": \"value\"}"

        # Run full pipeline
        result = _orchestrator.execute(
            collection_path=collection_path,
            config_path=config_path,
            variables=var_dict,
            folder=folder,
            stop_on_error=stop_on_error,
            timeout=timeout,
            verify_ssl=verify_ssl,
            verbose=verbose,
            request_delay_ms=request_delay_ms,
        )

        return result.formatted_output

    except Exception as e:
        logger.exception("Error in run_collection")
        return f"❌ Unexpected error: {type(e).__name__}: {e}"


# ══════════════════════════════════════════════════════════════════════════════
# TOOL: inspect_collection
# ══════════════════════════════════════════════════════════════════════════════


@mcp.tool()
def inspect_collection(
    collection_path: str,
    show_requests: bool = False,
    folder: str | None = None,
) -> str:
    """Inspect a Postman collection without executing it.

    Shows collection metadata, folder structure, and optionally lists
    all requests with their methods and URLs.

    Args:
        collection_path: Absolute path to the Postman collection JSON file.
        show_requests: If True, list all individual requests with methods.
        folder: Filter to show requests only in this folder.

    Returns:
        Collection metadata, folders, and optionally a request listing.
    """
    try:
        data = CollectionParser.validate(collection_path)
        info = CollectionParser.get_info(data)
        folders = CollectionParser.list_folders(data)

        output = format_collection_info(info, folders)

        if show_requests:
            runner = CollectionRunner()
            runner.load_collection(collection_path)
            requests = runner.list_requests(folder=folder)
            output += f"\n\n  Requests ({len(requests)} total):\n"
            output += format_request_list(requests)

        return output

    except (FileNotFoundError, ValueError) as e:
        return f"❌ {e}"
    except Exception as e:
        logger.exception("Error inspecting collection")
        return f"❌ Unexpected error: {type(e).__name__}: {e}"


# ══════════════════════════════════════════════════════════════════════════════
# TOOL: check_status
# ══════════════════════════════════════════════════════════════════════════════


@mcp.tool()
def check_status(collection_path: str) -> str:
    """Check if a collection is ready to execute.

    Verifies whether the config file exists and all required
    variables have been provided.

    Args:
        collection_path: Absolute path to the Postman collection JSON file.

    Returns:
        Status message indicating readiness or what's still needed.
    """
    try:
        return _orchestrator.get_status(collection_path)
    except Exception as e:
        return f"❌ Error: {type(e).__name__}: {e}"


# ══════════════════════════════════════════════════════════════════════════════
# TOOL: dry_run_collection
# ══════════════════════════════════════════════════════════════════════════════


@mcp.tool()
def dry_run_collection(
    collection_path: str,
    config_path: str | None = None,
    variables: str | None = None,
    folder: str | None = None,
) -> str:
    """Preview what would be executed without making HTTP calls.

    Still validates the collection and config first — shows resolved
    URLs with all variables substituted.

    Args:
        collection_path: Absolute path to the Postman collection JSON file.
        config_path: Path to the filled config file.
        variables: JSON string of key-value pairs to override variables.
        folder: Filter to preview only requests in this folder.

    Returns:
        Numbered list of requests with resolved URLs.
    """
    try:
        # Parse variables
        var_dict: dict[str, str] | None = None
        if variables:
            try:
                var_dict = json.loads(variables)
            except json.JSONDecodeError:
                return "❌ Invalid 'variables' JSON."

        # Prepare (validate + scan)
        prepare = _orchestrator.prepare(collection_path)
        if prepare.stage == PipelineStage.FAILED:
            return prepare.message

        # Load runner
        runner = CollectionRunner()
        runner.load_collection(collection_path)

        # Load config
        if config_path:
            analyzer = PreflightAnalyzer()
            user_vars = analyzer.load_user_config(config_path)
            for key, value in user_vars.items():
                runner.set_variable(key, value, locked=True)

        if var_dict:
            for key, value in var_dict.items():
                runner.set_variable(key, value, locked=True)

        # Dry run
        summary = runner.run(folder=folder, dry_run=True)

        lines = [
            f"{'═' * 60}",
            f"  Dry Run: {summary.collection_name}",
            f"  Requests: {summary.total_requests}",
            f"{'═' * 60}",
            "",
        ]

        for i, result in enumerate(summary.results, 1):
            lines.append(f"  {i:>3}. [{result.method:<6}] {result.name}")
            lines.append(f"       → {result.url}")
            lines.append("")

        return "\n".join(lines)

    except (FileNotFoundError, ValueError) as e:
        return f"❌ {e}"
    except Exception as e:
        return f"❌ Unexpected error: {type(e).__name__}: {e}"


# ══════════════════════════════════════════════════════════════════════════════
# TOOL: list_collections
# ══════════════════════════════════════════════════════════════════════════════


@mcp.tool()
def list_collections(directory: str) -> str:
    """List all Postman collection files in a directory.

    Scans for JSON files that are valid Postman collections.

    Args:
        directory: Absolute path to the directory to scan.

    Returns:
        List of discovered collection files with metadata.
    """
    dir_path = Path(directory)
    if not dir_path.exists():
        return f"❌ Directory not found: {directory}"
    if not dir_path.is_dir():
        return f"❌ Not a directory: {directory}"

    collections: list[dict[str, str]] = []

    for json_file in sorted(dir_path.glob("*.json")):
        try:
            data = CollectionParser.validate(json_file)
            info = CollectionParser.get_info(data)
            folders = CollectionParser.list_folders(data)
            total_requests = sum(f.get("request_count", 0) for f in folders)
            for item in data.get("item", []):
                if "request" in item:
                    total_requests += 1

            collections.append({
                "file": json_file.name,
                "name": info["name"],
                "requests": str(total_requests),
                "folders": str(len(folders)),
            })
        except (ValueError, KeyError):
            continue

    if not collections:
        return f"  No Postman collections found in: {directory}"

    lines = [
        f"{'═' * 60}",
        f"  Collections in: {directory}",
        f"{'═' * 60}",
        "",
    ]

    for i, col in enumerate(collections, 1):
        lines.append(f"  {i}. {col['name']}")
        lines.append(f"     File: {col['file']}")
        lines.append(f"     Requests: {col['requests']} | Folders: {col['folders']}")
        lines.append("")

    return "\n".join(lines)


# ── Entry Point ──────────────────────────────────────────────────────────────


def main() -> None:
    """Start the Postman Runner MCP server."""
    logger.info("Starting Postman Runner MCP server v1.0.0")
    mcp.run()
