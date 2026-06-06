"""JUnit XML exporter for CI/CD integration.

Generates JUnit-compatible XML reports that can be parsed by
Jenkins, GitHub Actions, GitLab CI, and other CI systems.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from ..runner.models import RunSummary


class JUnitExporter:
    """Exports run results as JUnit XML format.

    Produces XML compatible with the JUnit4 schema used by most CI/CD
    platforms for test result reporting and visualization.
    """

    @staticmethod
    def export(summary: RunSummary, output_path: str | Path | None = None) -> str:
        """Export run summary as JUnit XML.

        Args:
            summary: The RunSummary to export.
            output_path: Optional file path to write the XML.
                         If None, returns the XML string only.

        Returns:
            JUnit XML string.
        """
        # Root <testsuites>
        testsuites = ET.Element("testsuites")
        testsuites.set("name", summary.collection_name)
        testsuites.set("tests", str(summary.total_requests))
        testsuites.set("failures", str(summary.failed))
        testsuites.set("time", f"{summary.duration_ms / 1000:.3f}")
        testsuites.set("timestamp", datetime.now(timezone.utc).isoformat())

        # Single <testsuite> for the collection
        testsuite = ET.SubElement(testsuites, "testsuite")
        testsuite.set("name", summary.collection_name)
        testsuite.set("tests", str(summary.total_requests))
        testsuite.set("failures", str(summary.failed))
        testsuite.set("skipped", str(summary.skipped))
        testsuite.set("time", f"{summary.duration_ms / 1000:.3f}")

        for result in summary.results:
            testcase = ET.SubElement(testsuite, "testcase")
            testcase.set("name", result.name)
            testcase.set("classname", result.folder_path or summary.collection_name)
            testcase.set("time", f"{result.duration_ms / 1000:.3f}")

            if not result.success:
                failure = ET.SubElement(testcase, "failure")
                failure.set("message", f"HTTP {result.status_code}")
                failure.set("type", "AssertionError")
                failure.text = result.error or f"Expected 2xx, got {result.status_code}"

            # System output with response details
            system_out = ET.SubElement(testcase, "system-out")
            system_out.text = (
                f"Method: {result.method}\n"
                f"URL: {result.url}\n"
                f"Status: {result.status_code}\n"
                f"Duration: {result.duration_ms:.0f}ms"
            )

        # Generate XML string
        tree = ET.ElementTree(testsuites)
        ET.indent(tree, space="  ")

        xml_str = ET.tostring(testsuites, encoding="unicode", xml_declaration=True)

        if output_path:
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(xml_str, encoding="utf-8")

        return xml_str
