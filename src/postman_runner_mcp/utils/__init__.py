"""Utility module — formatting, diffing, and validation."""

from .formatting import format_results, format_summary
from .diff import compare_runs, format_diff, DiffResult
from .validator import CollectionValidator, format_validation_report, ValidationReport

__all__ = [
    "format_results",
    "format_summary",
    "compare_runs",
    "format_diff",
    "DiffResult",
    "CollectionValidator",
    "format_validation_report",
    "ValidationReport",
]
