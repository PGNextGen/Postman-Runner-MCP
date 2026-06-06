"""Orchestrator — enforces the strict execution pipeline.

The orchestrator ensures collections follow a safe execution flow:

    ┌──────────────┐     ┌──────────────┐     ┌──────────────────┐
    │ 1. VALIDATE  │ ──▶ │ 2. SCAN VARS │ ──▶ │ 3. GENERATE      │
    │   collection │     │   & analyze  │     │   config file    │
    └──────────────┘     └──────────────┘     └───────┬──────────┘
                                                      │
                                            (user fills config)
                                                      │
    ┌──────────────┐     ┌──────────────┐     ┌──────▼──────────┐
    │ 5. EXECUTE   │ ◀── │ 4. VALIDATE  │ ◀── │   user provides │
    │   collection │     │   user config│     │   variables     │
    └──────────────┘     └──────────────┘     └─────────────────┘

Each step MUST complete successfully before the next can proceed.
The orchestrator refuses to execute until the config is validated.

Usage (as a library):
    from postman_runner_mcp.orchestrator import Orchestrator

    orch = Orchestrator()
    result = orch.prepare("path/to/collection.json")
    # User fills the generated config file...
    result = orch.execute("path/to/collection.json", config_path="path/to/config.env")

Usage (as MCP — the MCP server calls this internally):
    The MCP tool `run_collection` calls orchestrator.execute() which
    validates everything before running.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from .parsers import CollectionParser
from .runner import CollectionRunner, RunSummary
from .runner.preflight import PreflightAnalyzer, VariableAnalysis, format_analysis
from .runner.retry import RetryConfig
from .utils.formatting import format_results
from .utils.validator import CollectionValidator, ValidationReport, format_validation_report

logger = logging.getLogger(__name__)


class PipelineStage(Enum):
    """Stages of the execution pipeline."""

    NOT_STARTED = "not_started"
    VALIDATED = "validated"
    SCANNED = "scanned"
    CONFIG_GENERATED = "config_generated"
    CONFIG_VALIDATED = "config_validated"
    EXECUTED = "executed"
    FAILED = "failed"


@dataclass
class PrepareResult:
    """Result of the prepare phase (validate + scan + generate config).

    Attributes:
        stage: Current pipeline stage reached.
        collection_name: Name of the collection.
        validation_report: Collection validation results.
        variable_analysis: Variable scan results.
        config_path: Path to the generated config file.
        required_variables: List of variable names the user must fill.
        message: Human-readable status message.
        errors: List of blocking errors (if any).
    """

    stage: PipelineStage
    collection_name: str = ""
    validation_report: ValidationReport | None = None
    variable_analysis: VariableAnalysis | None = None
    config_path: str = ""
    required_variables: list[str] = field(default_factory=list)
    message: str = ""
    errors: list[str] = field(default_factory=list)


@dataclass
class ExecuteResult:
    """Result of the execute phase.

    Attributes:
        stage: Final pipeline stage.
        success: Whether execution completed without blocking errors.
        summary: Run summary (if executed).
        formatted_output: Human-readable formatted results.
        errors: List of errors encountered.
    """

    stage: PipelineStage
    success: bool = False
    summary: RunSummary | None = None
    formatted_output: str = ""
    errors: list[str] = field(default_factory=list)


class Orchestrator:
    """Strict pipeline orchestrator for Postman collection execution.

    Enforces the flow: Validate → Scan → Config → Execute.
    No step can be skipped.
    """

    def __init__(
        self,
        config_dir: str | Path | None = None,
        config_format: str = "env",
    ) -> None:
        """Initialize the orchestrator.

        Args:
            config_dir: Directory to store generated config files.
                        Defaults to a `.postman-runner/` folder next to the collection.
            config_format: Format for generated configs: 'env', 'json', or 'yaml'.
        """
        self._config_dir = Path(config_dir) if config_dir else None
        self._config_format = config_format
        self._validator = CollectionValidator()
        self._analyzer = PreflightAnalyzer()

    def prepare(
        self,
        collection_path: str | Path,
        config_format: str | None = None,
    ) -> PrepareResult:
        """Run phases 1-3: Validate → Scan → Generate Config.

        Call this first. It will:
        1. Validate the collection structure
        2. Scan for all required variables
        3. Generate a config file the user must fill

        Args:
            collection_path: Path to the Postman collection JSON.
            config_format: Override config format ('env', 'json', 'yaml').

        Returns:
            PrepareResult with config file path and required variables.
        """
        path = Path(collection_path)
        fmt = config_format or self._config_format
        result = PrepareResult(stage=PipelineStage.NOT_STARTED)

        # ── PHASE 1: Validate Collection ─────────────────────────────────────

        logger.info("Phase 1: Validating collection '%s'", path.name)

        if not path.exists():
            result.errors.append(f"Collection file not found: {path}")
            result.stage = PipelineStage.FAILED
            result.message = f"❌ File not found: {path}"
            return result

        validation = self._validator.validate(path)
        result.validation_report = validation
        result.collection_name = validation.collection_name

        if not validation.is_valid:
            result.errors = [
                issue.message for issue in validation.issues if issue.level == "error"
            ]
            result.stage = PipelineStage.FAILED
            result.message = (
                f"❌ Collection '{validation.collection_name}' has {validation.error_count} "
                f"error(s). Fix these before running."
            )
            return result

        result.stage = PipelineStage.VALIDATED
        logger.info(
            "Phase 1 ✓: Collection valid (%d warnings, %d info)",
            validation.warning_count, validation.info_count,
        )

        # ── PHASE 2: Scan Variables ──────────────────────────────────────────

        logger.info("Phase 2: Scanning variables")

        analysis = self._analyzer.analyze(path)
        result.variable_analysis = analysis
        result.required_variables = [v["key"] for v in analysis.required]
        result.stage = PipelineStage.SCANNED

        logger.info(
            "Phase 2 ✓: %d required, %d auto-resolved, %d dynamic",
            len(analysis.required), len(analysis.auto_resolved), len(analysis.dynamic),
        )

        # ── PHASE 3: Generate Config File ────────────────────────────────────

        if not analysis.required:
            # No user input needed — skip config generation
            result.stage = PipelineStage.CONFIG_VALIDATED
            result.message = (
                f"✅ Collection '{result.collection_name}' validated. "
                f"No user variables required — ready to execute."
            )
            return result

        # Determine config directory
        config_dir = self._config_dir or path.parent / ".postman-runner"
        config_dir.mkdir(parents=True, exist_ok=True)

        # Generate config file
        extensions = {"env": ".env", "json": ".json", "yaml": ".yaml"}
        ext = extensions.get(fmt, ".env")
        config_filename = f"{path.stem}_config{ext}"
        config_path = config_dir / config_filename

        # Only generate if the config file doesn't already exist
        # (don't overwrite a user-filled config)
        if not config_path.exists():
            self._analyzer.generate_env_file(analysis, config_path, format=fmt)

        result.config_path = str(config_path)
        result.stage = PipelineStage.CONFIG_GENERATED

        result.message = (
            f"⚠️  Collection '{result.collection_name}' requires {len(analysis.required)} "
            f"variable(s) from you.\n\n"
            f"📄 Config file generated at:\n"
            f"   {config_path}\n\n"
            f"Required variables:\n"
            + "\n".join(f"   • {v['key']} — {v['hint']}" for v in analysis.required)
            + f"\n\n"
            f"👉 Fill in the config file, then run again with:\n"
            f"   config_path=\"{config_path}\""
        )

        return result

    def execute(
        self,
        collection_path: str | Path,
        config_path: str | Path | None = None,
        variables: dict[str, str] | None = None,
        folder: str | None = None,
        stop_on_error: bool = False,
        timeout: int = 30,
        verify_ssl: bool = False,
        verbose: bool = False,
        request_delay_ms: int = 0,
        retry_config: RetryConfig | None = None,
    ) -> ExecuteResult:
        """Run all 5 phases: Validate → Scan → Validate Config → Execute.

        This is the main entry point. It runs the full pipeline and
        refuses to execute if required variables are missing.

        Args:
            collection_path: Path to the Postman collection JSON.
            config_path: Path to the user-filled config file.
            variables: Direct variable dict (alternative to config file).
            folder: Run only requests in this folder.
            stop_on_error: Stop on first failure.
            timeout: HTTP timeout in seconds.
            verify_ssl: Verify SSL certificates.
            verbose: Include response bodies in output.
            request_delay_ms: Delay between requests.
            retry_config: Optional retry configuration.

        Returns:
            ExecuteResult with run summary or error details.
        """
        path = Path(collection_path)
        exec_result = ExecuteResult(stage=PipelineStage.NOT_STARTED)

        # ── PHASES 1-2: Validate + Scan ──────────────────────────────────────

        prepare = self.prepare(path)

        if prepare.stage == PipelineStage.FAILED:
            exec_result.stage = PipelineStage.FAILED
            exec_result.errors = prepare.errors
            exec_result.formatted_output = prepare.message
            return exec_result

        # ── PHASE 4: Validate User Config ────────────────────────────────────

        if prepare.required_variables:
            # User must provide variables — check they did
            if not config_path and not variables:
                # Check if a config file exists from a previous prepare()
                if prepare.config_path and Path(prepare.config_path).exists():
                    config_path = prepare.config_path
                else:
                    exec_result.stage = PipelineStage.CONFIG_GENERATED
                    exec_result.errors.append("Required variables not provided")
                    exec_result.formatted_output = prepare.message
                    return exec_result

            # Validate the config has all required values
            is_valid, missing = self._analyzer.validate_config(
                prepare.variable_analysis,  # type: ignore
                config_path=config_path,
                variables=variables,
            )

            if not is_valid:
                exec_result.stage = PipelineStage.CONFIG_GENERATED
                exec_result.errors = [f"Missing variable: {v}" for v in missing]
                exec_result.formatted_output = (
                    f"❌ Config validation failed — {len(missing)} variable(s) still empty:\n\n"
                    + "\n".join(f"   • {v}" for v in missing)
                    + f"\n\n📄 Fill these in: {config_path or '(provide config_path or variables)'}"
                )
                return exec_result

        exec_result.stage = PipelineStage.CONFIG_VALIDATED
        logger.info("Phase 4 ✓: All required variables provided")

        # ── PHASE 5: Execute ─────────────────────────────────────────────────

        logger.info("Phase 5: Executing collection")

        try:
            # Build runner
            runner = CollectionRunner(
                timeout=timeout,
                verify_ssl=verify_ssl,
                retry_config=retry_config,
            )
            runner.load_collection(path)

            # Load user variables (locked — can't be overwritten by scripts)
            if config_path:
                user_vars = self._analyzer.load_user_config(config_path)
                for key, value in user_vars.items():
                    runner.set_variable(key, value, locked=True)

            if variables:
                for key, value in variables.items():
                    runner.set_variable(key, value, locked=True)

            # Resolve optional variables: user-provided or auto-generated
            if prepare.variable_analysis and prepare.variable_analysis.optional:
                optional_vars = self._analyzer.resolve_optional_variables(
                    prepare.variable_analysis,
                    config_path=config_path,
                    variables=variables,
                )
                for key, value in optional_vars.items():
                    # Only set if not already provided by user config
                    if not runner.variables.get(key):
                        runner.set_variable(key, value, locked=True)
                logger.info(
                    "Optional variables resolved: %s",
                    {k: v[:20] for k, v in optional_vars.items()},
                )

            # Execute
            summary = runner.run(
                folder=folder,
                stop_on_error=stop_on_error,
                request_delay_ms=request_delay_ms,
            )

            exec_result.stage = PipelineStage.EXECUTED
            exec_result.success = summary.failed == 0
            exec_result.summary = summary
            exec_result.formatted_output = format_results(summary, verbose=verbose)

            return exec_result

        except Exception as e:
            logger.exception("Execution failed")
            exec_result.stage = PipelineStage.FAILED
            exec_result.errors.append(f"{type(e).__name__}: {e}")
            exec_result.formatted_output = f"❌ Execution error: {type(e).__name__}: {e}"
            return exec_result

    def get_status(self, collection_path: str | Path) -> str:
        """Get the current pipeline status for a collection.

        Checks whether a config file exists and is filled.

        Args:
            collection_path: Path to the collection.

        Returns:
            Human-readable status string.
        """
        path = Path(collection_path)
        config_dir = self._config_dir or path.parent / ".postman-runner"

        # Check for existing config
        for ext in [".env", ".json", ".yaml"]:
            config_path = config_dir / f"{path.stem}_config{ext}"
            if config_path.exists():
                # Validate it
                analysis = self._analyzer.analyze(path)
                is_valid, missing = self._analyzer.validate_config(
                    analysis, config_path=config_path
                )
                if is_valid:
                    return (
                        f"✅ Ready to execute.\n"
                        f"   Config: {config_path}\n"
                        f"   All {len(analysis.required)} required variables provided."
                    )
                else:
                    return (
                        f"⚠️  Config found but incomplete.\n"
                        f"   Config: {config_path}\n"
                        f"   Missing: {', '.join(missing)}"
                    )

        return f"📋 No config found. Run prepare() first to generate one."
