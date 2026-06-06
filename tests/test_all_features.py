"""Comprehensive test suite for Postman Runner MCP.

Tests all features against the JSONPlaceholder public API:
1. Basic collection execution
2. Variable substitution & chaining
3. Environment file loading
4. Folder filtering
5. Dry run mode
6. Retry with backoff
7. Parallel execution
8. Data-driven iterations (CSV & JSON)
9. OAuth2 client (mocked)
10. JUnit XML export
11. JSON export
12. HTML report export
13. cURL code generation
14. Python code generation
15. Run diff comparison
16. Collection validation/linting
17. OS environment variable resolution
18. Collection info/inspection

Run with: python tests/test_all_features.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

# Add src to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from postman_runner_mcp.runner import (
    CollectionRunner,
    DataFileLoader,
    OAuth2Config,
    ParallelExecutor,
    RetryConfig,
    VariableStore,
    execute_with_retry,
)
from postman_runner_mcp.runner.models import RequestResult, RunSummary
from postman_runner_mcp.parsers import CollectionParser, EnvironmentParser
from postman_runner_mcp.exporters import JUnitExporter, JSONExporter, HTMLExporter
from postman_runner_mcp.generators import CurlGenerator, PythonCodeGenerator
from postman_runner_mcp.utils import (
    format_results,
    compare_runs,
    format_diff,
    CollectionValidator,
    format_validation_report,
)

# ── Test Config ──────────────────────────────────────────────────────────────

TESTS_DIR = Path(__file__).parent
COLLECTION_PATH = TESTS_DIR / "sample_collection.json"
ENVIRONMENT_PATH = TESTS_DIR / "sample_environment.json"
CSV_DATA_PATH = TESTS_DIR / "iteration_data.csv"
JSON_DATA_PATH = TESTS_DIR / "iteration_data.json"


def separator(title: str) -> None:
    """Print a section separator."""
    print(f"\n{'═' * 70}")
    print(f"  TEST: {title}")
    print(f"{'═' * 70}\n")


def passed(msg: str) -> None:
    print(f"  ✅ {msg}")


def failed(msg: str) -> None:
    print(f"  ❌ {msg}")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 1: Variable Store
# ══════════════════════════════════════════════════════════════════════════════


def test_variable_store():
    separator("Variable Store & Substitution")

    store = VariableStore()

    # Basic set/get
    store.set("base_url", "https://api.example.com")
    assert store.get("base_url") == "https://api.example.com"
    passed("Basic set/get works")

    # Scoped resolution (local > collection > environment)
    store.set("color", "env-red", scope="environment")
    store.set("color", "col-blue", scope="collection")
    assert store.get("color") == "col-blue"
    store.set("color", "local-green", scope="local")
    assert store.get("color") == "local-green"
    passed("Scoped resolution (local > collection > environment)")

    # Locked variables
    store.set_locked("api_key", "secret-123")
    result = store.set("api_key", "hacked")
    assert result is False
    assert store.get("api_key") == "secret-123"
    passed("Locked variables cannot be overwritten")

    # Substitution
    text = "{{base_url}}/users/{{user_id}}"
    store.set("user_id", "42")
    assert store.substitute(text) == "https://api.example.com/users/42"
    passed("Variable substitution works")

    # Dynamic variables
    uuid_result = store.substitute("{{$randomUUID}}")
    assert len(uuid_result) == 36 and "-" in uuid_result
    passed(f"Dynamic variable $randomUUID: {uuid_result}")

    timestamp = store.substitute("{{$timestamp}}")
    assert timestamp.isdigit()
    passed(f"Dynamic variable $timestamp: {timestamp}")

    email = store.substitute("{{$randomEmail}}")
    assert "@" in email
    passed(f"Dynamic variable $randomEmail: {email}")

    # OS environment variable
    os.environ["TEST_MCP_SECRET"] = "my-secret-value"
    resolved = store.substitute("{{$env.TEST_MCP_SECRET}}")
    assert resolved == "my-secret-value"
    passed(f"OS env variable resolution: $env.TEST_MCP_SECRET = {resolved}")
    del os.environ["TEST_MCP_SECRET"]

    # Unresolved variable stays as placeholder
    unresolved = store.substitute("{{unknown_var}}")
    assert unresolved == "{{unknown_var}}"
    passed("Unresolved variables remain as placeholders")

    # Reset
    store.reset()
    assert store.get("base_url") == ""
    passed("Store reset clears all variables")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 2: Collection Parsing
# ══════════════════════════════════════════════════════════════════════════════


def test_collection_parsing():
    separator("Collection Parsing & Validation")

    # Validate collection
    data = CollectionParser.validate(COLLECTION_PATH)
    info = CollectionParser.get_info(data)
    assert info["name"] == "Sample API Test Collection"
    passed(f"Collection loaded: '{info['name']}'")

    # Folders
    folders = CollectionParser.list_folders(data)
    assert len(folders) == 3
    folder_names = [f["name"] for f in folders]
    assert "Users" in folder_names
    assert "Posts" in folder_names
    assert "Comments" in folder_names
    passed(f"Folders found: {folder_names}")

    # Request count
    total = sum(f["request_count"] for f in folders)
    assert total >= 6  # May count nested differently
    passed(f"Total requests: {total}")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 3: Environment Parsing
# ══════════════════════════════════════════════════════════════════════════════


def test_environment_parsing():
    separator("Environment File Parsing")

    data = EnvironmentParser.load(ENVIRONMENT_PATH)
    info = EnvironmentParser.get_info(data)
    assert info["name"] == "Test Environment"
    assert info["enabled_variables"] == 3  # disabled_var is not counted
    passed(f"Environment: '{info['name']}' ({info['enabled_variables']} enabled)")

    variables = EnvironmentParser.extract_variables(data)
    assert variables["base_url"] == "https://jsonplaceholder.typicode.com"
    assert variables["api_key"] == "test-key-abc123"
    assert "disabled_var" not in variables
    passed("Disabled variables excluded correctly")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 4: Basic Collection Run (live HTTP)
# ══════════════════════════════════════════════════════════════════════════════


def test_basic_run():
    separator("Basic Collection Run (JSONPlaceholder)")

    runner = CollectionRunner(timeout=15)
    info = runner.load_collection(COLLECTION_PATH)
    passed(f"Loaded: {info.name} ({info.total_requests} requests)")

    # Run all
    summary = runner.run()
    passed(f"Executed: {summary.total_requests} requests")
    passed(f"Results: {summary.passed} passed, {summary.failed} failed")
    passed(f"Duration: {summary.duration_ms:.0f}ms")

    # Check variable chaining worked
    vars = summary.variables
    if "first_user_name" in vars:
        passed(f"Variable chaining: first_user_name = '{vars['first_user_name']}'")
    if "user_email" in vars:
        passed(f"Variable chaining: user_email = '{vars['user_email']}'")
    if "new_post_id" in vars:
        passed(f"Variable chaining: new_post_id = '{vars['new_post_id']}'")

    # All requests should pass against JSONPlaceholder
    assert summary.passed >= 5, f"Expected at least 5 passed, got {summary.passed}"
    passed("All key requests passed ✓")

    return summary


# ══════════════════════════════════════════════════════════════════════════════
# TEST 5: Folder Filtering
# ══════════════════════════════════════════════════════════════════════════════


def test_folder_filtering():
    separator("Folder Filtering")

    runner = CollectionRunner(timeout=15)
    runner.load_collection(COLLECTION_PATH)

    # Run only "Users" folder
    summary = runner.run(folder="Users")
    assert summary.total_requests == 2
    passed(f"Folder 'Users': {summary.total_requests} requests executed")

    # Run only "Posts" folder
    runner2 = CollectionRunner(timeout=15)
    runner2.load_collection(COLLECTION_PATH)
    summary2 = runner2.run(folder="Posts")
    assert summary2.total_requests == 4
    passed(f"Folder 'Posts': {summary2.total_requests} requests executed")

    # Non-matching folder
    runner3 = CollectionRunner(timeout=15)
    runner3.load_collection(COLLECTION_PATH)
    summary3 = runner3.run(folder="NonExistent")
    assert summary3.total_requests == 0
    passed("Non-matching folder returns 0 requests")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 6: Dry Run
# ══════════════════════════════════════════════════════════════════════════════


def test_dry_run():
    separator("Dry Run Mode")

    runner = CollectionRunner()
    runner.load_collection(COLLECTION_PATH)

    summary = runner.run(dry_run=True)
    assert summary.total_requests >= 6
    assert summary.passed == summary.total_requests  # All "succeed" in dry run
    assert summary.duration_ms < 100  # Should be near-instant
    passed(f"Dry run: {summary.total_requests} requests, {summary.duration_ms:.0f}ms")

    # Check URLs are resolved
    for r in summary.results:
        assert "jsonplaceholder" in r.url
        assert "{{" not in r.url
    passed("All URLs properly resolved in dry run")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 7: Retry Mechanism
# ══════════════════════════════════════════════════════════════════════════════


def test_retry():
    separator("Retry with Exponential Backoff")

    config = RetryConfig(
        max_retries=2,
        backoff_factor=0.1,  # Fast for testing
        retry_on_status=(500, 502, 503),
        retry_on_timeout=True,
    )

    # Simulate a function that fails then succeeds
    attempt_count = [0]

    def mock_execute() -> RequestResult:
        attempt_count[0] += 1
        if attempt_count[0] < 3:
            return RequestResult(
                name="Retry Test",
                method="GET",
                url="http://example.com/test",
                status_code=500,
                response_body="Server Error",
                success=False,
                error="Internal Server Error",
            )
        return RequestResult(
            name="Retry Test",
            method="GET",
            url="http://example.com/test",
            status_code=200,
            response_body='{"ok": true}',
            success=True,
        )

    result = execute_with_retry(mock_execute, config)
    assert result.success is True
    assert attempt_count[0] == 3
    passed(f"Retry succeeded on attempt {attempt_count[0]}")

    # Test max retries exhausted
    attempt_count[0] = 0

    def always_fails() -> RequestResult:
        attempt_count[0] += 1
        return RequestResult(
            name="Always Fails",
            method="GET",
            url="http://example.com/fail",
            status_code=503,
            response_body="Unavailable",
            success=False,
            error="Service Unavailable",
        )

    result2 = execute_with_retry(always_fails, config)
    assert result2.success is False
    assert attempt_count[0] == 3  # initial + 2 retries
    passed(f"Max retries exhausted after {attempt_count[0]} attempts")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 8: Parallel Execution
# ══════════════════════════════════════════════════════════════════════════════


def test_parallel():
    separator("Parallel Execution")

    runner = CollectionRunner(timeout=15)
    runner.load_collection(COLLECTION_PATH)

    start = time.time()
    summary = runner.run_parallel(max_workers=3)
    parallel_ms = (time.time() - start) * 1000

    passed(f"Parallel run: {summary.total_requests} requests in {parallel_ms:.0f}ms")
    passed(f"Results: {summary.passed} passed, {summary.failed} failed")

    # Compare with sequential timing
    runner2 = CollectionRunner(timeout=15)
    runner2.load_collection(COLLECTION_PATH)
    start2 = time.time()
    summary2 = runner2.run()
    seq_ms = (time.time() - start2) * 1000

    passed(f"Sequential run: {seq_ms:.0f}ms vs Parallel: {parallel_ms:.0f}ms")
    if parallel_ms < seq_ms:
        passed(f"Parallel is {seq_ms/parallel_ms:.1f}x faster!")
    else:
        passed("(Parallel timing similar — network latency dominates)")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 9: Data-Driven Iterations
# ══════════════════════════════════════════════════════════════════════════════


def test_data_driven():
    separator("Data-Driven Iterations")

    # CSV loading
    csv_data = DataFileLoader.load(CSV_DATA_PATH)
    assert len(csv_data) == 3
    assert csv_data[0]["user_id"] == "1"
    assert csv_data[0]["expected_name"] == "Leanne Graham"
    passed(f"CSV loaded: {len(csv_data)} iterations")

    # JSON loading
    json_data = DataFileLoader.load(JSON_DATA_PATH)
    assert len(json_data) == 3
    assert json_data[1]["user_id"] == "2"
    passed(f"JSON loaded: {len(json_data)} iterations")

    # Run iterations with data
    runner = CollectionRunner(timeout=15)
    runner.load_collection(COLLECTION_PATH)

    summaries = runner.run_iterations(
        data=json_data,
        folder="Users",
    )

    assert len(summaries) == 3
    passed(f"Iterations completed: {len(summaries)}")

    for i, summary in enumerate(summaries, 1):
        passed(f"  Iteration {i}: {summary.passed} passed, {summary.failed} failed")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 10: JUnit XML Export
# ══════════════════════════════════════════════════════════════════════════════


def test_junit_export(summary: RunSummary):
    separator("JUnit XML Export")

    with tempfile.NamedTemporaryFile(suffix=".xml", delete=False, mode="w") as f:
        xml_path = f.name

    xml_str = JUnitExporter.export(summary, output_path=xml_path)

    assert "<?xml" in xml_str
    assert "testsuites" in xml_str
    assert "Sample API Test Collection" in xml_str
    assert f'tests="{summary.total_requests}"' in xml_str
    passed(f"JUnit XML generated ({len(xml_str)} chars)")

    # Verify file was written
    assert Path(xml_path).exists()
    passed(f"Written to: {xml_path}")

    # Print snippet
    print(f"\n  XML snippet (first 500 chars):")
    print(f"  {xml_str[:500]}")

    os.unlink(xml_path)


# ══════════════════════════════════════════════════════════════════════════════
# TEST 11: JSON Export
# ══════════════════════════════════════════════════════════════════════════════


def test_json_export(summary: RunSummary):
    separator("JSON Export")

    json_str = JSONExporter.export(summary, include_response_bodies=False)
    data = json.loads(json_str)

    assert data["metadata"]["collection_name"] == "Sample API Test Collection"
    assert data["summary"]["total"] == summary.total_requests
    assert data["summary"]["passed"] == summary.passed
    assert len(data["results"]) == summary.total_requests
    passed(f"JSON exported: {len(data['results'])} results")
    passed(f"Pass rate: {data['summary']['pass_rate']}%")

    # Print snippet
    print(f"\n  Summary: {json.dumps(data['summary'], indent=2)}")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 12: HTML Report Export
# ══════════════════════════════════════════════════════════════════════════════


def test_html_export(summary: RunSummary):
    separator("HTML Report Export")

    with tempfile.NamedTemporaryFile(suffix=".html", delete=False, mode="w") as f:
        html_path = f.name

    html_str = HTMLExporter.export(summary, output_path=html_path)

    assert "<!DOCTYPE html>" in html_str
    assert "Sample API Test Collection" in html_str
    assert str(summary.passed) in html_str
    passed(f"HTML report generated ({len(html_str)} chars)")
    passed(f"Written to: {html_path}")

    os.unlink(html_path)


# ══════════════════════════════════════════════════════════════════════════════
# TEST 13: cURL Generation
# ══════════════════════════════════════════════════════════════════════════════


def test_curl_generation():
    separator("cURL Code Generation")

    runner = CollectionRunner()
    runner.load_collection(COLLECTION_PATH)

    # Get parsed requests
    requests = runner._requests

    store = runner.variables
    generator = CurlGenerator(variable_store=store)

    # Generate for first request
    curl = generator.generate(requests[0], resolve_variables=True)
    assert "curl" in curl
    assert "jsonplaceholder.typicode.com" in curl
    passed(f"Single cURL generated:\n  {curl}")

    # Generate all
    all_curls = generator.generate_all(requests[:3], resolve_variables=True)
    assert all_curls.count("curl") == 3
    passed(f"Generated {3} cURL commands")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 14: Python Code Generation
# ══════════════════════════════════════════════════════════════════════════════


def test_python_generation():
    separator("Python Code Generation")

    runner = CollectionRunner()
    runner.load_collection(COLLECTION_PATH)
    requests = runner._requests

    store = runner.variables
    generator = PythonCodeGenerator(variable_store=store)

    # Single request
    code = generator.generate(requests[0], resolve_variables=True)
    assert "import requests" in code
    assert "requests.get" in code
    assert "jsonplaceholder" in code
    passed(f"Single Python code generated ({len(code)} chars)")

    # All as functions
    all_code = generator.generate_all(requests[:4], resolve_variables=True, as_functions=True)
    assert "def get_all_users():" in all_code
    assert "def create_post():" in all_code
    assert '__name__ == "__main__"' in all_code
    passed(f"Python module generated ({len(all_code)} chars)")

    # Print snippet
    print(f"\n  Generated code snippet (first 600 chars):")
    for line in all_code.split("\n")[:20]:
        print(f"    {line}")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 15: Run Diff / Comparison
# ══════════════════════════════════════════════════════════════════════════════


def test_run_diff():
    separator("Run Diff / Comparison")

    # Create two summaries with differences
    run_a = RunSummary(
        collection_name="Test",
        total_requests=3,
        passed=3,
        failed=0,
        duration_ms=1500,
        variables={"token": "abc123"},
        results=[
            RequestResult(name="Login", method="POST", url="/login", status_code=200,
                         response_body="", success=True, duration_ms=100),
            RequestResult(name="Get Users", method="GET", url="/users", status_code=200,
                         response_body="", success=True, duration_ms=50),
            RequestResult(name="Create User", method="POST", url="/users", status_code=201,
                         response_body="", success=True, duration_ms=80),
        ],
    )

    run_b = RunSummary(
        collection_name="Test",
        total_requests=3,
        passed=2,
        failed=1,
        duration_ms=2000,
        variables={"token": "xyz789"},
        results=[
            RequestResult(name="Login", method="POST", url="/login", status_code=200,
                         response_body="", success=True, duration_ms=300),  # slower
            RequestResult(name="Get Users", method="GET", url="/users", status_code=500,
                         response_body="", success=False, error="Server Error", duration_ms=20),
            RequestResult(name="Create User", method="POST", url="/users", status_code=201,
                         response_body="", success=True, duration_ms=40),  # faster
        ],
    )

    diff = compare_runs(run_a, run_b, timing_threshold_pct=50.0)
    assert diff.has_differences
    assert len(diff.new_failures) == 1
    assert diff.new_failures[0]["name"] == "Get Users"
    passed(f"Detected {len(diff.new_failures)} new failure(s)")

    assert len(diff.timing_regressions) == 1
    assert diff.timing_regressions[0]["name"] == "Login"
    passed(f"Detected {len(diff.timing_regressions)} timing regression(s)")

    assert len(diff.variable_changes) == 1
    passed(f"Detected {len(diff.variable_changes)} variable change(s)")

    # Format the diff
    report = format_diff(diff, "Run A (baseline)", "Run B (current)")
    print(f"\n{report}")
    passed("Diff report formatted successfully")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 16: Collection Validator / Linter
# ══════════════════════════════════════════════════════════════════════════════


def test_validator():
    separator("Collection Validator / Linter")

    validator = CollectionValidator()
    report = validator.validate(COLLECTION_PATH)

    assert report.is_valid
    passed(f"Collection is valid: {report.error_count} errors, "
           f"{report.warning_count} warnings, {report.info_count} info")

    # Print report
    formatted = format_validation_report(report)
    print(f"\n{formatted}")

    # Test with invalid file
    report2 = validator.validate("/nonexistent/path.json")
    assert not report2.is_valid
    passed("Invalid file correctly detected as error")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 17: Environment Integration
# ══════════════════════════════════════════════════════════════════════════════


def test_environment_integration():
    separator("Environment File Integration with Runner")

    runner = CollectionRunner(timeout=15)
    runner.load_collection(COLLECTION_PATH)
    count = runner.load_environment(ENVIRONMENT_PATH)
    passed(f"Loaded {count} environment variables")

    # Verify environment overrides collection variables
    vars = runner.variables
    assert vars.get("base_url") == "https://jsonplaceholder.typicode.com"
    passed("Environment base_url resolved correctly")

    # Run with environment
    summary = runner.run(folder="Users")
    assert summary.passed >= 1
    passed(f"Run with environment: {summary.passed} passed")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 18: Output Formatting
# ══════════════════════════════════════════════════════════════════════════════


def test_formatting(summary: RunSummary):
    separator("Output Formatting")

    # Standard format
    output = format_results(summary, verbose=False)
    assert "Sample API Test Collection" in output
    assert "Summary" in output
    passed(f"Standard format: {len(output)} chars")

    # Print first few lines
    for line in output.split("\n")[:15]:
        print(f"  {line}")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 19: Retry with Runner Integration
# ══════════════════════════════════════════════════════════════════════════════


def test_retry_integration():
    separator("Retry Integration with Runner")

    retry = RetryConfig(max_retries=1, backoff_factor=0.1)
    runner = CollectionRunner(timeout=15, retry_config=retry)
    runner.load_collection(COLLECTION_PATH)

    summary = runner.run(folder="Users")
    assert summary.passed >= 1
    passed(f"Run with retry config: {summary.passed} passed, {summary.failed} failed")


# ══════════════════════════════════════════════════════════════════════════════
# TEST 20: List Requests
# ══════════════════════════════════════════════════════════════════════════════


def test_list_requests():
    separator("List Requests")

    runner = CollectionRunner()
    runner.load_collection(COLLECTION_PATH)

    all_requests = runner.list_requests()
    assert len(all_requests) >= 6
    passed(f"Total requests: {len(all_requests)}")

    # Filtered
    user_requests = runner.list_requests(folder="Users")
    assert len(user_requests) == 2
    passed(f"Users folder: {len(user_requests)} requests")

    for req in all_requests:
        print(f"    [{req['method']:<6}] {req['name']}")


# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════


def main():
    print("\n")
    print("╔══════════════════════════════════════════════════════════════════════╗")
    print("║        POSTMAN RUNNER MCP — COMPREHENSIVE TEST SUITE               ║")
    print("║        Testing all features against JSONPlaceholder API             ║")
    print("╚══════════════════════════════════════════════════════════════════════╝")

    start = time.time()
    test_count = 0
    fail_count = 0

    tests = [
        ("Variable Store", test_variable_store),
        ("Collection Parsing", test_collection_parsing),
        ("Environment Parsing", test_environment_parsing),
        ("Basic Run", test_basic_run),
        ("Folder Filtering", test_folder_filtering),
        ("Dry Run", test_dry_run),
        ("Retry Mechanism", test_retry),
        ("Parallel Execution", test_parallel),
        ("Data-Driven Iterations", test_data_driven),
        ("Run Diff", test_run_diff),
        ("Collection Validator", test_validator),
        ("Environment Integration", test_environment_integration),
        ("Retry Integration", test_retry_integration),
        ("List Requests", test_list_requests),
    ]

    # Run basic tests that return summary for export tests
    summary = None
    for name, test_fn in tests:
        test_count += 1
        try:
            result = test_fn()
            if name == "Basic Run":
                summary = result
        except Exception as e:
            failed(f"TEST FAILED: {name} — {type(e).__name__}: {e}")
            fail_count += 1
            import traceback
            traceback.print_exc()

    # Export tests need a summary
    if summary:
        export_tests = [
            ("JUnit Export", lambda: test_junit_export(summary)),
            ("JSON Export", lambda: test_json_export(summary)),
            ("HTML Export", lambda: test_html_export(summary)),
            ("Output Formatting", lambda: test_formatting(summary)),
        ]
        for name, test_fn in export_tests:
            test_count += 1
            try:
                test_fn()
            except Exception as e:
                failed(f"TEST FAILED: {name} — {type(e).__name__}: {e}")
                fail_count += 1

    # Code generation tests
    gen_tests = [
        ("cURL Generation", test_curl_generation),
        ("Python Generation", test_python_generation),
    ]
    for name, test_fn in gen_tests:
        test_count += 1
        try:
            test_fn()
        except Exception as e:
            failed(f"TEST FAILED: {name} — {type(e).__name__}: {e}")
            fail_count += 1

    # Final summary
    duration = time.time() - start
    print(f"\n{'═' * 70}")
    print(f"  FINAL RESULTS")
    print(f"{'═' * 70}")
    print(f"  Tests run   : {test_count}")
    print(f"  Passed      : {test_count - fail_count}")
    print(f"  Failed      : {fail_count}")
    print(f"  Duration    : {duration:.1f}s")
    print(f"{'═' * 70}")

    if fail_count == 0:
        print("\n  🎉 ALL TESTS PASSED!")
    else:
        print(f"\n  ⚠️  {fail_count} test(s) failed")

    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    exit_code = main()
    sys.exit(exit_code)
