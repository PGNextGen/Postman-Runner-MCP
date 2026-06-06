"""JSON exporter for machine-readable results.

Generates structured JSON output suitable for further processing,
dashboarding, or integration with other tools.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from ..runner.models import RunSummary


class JSONExporter:
    """Exports run results as structured JSON.

    Produces a comprehensive JSON document with all run details
    including timing, variables, and individual request results.
    """

    @staticmethod
    def export(
        summary: RunSummary,
        output_path: str | Path | None = None,
        include_response_bodies: bool = False,
    ) -> str:
        """Export run summary as JSON.

        Args:
            summary: The RunSummary to export.
            output_path: Optional file path to write the JSON.
            include_response_bodies: Include full response bodies in output.

        Returns:
            JSON string.
        """
        data = {
            "metadata": {
                "collection_name": summary.collection_name,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "duration_ms": round(summary.duration_ms, 2),
            },
            "summary": {
                "total": summary.total_requests,
                "passed": summary.passed,
                "failed": summary.failed,
                "skipped": summary.skipped,
                "pass_rate": (
                    round(summary.passed / summary.total_requests * 100, 1)
                    if summary.total_requests > 0 else 0
                ),
            },
            "results": [],
            "variables": summary.variables,
        }

        for result in summary.results:
            result_dict = {
                "name": result.name,
                "method": result.method,
                "url": result.url,
                "status_code": result.status_code,
                "success": result.success,
                "duration_ms": round(result.duration_ms, 2),
                "folder_path": result.folder_path,
                "variables_set": result.variables_set,
            }

            if not result.success:
                result_dict["error"] = result.error

            if include_response_bodies:
                result_dict["response_body"] = result.response_body
                result_dict["response_headers"] = result.response_headers

            data["results"].append(result_dict)

        json_str = json.dumps(data, indent=2, ensure_ascii=False)

        if output_path:
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json_str, encoding="utf-8")

        return json_str
