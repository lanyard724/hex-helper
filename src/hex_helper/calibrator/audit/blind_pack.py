"""Entity-safe authority redaction, zero-leak verification, and 5-artifact blind-audit generator."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
import uuid

from hex_helper.calibrator.models import CONDITION_TAG_OPTIONS, INSIGHT_CATEGORY_OPTIONS

SCHEMA_VERSION = "1.0"

AUDIT_VERDICT_ENUM: tuple[str, ...] = (
    "ACCEPT_DIRECT",
    "ACCEPT_SCOPED",
    "DEFER_NEED_DATA",
    "REJECT_CONFLICT",
)

PROTECTED_ENTITY_NAMES: tuple[str, ...] = (
    "破败王者之刃",
    "武器大师",
    "卡牌大师",
    "仆从大师",
    "大师铸就",
    "Master Yi",
)

# Lookaround-protected patterns for bare rank terms outside canonical LoL entity names.
ENTITY_PROTECTED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<!破败)王者(?!之刃)"),
    re.compile(r"(?<!武器)(?<!卡牌)(?<!仆从)大师(?!铸就)"),
)

_AUTHORITY_REDACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"单排.{0,6}(?:大师|宗师|王者)"),
    re.compile(
        r"\d{2,4}\s*(?:LP|点(?!(?:攻击力|法强|法术强度|生命值?|血量?|护甲|魔抗|法力值?|蓝量?|移速|移动速度|攻速|技能急速|急速|护盾|治疗|吸血|穿透|暴击|真伤|伤害|减伤|抗性|回血|经验|金币|冷却)))",
        re.IGNORECASE,
    ),
    re.compile(r"(?:傲世)?宗师\d*点?"),
    re.compile(r"(?:电一|网一|艾欧尼亚|峡谷之巅|韩服|美服)"),
    re.compile(r"(?:最强)?(?<!破败)王者(?!之刃)"),
    re.compile(r"(?:超凡)?(?<!武器)(?<!卡牌)(?<!仆从)大师(?!铸就)"),
    re.compile(r"高分(?:玩家|大佬|选手|哥|爷)"),
    re.compile(r"(?<![A-Za-z0-9_])(?:challenger|grandmaster|master)(?![A-Za-z0-9_])", re.IGNORECASE),
)

_FORBIDDEN_BLIND_KEYS: frozenset[str] = frozenset(
    {
        "expert_profile",
        "pack_path",
        "session_id",
        "nickname",
        "server",
        "rank_tier",
        "notes",
    }
)

_GENERIC_STOPWORDS: frozenset[str] = frozenset(
    {
        "ap",
        "ad",
        "hp",
        "cd",
        "adc",
        "dps",
        "aram",
        "id",
        "ui",
        "md",
        "wr",
        "pr",
        "lp",
        "json",
        "vs",
        "ok",
        "ai",
        "装备",
        "出装",
        "海克斯",
        "大乱斗",
        "法师",
        "射手",
        "坦克",
        "战士",
        "刺客",
        "辅助",
        "已脱敏",
        "未填写",
        "高分段",
        "高分",
        "分段",
        "段位",
        "版本",
        "英雄",
        "常规",
        "特殊",
        "流派",
        "推荐",
        "校准",
        "偏好",
        "常玩",
        "擅长",
        "主玩",
        "单排",
        "双排",
        "排位",
        "胜率",
        "对局",
        "阵容",
        "默认",
        "数据",
        "规则",
        "提交",
        "顺位",
        "核心",
        "破败",
        "测试",
        "示例",
        "备注",
    }
)

_REDACT_MARKER = "[已脱敏]"
_SPLIT_TOKEN_RE = re.compile(r"[\s,，。；;、/\\|()\[\]{}（）【】:：~～·•_]+")
_CLAUSE_SPLIT_RE = re.compile(r"[,，。；;\n]+")
_ASCII_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]*[A-Za-z][A-Za-z0-9_-]*")
_CJK_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_CONDITION_LABELS = dict(CONDITION_TAG_OPTIONS)
_INSIGHT_LABELS = dict(INSIGHT_CATEGORY_OPTIONS)


def _collect_canonical_game_names(reconciled: Mapping[str, Any]) -> set[str]:
    names: set[str] = set(PROTECTED_ENTITY_NAMES)
    for nm in (reconciled.get("item_names") or {}).values():
        s = str(nm or "").strip()
        if len(s) >= 2:
            names.add(s)
    for prop in reconciled.get("proposals") or ():
        if not isinstance(prop, Mapping):
            continue
        tn = str(prop.get("target_name") or "").strip()
        if len(tn) >= 2:
            names.add(tn)
    return names


def _protect_entities(
    text: str,
    nonce: str,
    extra_protected: Sequence[str] = (),
) -> tuple[str, list[tuple[str, str]]]:
    mapping: list[tuple[str, str]] = []
    out = text
    entities = set(PROTECTED_ENTITY_NAMES)
    for raw in extra_protected or ():
        s = str(raw or "").strip()
        if len(s) >= 2:
            entities.add(s)
    for idx, ent in enumerate(sorted(entities, key=len, reverse=True)):
        placeholder = f"__HEX_ENT_{nonce}_{idx}__"
        if ent in out:
            out = out.replace(ent, placeholder)
            mapping.append((placeholder, ent))
    return out, mapping


def _restore_entities(text: str, mapping: Sequence[tuple[str, str]]) -> str:
    out = text
    for placeholder, ent in mapping:
        out = out.replace(placeholder, ent)
    return out


def _compile_token_pattern(token: str) -> re.Pattern[str]:
    escaped = re.escape(token)
    if token.isascii() and token.replace("_", "").isalnum():
        return re.compile(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])", re.IGNORECASE)
    return re.compile(escaped, re.IGNORECASE)


def _normalize_forbidden_tokens(
    extra_forbidden_tokens: Sequence[str] | None,
    *,
    canonical_game_names: set[str] | None = None,
) -> list[str]:
    protected_set = set(PROTECTED_ENTITY_NAMES)
    if canonical_game_names:
        protected_set.update(canonical_game_names)
    out: list[str] = []
    seen: set[str] = set()
    for raw in extra_forbidden_tokens or ():
        tok = str(raw or "").strip()
        if len(tok) < 2:
            continue
        if tok.isdigit():
            continue
        if tok in protected_set:
            continue
        low = tok.lower()
        if low in _GENERIC_STOPWORDS:
            continue
        if low not in seen:
            seen.add(low)
            out.append(tok)
    out.sort(key=len, reverse=True)
    return out


def extract_forbidden_tokens(
    reconciled: Mapping[str, Any],
    extra_tokens: Sequence[str] = (),
) -> list[str]:
    """Derive safe identity/authority redaction tokens from submitter profiles without capturing generic game/template terms."""
    canonical_names = _collect_canonical_game_names(reconciled)
    raw_tokens: list[str] = list(extra_tokens or ())
    for sub in reconciled.get("submitters") or ():
        if not isinstance(sub, Mapping):
            continue
        prof = sub.get("expert_profile")
        if not isinstance(prof, Mapping):
            continue
        # Identity fields (nickname & server) are split aggressively; rank_tier is already covered
        # by built-in authority regexes and only contributes full value + non-stopword segments.
        for field_name in ("nickname", "server", "rank_tier"):
            val = str(prof.get(field_name) or "").strip()
            if not val:
                continue
            if len(val) >= 2:
                raw_tokens.append(val)
            for part in _SPLIT_TOKEN_RE.split(val):
                p = part.strip()
                if len(p) >= 2:
                    raw_tokens.append(p)
                for sub_tok in _ASCII_TOKEN_RE.findall(p):
                    if len(sub_tok) >= 2:
                        raw_tokens.append(sub_tok)
                for sub_tok in _CJK_TOKEN_RE.findall(p):
                    if len(sub_tok) >= 2:
                        raw_tokens.append(sub_tok)
        # Notes: keep clause-level redaction only (never split into 2-char hero/item/template fragments).
        notes_val = str(prof.get("notes") or "").strip()
        if notes_val:
            for clause in _CLAUSE_SPLIT_RE.split(notes_val):
                c = clause.strip()
                if len(c) < 4:
                    continue
                if c in canonical_names or c.lower() in _GENERIC_STOPWORDS:
                    continue
                # Skip clauses composed purely of canonical game names or generic words.
                clause_parts = [p.strip() for p in _SPLIT_TOKEN_RE.split(c) if p.strip()]
                if clause_parts and all(
                    (p in canonical_names or p.lower() in _GENERIC_STOPWORDS)
                    for p in clause_parts
                ):
                    continue
                raw_tokens.append(c)
    return _normalize_forbidden_tokens(raw_tokens, canonical_game_names=canonical_names)


def sanitize_authority_text(
    text: str,
    extra_forbidden_tokens: Sequence[str] = (),
) -> tuple[str, list[str]]:
    """Strip authority/rank/server/LP signals while strictly preserving canonical LoL entity names."""
    raw_text = str(text or "")
    if not raw_text:
        return "", []

    nonce = uuid.uuid4().hex[:10]
    while nonce in raw_text:
        nonce = uuid.uuid4().hex[:10]

    working, ent_mapping = _protect_entities(raw_text, nonce)
    redacted_hits: list[str] = []

    def _apply_pattern(pat: re.Pattern[str], buf: str) -> str:
        def _repl(match: re.Match[str]) -> str:
            span = match.group(0)
            if span and span != _REDACT_MARKER:
                redacted_hits.append(span)
            return _REDACT_MARKER

        return pat.sub(_repl, buf)

    for pat in _AUTHORITY_REDACTION_PATTERNS:
        working = _apply_pattern(pat, working)

    for tok in _normalize_forbidden_tokens(extra_forbidden_tokens):
        tok_pat = _compile_token_pattern(tok)
        working = _apply_pattern(tok_pat, working)

    working = re.sub(r"(?:\[已脱敏\]\s*)+", _REDACT_MARKER, working)
    restored = _restore_entities(working, ent_mapping)
    return restored, redacted_hits


def _find_forbidden_keys_recursive(obj: Any, path: str = "$") -> list[str]:
    bad: list[str] = []
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            ks = str(k)
            cur_path = f"{path}.{ks}"
            if ks in _FORBIDDEN_BLIND_KEYS:
                bad.append(cur_path)
            bad.extend(_find_forbidden_keys_recursive(v, cur_path))
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            bad.extend(_find_forbidden_keys_recursive(item, f"{path}[{idx}]"))
    return bad


def _scan_text_for_leaks(
    text: str,
    forbidden_tokens: Sequence[str],
    *,
    extra_protected: Sequence[str] = (),
) -> list[str]:
    if not text:
        return []
    nonce = uuid.uuid4().hex[:10]
    while nonce in text:
        nonce = uuid.uuid4().hex[:10]
    masked, _ = _protect_entities(text, nonce, extra_protected=extra_protected)
    leaks: list[str] = []
    for pat in _AUTHORITY_REDACTION_PATTERNS:
        for m in pat.finditer(masked):
            leaks.append(m.group(0))
    for tok in forbidden_tokens:
        tpat = _compile_token_pattern(tok)
        for m in tpat.finditer(masked):
            leaks.append(m.group(0))
    return leaks


def _build_blind_bundle(
    reconciled: Mapping[str, Any],
    forbidden_tokens: Sequence[str],
    generated_at: str,
) -> dict[str, Any]:
    submitter_ids = [
        str(s["submitter_id"])
        for s in (reconciled.get("submitters") or ())
        if isinstance(s, Mapping) and s.get("submitter_id")
    ]

    blind_proposals: list[dict[str, Any]] = []
    for prop in reconciled.get("proposals") or ():
        if not isinstance(prop, Mapping):
            continue
        blind_subs: list[dict[str, Any]] = []
        for sub in prop.get("submissions") or ():
            if not isinstance(sub, Mapping):
                continue
            sanitized_advice, advice_hits = sanitize_authority_text(
                str(sub.get("advice_text") or ""),
                extra_forbidden_tokens=forbidden_tokens,
            )
            raw_trace = sub.get("trace") if isinstance(sub.get("trace"), Mapping) else {}
            sanitized_queries: list[str] = []
            query_hits: list[str] = []
            for q in raw_trace.get("search_queries") or ():
                sq, qh = sanitize_authority_text(str(q), extra_forbidden_tokens=forbidden_tokens)
                sanitized_queries.append(sq)
                query_hits.extend(qh)

            blind_subs.append(
                {
                    "submitter_id": str(sub.get("submitter_id") or ""),
                    "status": str(sub.get("status") or ""),
                    "condition_tags": list(sub.get("condition_tags") or ()),
                    "advice_text": sanitized_advice,
                    "calibrated_slots": deepcopy(list(sub.get("calibrated_slots") or ())),
                    "trap_items": list(sub.get("trap_items") or ()),
                    "diff": deepcopy(dict(sub.get("diff") or {})),
                    "focus_item_ids": list(sub.get("focus_item_ids") or ()),
                    "rule_findings": deepcopy(list(sub.get("rule_findings") or ())),
                    "item_metrics": deepcopy(list(sub.get("item_metrics") or ())),
                    "label": str(sub.get("label") or ""),
                    "trace": {
                        "selection_sequence": deepcopy(list(raw_trace.get("selection_sequence") or ())),
                        "search_queries": sanitized_queries,
                        "revision_count": int(raw_trace.get("revision_count") or 0),
                        "dwell_seconds": float(raw_trace.get("dwell_seconds") or 0.0),
                    },
                    "redacted_span_count": len(advice_hits) + len(query_hits),
                }
            )

        raw_consensus = (
            dict(prop.get("consensus_summary") or {})
            if isinstance(prop.get("consensus_summary"), Mapping)
            else {}
        )
        if "summary_text" in raw_consensus:
            clean_cons_text, _ = sanitize_authority_text(
                str(raw_consensus["summary_text"]),
                extra_forbidden_tokens=forbidden_tokens,
            )
            raw_consensus["summary_text"] = clean_cons_text

        blind_proposals.append(
            {
                "proposal_id": str(prop.get("proposal_id") or ""),
                "target_type": str(prop.get("target_type") or ""),
                "target_id": str(prop.get("target_id") or ""),
                "target_name": str(prop.get("target_name") or ""),
                "target_meta": deepcopy(dict(prop.get("target_meta") or {})),
                "baseline_slots": deepcopy(list(prop.get("baseline_slots") or ())),
                "baseline_trap_items": list(prop.get("baseline_trap_items") or ()),
                "group_label": str(prop.get("group_label") or ""),
                "consensus_summary": raw_consensus,
                "submissions": blind_subs,
            }
        )

    blind_insights: list[dict[str, Any]] = []
    for idx, gi in enumerate(reconciled.get("global_insights") or (), start=1):
        if not isinstance(gi, Mapping):
            continue
        clean_title, _ = sanitize_authority_text(
            str(gi.get("title") or ""),
            extra_forbidden_tokens=forbidden_tokens,
        )
        clean_content, _ = sanitize_authority_text(
            str(gi.get("content") or ""),
            extra_forbidden_tokens=forbidden_tokens,
        )
        blind_insights.append(
            {
                "insight_ref": f"Insight-{idx:03d}",
                "submitter_id": str(gi.get("submitter_id") or ""),
                "category": str(gi.get("category") or "general_meta"),
                "title": clean_title,
                "content": clean_content,
                "related_hero_ids": list(gi.get("related_hero_ids") or ()),
                "related_item_ids": list(gi.get("related_item_ids") or ()),
                "related_augment_ids": list(gi.get("related_augment_ids") or ()),
            }
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "patch": str(reconciled.get("patch") or "26.24"),
        "dataset_patch": str(reconciled.get("dataset_patch") or "16.24"),
        "dataset_mode": str(reconciled.get("dataset_mode") or "normal"),
        "generated_at": generated_at,
        "data_context": {
            "has_high_items": bool(reconciled.get("has_high_items", False)),
            "has_high_band": bool(reconciled.get("has_high_band", False)),
            "data_notice": str(reconciled.get("data_notice") or ""),
            "flywheel_used": bool(reconciled.get("flywheel_used", False)),
            "flywheel_match_count": int(reconciled.get("flywheel_match_count") or 0),
        },
        "submitter_ids": submitter_ids,
        "proposals": blind_proposals,
        "global_insights": blind_insights,
        "item_names": dict(reconciled.get("item_names") or {}),
        "summary": deepcopy(dict(reconciled.get("summary") or {})),
    }


def _verify_blind_zero_leak(
    blind_bundle: Mapping[str, Any],
    prompt_text: str,
    forbidden_tokens: Sequence[str],
) -> None:
    bad_keys = _find_forbidden_keys_recursive(blind_bundle)
    if bad_keys:
        raise RuntimeError(
            f"Blind audit structural zero-leak assertion failed; forbidden keys present: {bad_keys}"
        )

    dynamic_game_entities = sorted(_collect_canonical_game_names(blind_bundle))
    prompt_leaks = _scan_text_for_leaks(
        prompt_text,
        forbidden_tokens,
        extra_protected=dynamic_game_entities,
    )
    if prompt_leaks:
        raise RuntimeError(
            f"Blind audit text zero-leak assertion failed at blind_audit_prompt.md: leaked {prompt_leaks!r}"
        )

    fields_to_scan: list[tuple[str, str]] = []
    for p_idx, prop in enumerate(blind_bundle.get("proposals") or ()):
        pid = str(prop.get("proposal_id") or f"proposals[{p_idx}]")
        cons = prop.get("consensus_summary") or {}
        if cons.get("summary_text"):
            fields_to_scan.append((f"{pid}.consensus_summary.summary_text", str(cons["summary_text"])))
        for sub in prop.get("submissions") or ():
            sid = str(sub.get("submitter_id") or "unknown")
            if sub.get("advice_text"):
                fields_to_scan.append((f"{pid}.{sid}.advice_text", str(sub["advice_text"])))
            for q_idx, q in enumerate((sub.get("trace") or {}).get("search_queries") or ()):
                fields_to_scan.append((f"{pid}.{sid}.trace.search_queries[{q_idx}]", str(q)))

    for g_idx, gi in enumerate(blind_bundle.get("global_insights") or ()):
        gref = str(gi.get("insight_ref") or f"global_insights[{g_idx}]")
        if gi.get("title"):
            fields_to_scan.append((f"{gref}.title", str(gi["title"])))
        if gi.get("content"):
            fields_to_scan.append((f"{gref}.content", str(gi["content"])))

    for loc, text in fields_to_scan:
        leaks = _scan_text_for_leaks(text, forbidden_tokens)
        if leaks:
            raise RuntimeError(
                f"Blind audit text zero-leak assertion failed at {loc}: leaked {leaks!r}"
            )


def _format_slots_inline(
    slots: Sequence[Mapping[str, Any]],
    item_names: Mapping[str, str],
) -> str:
    parts: list[str] = []
    for slot in slots:
        idx = int(slot.get("slot_index", 0))
        items = slot.get("items") or ()
        if not items:
            parts.append(f"槽{idx + 1}: 空")
            continue
        entries = []
        for it in items:
            iid = str(it.get("item_id") or "")
            name = item_names.get(iid, iid)
            star = "★" if it.get("is_force") else ""
            entries.append(f"{star}{iid} {name}" if name != iid else f"{star}{iid}")
        parts.append(f"槽{idx + 1}: {' / '.join(entries)}")
    return " | ".join(parts)


def _format_item_label(iid: str, item_names: Mapping[str, str]) -> str:
    name = item_names.get(iid, "")
    return f"{iid} {name}" if name and name != iid else iid


def _build_verdict_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "HexBuildCalibratorBlindAuditVerdicts",
        "type": "object",
        "required": ["schema_version", "patch", "verdicts"],
        "additionalProperties": False,
        "properties": {
            "schema_version": {"type": "string", "const": SCHEMA_VERSION},
            "patch": {"type": "string"},
            "verdicts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": [
                        "proposal_id",
                        "verdict",
                        "confidence",
                        "scope_conditions",
                        "accepted_item_changes",
                        "rejected_item_changes",
                        "rule_blockers",
                        "rationale",
                    ],
                    "additionalProperties": False,
                    "properties": {
                        "proposal_id": {"type": "string", "pattern": r"^Proposal-\d{3,}$"},
                        "verdict": {"type": "string", "enum": list(AUDIT_VERDICT_ENUM)},
                        "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                        "scope_conditions": {"type": "array", "items": {"type": "string"}},
                        "accepted_item_changes": {"type": "array", "items": {"type": "string"}},
                        "rejected_item_changes": {"type": "array", "items": {"type": "string"}},
                        "rule_blockers": {"type": "array", "items": {"type": "string"}},
                        "rationale": {"type": "string", "minLength": 1},
                    },
                },
            },
        },
    }


def _render_blind_prompt_markdown(
    blind_bundle: Mapping[str, Any],
    verdict_schema: Mapping[str, Any],
) -> str:
    item_names = blind_bundle.get("item_names") or {}
    summary = blind_bundle.get("summary") or {}
    data_ctx = blind_bundle.get("data_context") or {}

    lines: list[str] = [
        "# HexHelper 匿名双盲构建评审任务包",
        "",
        "请作为独立构建评审员，严格仅依据以下已脱敏的结构化变更、规则检查结论与离线 26.24 统计数据进行客观裁决。",
        "禁止假设或推测提交者身份背景；遇 `RULE_CONFLICT`（`ERROR` 级硬规则冲突）原则上应拒绝合入或降级隔离，遇样本不足应诚实标记 `DEFER_NEED_DATA`。",
        "",
        "## 数据基线声明",
        f"- 游戏版本: {blind_bundle.get('patch', '26.24')} (数据集 {blind_bundle.get('dataset_patch', '16.24')}/{blind_bundle.get('dataset_mode', 'normal')})",
        f"- 高分段装备表状态: `has_high_items={data_ctx.get('has_high_items', False)}` — {data_ctx.get('data_notice', '')}",
        f"- 提案总数: {summary.get('proposal_count', 0)} | 匿名提交人次: {summary.get('submission_count', 0)} | 规则 ERROR: {summary.get('rule_error_count', 0)} | 规则 WARNING: {summary.get('rule_warning_count', 0)}",
        "",
        "## 裁决枚举说明",
        "- `ACCEPT_DIRECT`: 规则无硬冲突且数据支撑充分，可直接合入默认构建。",
        "- `ACCEPT_SCOPED`: 逻辑合理但仅在特定对局条件（见 `condition_tags`）下成立，按条件分支合入。",
        "- `DEFER_NEED_DATA`: 无硬规则错误但样本不足（如特殊流派缺少条件统计或飞轮局数不足），暂缓合入待补充对局样本。",
        "- `REJECT_CONFLICT`: 触发硬规则冲突（`ERROR`）或大样本显著负胜率且无充分条件解释，驳回修改。",
        "",
        "## 匿名提案明细",
    ]

    for prop in blind_bundle.get("proposals") or ():
        pid = prop.get("proposal_id", "")
        ttype = "特殊流派" if prop.get("target_type") == "special_augment" else "英雄常规"
        lines.extend(
            [
                "",
                f"### {pid} [{ttype}] {prop.get('target_id', '')} {prop.get('target_name', '')} — 组别判定: `{prop.get('group_label', '')}`",
                f"- 共识摘要: {(prop.get('consensus_summary') or {}).get('summary_text', '')}",
                f"- 离线基线 6 槽: {_format_slots_inline(prop.get('baseline_slots') or (), item_names)}",
            ]
        )
        base_traps = prop.get("baseline_trap_items") or ()
        if base_traps:
            lines.append(
                "- 基线陷阱装备: " + "、".join(_format_item_label(t, item_names) for t in base_traps)
            )

        for sub in prop.get("submissions") or ():
            sid = sub.get("submitter_id", "")
            lines.append(f"#### 提交方 {sid} (状态: `{sub.get('status', '')}`, 判定: `{sub.get('label', '')}`)")
            lines.append(f"- 调整后 6 槽: {_format_slots_inline(sub.get('calibrated_slots') or (), item_names)}")
            if sub.get("trap_items"):
                lines.append(
                    "- 调整后陷阱装备: "
                    + "、".join(_format_item_label(t, item_names) for t in sub["trap_items"])
                )
            tags = sub.get("condition_tags") or ()
            if tags:
                tag_strs = [f"{t}({_CONDITION_LABELS.get(t, t)})" for t in tags]
                lines.append("- 适用条件标签: " + "、".join(tag_strs))
            if sub.get("advice_text"):
                lines.append(f"- 匿名说明文本: {sub['advice_text']}")

            findings = sub.get("rule_findings") or ()
            if findings:
                lines.append("- 规则检查命中:")
                for rf in findings:
                    lines.append(f"  - `[{rf['severity']}] {rf['rule_id']}`: {rf['message']}")
            else:
                lines.append("- 规则检查命中: 无违规或告警")

            metrics = sub.get("item_metrics") or ()
            if metrics:
                lines.append("- 装备数据对账:")
                for m in metrics:
                    wr_s = f"{m['win_rate'] * 100:.2f}%" if m.get("win_rate") is not None else "N/A"
                    d_s = (
                        f"{m['wr_delta'] * 100:+.2f}%p"
                        if m.get("wr_delta") is not None
                        else "N/A"
                    )
                    pr_s = (
                        f"{m['pick_rate'] * 100:.2f}%"
                        if m.get("pick_rate") is not None
                        else "N/A"
                    )
                    focus_mark = "[焦点变动]" if m.get("is_changed_focus") else "[保留]"
                    extra_ctx = f"bias={m.get('global_bias', 0.0):+.4f}"
                    if m.get("synergy_match") is not None:
                        extra_ctx += f", synergy_match={m['synergy_match']}"
                    lines.append(
                        f"  - {focus_mark} `{m['item_id']} {m['item_name']}`: "
                        f"label=`{m['item_label']}`, source=`{m['source']}`, "
                        f"games={m['sample_games']}, wr={wr_s}, delta={d_s}, pr={pr_s}, {extra_ctx}"
                    )

            trace = sub.get("trace") or {}
            lines.append(
                f"- 操作轨迹: 修改 {trace.get('revision_count', 0)} 次, "
                f"停留 {trace.get('dwell_seconds', 0.0):.1f}s, "
                f"搜索词={trace.get('search_queries', [])}"
            )

    insights = blind_bundle.get("global_insights") or ()
    lines.extend(["", f"## 通用策略条目 ({len(insights)})"])
    if not insights:
        lines.append("- 无通用策略条目")
    else:
        for gi in insights:
            cat = gi.get("category", "general_meta")
            lines.append(
                f"### {gi.get('insight_ref', '')} [{gi.get('submitter_id', '')} · {_INSIGHT_LABELS.get(cat, cat)}] {gi.get('title', '')}"
            )
            lines.append(gi.get("content", "") or "(无正文)")

    lines.extend(
        [
            "",
            "## 输出格式要求（严格遵循 `audit_verdict_schema.json`）",
            "请仅输出一个符合以下 JSON Schema 的 UTF-8 JSON 对象：",
            "```json",
            json.dumps(verdict_schema, ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def _render_owner_report_markdown(
    reconciled: Mapping[str, Any],
    generated_at: str,
) -> str:
    item_names = reconciled.get("item_names") or {}
    summary = reconciled.get("summary") or {}
    lines: list[str] = [
        "# HexBuildCalibrator 完整对账与审核报告（Owner 内部版）",
        "",
        f"- 生成时间 (UTC): {generated_at}",
        f"- 版本基线: {reconciled.get('patch', '26.24')} (数据 {reconciled.get('dataset_patch', '16.24')}/{reconciled.get('dataset_mode', 'normal')})",
        f"- 数据可信声明: {reconciled.get('data_notice', '')}",
        f"- 飞轮本地仓库: {'已接入 (' + str(reconciled.get('flywheel_match_count', 0)) + ' 局)' if reconciled.get('flywheel_used') else '未接入'}",
        f"- 汇总统计: 反馈包={summary.get('pack_count', 0)}, 提案={summary.get('proposal_count', 0)}, 提交人次={summary.get('submission_count', 0)}, 跳过未操作={summary.get('skipped_unseen_count', 0)}, 规则 ERROR={summary.get('rule_error_count', 0)}, 规则 WARNING={summary.get('rule_warning_count', 0)}",
        f"- 标签分布 (提交人次): {json.dumps(summary.get('label_counts', {}), ensure_ascii=False)}",
        "",
        "## 提交者档案（仅 Owner 可见）",
    ]

    for sub in reconciled.get("submitters") or ():
        prof = sub.get("expert_profile") or {}
        lines.append(
            f"- `{sub.get('submitter_id')}`: 昵称=`{prof.get('nickname') or '未填写'}` | "
            f"大区=`{prof.get('server') or '未填写'}` | 段位=`{prof.get('rank_tier') or '未填写'}` | "
            f"已校准={sub.get('touched_count', 0)} | 通用理解={sub.get('global_insights_count', 0)} | "
            f"session=`{sub.get('session_id')}` | pack=`{sub.get('pack_path')}`"
        )
        if prof.get("notes"):
            lines.append(f"  - 个人备注: {prof['notes']}")

    lines.extend(["", "## 提案对账详情"])
    for prop in reconciled.get("proposals") or ():
        lines.extend(
            [
                "",
                f"### {prop.get('proposal_id')} [{prop.get('target_type')}] {prop.get('target_id')} {prop.get('target_name')} (`{prop.get('group_label')}`)",
                f"- 共识结论: {(prop.get('consensus_summary') or {}).get('summary_text', '')}",
                f"- 基线出装: {_format_slots_inline(prop.get('baseline_slots') or (), item_names)}",
            ]
        )
        for sub in prop.get("submissions") or ():
            lines.append(
                f"#### {sub.get('submitter_id')} | 状态=`{sub.get('status')}` | 标签=`{sub.get('label')}` | "
                f"修改={sub['trace']['revision_count']}次 | 停留={sub['trace']['dwell_seconds']}s"
            )
            lines.append(f"- 校准出装: {_format_slots_inline(sub.get('calibrated_slots') or (), item_names)}")
            if sub.get("trap_items"):
                lines.append(
                    "- 陷阱装备: "
                    + "、".join(_format_item_label(t, item_names) for t in sub["trap_items"])
                )
            if sub.get("advice_text"):
                lines.append(f"- 原始说明: {sub['advice_text']}")
            for rf in sub.get("rule_findings") or ():
                lines.append(f"- 规则 `[{rf['severity']}] {rf['rule_id']}`: {rf['message']}")
            for m in sub.get("item_metrics") or ():
                wr_s = f"{m['win_rate'] * 100:.2f}%" if m.get("win_rate") is not None else "N/A"
                d_s = f"{m['wr_delta'] * 100:+.2f}%p" if m.get("wr_delta") is not None else "N/A"
                pr_s = f"{m['pick_rate'] * 100:.2f}%" if m.get("pick_rate") is not None else "N/A"
                lines.append(
                    f"  - `{m['item_id']} {m['item_name']}` ({'焦点' if m.get('is_changed_focus') else '保留'}): "
                    f"`{m['item_label']}` [{m['source']}] games={m['sample_games']} wr={wr_s} delta={d_s} pr={pr_s} "
                    f"fw_games={m['flywheel_games']}"
                )

    insights = reconciled.get("global_insights") or ()
    lines.extend(["", f"## 高分玩家通用理解（原文，共 {len(insights)} 条）"])
    if not insights:
        lines.append("- 暂无条目")
    else:
        for gi in insights:
            lines.append(
                f"- [{gi.get('submitter_id')} · {gi.get('category')}] {gi.get('title') or gi.get('insight_id')}: {gi.get('content')}"
            )
    lines.append("")
    return "\n".join(lines)


def generate_audit_outputs(
    reconciled: dict[str, Any],
    out_dir: Path,
    *,
    extra_redact_tokens: Sequence[str] = (),
) -> dict[str, Path]:
    """Emit all 5 audit artifacts with strict structural & textual blind zero-leak checks."""
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    forbidden_tokens = extract_forbidden_tokens(reconciled, extra_tokens=extra_redact_tokens)
    verdict_schema = _build_verdict_schema()
    blind_bundle = _build_blind_bundle(reconciled, forbidden_tokens, generated_at)
    blind_prompt = _render_blind_prompt_markdown(blind_bundle, verdict_schema)

    # Hard zero-leak assertion BEFORE writing blind artifacts to disk.
    _verify_blind_zero_leak(blind_bundle, blind_prompt, forbidden_tokens)

    owner_full = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        **reconciled,
    }
    owner_report = _render_owner_report_markdown(reconciled, generated_at)

    paths = {
        "owner_audit_report": target_dir / "owner_audit_report.md",
        "owner_audit_full": target_dir / "owner_audit_full.json",
        "blind_audit_bundle": target_dir / "blind_audit_bundle.json",
        "blind_audit_prompt": target_dir / "blind_audit_prompt.md",
        "audit_verdict_schema": target_dir / "audit_verdict_schema.json",
    }

    paths["owner_audit_report"].write_text(owner_report, encoding="utf-8", newline="\n")
    paths["owner_audit_full"].write_text(
        json.dumps(owner_full, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    paths["blind_audit_bundle"].write_text(
        json.dumps(blind_bundle, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    paths["blind_audit_prompt"].write_text(blind_prompt, encoding="utf-8", newline="\n")
    paths["audit_verdict_schema"].write_text(
        json.dumps(verdict_schema, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    return paths
