"""CLI to build HexHelper's 100% self-owned native datasets from flywheel_warehouse.db."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from hex_helper.aram_elo.native_dataset_builder import build_native_datasets  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compile self-owned HexHelper datasets from flywheel_warehouse.db + static Riot/Tencent metadata."
    )
    parser.add_argument(
        "--warehouse-db",
        default=str(REPO_ROOT / "data" / "flywheel" / "flywheel_warehouse.db"),
        help="Path to flywheel_warehouse.db",
    )
    parser.add_argument(
        "--static-dir",
        default=str(REPO_ROOT / "build" / "bundled_seed" / "static"),
        help="Directory containing static ddragon_items.json, cdragon_augments.json, tencent_heroes.json",
    )
    parser.add_argument(
        "--assets-dir",
        default=str(REPO_ROOT / "src" / "hex_helper" / "assets"),
        help="Directory containing HexHelper authored rule assets (hero_signature_builds.json)",
    )
    parser.add_argument(
        "--out-dir",
        default=str(REPO_ROOT / "build" / "bundled_seed" / "datasets"),
        help="Output datasets directory (replaces existing dataset files when --clean is set)",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Remove existing files in --out-dir before generating fresh native datasets",
    )
    parser.add_argument(
        "--patches",
        nargs="*",
        default=None,
        help="Optional list of patch versions to compile (defaults to all patches in warehouse)",
    )
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    if args.clean and out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = build_native_datasets(
        warehouse_db=Path(args.warehouse_db),
        static_dir=Path(args.static_dir),
        output_datasets_dir=out_dir,
        assets_dir=Path(args.assets_dir),
        target_patches=args.patches,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
