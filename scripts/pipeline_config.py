#!/usr/bin/env python3
"""Pipeline Configuration Loader with Schema Validation.

Loads stability-limits.yaml and model-pinning.yaml (or their .example fallbacks),
validates required keys and types, exits with code 2 on any schema violation.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    print("PyYAML not installed", file=sys.stderr)
    sys.exit(2)

# Stability limits schema
STABILITY_REQUIRED: dict[str, dict[str, type]] = {
    "personality": {
        "max_changes_per_week": int,
        "critic_bias": str,
        "evidence_threshold": str,
        "editable_sections": list,
        "protected_sections": list,
    },
    "autonomy": {
        "max_changes_per_week": int,
        "critic_bias": str,
        "evidence_threshold": str,
        "editable_sections": list,
        "protected_sections": list,
    },
    "general": {
        "max_lines_per_change": int,
        "max_lines_per_cycle": int,
        "require_reversibility": bool,
        "require_backup_note": bool,
        "log_rejections": bool,
        "prefer_stability": bool,
    },
}

# Model pinning schema
MODEL_PINNING_REQUIRED: dict[str, type] = {
    "model": str,
    "provider": str,
    "critic_model": str,
    "critic_provider": str,
}

VALID_CRITIC_BIAS = {"reject", "neutral", "approve"}
VALID_EVIDENCE_THRESHOLD = {"single", "repeated", "strong"}


SCHEDULED_JOBS = ("personality_review", "personality_critic", "autonomy_review", "autonomy_critic", "apply_gate")
CRON_EXPRESSION = re.compile(r"[0-9*][0-9*/,-]*(?: [0-9*][0-9*/,-]*){4}")


def load_yaml(path: Path) -> dict[str, Any]:
    """Load YAML file, return empty dict if file doesn't exist."""
    if not path.exists():
        return {}
    try:
        with path.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        print(f"YAML parse error in {path}: {e}", file=sys.stderr)
        sys.exit(2)


def validate_schema(
    data: dict[str, Any],
    schema: dict[str, Any],
    config_name: str,
    path: Path,
) -> None:
    """Validate data against schema. Exits with code 2 on failure."""
    # Check if schema is nested (sections with fields) or flat
    if schema and isinstance(next(iter(schema.values())), dict):
        # Nested schema: {section: {field: type}}
        for section, fields in schema.items():
            if section not in data:
                print(f"{config_name}: missing section '{section}' in {path}", file=sys.stderr)
                sys.exit(2)
            section_data = data[section]
            if not isinstance(section_data, dict):
                print(f"{config_name}: section '{section}' must be a mapping in {path}", file=sys.stderr)
                sys.exit(2)
            for field, expected_type in fields.items():
                if field not in section_data:
                    print(f"{config_name}: missing key '{field}' in section '{section}' ({path})", file=sys.stderr)
                    sys.exit(2)
                value = section_data[field]
                if not isinstance(value, expected_type):
                    print(
                        f"{config_name}: key '{field}' in section '{section}' has wrong type "
                        f"(expected {expected_type.__name__}, got {type(value).__name__}) ({path})",
                        file=sys.stderr,
                    )
                    sys.exit(2)
    else:
        # Flat schema: {field: type}
        for field, expected_type in schema.items():
            if field not in data:
                print(f"{config_name}: missing key '{field}' ({path})", file=sys.stderr)
                sys.exit(2)
            value = data[field]
            if not isinstance(value, expected_type):
                print(
                    f"{config_name}: key '{field}' has wrong type "
                    f"(expected {expected_type.__name__}, got {type(value).__name__}) ({path})",
                    file=sys.stderr,
                )
                sys.exit(2)


def validate_stability_values(data: dict[str, Any], path: Path) -> None:
    """Validate enum values in stability-limits."""
    for track in ("personality", "autonomy"):
        if track not in data:
            continue
        bias = data[track].get("critic_bias")
        if bias not in VALID_CRITIC_BIAS:
            print(
                f"stability-limits: critic_bias in '{track}' must be one of {sorted(VALID_CRITIC_BIAS)} "
                f"(got '{bias}') ({path})",
                file=sys.stderr,
            )
            sys.exit(2)
        evidence = data[track].get("evidence_threshold")
        if evidence not in VALID_EVIDENCE_THRESHOLD:
            print(
                f"stability-limits: evidence_threshold in '{track}' must be one of {sorted(VALID_EVIDENCE_THRESHOLD)} "
                f"(got '{evidence}') ({path})",
                file=sys.stderr,
            )
            sys.exit(2)

    general = data["general"]
    per_change, per_cycle = general["max_lines_per_change"], general["max_lines_per_cycle"]
    if isinstance(per_change, bool) or isinstance(per_cycle, bool) or not 1 <= per_change <= per_cycle:
        print(
            f"stability-limits: need 1 <= max_lines_per_change <= max_lines_per_cycle "
            f"(got {per_change} and {per_cycle}) ({path})",
            file=sys.stderr,
        )
        sys.exit(2)

    # autonomy must have reject bias
    if data.get("autonomy", {}).get("critic_bias") != "reject":
        print("stability-limits: autonomy.critic_bias MUST be 'reject' ({path})", file=sys.stderr)
        sys.exit(2)

    # autonomy evidence must be repeated or strong
    autonomy_evidence = data.get("autonomy", {}).get("evidence_threshold")
    if autonomy_evidence not in ("repeated", "strong"):
        print(
            "stability-limits: autonomy.evidence_threshold MUST be 'repeated' or 'strong' ({path})",
            file=sys.stderr,
        )
        sys.exit(2)


