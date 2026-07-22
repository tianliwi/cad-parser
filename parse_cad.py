#!/usr/bin/env python
"""Extract a component inventory and drawing summary from a DXF file."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

import ezdxf
from ezdxf.entities import DXFEntity, Insert

NAME_HEADERS = ("设备名称", "equipment name", "component name")
MODEL_HEADERS = ("型号及规范", "model", "specification", "description")


def entity_layer(entity: DXFEntity) -> str:
    return str(entity.dxf.get("layer", "0"))


def point(value: Any) -> list[float]:
    return [float(value.x), float(value.y), float(value.z)]


def insert_attributes(insert: Insert) -> dict[str, str]:
    return {
        str(attribute.dxf.tag): str(attribute.dxf.text)
        for attribute in insert.attribs
    }


def component_record(
    insert: Insert,
    space: str,
    parent_path: tuple[str, ...],
    depth: int,
) -> dict[str, Any]:
    scale = [
        float(insert.dxf.get("xscale", 1.0)),
        float(insert.dxf.get("yscale", 1.0)),
        float(insert.dxf.get("zscale", 1.0)),
    ]
    return {
        "handle": str(insert.dxf.get("handle", "")),
        "block_name": str(insert.dxf.name),
        "layer": entity_layer(insert),
        "space": space,
        "parent_path": list(parent_path),
        "depth": depth,
        "position": point(insert.dxf.insert),
        "rotation_degrees": float(insert.dxf.get("rotation", 0.0)),
        "scale": scale,
        "attributes": insert_attributes(insert),
    }


def walk_inserts(
    doc: ezdxf.document.Drawing,
    entities: Iterable[DXFEntity],
    space: str,
    parent_path: tuple[str, ...] = (),
    active_blocks: frozenset[str] = frozenset(),
    depth: int = 0,
) -> Iterable[dict[str, Any]]:
    for entity in entities:
        if entity.dxftype() != "INSERT":
            continue

        insert = entity
        yield component_record(insert, space, parent_path, depth)

        block_name = str(insert.dxf.name)
        if block_name in active_blocks or block_name not in doc.blocks:
            continue

        block = doc.blocks.get(block_name)
        yield from walk_inserts(
            doc,
            block,
            space,
            parent_path + (block_name,),
            active_blocks | {block_name},
            depth + 1,
        )


def collect_text(entity: DXFEntity, space: str) -> dict[str, Any] | None:
    entity_type = entity.dxftype()
    if entity_type == "TEXT":
        content = str(entity.dxf.text)
        location = point(entity.dxf.insert)
    elif entity_type == "MTEXT":
        content = entity.plain_text()
        location = point(entity.dxf.insert)
    else:
        return None

    return {
        "type": entity_type,
        "handle": str(entity.dxf.get("handle", "")),
        "layer": entity_layer(entity),
        "space": space,
        "position": location,
        "text": content,
    }


def named_spaces(doc: ezdxf.document.Drawing) -> Iterable[tuple[str, Any]]:
    yield "Model", doc.modelspace()
    for layout in doc.layouts:
        if layout.name != "Model":
            yield layout.name, layout


def normalized_text(value: str) -> str:
    return " ".join(value.replace("\\P", " ").split())


def header_matches(value: str, candidates: tuple[str, ...]) -> bool:
    normalized = normalized_text(value).casefold()
    return any(candidate in normalized for candidate in candidates)


def extract_equipment_schedule(
    text_labels: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    schedules: list[dict[str, Any]] = []
    for name_header in text_labels:
        if not header_matches(name_header["text"], NAME_HEADERS):
            continue

        same_space = [
            label
            for label in text_labels
            if label["space"] == name_header["space"]
        ]
        model_headers = [
            label
            for label in same_space
            if header_matches(label["text"], MODEL_HEADERS)
            and label["position"][0] > name_header["position"][0]
            and abs(label["position"][1] - name_header["position"][1]) <= 2.0
        ]
        if not model_headers:
            continue

        model_header = min(
            model_headers,
            key=lambda label: label["position"][0] - name_header["position"][0],
        )
        name_x = name_header["position"][0]
        model_x = model_header["position"][0]
        header_y = name_header["position"][1]
        column_gap = model_x - name_x
        name_tolerance = max(2.0, column_gap * 0.3)
        model_tolerance = max(3.0, column_gap * 0.65)

        name_cells = sorted(
            [
            label
            for label in same_space
            if label is not name_header
            and label["position"][1] < header_y - 0.5
            and abs(label["position"][0] - name_x) <= name_tolerance
            ],
            key=lambda label: label["position"][1],
            reverse=True,
        )
        contiguous_name_cells = []
        for name_cell in name_cells:
            if contiguous_name_cells:
                previous_y = contiguous_name_cells[-1]["position"][1]
                if previous_y - name_cell["position"][1] > max(12.0, column_gap):
                    break
            contiguous_name_cells.append(name_cell)
        name_cells = contiguous_name_cells
        model_cells = [
            label
            for label in same_space
            if label is not model_header
            and label["position"][1] < header_y - 0.5
            and abs(label["position"][0] - model_x) <= model_tolerance
        ]

        rows = []
        for index, name_cell in enumerate(name_cells):
            row_y = name_cell["position"][1]
            upper_y = (
                (name_cells[index - 1]["position"][1] + row_y) / 2.0
                if index > 0
                else header_y
            )
            lower_y = (
                (row_y + name_cells[index + 1]["position"][1]) / 2.0
                if index + 1 < len(name_cells)
                else row_y - 3.0
            )
            nearby_models = [
                label
                for label in model_cells
                if label["position"][0] > name_cell["position"][0]
                and lower_y < label["position"][1] <= upper_y
            ]
            specifications = " | ".join(
                normalized_text(label["text"])
                for label in sorted(
                    nearby_models,
                    key=lambda label: label["position"][1],
                    reverse=True,
                )
            )
            rows.append(
                {
                    "name": normalized_text(name_cell["text"]),
                    "model_or_specification": specifications,
                    "space": name_cell["space"],
                    "layer": name_cell["layer"],
                    "position": name_cell["position"],
                }
            )

        if rows:
            schedules.append(
                {
                    "space": name_header["space"],
                    "name_header": normalized_text(name_header["text"]),
                    "model_header": normalized_text(model_header["text"]),
                    "rows": rows,
                }
            )
    return schedules


def parse_drawing(path: Path) -> dict[str, Any]:
    doc = ezdxf.readfile(path)
    auditor = doc.audit()

    components: list[dict[str, Any]] = []
    text_labels: list[dict[str, Any]] = []
    entity_counts: Counter[str] = Counter()
    layer_counts: dict[str, Counter[str]] = defaultdict(Counter)

    for space_name, layout in named_spaces(doc):
        entities = list(layout)
        components.extend(walk_inserts(doc, entities, space_name))

        for entity in entities:
            entity_type = entity.dxftype()
            entity_counts[entity_type] += 1
            layer_counts[entity_layer(entity)][entity_type] += 1
            label = collect_text(entity, space_name)
            if label is not None:
                text_labels.append(label)

    component_counts = Counter(component["block_name"] for component in components)
    equipment_schedules = extract_equipment_schedule(text_labels)
    scheduled_equipment = [
        row for schedule in equipment_schedules for row in schedule["rows"]
    ]
    equipment_counts = Counter(row["name"] for row in scheduled_equipment)
    block_definitions = []
    for block in doc.blocks:
        if block.name.startswith("*"):
            continue
        block_definitions.append(
            {
                "name": block.name,
                "entity_count": len(block),
                "entity_types": dict(
                    sorted(Counter(entity.dxftype() for entity in block).items())
                ),
            }
        )

    return {
        "source_file": str(path.resolve()),
        "dxf_version": doc.dxfversion,
        "audit": {
            "errors": len(auditor.errors),
            "fixes": len(auditor.fixes),
        },
        "summary": {
            "component_instances": len(components),
            "component_types": len(component_counts),
            "scheduled_equipment_rows": len(scheduled_equipment),
            "text_labels": len(text_labels),
            "top_level_entities": sum(entity_counts.values()),
        },
        "component_counts": dict(component_counts.most_common()),
        "components": components,
        "scheduled_equipment_counts": dict(equipment_counts.most_common()),
        "equipment_schedules": equipment_schedules,
        "text_labels": text_labels,
        "top_level_entity_counts": dict(entity_counts.most_common()),
        "entities_by_layer": {
            layer: dict(counts.most_common())
            for layer, counts in sorted(layer_counts.items())
        },
        "block_definitions": sorted(
            block_definitions, key=lambda item: item["name"].casefold()
        ),
    }


def write_csv(path: Path, components: list[dict[str, Any]]) -> None:
    columns = [
        "block_name",
        "handle",
        "layer",
        "space",
        "parent_path",
        "depth",
        "x",
        "y",
        "z",
        "rotation_degrees",
        "xscale",
        "yscale",
        "zscale",
        "attributes",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for component in components:
            writer.writerow(
                {
                    "block_name": component["block_name"],
                    "handle": component["handle"],
                    "layer": component["layer"],
                    "space": component["space"],
                    "parent_path": " > ".join(component["parent_path"]),
                    "depth": component["depth"],
                    "x": component["position"][0],
                    "y": component["position"][1],
                    "z": component["position"][2],
                    "rotation_degrees": component["rotation_degrees"],
                    "xscale": component["scale"][0],
                    "yscale": component["scale"][1],
                    "zscale": component["scale"][2],
                    "attributes": json.dumps(
                        component["attributes"], ensure_ascii=False
                    ),
                }
            )


def write_equipment_csv(
    path: Path, equipment_schedules: list[dict[str, Any]]
) -> None:
    columns = [
        "name",
        "model_or_specification",
        "space",
        "layer",
        "x",
        "y",
        "z",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for schedule in equipment_schedules:
            for row in schedule["rows"]:
                writer.writerow(
                    {
                        "name": row["name"],
                        "model_or_specification": row["model_or_specification"],
                        "space": row["space"],
                        "layer": row["layer"],
                        "x": row["position"][0],
                        "y": row["position"][1],
                        "z": row["position"][2],
                    }
                )


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "List DXF block references as components and summarize text, "
            "layers, block definitions, and loose geometry."
        )
    )
    parser.add_argument("input", type=Path, help="Input DXF file")
    parser.add_argument(
        "-o",
        "--output-prefix",
        type=Path,
        help="Output path without extension (default: beside the input file)",
    )
    return parser.parse_args()


def main() -> int:
    args = arguments()
    input_path = args.input.expanduser().resolve()
    if not input_path.is_file():
        print(f"error: file not found: {input_path}", file=sys.stderr)
        return 2
    if input_path.suffix.casefold() != ".dxf":
        print("error: input must be a DXF file", file=sys.stderr)
        return 2

    prefix = (
        args.output_prefix.expanduser().resolve()
        if args.output_prefix
        else input_path.with_suffix("")
    )
    prefix.parent.mkdir(parents=True, exist_ok=True)
    json_path = prefix.parent / f"{prefix.name}-components.json"
    csv_path = prefix.parent / f"{prefix.name}-components.csv"
    equipment_csv_path = prefix.parent / f"{prefix.name}-equipment.csv"

    try:
        report = parse_drawing(input_path)
    except (OSError, ezdxf.DXFError) as error:
        print(f"error: could not parse {input_path}: {error}", file=sys.stderr)
        return 1

    with json_path.open("w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    write_csv(csv_path, report["components"])
    write_equipment_csv(equipment_csv_path, report["equipment_schedules"])

    summary = report["summary"]
    print(f"Component instances: {summary['component_instances']}")
    print(f"Component types:     {summary['component_types']}")
    print(f"Equipment rows:      {summary['scheduled_equipment_rows']}")
    print(f"Text labels:         {summary['text_labels']}")
    print(f"JSON report:         {json_path}")
    print(f"CSV inventory:       {csv_path}")
    print(f"Equipment schedule:  {equipment_csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
