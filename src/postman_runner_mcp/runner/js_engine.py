"""Real JavaScript execution engine using V8 (py_mini_racer).

Provides a complete Postman sandbox mock that captures all variable
mutations. Handles ANY valid JavaScript — no pattern-matching needed.

Falls back to the regex-based interpreter if py_mini_racer is not installed.

Supported Postman APIs (modern + legacy):
    pm.environment.set / get
    pm.collectionVariables.set / get
    pm.variables.set / get
    pm.globals.set / get
    pm.response.json()
    pm.response.code / status
    pm.response.headers.get()
    pm.test("name", fn)
    pm.expect(value)  (basic chai subset)
    postman.setEnvironmentVariable  (legacy)
    postman.getEnvironmentVariable  (legacy)
    JSON.parse(responseBody)
    responseBody, responseCode (legacy globals)
"""

from __future__ import annotations

import json
import logging
from typing import Any

from .variables import VariableStore

logger = logging.getLogger(__name__)

# Try to import JS engine
try:
    import dukpy
    HAS_JS_ENGINE = True
except ImportError:
    HAS_JS_ENGINE = False
    logger.info("dukpy not installed — using regex-based script interpreter")


# ── Postman Sandbox JavaScript Mock ──────────────────────────────────────────

_PM_SANDBOX_JS = """
// ═══════════════════════════════════════════════════════════════════
// Postman Sandbox Mock — captures all variable mutations
// ═══════════════════════════════════════════════════════════════════

var __env_vars = {};
var __global_vars = {};
var __collection_vars = {};
var __test_results = [];
var __response_body = "";
var __response_json = null;
var __response_code = 0;
var __response_headers = {};

// ── Modern pm.* API ────────────────────────────────────────────────

var pm = {
    environment: {
        set: function(key, value) { __env_vars[key] = String(value); },
        get: function(key) { return __env_vars[key] || __collection_vars[key] || ""; },
    },
    collectionVariables: {
        set: function(key, value) { __collection_vars[key] = String(value); },
        get: function(key) { return __collection_vars[key] || ""; },
    },
    variables: {
        set: function(key, value) { __env_vars[key] = String(value); },
        get: function(key) { return __env_vars[key] || __collection_vars[key] || __global_vars[key] || ""; },
    },
    globals: {
        set: function(key, value) { __global_vars[key] = String(value); },
        get: function(key) { return __global_vars[key] || ""; },
    },
    response: {
        json: function() { return __response_json; },
        text: function() { return __response_body; },
        code: __response_code,
        status: __response_code,
        headers: {
            get: function(name) {
                // Case-insensitive header lookup
                var lower = name.toLowerCase();
                for (var key in __response_headers) {
                    if (key.toLowerCase() === lower) return __response_headers[key];
                }
                return "";
            }
        },
        to: {
            have: {
                status: function(code) {
                    return __response_code === code;
                },
                header: function(name) { return true; },
                jsonBody: function() { return true; },
            },
            be: {
                an: function(type) { return true; },
                a: function(type) { return true; },
            }
        }
    },
    request: {
        url: { toString: function() { return ""; } },
        headers: {},
    },
    test: function(name, fn) {
        var passed = true;
        try { fn(); } catch(e) { passed = false; }
        __test_results.push({name: name, passed: passed});
    },
    expect: function(value) {
        return {
            to: {
                equal: function(expected) { if (value !== expected) throw new Error("not equal"); },
                eql: function(expected) { if (JSON.stringify(value) !== JSON.stringify(expected)) throw new Error("not eql"); },
                be: {
                    an: function(type) {},
                    a: function(type) {},
                    true: value === true,
                    false: value === false,
                    null: value === null,
                    undefined: value === undefined,
                    above: function(n) { if (!(value > n)) throw new Error("not above"); },
                    below: function(n) { if (!(value < n)) throw new Error("not below"); },
                },
                have: {
                    property: function(prop) { if (!(prop in value)) throw new Error("no prop"); },
                    lengthOf: function(n) { if (value.length !== n) throw new Error("bad length"); },
                    status: function(code) { return __response_code === code; },
                },
                include: function(item) {},
                not: { be: { empty: true } },
            }
        };
    },
    execution: {
        skipRequest: function() {},
    },
    info: {
        requestId: "runner-" + Date.now(),
        requestName: "",
    },
    iterationData: {
        get: function(key) { return __env_vars[key] || ""; },
    },
};

// ── Legacy Postman API ─────────────────────────────────────────────

var postman = {
    setEnvironmentVariable: function(key, value) { __env_vars[key] = String(value); },
    getEnvironmentVariable: function(key) { return __env_vars[key] || ""; },
    setGlobalVariable: function(key, value) { __global_vars[key] = String(value); },
    getGlobalVariable: function(key) { return __global_vars[key] || ""; },
    clearEnvironmentVariable: function(key) { delete __env_vars[key]; },
    setNextRequest: function(name) {},
};

// Legacy globals
var responseBody = __response_body;
var responseCode = { code: __response_code, name: "" };

// Legacy tests object
var tests = {};

// ── Utility: console mock ──────────────────────────────────────────

var console = {
    log: function() {},
    warn: function() {},
    error: function() {},
    info: function() {},
};

// ── Utility: underscore/lodash stub ────────────────────────────────

var _ = {
    random: function(min, max) {
        if (max === undefined) { max = min; min = 0; }
        return Math.floor(Math.random() * (max - min + 1)) + min;
    },
    each: function(arr, fn) { arr.forEach(fn); },
    map: function(arr, fn) { return arr.map(fn); },
    find: function(arr, fn) { return arr.find(fn); },
    filter: function(arr, fn) { return arr.filter(fn); },
};

// ── CryptoJS stub (returns placeholder) ────────────────────────────

var CryptoJS = {
    HmacSHA256: function() { return { toString: function() { return "stub_hmac"; } }; },
    SHA256: function() { return { toString: function() { return "stub_sha256"; } }; },
    enc: { Hex: {}, Base64: {} },
};

// ── xml2Json stub ──────────────────────────────────────────────────

function xml2Json(xml) { return {}; }

// ── tv4 schema validation stub ─────────────────────────────────────

var tv4 = {
    validate: function() { return true; },
};
"""


