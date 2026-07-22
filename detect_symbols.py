#!/usr/bin/env python
"""Prototype detector for exploded electrical symbols in a DXF drawing."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

import cv2
import ezdxf
import numpy as np
from ezdxf import bbox
from ezdxf.entities import DXFEntity
from ezdxf.path import make_path


LEGEND_SYMBOLS = {
    "断路器": ("circuit_breaker", 0.62),
    "隔离开关": ("disconnect_switch", 0.67),
    "接地开关": ("grounding_switch", 0.58),
    "熔断器": ("fuse", 0.74),
    "避雷器": ("surge_arrester", 0.77),
    "消弧线圈": ("arc_suppression_coil", 0.67),
    "电压互感器": ("voltage_transformer", 0.54),
    "电流互感器": ("current_transformer", 0.67),
    "带电显示装置": ("voltage_presence_indicator", 0.74),
    "过电压保护装置": ("overvoltage_protection", 0.77),
    "电缆终端": ("cable_termination", 0.82),
}


@dataclass(frozen=True)
class Bounds:
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    @property
    def width(self) -> float:
        return self.max_x - self.min_x

    @property
    def height(self) -> float:
        return self.max_y - self.min_y


def expand_entities(
    entities: Iterable[DXFEntity],
    active_blocks: frozenset[str] = frozenset(),
) -> Iterator[DXFEntity]:
    for entity in entities:
        if entity.dxftype() != "INSERT":
            yield entity
            continue

        block_name = str(entity.dxf.name)
        if block_name in active_blocks:
            continue
        yield from expand_entities(
            entity.virtual_entities(), active_blocks | {block_name}
        )


def entity_vertices(entity: DXFEntity, curve_step: float) -> list[tuple[float, float]]:
    entity_type = entity.dxftype()
    if entity_type == "LINE":
        start = entity.dxf.start
        end = entity.dxf.end
        return [(float(start.x), float(start.y)), (float(end.x), float(end.y))]
    if entity_type not in {"ARC", "CIRCLE", "ELLIPSE", "LWPOLYLINE", "SPLINE"}:
        return []

    try:
        path = make_path(entity)
        return [
            (float(vertex.x), float(vertex.y))
            for vertex in path.flattening(curve_step, segments=8)
        ]
    except (TypeError, ValueError, AttributeError):
        return []


def geometry_bounds(entities: Iterable[DXFEntity]) -> Bounds:
    extents = bbox.extents(entities, fast=True)
    if not extents.has_data:
        raise ValueError("no supported geometry found")
    return Bounds(
        float(extents.extmin.x),
        float(extents.extmin.y),
        float(extents.extmax.x),
        float(extents.extmax.y),
    )


def rasterize(
    entities: Iterable[DXFEntity],
    bounds: Bounds,
    pixels_per_unit: float,
    line_width: int,
    margin: int = 0,
) -> np.ndarray:
    width = max(1, int(math.ceil(bounds.width * pixels_per_unit)) + 2 * margin + 1)
    height = max(
        1, int(math.ceil(bounds.height * pixels_per_unit)) + 2 * margin + 1
    )
    image = np.zeros((height, width), dtype=np.uint8)
    curve_step = max(0.02, 0.35 / pixels_per_unit)

    def to_pixel(vertex: tuple[float, float]) -> tuple[int, int]:
        x = round((vertex[0] - bounds.min_x) * pixels_per_unit) + margin
        y = round((bounds.max_y - vertex[1]) * pixels_per_unit) + margin
        return x, y

    for entity in entities:
        vertices = entity_vertices(entity, curve_step)
        if len(vertices) < 2:
            continue
        points = np.array([to_pixel(vertex) for vertex in vertices], dtype=np.int32)
        cv2.polylines(
            image,
            [points],
            isClosed=bool(
                entity.dxftype() == "LWPOLYLINE" and entity.closed
            ),
            color=255,
            thickness=line_width,
            lineType=cv2.LINE_8,
        )
    return image


def rotate_image(image: np.ndarray, degrees: int) -> np.ndarray:
    if degrees == 0:
        return image
    if degrees == 90:
        return cv2.rotate(image, cv2.ROTATE_90_CLOCKWISE)
    if degrees == 180:
        return cv2.rotate(image, cv2.ROTATE_180)
    if degrees == 270:
        return cv2.rotate(image, cv2.ROTATE_90_COUNTERCLOCKWISE)
    raise ValueError(f"unsupported rotation: {degrees}")


def scaled_image(image: np.ndarray, scale: float) -> np.ndarray:
    if scale == 1.0:
        return image
    width = max(3, round(image.shape[1] * scale))
    height = max(3, round(image.shape[0] * scale))
    return cv2.resize(image, (width, height), interpolation=cv2.INTER_NEAREST)


def overlap_ratio(
    left: tuple[int, int, int, int],
    right: tuple[int, int, int, int],
) -> float:
    x1 = max(left[0], right[0])
    y1 = max(left[1], right[1])
    x2 = min(left[2], right[2])
    y2 = min(left[3], right[3])
    intersection = max(0, x2 - x1) * max(0, y2 - y1)
    if intersection == 0:
        return 0.0
    left_area = (left[2] - left[0]) * (left[3] - left[1])
    right_area = (right[2] - right[0]) * (right[3] - right[1])
    return intersection / min(left_area, right_area)


def suppress_overlaps(
    matches: list[dict[str, object]], threshold: float = 0.35
) -> list[dict[str, object]]:
    kept: list[dict[str, object]] = []
    for match in sorted(matches, key=lambda item: float(item["confidence"]), reverse=True):
        box = tuple(match["pixel_box"])
        if any(overlap_ratio(box, tuple(item["pixel_box"])) > threshold for item in kept):
            continue
        kept.append(match)
    return kept


def pixel_box_to_world(
    pixel_box: tuple[int, int, int, int],
    drawing_bounds: Bounds,
    pixels_per_unit: float,
) -> list[float]:
    left, top, right, bottom = pixel_box
    return [
        drawing_bounds.min_x + left / pixels_per_unit,
        drawing_bounds.max_y - bottom / pixels_per_unit,
        drawing_bounds.min_x + right / pixels_per_unit,
        drawing_bounds.max_y - top / pixels_per_unit,
    ]


def crop_world(
    image: np.ndarray,
    bounds: Bounds,
    crop_bounds: Bounds,
    pixels_per_unit: float,
) -> np.ndarray:
    left = max(0, round((crop_bounds.min_x - bounds.min_x) * pixels_per_unit))
    right = min(
        image.shape[1],
        round((crop_bounds.max_x - bounds.min_x) * pixels_per_unit),
    )
    top = max(0, round((bounds.max_y - crop_bounds.max_y) * pixels_per_unit))
    bottom = min(
        image.shape[0],
        round((bounds.max_y - crop_bounds.min_y) * pixels_per_unit),
    )
    return image[top:bottom, left:right].copy()


def detect_template(
    drawing: np.ndarray,
    template: np.ndarray,
    source_label: str,
    component_type: str,
    rotation: int,
    threshold: float,
    drawing_bounds: Bounds,
    pixels_per_unit: float,
    excluded_bounds: Bounds,
) -> list[dict[str, object]]:
    if template.shape[0] >= drawing.shape[0] or template.shape[1] >= drawing.shape[1]:
        return []

    foreground = (template > 0).astype(np.float32)
    foreground_pixels = float(foreground.sum())
    if foreground_pixels < 20 or min(template.shape) < 8:
        return []

    source = (drawing > 0).astype(np.float32)
    scores = cv2.matchTemplate(source, foreground, cv2.TM_CCOEFF_NORMED)
    candidate_mask = scores >= threshold
    count, _, stats, centroids = cv2.connectedComponentsWithStats(
        candidate_mask.astype(np.uint8)
    )

    matches = []
    template_height, template_width = template.shape
    for label in range(1, count):
        x, y = (int(round(value)) for value in centroids[label])
        region_x = int(stats[label, cv2.CC_STAT_LEFT])
        region_y = int(stats[label, cv2.CC_STAT_TOP])
        region_w = int(stats[label, cv2.CC_STAT_WIDTH])
        region_h = int(stats[label, cv2.CC_STAT_HEIGHT])
        region = scores[region_y : region_y + region_h, region_x : region_x + region_w]
        _, confidence, _, peak = cv2.minMaxLoc(region)
        x = region_x + peak[0]
        y = region_y + peak[1]
        pixel_box = (x, y, x + template_width, y + template_height)
        world_box = pixel_box_to_world(pixel_box, drawing_bounds, pixels_per_unit)
        center = [
            (world_box[0] + world_box[2]) / 2.0,
            (world_box[1] + world_box[3]) / 2.0,
        ]
        if (
            excluded_bounds.min_x <= center[0] <= excluded_bounds.max_x
            and excluded_bounds.min_y <= center[1] <= excluded_bounds.max_y
        ):
            continue
        matches.append(
            {
                "source_label": source_label,
                "symbol_name": source_label,
                "component_type": component_type,
                "confidence": round(float(confidence), 4),
                "rotation_degrees": rotation,
                "scale": 1.0,
                "pixel_box": list(pixel_box),
                "world_box": [round(value, 4) for value in world_box],
                "center": [
                    round(center[0], 4),
                    round(center[1], 4),
                ],
            }
        )
    return matches


def annotate(image: np.ndarray, detections: list[dict[str, object]]) -> np.ndarray:
    output = cv2.cvtColor(255 - image, cv2.COLOR_GRAY2BGR)
    for detection in detections:
        left, top, right, bottom = detection["pixel_box"]
        cv2.rectangle(output, (left, top), (right, bottom), (0, 0, 255), 2)
        label = f"{detection['component_type']} {detection['confidence']:.2f}"
        cv2.putText(
            output,
            label,
            (left, max(14, top - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (0, 0, 255),
            1,
            cv2.LINE_AA,
        )
    return output


def write_csv(path: Path, detections: list[dict[str, object]]) -> None:
    columns = [
        "source_label",
        "symbol_name",
        "component_type",
        "confidence",
        "rotation_degrees",
        "scale",
        "center_x",
        "center_y",
        "min_x",
        "min_y",
        "max_x",
        "max_y",
    ]
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for detection in detections:
            box = detection["world_box"]
            center = detection["center"]
            writer.writerow(
                {
                    "source_label": detection["source_label"],
                    "symbol_name": detection["symbol_name"],
                    "component_type": detection["component_type"],
                    "confidence": detection["confidence"],
                    "rotation_degrees": detection["rotation_degrees"],
                    "scale": detection["scale"],
                    "center_x": center[0],
                    "center_y": center[1],
                    "min_x": box[0],
                    "min_y": box[1],
                    "max_x": box[2],
                    "max_y": box[3],
                }
            )


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Detect exploded DXF electrical symbols by learning templates "
            "from the drawing's symbol legend."
        )
    )
    parser.add_argument("input", type=Path, help="Input DXF file")
    parser.add_argument(
        "-o",
        "--output-prefix",
        type=Path,
        help="Output path without extension (default: beside input)",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        help="Override all per-symbol confidence thresholds",
    )
    parser.add_argument("--pixels-per-unit", type=float, default=16.0)
    return parser.parse_args()


def main() -> int:
    args = arguments()
    input_path = args.input.expanduser().resolve()
    if not input_path.is_file():
        print(f"error: file not found: {input_path}", file=sys.stderr)
        return 2

    prefix = (
        args.output_prefix.expanduser().resolve()
        if args.output_prefix
        else input_path.with_suffix("")
    )
    doc = ezdxf.readfile(input_path)
    model_entities = list(expand_entities(doc.modelspace()))
    drawing_bounds = geometry_bounds(model_entities)
    drawing_image = rasterize(
        model_entities,
        drawing_bounds,
        args.pixels_per_unit,
        line_width=1,
    )

    legend_text = {
        str(entity.dxf.text): entity
        for entity in doc.modelspace()
        if entity.dxftype() == "TEXT"
        and str(entity.dxf.text) in LEGEND_SYMBOLS
    }
    if not legend_text:
        print("error: no supported electrical symbol legend found", file=sys.stderr)
        return 1

    label_x_values = [float(entity.dxf.insert.x) for entity in legend_text.values()]
    label_y_values = [float(entity.dxf.insert.y) for entity in legend_text.values()]
    excluded_bounds = Bounds(
        min(label_x_values) - 15.0,
        min(label_y_values) - 5.0,
        max(label_x_values) + 15.0,
        max(label_y_values) + 8.0,
    )

    detections: list[dict[str, object]] = []
    for source_label, (component_type, default_threshold) in LEGEND_SYMBOLS.items():
        label_entity = legend_text.get(source_label)
        if label_entity is None:
            continue
        label_x = float(label_entity.dxf.insert.x)
        label_y = float(label_entity.dxf.insert.y)
        template_bounds = Bounds(
            label_x - 12.0,
            label_y - 0.5,
            label_x - 3.0,
            label_y + 3.0,
        )
        template = crop_world(
            drawing_image,
            drawing_bounds,
            template_bounds,
            args.pixels_per_unit,
        )
        threshold = args.threshold or default_threshold
        for rotation in (0, 90, 180, 270):
            rotated = rotate_image(template, rotation)
            detections.extend(
                detect_template(
                    drawing_image,
                    rotated,
                    source_label,
                    component_type,
                    rotation,
                    threshold,
                    drawing_bounds,
                    args.pixels_per_unit,
                    excluded_bounds,
                )
            )

    detections = suppress_overlaps(detections)
    for index, detection in enumerate(detections, start=1):
        detection["id"] = f"detected-{index:04d}"

    json_path = prefix.parent / f"{prefix.name}-detections.json"
    csv_path = prefix.parent / f"{prefix.name}-detections.csv"
    image_path = prefix.parent / f"{prefix.name}-detections.png"
    with json_path.open("w", encoding="utf-8") as stream:
        json.dump(
            {
                "source_file": str(input_path),
                "method": "drawing-legend-template-matching",
                "threshold_override": args.threshold,
                "detections": detections,
            },
            stream,
            indent=2,
            ensure_ascii=False,
        )
        stream.write("\n")
    write_csv(csv_path, detections)
    cv2.imwrite(str(image_path), annotate(drawing_image, detections))

    print(f"Detected symbols: {len(detections)}")
    print(f"JSON:             {json_path}")
    print(f"CSV:              {csv_path}")
    print(f"Annotated image:  {image_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
