"""Offline deterministic build rule checker, reconciler, and dual-blind audit pack engine."""

from __future__ import annotations

from hex_helper.calibrator.audit import blind_pack, reconciler, rule_checker
from hex_helper.calibrator.audit.blind_pack import (
    AUDIT_VERDICT_ENUM,
    ENTITY_PROTECTED_PATTERNS,
    PROTECTED_ENTITY_NAMES,
    extract_forbidden_tokens,
    generate_audit_outputs,
    sanitize_authority_text,
)
from hex_helper.calibrator.audit.reconciler import (
    ALL_AUDIT_LABELS,
    ALPHA_MAX_PICK_RATE,
    ALPHA_MIN_WR_DELTA,
    CONFIRMED_MIN_WR_DELTA,
    FLYWHEEL_MIN_GAMES,
    LABEL_CONFLICT_LOW_WR,
    LABEL_DATA_CONFIRMED,
    LABEL_HIGH_ELO_ALPHA,
    LABEL_NEUTRAL_INSUFFICIENT,
    LABEL_PRECEDENCE,
    LABEL_RULE_CONFLICT,
    LOW_WR_MAX_DELTA,
    MIN_SAMPLE_GAMES,
    LoadedFeedbackPack,
    load_feedback_zip,
    reconcile_packs,
)
from hex_helper.calibrator.audit.rule_checker import (
    WOOGLET_EXEMPT_AUGMENT_IDS,
    RuleFinding,
    check_calibrated_build_rules,
)

__all__ = [
    "ALL_AUDIT_LABELS",
    "ALPHA_MAX_PICK_RATE",
    "ALPHA_MIN_WR_DELTA",
    "AUDIT_VERDICT_ENUM",
    "CONFIRMED_MIN_WR_DELTA",
    "ENTITY_PROTECTED_PATTERNS",
    "FLYWHEEL_MIN_GAMES",
    "LABEL_CONFLICT_LOW_WR",
    "LABEL_DATA_CONFIRMED",
    "LABEL_HIGH_ELO_ALPHA",
    "LABEL_NEUTRAL_INSUFFICIENT",
    "LABEL_PRECEDENCE",
    "LABEL_RULE_CONFLICT",
    "LOW_WR_MAX_DELTA",
    "LoadedFeedbackPack",
    "MIN_SAMPLE_GAMES",
    "PROTECTED_ENTITY_NAMES",
    "RuleFinding",
    "WOOGLET_EXEMPT_AUGMENT_IDS",
    "blind_pack",
    "check_calibrated_build_rules",
    "extract_forbidden_tokens",
    "generate_audit_outputs",
    "load_feedback_zip",
    "reconcile_packs",
    "reconciler",
    "rule_checker",
    "sanitize_authority_text",
]
