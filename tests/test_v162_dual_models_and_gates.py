from __future__ import annotations

from pathlib import Path
import sys

SRC_ROOT = Path(__file__).resolve().parent.parent / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from hex_helper.aram_elo.high_band_builder import (
    HighBandCohortConfig,
    build_flywheel_high_overlay_bundle,
    build_high_band_builds_gate,
    build_universal_rating_gate,
    export_flywheel_overlay,
)
from hex_helper.aram_elo.rating_lab import calibrate_5000_ratings, simulate_rating_lab_matches


def test_gates_are_independent_and_reject_under_sampled_heroes(tmp_path: Path) -> None:
    gate_a = build_universal_rating_gate(
        total_matches=3200,
        rated_players=550,
        eval_n=600,
        roc_auc=0.57,
        model_brier=0.244,
        baseline_brier=0.250,
        calibration_ece=0.02,
        role_perf_spread=0.45,
    )
    gate_b = build_high_band_builds_gate(
        qualified_heroes_count=8,
        build_jsd=0.14,
        item_coverage_rate=0.98,
        slot_coverage_rate=0.65,
    )
    assert gate_a["passed"] is True
    assert gate_b["passed"] is False
    assert any("qualified_heroes_below_threshold" in r for r in gate_b["blocking_reasons"])

    matches, anchors = simulate_rating_lab_matches(rng_seed=20261210, match_count=260, include_high_tiers=True)
    ratings = calibrate_5000_ratings(matches, seed_anchors=anchors)
    cfg = HighBandCohortConfig(min_hero_beta_games=12, min_hero_full_games=30, gate_b_min_heroes=3)
    bundle = build_flywheel_high_overlay_bundle(matches, ratings, dataset_patch="16.23", dataset_mode="normal", cfg=cfg)
    assert bundle["summary"]["qualified_heroes"] >= 1
    for hid, cnt in bundle["summary"]["hero_sample_counts"].items():
        assert cnt >= cfg.min_hero_beta_games
        assert hid in bundle["files"]["hero_item_recommendations.json"]

    manifest = export_flywheel_overlay(tmp_path / "flywheel_overlay", dataset_patch="16.23", dataset_mode="normal", bundle=bundle)
    assert (tmp_path / "flywheel_overlay" / "16.23" / "normal" / "high" / "manifest.json").is_file()
    assert manifest["overlay_version"]