def load_config(config_dir: Path) -> dict[str, Any]:
    """Load both config files, validate, and return combined dict."""
    stability_path = config_dir / "stability-limits.yaml"
    model_path = config_dir / "model-pinning.yaml"

    # Fallback to .example files if main files don't exist
    if not stability_path.exists():
        stability_path = config_dir / "stability-limits.yaml.example"
    if not model_path.exists():
        model_path = config_dir / "model-pinning.yaml.example"

    stability = load_yaml(stability_path)
    model = load_yaml(model_path)

    if not stability:
        print(f"stability-limits: config file not found ({stability_path})", file=sys.stderr)
        sys.exit(2)
    if not model:
        print(f"model-pinning: config file not found ({model_path})", file=sys.stderr)
        sys.exit(2)

    validate_schema(stability, STABILITY_REQUIRED, "stability-limits", stability_path)
    validate_schema(model, MODEL_PINNING_REQUIRED, "model-pinning", model_path)
    validate_stability_values(stability, stability_path)

    return {
        "stability_limits": stability,
        "model_pinning": model,
        "_meta": {
            "stability_path": str(stability_path),
            "model_path": str(model_path),
        },
    }


def load_schedules(config_dir: Path) -> dict[str, str]:
    """The cron expression of every job, from cron-schedules.yaml (or its .example)."""
    path = config_dir / "cron-schedules.yaml"
    if not path.exists():
        path = config_dir / "cron-schedules.yaml.example"
    data = load_yaml(path)
    schedules = {}
    for job in SCHEDULED_JOBS:
        section = data.get(job)
        value = section.get("schedule") if isinstance(section, dict) else None
        if not isinstance(value, str) or not CRON_EXPRESSION.fullmatch(value):
            print(f"cron-schedules: '{job}.schedule' must be a 5-field cron expression, got {value!r} ({path})", file=sys.stderr)
            sys.exit(2)
        schedules[job] = value
    return schedules


def cycle_start(schedules: dict[str, str]) -> int:
    """Minute of the day (UTC) at which a cycle begins: the earliest review.

    The critic, the gate and the notice run after it, if need be past midnight, so
    the 24 hours from here hold the whole cycle that is named after the review's date.
    """
    def first(field: str) -> int:
        return int(re.match(r"\d+", field).group()) if field[0].isdigit() else 0

    starts = []
    for job in ("personality_review", "autonomy_review"):
        minute, hour = schedules[job].split()[:2]
        starts.append((first(hour) * 60 + first(minute)) % 1440)
    return min(starts)


def print_summary(config: dict[str, Any]) -> None:
    """Print a short summary of loaded config."""
    sl = config["stability_limits"]
    mp = config["model_pinning"]

    print("=== Pipeline Config Summary ===")
    print(f"stability-limits: {config['_meta']['stability_path']}")
    print(f"  personality: max_changes/week={sl['personality']['max_changes_per_week']}, "
          f"bias={sl['personality']['critic_bias']}, evidence={sl['personality']['evidence_threshold']}")
    print(f"  autonomy: max_changes/week={sl['autonomy']['max_changes_per_week']}, "
          f"bias={sl['autonomy']['critic_bias']}, evidence={sl['autonomy']['evidence_threshold']}")
    print(f"  general: max_lines_per_change={sl['general']['max_lines_per_change']}, "
          f"max_lines_per_cycle={sl['general']['max_lines_per_cycle']}")
    print(f"model-pinning: {config['_meta']['model_path']}")
    print(f"  model={mp['model']}, provider={mp['provider']}")
    print(f"  critic_model={mp['critic_model']}, critic_provider={mp['critic_provider']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Load and validate pipeline configuration",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=Path.cwd() / "config",
        help="Directory containing stability-limits.yaml and model-pinning.yaml (default: ./config)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output config as JSON instead of summary",
    )
    args = parser.parse_args(argv)

    config = load_config(args.config_dir)

    if args.json:
        import json
        # Remove _meta for clean output
        output = {k: v for k, v in config.items() if k != "_meta"}
        print(json.dumps(output, indent=2))
    else:
        print_summary(config)

    return 0


if __name__ == "__main__":
    sys.exit(main())