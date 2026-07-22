#!/usr/bin/env python
"""Apply deterministic YAML rules to extracted CAD analysis results."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def finding(
    rule: dict[str, Any],
    status: str,
    message: str,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    return {
        "rule_id": rule["id"],
        "description": rule.get("description", ""),
        "severity": rule.get("severity", "warning"),
        "status": status,
        "message": message,
        "evidence": evidence,
    }


def evaluate_rule(
    rule: dict[str, Any],
    detections: list[dict[str, Any]],
    equipment: list[dict[str, str]],
) -> dict[str, Any]:
    rule_type = rule["type"]
    if rule_type == "min_detected_components":
        component_type = rule["component_type"]
        minimum = int(rule["minimum"])
        count = sum(
            detection["component_type"] == component_type
            for detection in detections
        )
        status = "pass" if count >= minimum else "fail"
        return finding(
            rule,
            status,
            f"Detected {count} {component_type} component(s); minimum is {minimum}.",
            {"component_type": component_type, "detected": count, "minimum": minimum},
        )

    if rule_type == "minimum_confidence":
        threshold = float(rule["threshold"])
        low_confidence = [
            {
                "id": detection["id"],
                "component_type": detection["component_type"],
                "confidence": detection["confidence"],
                "center": detection["center"],
            }
            for detection in detections
            if float(detection["confidence"]) < threshold
        ]
        status = "pass" if not low_confidence else "review"
        return finding(
            rule,
            status,
            (
                f"{len(low_confidence)} detection(s) are below the "
                f"{threshold:.2f} confidence threshold."
            ),
            {"threshold": threshold, "detections": low_confidence},
        )

    if rule_type == "schedule_field_required":
        field = rule["field"]
        missing = [
            {"row": index + 1, "name": row.get("name", "")}
            for index, row in enumerate(equipment)
            if not row.get(field, "").strip()
        ]
        status = "pass" if not missing else "fail"
        return finding(
            rule,
            status,
            f"{len(missing)} equipment schedule row(s) are missing '{field}'.",
            {"field": field, "rows": missing},
        )

    raise ValueError(f"unsupported rule type: {rule_type}")


def write_markdown(path: Path, report: dict[str, Any]) -> None:
    status_counts = Counter(item["status"] for item in report["findings"])
    lines = [
        "# Electrical Design MVP Validation",
        "",
        f"- Detected components: {report['summary']['detected_components']}",
        f"- Equipment schedule rows: {report['summary']['equipment_rows']}",
        f"- Passed rules: {status_counts['pass']}",
        f"- Failed rules: {status_counts['fail']}",
        f"- Manual reviews: {status_counts['review']}",
        "",
        "## Findings",
        "",
    ]
    for item in report["findings"]:
        lines.extend(
            [
                f"### [{item['status'].upper()}] {item['rule_id']}",
                "",
                item["message"],
                "",
            ]
        )
    path.write_text("\n".join(lines), encoding="utf-8")


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate extracted electrical components with YAML rules."
    )
    parser.add_argument("detections", type=Path, help="Detection JSON")
    parser.add_argument("equipment", type=Path, help="Equipment schedule CSV")
    parser.add_argument("rules", type=Path, help="Validation rules YAML")
    parser.add_argument(
        "-o",
        "--output-prefix",
        type=Path,
        help="Output path without extension",
    )
    return parser.parse_args()


def main() -> int:
    args = arguments()
    for path in (args.detections, args.equipment, args.rules):
        if not path.is_file():
            print(f"error: file not found: {path}", file=sys.stderr)
            return 2

    detection_report = load_json(args.detections)
    equipment = load_csv(args.equipment)
    with args.rules.open(encoding="utf-8") as stream:
        rules_document = yaml.safe_load(stream)

    detections = detection_report["detections"]
    findings = [
        evaluate_rule(rule, detections, equipment)
        for rule in rules_document.get("rules", [])
    ]
    report = {
        "summary": {
            "detected_components": len(detections),
            "equipment_rows": len(equipment),
            "rules": len(findings),
        },
        "component_counts": dict(
            Counter(
                detection["component_type"] for detection in detections
            ).most_common()
        ),
        "findings": findings,
        "llm_context": {
            "instruction": (
                "Explain these deterministic findings. Do not invent missing "
                "connections, ratings, standards, or safety conclusions."
            ),
            "facts": {
                "component_counts": dict(
                    Counter(
                        detection["component_type"] for detection in detections
                    ).most_common()
                ),
                "equipment_schedule": equipment,
            },
        },
    }

    prefix = args.output_prefix or args.detections.with_name("cad-validation")
    json_path = prefix.with_suffix(".json")
    markdown_path = prefix.with_suffix(".md")
    with json_path.open("w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    write_markdown(markdown_path, report)

    statuses = Counter(item["status"] for item in findings)
    print(f"Passed:       {statuses['pass']}")
    print(f"Failed:       {statuses['fail']}")
    print(f"Needs review: {statuses['review']}")
    print(f"JSON report:  {json_path}")
    print(f"Markdown:     {markdown_path}")
    return 1 if statuses["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
