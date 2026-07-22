#!/usr/bin/env python
"""Run extraction, symbol detection, and deterministic validation."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def run(command: list[str]) -> None:
    subprocess.run(command, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the electrical CAD MVP.")
    parser.add_argument("input", type=Path, help="Input DXF file")
    args = parser.parse_args()

    input_path = args.input.expanduser().resolve()
    script_dir = Path(__file__).resolve().parent
    output_prefix = input_path.with_suffix("")

    run([sys.executable, str(script_dir / "parse_cad.py"), str(input_path)])
    run([sys.executable, str(script_dir / "detect_symbols.py"), str(input_path)])
    run(
        [
            sys.executable,
            str(script_dir / "validate_design.py"),
            str(output_prefix.parent / f"{output_prefix.name}-detections.json"),
            str(output_prefix.parent / f"{output_prefix.name}-equipment.csv"),
            str(script_dir / "rules.yaml"),
            "--output-prefix",
            str(output_prefix.parent / f"{output_prefix.name}-validation"),
        ]
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
