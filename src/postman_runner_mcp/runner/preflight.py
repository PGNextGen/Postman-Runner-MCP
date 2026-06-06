"""Pre-flight analyzer — scans collections for required variables.

Analyzes a Postman collection BEFORE execution to identify which
variables the user must provide. Generates a config file with three
categories:

    required  → MUST be provided, runner blocks if empty
    optional  → User CAN provide, auto-generated if left empty
    auto_resolved → Set by scripts during execution, don't touch

The analyzer is SMART about detecting scripts it cannot interpret:
if a variable is "set" by a script that uses pm.globals, if/else,
Number(), or other unsupported patterns, it promotes that variable
to "optional" instead of blindly trusting the script will work.
"""

from __future__ import annotations

import json
import os
import random
import re
import string
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


# ── Patterns the script interpreter CANNOT handle ────────────────────────────

_UNHANDLEABLE_PATTERNS = [
    r"pm\.globals\.get",
    r"pm\.globals\.set",
    r"\bif\s*\(",
    r"\belse\s*\{",
    r"\bfor\s*\(",
    r"\bwhile\s*\(",
    r"Number\s*\(",
    r"parseInt\s*\(",
    r"Math\.\w+",
    r"_\.random",
    r"Array\.",
    r"\.map\s*\(",
    r"\.filter\s*\(",
    r"\.forEach\s*\(",
    r"new\s+Date\(",
    r"switch\s*\(",
]

# Variables set by Postman dynamic functions — never need user input
DYNAMIC_VARIABLES = {
    "$randomFirstName", "$randomLastName", "$randomEmail",
    "$timestamp", "$randomUUID", "$guid", "$randomInt",
    "$randomAlphaNumeric", "$randomBoolean", "$randomPhoneNumber",
    "$randomColor", "$randomIP", "$isoTimestamp",
}


@dataclass
class VariableAnalysis:
    """Result of analyzing a collection's variable requirements.

    Attributes:
        required: Variables that MUST be provided by the user (blocks if empty).
        optional: Variables the user CAN provide; auto-generated if left empty.
        auto_resolved: Variables reliably set by simple scripts.
        dynamic: Postman dynamic variables (auto-generated).
        collection_defined: Variables defined in the collection itself.
        total_used: All variables referenced in the collection.
    """

    required: list[dict[str, str]] = field(default_factory=list)
    optional: list[dict[str, str]] = field(default_factory=list)
    auto_resolved: list[dict[str, str]] = field(default_factory=list)
    dynamic: list[str] = field(default_factory=list)
    collection_defined: list[str] = field(default_factory=list)
    total_used: set[str] = field(default_factory=set)


