"""HTML report exporter.

Generates self-contained HTML reports with styled results,
charts summary, and expandable request details.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from ..runner.models import RunSummary


class HTMLExporter:
    """Exports run results as a self-contained HTML report.

    Generates a styled HTML page with:
    - Summary dashboard with pass/fail metrics
    - Individual request results with expandable details
    - Color-coded status indicators
    - No external dependencies (fully self-contained CSS)
    """

    @staticmethod
    def export(summary: RunSummary, output_path: str | Path | None = None) -> str:
        """Export run summary as an HTML report.

        Args:
            summary: The RunSummary to export.
            output_path: Optional file path to write the HTML.

        Returns:
            HTML string.
        """
        pass_rate = (
            round(summary.passed / summary.total_requests * 100, 1)
            if summary.total_requests > 0 else 0
        )
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        duration = f"{summary.duration_ms / 1000:.2f}s"

        # Build request rows
        request_rows = ""
        for i, result in enumerate(summary.results, 1):
            status_class = "pass" if result.success else "fail"
            icon = "&#x2705;" if result.success else "&#x274C;"
            error_html = ""
            if not result.success and result.error:
                error_preview = result.error[:300].replace("<", "&lt;").replace(">", "&gt;")
                error_html = f'<div class="error">{error_preview}</div>'

            vars_html = ""
            if result.variables_set:
                vars_items = ", ".join(
                    f"<code>{k}</code>={v[:40]}" for k, v in result.variables_set.items()
                )
                vars_html = f'<div class="vars">Variables set: {vars_items}</div>'

            request_rows += f"""
            <tr class="{status_class}">
                <td>{i}</td>
                <td>{icon}</td>
                <td><strong>{result.name}</strong></td>
                <td><code>{result.method}</code></td>
                <td>{result.status_code}</td>
                <td>{result.duration_ms:.0f}ms</td>
                <td class="details">{error_html}{vars_html}</td>
            </tr>"""

        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Postman Runner Report - {summary.collection_name}</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
               background: #f5f7fa; color: #333; padding: 2rem; }}
        .container {{ max-width: 1200px; margin: 0 auto; }}
        h1 {{ color: #1a1a2e; margin-bottom: 0.5rem; }}
        .meta {{ color: #666; margin-bottom: 2rem; font-size: 0.9rem; }}
        .dashboard {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
                     gap: 1rem; margin-bottom: 2rem; }}
        .card {{ background: white; border-radius: 8px; padding: 1.5rem;
                box-shadow: 0 2px 4px rgba(0,0,0,0.1); text-align: center; }}
        .card .value {{ font-size: 2rem; font-weight: bold; }}
        .card .label {{ font-size: 0.85rem; color: #666; margin-top: 0.3rem; }}
        .card.passed .value {{ color: #27ae60; }}
        .card.failed .value {{ color: #e74c3c; }}
        .card.rate .value {{ color: #2980b9; }}
        table {{ width: 100%; background: white; border-radius: 8px; overflow: hidden;
                box-shadow: 0 2px 4px rgba(0,0,0,0.1); border-collapse: collapse; }}
        th {{ background: #1a1a2e; color: white; padding: 0.8rem; text-align: left;
             font-size: 0.85rem; text-transform: uppercase; }}
        td {{ padding: 0.7rem 0.8rem; border-bottom: 1px solid #eee; font-size: 0.9rem; }}
        tr.fail {{ background: #fff5f5; }}
        tr.pass:hover, tr.fail:hover {{ background: #f0f7ff; }}
        .error {{ color: #e74c3c; font-size: 0.8rem; margin-top: 0.3rem; }}
        .vars {{ color: #666; font-size: 0.8rem; margin-top: 0.3rem; }}
        code {{ background: #f0f0f0; padding: 0.1rem 0.4rem; border-radius: 3px;
               font-size: 0.85rem; }}
        .details {{ max-width: 400px; }}
        .footer {{ margin-top: 2rem; text-align: center; color: #999; font-size: 0.8rem; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>&#x1F4E6; {summary.collection_name}</h1>
        <p class="meta">Generated: {timestamp} | Duration: {duration}</p>

        <div class="dashboard">
            <div class="card">
                <div class="value">{summary.total_requests}</div>
                <div class="label">Total Requests</div>
            </div>
            <div class="card passed">
                <div class="value">{summary.passed}</div>
                <div class="label">Passed</div>
            </div>
            <div class="card failed">
                <div class="value">{summary.failed}</div>
                <div class="label">Failed</div>
            </div>
            <div class="card rate">
                <div class="value">{pass_rate}%</div>
                <div class="label">Pass Rate</div>
            </div>
        </div>

        <table>
            <thead>
                <tr>
                    <th>#</th>
                    <th>Status</th>
                    <th>Request</th>
                    <th>Method</th>
                    <th>Code</th>
                    <th>Time</th>
                    <th>Details</th>
                </tr>
            </thead>
            <tbody>
                {request_rows}
            </tbody>
        </table>

        <p class="footer">Generated by Postman Runner MCP v1.0.0</p>
    </div>
</body>
</html>"""

        if output_path:
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(html, encoding="utf-8")

        return html
