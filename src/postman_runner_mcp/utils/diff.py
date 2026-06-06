"""Run diff — compare two collection run results.

Identifies differences between two runs including:
- New failures / new passes
- Response time regressions
- Missing/extra requests
- Variable differences
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..runner.models import RunSummary


@dataclass
class DiffResult:
    """Result of comparing two collection runs.

    Attributes:
        new_failures: Requests that passed in run A but failed in run B.
        new_passes: Requests that failed in run A but passed in run B.
        timing_regressions: Requests that slowed down significantly.
        timing_improvements: Requests that sped up significantly.
        missing_in_b: Requests present in A but not in B.
        extra_in_b: Requests present in B but not in A.
        variable_changes: Variables that changed between runs.
    """

    new_failures: list[dict[str, str]] = field(default_factory=list)
    new_passes: list[dict[str, str]] = field(default_factory=list)
    timing_regressions: list[dict[str, str]] = field(default_factory=list)
    timing_improvements: list[dict[str, str]] = field(default_factory=list)
    missing_in_b: list[str] = field(default_factory=list)
    extra_in_b: list[str] = field(default_factory=list)
    variable_changes: list[dict[str, str]] = field(default_factory=list)

    @property
    def has_differences(self) -> bool:
        """Check if there are any differences between runs."""
        return bool(
            self.new_failures
            or self.new_passes
            or self.timing_regressions
            or self.missing_in_b
            or self.extra_in_b
        )


def compare_runs(
    run_a: RunSummary,
    run_b: RunSummary,
    timing_threshold_pct: float = 50.0,
) -> DiffResult:
    """Compare two collection run summaries.

    Args:
        run_a: First run (baseline / "before").
        run_b: Second run (current / "after").
        timing_threshold_pct: Percentage change in duration to flag
                              as regression/improvement (default: 50%).

    Returns:
        DiffResult with all identified differences.
    """
    diff = DiffResult()

    # Index results by name for comparison
    results_a = {r.name: r for r in run_a.results}
    results_b = {r.name: r for r in run_b.results}

    # Find missing/extra requests
    names_a = set(results_a.keys())
    names_b = set(results_b.keys())
    diff.missing_in_b = sorted(names_a - names_b)
    diff.extra_in_b = sorted(names_b - names_a)

    # Compare common requests
    common = names_a & names_b
    for name in sorted(common):
        a = results_a[name]
        b = results_b[name]

        # Status changes
        if a.success and not b.success:
            diff.new_failures.append({
                "name": name,
                "was": str(a.status_code),
                "now": str(b.status_code),
                "error": b.error or "",
            })
        elif not a.success and b.success:
            diff.new_passes.append({
                "name": name,
                "was": str(a.status_code),
                "now": str(b.status_code),
            })

        # Timing changes
        if a.duration_ms > 0 and b.duration_ms > 0:
            pct_change = ((b.duration_ms - a.duration_ms) / a.duration_ms) * 100
            if pct_change > timing_threshold_pct:
                diff.timing_regressions.append({
                    "name": name,
                    "before": f"{a.duration_ms:.0f}ms",
                    "after": f"{b.duration_ms:.0f}ms",
                    "change": f"+{pct_change:.0f}%",
                })
            elif pct_change < -timing_threshold_pct:
                diff.timing_improvements.append({
                    "name": name,
                    "before": f"{a.duration_ms:.0f}ms",
                    "after": f"{b.duration_ms:.0f}ms",
                    "change": f"{pct_change:.0f}%",
                })

    # Variable differences
    vars_a = run_a.variables
    vars_b = run_b.variables
    all_keys = set(vars_a.keys()) | set(vars_b.keys())
    for key in sorted(all_keys):
        val_a = vars_a.get(key, "(not set)")
        val_b = vars_b.get(key, "(not set)")
        if val_a != val_b:
            diff.variable_changes.append({
                "key": key,
                "before": val_a[:50],
                "after": val_b[:50],
            })

    return diff


def format_diff(diff: DiffResult, run_a_name: str = "Run A", run_b_name: str = "Run B") -> str:
    """Format a DiffResult into a human-readable string.

    Args:
        diff: DiffResult to format.
        run_a_name: Label for the first run.
        run_b_name: Label for the second run.

    Returns:
        Formatted diff report.
    """
    if not diff.has_differences:
        return f"✅ No significant differences between {run_a_name} and {run_b_name}."

    lines: list[str] = [
        f"{'═' * 60}",
        f"  Diff: {run_a_name} → {run_b_name}",
        f"{'═' * 60}",
        "",
    ]

    if diff.new_failures:
        lines.append(f"  ❌ New Failures ({len(diff.new_failures)}):")
        for f in diff.new_failures:
            lines.append(f"    • {f['name']}: {f['was']} → {f['now']}")
            if f.get("error"):
                lines.append(f"      Error: {f['error'][:100]}")
        lines.append("")

    if diff.new_passes:
        lines.append(f"  ✅ New Passes ({len(diff.new_passes)}):")
        for p in diff.new_passes:
            lines.append(f"    • {p['name']}: {p['was']} → {p['now']}")
        lines.append("")

    if diff.timing_regressions:
        lines.append(f"  🐢 Timing Regressions ({len(diff.timing_regressions)}):")
        for t in diff.timing_regressions:
            lines.append(f"    • {t['name']}: {t['before']} → {t['after']} ({t['change']})")
        lines.append("")

    if diff.timing_improvements:
        lines.append(f"  🚀 Timing Improvements ({len(diff.timing_improvements)}):")
        for t in diff.timing_improvements:
            lines.append(f"    • {t['name']}: {t['before']} → {t['after']} ({t['change']})")
        lines.append("")

    if diff.missing_in_b:
        lines.append(f"  ⚠️  Missing in {run_b_name} ({len(diff.missing_in_b)}):")
        for name in diff.missing_in_b:
            lines.append(f"    • {name}")
        lines.append("")

    if diff.extra_in_b:
        lines.append(f"  ➕ New in {run_b_name} ({len(diff.extra_in_b)}):")
        for name in diff.extra_in_b:
            lines.append(f"    • {name}")
        lines.append("")

    if diff.variable_changes:
        lines.append(f"  🔄 Variable Changes ({len(diff.variable_changes)}):")
        for v in diff.variable_changes[:10]:
            lines.append(f"    • {v['key']}: {v['before']} → {v['after']}")
        lines.append("")

    return "\n".join(lines)