class PreflightAnalyzer:
    """Analyzes a collection to determine what the user needs to provide.

    Smart detection:
    - If a script sets a variable using simple patterns (pm.response.json().field),
      it's classified as "auto_resolved" — the interpreter can handle it.
    - If a script sets a variable BUT uses pm.globals, if/else, Number(), etc.,
      the variable is promoted to "optional" — user can provide it, or the runner
      will auto-generate a sensible random value.
    """

    def analyze(self, collection_path: str | Path) -> VariableAnalysis:
        """Analyze a collection for required variables.

        Args:
            collection_path: Path to the Postman collection JSON.

        Returns:
            VariableAnalysis with categorized variables.

        Raises:
            FileNotFoundError: If collection doesn't exist.
        """
        path = Path(collection_path)
        if not path.exists():
            raise FileNotFoundError(f"Collection not found: {path}")

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        # 1. Find all variables USED anywhere in the collection
        all_used = self._find_all_variables(data)

        # 2. Find variables SET by scripts + whether the script is handleable
        script_set_reliable, script_set_unreliable = self._analyze_script_variables(
            data.get("item", [])
        )

        # 3. Find collection-level variable definitions
        collection_vars = set()
        for var in data.get("variable", []):
            key = var.get("key", "")
            if key:
                collection_vars.add(key)

        # 4. Identify dynamic variables
        dynamic = {v for v in all_used if v.startswith("$")}

        # 5. Categorize:
        #    - auto_resolved: set by reliable scripts OR collection defaults OR dynamic
        #    - optional: set by unreliable scripts (user can override or auto-generate)
        #    - required: not set anywhere — user MUST provide
        auto_resolved_keys = (script_set_reliable - script_set_unreliable) | collection_vars | dynamic
        optional_keys = script_set_unreliable - collection_vars - dynamic
        required_keys = all_used - auto_resolved_keys - optional_keys - dynamic

        # 6. Build structured analysis
        analysis = VariableAnalysis(
            total_used=all_used,
            dynamic=sorted(dynamic),
            collection_defined=sorted(collection_vars),
        )

        for key in sorted(required_keys):
            hint = self._guess_hint(key)
            analysis.required.append({"key": key, "hint": hint, "value": ""})

        for key in sorted(optional_keys):
            hint = self._guess_optional_hint(key)
            analysis.optional.append({"key": key, "hint": hint, "value": ""})

        for key in sorted(script_set_reliable - script_set_unreliable):
            first_set_by = self._find_first_setter(data.get("item", []), key)
            analysis.auto_resolved.append({"key": key, "set_by": first_set_by})

        return analysis

    def generate_env_file(
        self,
        analysis: VariableAnalysis,
        output_path: str | Path,
        format: str = "env",
    ) -> str:
        """Generate a config file template for the user to fill.

        Args:
            analysis: Result from analyze().
            output_path: Where to write the config file.
            format: One of 'env' (.env format), 'json', or 'yaml'.

        Returns:
            Path to the generated file.
        """
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)

        if format == "json":
            return self._generate_json(analysis, path)
        elif format == "yaml":
            return self._generate_yaml(analysis, path)
        else:
            return self._generate_dotenv(analysis, path)

    def validate_config(
        self,
        analysis: VariableAnalysis,
        config_path: str | Path | None = None,
        variables: dict[str, str] | None = None,
    ) -> tuple[bool, list[str]]:
        """Validate that all REQUIRED variables are provided.

        Optional variables don't block execution — they're auto-generated.

        Args:
            analysis: The VariableAnalysis from analyze().
            config_path: Path to a filled config file (.env or .json).
            variables: Direct dict of variables (alternative to file).

        Returns:
            Tuple of (is_valid, list_of_missing_required_variable_names).
        """
        provided: dict[str, str] = {}

        if variables:
            provided.update(variables)

        if config_path:
            path = Path(config_path)
            if path.exists():
                loaded = self._load_config(path)
                provided.update(loaded)

        # Also check OS environment
        for req in analysis.required:
            key = req["key"]
            env_val = os.environ.get(key, "")
            if env_val and key not in provided:
                provided[key] = env_val

        missing = []
        for req in analysis.required:
            key = req["key"]
            if key not in provided or not provided[key].strip():
                missing.append(key)

        return (len(missing) == 0, missing)

    def resolve_optional_variables(
        self,
        analysis: VariableAnalysis,
        config_path: str | Path | None = None,
        variables: dict[str, str] | None = None,
    ) -> dict[str, str]:
        """Resolve optional variables: use user value or auto-generate.

        Args:
            analysis: The VariableAnalysis from analyze().
            config_path: Path to a filled config file.
            variables: Direct dict of variables.

        Returns:
            Dict of resolved optional variable key-value pairs.
        """
        provided: dict[str, str] = {}

        if config_path:
            path = Path(config_path)
            if path.exists():
                loaded = self._load_config(path)
                provided.update(loaded)

        if variables:
            provided.update(variables)

        resolved: dict[str, str] = {}
        for opt in analysis.optional:
            key = opt["key"]
            user_val = provided.get(key, "").strip()
            if user_val:
                resolved[key] = user_val
            else:
                resolved[key] = self._auto_generate(key)

        return resolved

    def load_user_config(self, config_path: str | Path) -> dict[str, str]:
        """Load a user-filled config file.

        Supports .env, .json, and .yaml formats.

        Args:
            config_path: Path to the config file.

        Returns:
            Dict of variable key-value pairs.
        """
        return self._load_config(Path(config_path))

    # ── Private: Smart script analysis ───────────────────────────────────────

    def _analyze_script_variables(
        self, items: list[dict]
    ) -> tuple[set[str], set[str]]:
        """Analyze which variables are set by scripts and whether scripts are reliable.

        Returns:
            Tuple of (reliably_set_variables, unreliably_set_variables).
            A variable is "unreliable" if the script that sets it uses
            patterns our interpreter cannot handle.
        """
        reliable: set[str] = set()
        unreliable: set[str] = set()

        for item in items:
            for event in item.get("event", []):
                script = "\n".join(event.get("script", {}).get("exec", []))
                if not script.strip():
                    continue

                # Find variables SET in this script
                vars_set = set()
                for match in re.finditer(
                    r"pm\.(?:environment|collectionVariables|variables|globals)\.set\("
                    r'\s*["\']([^"\']+)["\']',
                    script,
                ):
                    vars_set.add(match.group(1))

                if not vars_set:
                    continue

                # Check if the script uses unhandleable patterns
                is_complex = any(
                    re.search(pattern, script) for pattern in _UNHANDLEABLE_PATTERNS
                )

                if is_complex:
                    unreliable.update(vars_set)
                else:
                    reliable.update(vars_set)

            if "item" in item:
                sub_reliable, sub_unreliable = self._analyze_script_variables(item["item"])
                reliable.update(sub_reliable)
                unreliable.update(sub_unreliable)

        return reliable, unreliable

    # ── Private: Auto-generation ─────────────────────────────────────────────

    def _auto_generate(self, key: str) -> str:
        """Auto-generate a sensible random value based on variable name.

        Args:
            key: Variable name to generate a value for.

        Returns:
            Generated value string.
        """
        key_lower = key.lower()

        if "email" in key_lower:
            rand = "".join(random.choices(string.ascii_lowercase, k=8))
            return f"{rand}@test-runner.com"

        if "phone" in key_lower or "mobile" in key_lower:
            return f"+49{random.randint(1000000000, 9999999999)}"

        if "name" in key_lower and "first" in key_lower:
            names = ["James", "Maria", "Robert", "Sarah", "Michael", "Emma"]
            return random.choice(names)

        if "name" in key_lower and "last" in key_lower:
            names = ["Smith", "Johnson", "Williams", "Brown", "Jones"]
            return random.choice(names)

        if "passport" in key_lower:
            return f"P{random.randint(10000000, 99999999)}"

        if "visa" in key_lower:
            return f"V{random.randint(10000000, 99999999)}"

        if "license" in key_lower or "driving" in key_lower:
            return f"DL{random.randint(1000000, 9999999)}"

        if "national_id" in key_lower:
            return f"NID{random.randint(100000000, 999999999)}"

        if "password" in key_lower:
            return "Test@1234"

        if "label" in key_lower or "workflow" in key_lower:
            return f"runner_{int(time.time() * 1000)}"

        if "count" in key_lower:
            return "1"

        # Generic fallback: random alphanumeric
        return "".join(random.choices(string.ascii_lowercase + string.digits, k=12))

    # ── Private: Variable discovery ──────────────────────────────────────────

    def _find_all_variables(self, obj: Any) -> set[str]:
        """Recursively find all {{variable}} references."""
        found: set[str] = set()
        if isinstance(obj, str):
            for match in re.finditer(r"\{\{([^}]+)\}\}", obj):
                found.add(match.group(1).strip())
        elif isinstance(obj, dict):
            for v in obj.values():
                found.update(self._find_all_variables(v))
        elif isinstance(obj, list):
            for v in obj:
                found.update(self._find_all_variables(v))
        return found

    def _find_first_setter(self, items: list[dict], key: str, path: str = "") -> str:
        """Find which request first sets a variable."""
        for item in items:
            name = item.get("name", "")
            current = f"{path} > {name}" if path else name
            for event in item.get("event", []):
                script = "\n".join(event.get("script", {}).get("exec", []))
                if re.search(
                    rf'pm\.(?:environment|collectionVariables|variables|globals)\.set\(\s*["\']'
                    + re.escape(key),
                    script,
                ):
                    return f"[{event.get('listen', '?')}] {name}"
            if "item" in item:
                result = self._find_first_setter(item["item"], key, current)
                if result:
                    return result
        return "(unknown)"

    # ── Private: Hints ───────────────────────────────────────────────────────

    def _guess_hint(self, key: str) -> str:
        """Guess a helpful hint for REQUIRED variables."""
        key_lower = key.lower()
        if "url" in key_lower or "host" in key_lower or "base" in key_lower:
            return "Base URL (e.g., https://api.example.com)"
        if "env" == key_lower:
            return "Environment domain suffix (e.g., myenv.domain.com)"
        if "token" in key_lower:
            return "Authentication token"
        if "secret" in key_lower:
            return "Client secret (sensitive)"
        if "password" in key_lower or "pass" in key_lower:
            return "Password (sensitive)"
        if "client_id" in key_lower:
            return "OAuth2 client identifier"
        if "keycloak" in key_lower:
            return "Keycloak base URL (e.g., https://idp.example.com)"
        if "realm" in key_lower:
            return "Keycloak realm name"
        if "email" in key_lower:
            return "Email address"
        if "phone" in key_lower:
            return "Phone number"
        if "id" in key_lower:
            return "Resource identifier (UUID or string)"
        return "Required value — check collection docs"

    def _guess_optional_hint(self, key: str) -> str:
        """Guess a helpful hint for OPTIONAL variables (with auto-gen info)."""
        key_lower = key.lower()
        if "email" in key_lower:
            return "Email address (leave empty → random@test-runner.com)"
        if "phone" in key_lower or "mobile" in key_lower:
            return "Phone number (leave empty → random +49...)"
        if "passport" in key_lower:
            return "Passport number (leave empty → random P########)"
        if "visa" in key_lower:
            return "Visa number (leave empty → random V########)"
        if "license" in key_lower or "driving" in key_lower:
            return "Driving license (leave empty → random DL#######)"
        if "national_id" in key_lower:
            return "National ID (leave empty → random NID#########)"
        if "label" in key_lower:
            return "Label/name (leave empty → auto-generated with timestamp)"
        if "count" in key_lower:
            return "Counter value (leave empty → starts at 1)"
        return f"Optional (leave empty → auto-generated random value)"

    # ── Private: Config file generation ──────────────────────────────────────

    def _generate_dotenv(self, analysis: VariableAnalysis, path: Path) -> str:
        """Generate a .env file template."""
        lines = [
            "# ═══════════════════════════════════════════════════════════════",
            "# Postman Runner — Collection Configuration",
            "# ═══════════════════════════════════════════════════════════════",
            "#",
            "# REQUIRED: Runner BLOCKS if these are empty.",
            "# OPTIONAL: Leave empty for auto-generated values, or provide your own.",
            "#",
            "# ═══════════════════════════════════════════════════════════════",
            "",
        ]

        if analysis.required:
            lines.append("# ── REQUIRED (you MUST provide these) ───────────────────────────")
            lines.append("")
            for var in analysis.required:
                lines.append(f"# {var['hint']}")
                lines.append(f"{var['key']}=")
                lines.append("")

        if analysis.optional:
            lines.append("")
            lines.append("# ── OPTIONAL (leave empty for auto-generated values) ───────────")
            lines.append("")
            for var in analysis.optional:
                lines.append(f"# {var['hint']}")
                lines.append(f"{var['key']}=")
                lines.append("")

        if analysis.collection_defined:
            lines.append("")
            lines.append("# ── Collection Defaults (uncomment to override) ────────────────")
            for key in analysis.collection_defined:
                lines.append(f"# {key}=")

        lines.append("")
        lines.append("# ── Auto-Resolved (do NOT set — handled by scripts) ────────────")
        for var in analysis.auto_resolved:
            lines.append(f"#   • {var['key']} ← {var['set_by']}")

        content = "\n".join(lines) + "\n"
        path.write_text(content, encoding="utf-8")
        return str(path)

    def _generate_json(self, analysis: VariableAnalysis, path: Path) -> str:
        """Generate a JSON config file template."""
        config: dict[str, Any] = {
            "_comment": (
                "Fill 'required' values (runner blocks if empty). "
                "'optional' values are auto-generated if left empty."
            ),
            "required": {},
            "optional": {},
            "overrides": {},
        }

        for var in analysis.required:
            config["required"][var["key"]] = {
                "value": "",
                "hint": var["hint"],
            }

        for var in analysis.optional:
            config["optional"][var["key"]] = {
                "value": "",
                "hint": var["hint"],
            }

        for key in analysis.collection_defined:
            config["overrides"][key] = ""

        content = json.dumps(config, indent=2, ensure_ascii=False)
        path.write_text(content, encoding="utf-8")
        return str(path)

    def _generate_yaml(self, analysis: VariableAnalysis, path: Path) -> str:
        """Generate a YAML config template."""
        lines = [
            "# Postman Runner — Collection Configuration",
            "# REQUIRED: Runner blocks if empty",
            "# OPTIONAL: Leave empty for auto-generated values",
            "",
            "required:",
        ]
        for var in analysis.required:
            lines.append(f"  # {var['hint']}")
            lines.append(f"  {var['key']}: \"\"")
            lines.append("")

        lines.append("")
        lines.append("optional:")
        for var in analysis.optional:
            lines.append(f"  # {var['hint']}")
            lines.append(f"  {var['key']}: \"\"")
            lines.append("")

        lines.append("")
        lines.append("overrides:")
        for key in analysis.collection_defined:
            lines.append(f"  # {key}: \"\"")

        content = "\n".join(lines) + "\n"
        path.write_text(content, encoding="utf-8")
        return str(path)

    # ── Private: Config loading ──────────────────────────────────────────────

    def _load_config(self, path: Path) -> dict[str, str]:
        """Load a config file in any supported format."""
        if not path.exists():
            return {}

        suffix = path.suffix.lower()

        if suffix == ".json":
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            result: dict[str, str] = {}
            # Load required
            for key, val in data.get("required", {}).items():
                if isinstance(val, dict):
                    v = val.get("value", "")
                else:
                    v = str(val)
                if v:
                    result[key] = v
            # Load optional
            for key, val in data.get("optional", {}).items():
                if isinstance(val, dict):
                    v = val.get("value", "")
                else:
                    v = str(val)
                if v:
                    result[key] = v
            # Load overrides
            for key, val in data.get("overrides", {}).items():
                if val:
                    result[key] = str(val)
            # Also support flat dict format
            if "required" not in data and "optional" not in data and "overrides" not in data:
                result = {k: str(v) for k, v in data.items() if not k.startswith("_") and v}
            return result

        elif suffix in (".yml", ".yaml"):
            result = {}
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.rstrip()
                    if line.startswith("#") or not line.strip():
                        continue
                    if line.endswith(":") and not line.startswith(" "):
                        continue
                    if line.startswith("  "):
                        match = re.match(r'\s+(\w+):\s*"?([^"]*)"?', line)
                        if match and match.group(2):
                            result[match.group(1)] = match.group(2)
            return result

        else:
            # .env format
            result = {}
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "=" in line:
                        key, _, value = line.partition("=")
                        key = key.strip()
                        value = value.strip().strip('"').strip("'")
                        if key and value:
                            result[key] = value
            return result