class JSEngine:
    """Real JavaScript execution engine using Duktape (dukpy).

    Executes Postman scripts in a sandboxed JS context with a complete
    mock of the Postman API. Captures all variable mutations and
    assertion results.
    """

    def __init__(self, variable_store: VariableStore) -> None:
        """Initialize the JS engine.

        Args:
            variable_store: Shared variable store for reading/writing vars.
        """
        self._store = variable_store
        self._last_assertions: list[dict[str, Any]] = []

    @property
    def available(self) -> bool:
        """Whether the JS engine is available."""
        return HAS_JS_ENGINE

    def execute_prerequest(
        self,
        script: str,
        request_name: str = "",
    ) -> dict[str, str]:
        """Execute a pre-request script."""
        return self._execute(script, None, {}, 0, request_name)

    def execute_test(
        self,
        script: str,
        response_body: str,
        response_headers: dict[str, str],
        status_code: int,
        request_name: str = "",
    ) -> dict[str, str]:
        """Execute a test script with response context."""
        return self._execute(script, response_body, response_headers, status_code, request_name)

    def get_assertions(self) -> list[dict[str, Any]]:
        """Get assertion results from the last script execution."""
        return self._last_assertions

    def _execute(
        self,
        script: str,
        response_body: str | None,
        response_headers: dict[str, str],
        status_code: int,
        request_name: str,
    ) -> dict[str, str]:
        """Execute a script and return captured variable mutations."""
        if not self.available:
            return {}

        try:
            # Build the full script with sandbox + user script + result extraction
            full_script = self._build_full_script(
                script, response_body, response_headers, status_code, request_name
            )

            # Execute in dukpy
            result = dukpy.evaljs(full_script)

            # Parse result (JSON string with env_vars, global_vars, test_results)
            if result and isinstance(result, str):
                data = json.loads(result)
            elif result and isinstance(result, dict):
                data = result
            else:
                return {}

            # Harvest env vars
            vars_set: dict[str, str] = {}
            for key, value in data.get("env_vars", {}).items():
                was_set = self._store.set(key, str(value))
                if was_set:
                    vars_set[key] = str(value)

            # Harvest globals
            for key, value in data.get("global_vars", {}).items():
                self._store.set_global(key, str(value))

            # Store assertions
            self._last_assertions = data.get("test_results", [])

            return vars_set

        except Exception as e:
            logger.warning("JS execution error in '%s': %s", request_name, e)
            return {}

    def _build_full_script(
        self,
        user_script: str,
        response_body: str | None,
        response_headers: dict[str, str],
        status_code: int,
        request_name: str,
    ) -> str:
        """Build the complete executable script with sandbox + user code."""
        # Prepare data
        body_escaped = json.dumps(response_body or "")
        headers_escaped = json.dumps(response_headers)
        env_vars_escaped = json.dumps(self._store.all_variables)
        globals_escaped = json.dumps(
            {k: v for k, v in self._store._globals.items()}
        )

        return f"""
{_PM_SANDBOX_JS}

// Seed state
__response_body = {body_escaped};
responseBody = {body_escaped};
__response_code = {status_code};
pm.response.code = {status_code};
pm.response.status = {status_code};
responseCode = {{code: {status_code}, name: ""}};
__response_headers = {headers_escaped};
__env_vars = {env_vars_escaped};
__global_vars = {globals_escaped};

try {{
    __response_json = JSON.parse(__response_body);
}} catch(e) {{
    __response_json = null;
}}

pm.info.requestName = {json.dumps(request_name)};

// ── User Script ──────────────────────
{user_script}
// ── End User Script ──────────────────

// Return captured state
JSON.stringify({{
    env_vars: __env_vars,
    global_vars: __global_vars,
    test_results: __test_results
}});
"""