def format_analysis(analysis: VariableAnalysis) -> str:
    """Format the analysis as a human-readable report."""
    lines = [
        f"{'═' * 60}",
        "  Pre-flight Variable Analysis",
        f"{'═' * 60}",
        "",
        f"  Total variables used: {len(analysis.total_used)}",
        "",
    ]

    if analysis.required:
        lines.append(f"  🔴 REQUIRED — blocks if empty ({len(analysis.required)}):")
        lines.append(f"  {'─' * 50}")
        for var in analysis.required:
            lines.append(f"    • {var['key']}")
            lines.append(f"      {var['hint']}")
        lines.append("")

    if analysis.optional:
        lines.append(f"  🟡 OPTIONAL — auto-generated if empty ({len(analysis.optional)}):")
        lines.append(f"  {'─' * 50}")
        for var in analysis.optional:
            lines.append(f"    • {var['key']}")
            lines.append(f"      {var['hint']}")
        lines.append("")

    if analysis.auto_resolved:
        lines.append(f"  ✅ Auto-resolved by scripts ({len(analysis.auto_resolved)}):")
        for var in analysis.auto_resolved:
            lines.append(f"    • {var['key']} ← {var['set_by']}")
        lines.append("")

    if analysis.dynamic:
        lines.append(f"  ⚡ Dynamic: {', '.join(analysis.dynamic)}")
        lines.append("")

    lines.append(f"{'═' * 60}")
    return "\n".join(lines)
