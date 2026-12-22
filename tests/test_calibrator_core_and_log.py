"""Comprehensive tests for Task 1 (calibrator-core): models, diff, catalog, offline baseline & dual-layer log."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from hex_helper.calibrator import (
    CATEGORY_BOOTS,
    CATEGORY_COMPLETE,
    CATEGORY_COMPONENT,
    CATEGORY_GUARDIAN,
    MAX_ITEMS_PER_SLOT,
    MAX_SLOTS,
    BaselineRecord,
    BuildSlot,
    CalibrationLoggerStore,
    CalibratorItemCatalog,
    ExpertProfile,
    GlobalInsightEntry,
    SlotItemEntry,
    compute_slot_diff,
    load_offline_baseline,
    pack_items_into_slots,
    resolve_bundled_seed_dir,
    resolve_workspace_dir,
)


@pytest.fixture(scope="module")
def offline_baseline():
    seed_dir = resolve_bundled_seed_dir()
    return load_offline_baseline(seed_dir=seed_dir)


def test_offline_baseline_counts_and_no_localappdata_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_local = tmp_path / "localappdata"
    override_dir = fake_local / "HexHelper"
    override_dir.mkdir(parents=True)
    # Write adversarial overrides that MUST be ignored by calibrator baseline_loader.
    (override_dir / "special_augment_builds.json").write_text(
        json.dumps(
            {
                "patch": "99.99",
                "archetypes": [
                    {
                        "id": "999999",
                        "name": "污染测试流派",
                        "core_items": ["3089"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (override_dir / "hero_signature_builds.json").write_text(
        json.dumps(
            {
                "heroes": [
                    {
                        "hero_id": "157",
                        "name": "亚索",
                        "archetype": "污染测试英雄",
                        "starter_items": ["3089"],
                        "signature_items": ["3089"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCALAPPDATA", str(fake_local))

    bundle = load_offline_baseline(resolve_bundled_seed_dir())
    assert bundle.patch == "26.24"
    assert len(bundle.special_records) == 92
    assert len(bundle.hero_records) == 173
    assert "999999" not in bundle.special_by_id
    assert bundle.hero_by_id["157"].category != "污染测试英雄"


def test_baseline_zero_winrate_and_pickrate_leakage(offline_baseline) -> None:
    forbidden_keys = {"win_rate", "pick_rate", "delta", "games", "wins", "rank"}
    for rec in [*offline_baseline.special_records, *offline_baseline.hero_records]:
        d = rec.to_dict()
        assert not (forbidden_keys & set(d.keys()))
        assert not (forbidden_keys & set(d.get("extra_meta", {}).keys()))
        blob = json.dumps(d, ensure_ascii=False)
        for token in ("win_rate", "pick_rate", "胜率", "选取率", "出场率"):
            assert token not in blob
        if rec.target_type == "hero":
            assert "%" not in blob
    assert "68%" not in offline_baseline.hero_by_id["157"].default_playstyle_tip


def test_special_1002_eleven_item_zero_drop_and_1004_traps(offline_baseline) -> None:
    # 1. Pure packer check: 11 synthetic items pack into 6 slots with reverse tail-fill & zero drop
    synth_11 = [(iid, False) for iid in ("3084", "2502", "6610", "3157", "6655", "3100", "3003", "3119", "3107", "3190", "6692")]
    packed_11 = [[e.item_id for e in s.items] for s in pack_items_into_slots(synth_11)]
    assert sum(len(s) for s in packed_11) == 11
    assert [s[0] for s in packed_11] == ["3084", "2502", "6610", "3157", "6655", "3100"]
    assert packed_11[5][1] == "3003"
    assert packed_11[4][1] == "3119"
    assert packed_11[3][1] == "3107"
    assert packed_11[2][1] == "3190"
    assert packed_11[1][1] == "6692"
    assert len(packed_11[0]) == 1

    # 2. Real calibrated baseline checks (v1.7 slot_tiers + audit_status)
    rec_1002 = offline_baseline.special_by_id["1002"]
    assert rec_1002.name == "尖端发明家"
    assert rec_1002.extra_meta.get("audit_status") == "blind_audited_v1"
    slot_items_1002 = [[e.item_id for e in s.items] for s in rec_1002.default_slots]
    assert sum(len(s) for s in slot_items_1002) == 7
    assert slot_items_1002[0] == ["3157"]
    assert len(slot_items_1002[5]) == 2

    rec_1004 = offline_baseline.special_by_id["1004"]
    assert rec_1004.name == "回归基本功"
    assert set(rec_1004.default_trap_items) == {"6696", "3118", "3050", "2512", "3073"}

    rec_3163 = offline_baseline.special_by_id["3163"]
    assert rec_3163.default_slots[0].items[0].item_id == "6616"
    assert rec_3163.default_slots[0].items[0].is_force is False
    assert all(e.item_id != "4011" for s in rec_3163.default_slots for e in s.items)

    # Top-level forced quest entry (1152) preserves is_force=True in slot 1
    rec_1152 = offline_baseline.special_by_id["1152"]
    assert rec_1152.default_slots[0].items[0].item_id == "3084"
    assert rec_1152.default_slots[0].items[0].is_force is True


def test_pack_items_24_capacity() -> None:
    items = [(str(3000 + i), i == 0) for i in range(26)]
    slots = pack_items_into_slots(items)
    assert len(slots) == MAX_SLOTS
    assert all(len(s.items) == MAX_ITEMS_PER_SLOT for s in slots)
    assert sum(len(s.items) for s in slots) == 24
    assert slots[0].items[0].is_force is True


def test_hero_baseline_6_slots_normalized_and_traps(offline_baseline) -> None:
    assert len(offline_baseline.hero_records) == 173
    for hero in offline_baseline.hero_records:
        assert len(hero.default_slots) == 6
        assert all(len(s.items) >= 1 for s in hero.default_slots), f"Hero {hero.target_id} missing slot"

    yasuo = offline_baseline.hero_by_id["157"]
    yasuo_ids = [s.items[0].item_id for s in yasuo.default_slots]
    assert "3430" in yasuo_ids  # 123430 normalized to 3430
    assert yasuo.default_slots[0].items[0].is_force is True

    mundo = offline_baseline.hero_by_id["36"]
    assert "3109" in mundo.default_trap_items


def test_item_catalog_counts_prices_boots_and_icons(tmp_path: Path, offline_baseline) -> None:
    catalog: CalibratorItemCatalog = offline_baseline.item_catalog
    all_items = catalog.all_items()
    by_cat: dict[str, list] = {}
    for it in all_items:
        by_cat.setdefault(it.category, []).append(it)

    assert len(by_cat[CATEGORY_COMPLETE]) == 108
    assert len(by_cat[CATEGORY_BOOTS]) == 7
    assert {it.item_id for it in by_cat[CATEGORY_BOOTS]} == {
        "3006",
        "3008",
        "3009",
        "3020",
        "3047",
        "3111",
        "3158",
    }
    assert len(by_cat[CATEGORY_GUARDIAN]) == 4
    assert {it.item_id for it in by_cat[CATEGORY_GUARDIAN]} == {"2051", "3112", "3177", "3184"}
    assert len(by_cat[CATEGORY_COMPONENT]) == 3
    assert {it.item_id for it in by_cat[CATEGORY_COMPONENT]} == {"3916", "3123", "3076"}
    assert len(all_items) == 122

    # 16.24 metadata prices win over stale 4-digit DDragon entries.
    assert catalog.get("3430") is not None
    assert catalog.get("3430").gold == 3000
    assert catalog.get("123430").gold == 3000
    assert catalog.get("4011").gold == 2350
    assert catalog.get("6697").gold == 2950

    # Icon resolution + extra_icon_dirs fallback without crashing.
    assert catalog.get("3089").icon_path is not None
    assert catalog.get("3089").icon_path.is_file()
    assert catalog.get("3430").icon_path is not None
    assert catalog.get("3430").icon_path.is_file()

    # Fallback icon dir completion test against raw build/bundled_seed (which truncates at 160 icons).
    raw_bundled_seed = Path(__file__).resolve().parents[1] / "build" / "bundled_seed"
    extra_dir = tmp_path / "extra_icons"
    extra_dir.mkdir()
    (extra_dir / "6697.png").write_bytes(b"PNG_STUB")
    cat_with_extra = CalibratorItemCatalog.from_bundled_seed(
        raw_bundled_seed,
        extra_icon_dirs=[extra_dir],
    )
    assert not (raw_bundled_seed / "icons" / "item" / "6697.png").is_file()
    assert cat_with_extra.get("6697").icon_path == extra_dir / "6697.png"


def test_item_catalog_search_slang_pinyin_and_t2s(offline_baseline) -> None:
    catalog: CalibratorItemCatalog = offline_baseline.item_catalog

    assert catalog.search("帽子")[0].item_id == "3089"
    assert catalog.search("金身")[0].item_id == "3157"
    assert catalog.search("心之钢")[0].item_id == "3084"
    assert catalog.search("攻速鞋", category="boots")[0].item_id == "3006"
    assert catalog.search("CD鞋", category="boots")[0].item_id == "3158"
    assert catalog.search("号角", category="guardian")[0].item_id == "2051"
    assert any(it.item_id == "3916" for it in catalog.search("800重伤", category="component"))
    assert catalog.search("無盡之刃")[0].item_id == "3031"
    assert catalog.search("xzg", category="complete")[0].item_id == "3084"
    assert catalog.search("mszdswzm")[0].item_id == "3089"
    assert catalog.search("dm")[0].item_id == "3089"
    assert catalog.search("123430")[0].item_id == "3430"


def test_build_slot_validation_and_dedup() -> None:
    with pytest.raises(ValueError):
        BuildSlot(slot_index=-1, items=[])
    with pytest.raises(ValueError):
        BuildSlot(slot_index=6, items=[])
    with pytest.raises(ValueError):
        BuildSlot(
            slot_index=0,
            items=[SlotItemEntry(x) for x in ("3089", "3157", "3135", "4645", "6655")],
        )

    # Deduplication within slot promotes is_force when duplicate has it.
    slot = BuildSlot(
        slot_index=0,
        items=[
            SlotItemEntry("123430", is_force=False),
            SlotItemEntry("3430", is_force=True),
            SlotItemEntry("3040", is_force=False),  # normalizes to 3003
        ],
    )
    assert [(e.item_id, e.is_force) for e in slot.items] == [("3430", True), ("3003", False)]


def test_compute_slot_diff_all_7_categories_and_precedence() -> None:
    base = [
        BuildSlot(0, [SlotItemEntry("3084", False), SlotItemEntry("2502", False)]),
        BuildSlot(1, [SlotItemEntry("3157", False), SlotItemEntry("3089", False)]),
        BuildSlot(2, [SlotItemEntry("6655", False)]),
        BuildSlot(3, [SlotItemEntry("3100", False), SlotItemEntry("3116", False)]),
        BuildSlot(4, [SlotItemEntry("3135", False)]),
        BuildSlot(5, []),
    ]

    # 1. Identical -> changed=False
    same = [s.clone() for s in base]
    same[0].items[0] = SlotItemEntry("3084", False)
    diff_same = compute_slot_diff(base, same, ["3109"], ["3109"])
    assert diff_same.changed is False
    assert diff_same.slot_order_summary[0] == ["3084", "2502"]

    # 2. Complex mutually-exclusive scenario covering all 7 diff buckets:
    # - Slot 0: within-slot reorder 2502 (1->0) & 3084 (0->1) + toggle 3084 force=True + add parallel 3065 (pos=2)
    # - Slot 1: replace pos=1 3089->4645; keep 3157 at pos=0
    # - Slot 2: 6655 moved to Slot 5 (pos=0) -> cross-slot move (2->5), NOT removed/added
    # - Slot 3: remove pos=1 3116; keep 3100 at pos=0
    # - Slot 4: keep 3135
    # - Slot 5: holds moved 6655 at pos=0, and also check pure added item on another test
    cal = [
        BuildSlot(
            0,
            [
                SlotItemEntry("2502", False),
                SlotItemEntry("3084", True),
                SlotItemEntry("3065", False),
            ],
        ),
        BuildSlot(1, [SlotItemEntry("3157", False), SlotItemEntry("4645", False)]),
        BuildSlot(2, []),
        BuildSlot(3, [SlotItemEntry("3100", False)]),
        BuildSlot(4, [SlotItemEntry("3135", False)]),
        BuildSlot(5, [SlotItemEntry("6655", True)]),
    ]
    diff = compute_slot_diff(base, cal, ["3109", "3075"], ["3075", "6695"])
    assert diff.changed is True
    assert diff.moved_items == [
        {"item_id": "6655", "from_slot": 2, "to_slot": 5, "from_pos": 0, "to_pos": 0}
    ]
    assert diff.replaced_pairs == [
        {"slot_index": 1, "pos": 1, "from_item_id": "3089", "to_item_id": "4645"}
    ]
    assert diff.added_parallel == [
        {"slot_index": 0, "pos": 2, "item_id": "3065"}
    ]
    assert diff.added_items == []
    assert diff.removed_items == [
        {"slot_index": 3, "pos": 1, "item_id": "3116"}
    ]
    assert diff.within_slot_reorders == [
        {"slot_index": 0, "item_id": "3084", "from_pos": 0, "to_pos": 1},
        {"slot_index": 0, "item_id": "2502", "from_pos": 1, "to_pos": 0},
    ]
    assert diff.force_changes == [
        {"slot_index": 0, "item_id": "3084", "from_force": False, "to_force": True},
        {"slot_index": 5, "item_id": "6655", "from_force": False, "to_force": True},
    ]
    assert diff.trap_added == ["6695"]
    assert diff.trap_removed == ["3109"]

    # 3. Pure addition at pos=0 into empty slot + duplicate same-item not stolen as move.
    base_dup = [
        BuildSlot(0, [SlotItemEntry("3084", False)]),
        BuildSlot(1, [SlotItemEntry("2502", False)]),
        BuildSlot(2, []),
        BuildSlot(3, []),
        BuildSlot(4, []),
        BuildSlot(5, []),
    ]
    cal_dup = [
        BuildSlot(0, [SlotItemEntry("3084", False)]),
        BuildSlot(1, [SlotItemEntry("2502", False), SlotItemEntry("3084", False)]),
        BuildSlot(2, [SlotItemEntry("6655", False)]),
        BuildSlot(3, []),
        BuildSlot(4, []),
        BuildSlot(5, []),
    ]
    diff_dup = compute_slot_diff(base_dup, cal_dup)
    assert diff_dup.moved_items == []
    assert diff_dup.added_parallel == [{"slot_index": 1, "pos": 1, "item_id": "3084"}]
    assert diff_dup.added_items == [{"slot_index": 2, "pos": 0, "item_id": "6655"}]


def test_logger_store_crud_crash_reload_and_zip_sha256(tmp_path: Path, offline_baseline) -> None:
    ws_dir = resolve_workspace_dir(tmp_path / "workspace")
    store = CalibrationLoggerStore(ws_dir, offline_baseline)

    prof = store.update_expert_profile(
        ExpertProfile(nickname="测试高分玩家", server="艾欧尼亚", rank_tier="宗师400点", notes="主玩ADC与软辅")
    )
    assert prof.nickname == "测试高分玩家"

    # Special augment edits + confirm + reset + rewrite
    store.record_open_target("special_augment", "1002")
    store.record_search("帽子", 1)
    store.record_search("item_picker", "心之钢", 1, target_type="special_augment", target_id="1002")

    ent_confirm = store.record_open_target("special_augment", "3163")
    assert ent_confirm.status == "unseen"
    store.mark_confirmed_as_is("special_augment", "3163")
    assert store.get_or_init_entry("special_augment", "3163").status == "confirmed"

    # Edit 1002: replace, add parallel, move within, swap slots, toggle force, set traps, advice, dwell
    store.replace_slot_item("special_augment", "1002", 0, 0, "123430")
    store.add_parallel_item("special_augment", "1002", 0, "3089")
    store.move_item_within_slot("special_augment", "1002", 0, 1, 0)
    store.toggle_force_flag("special_augment", "1002", 0, 0)
    store.swap_slots("special_augment", "1002", 1, 2)
    store.remove_slot_item("special_augment", "1002", 5, 1)
    store.set_trap_items("special_augment", "1002", ["3109", "6695"])
    store.update_advice(
        "special_augment",
        "1002",
        condition_tags=["vs_tank", "ahead_snowball"],
        advice_text="100装备急速优先主动与短CD内置被动装。",
    )
    store.record_dwell("special_augment", "1002", 12500)

    ent_1002 = store.get_or_init_entry("special_augment", "1002")
    assert ent_1002.status == "rewritten"
    assert ent_1002.total_dwell_ms == 12500
    assert ent_1002.calibrated_slots[0].items[0].item_id == "3089"
    assert ent_1002.calibrated_slots[0].items[0].is_force is True
    assert ent_1002.calibrated_slots[0].items[1].item_id == "3430"

    # Hero edit + reset flow
    store.record_open_target("hero", "157")
    store.replace_slot_item("hero", "157", 0, 0, "3153")
    assert store.get_or_init_entry("hero", "157").status == "tweaked"
    store.reset_target_to_baseline("hero", "157")
    ent_157 = store.get_or_init_entry("hero", "157")
    assert ent_157.status == "unseen"
    assert ent_157.compute_diff().changed is False

    # Hero minor tweak kept for export
    store.replace_slot_item("hero", "4", 0, 0, "4645")
    store.update_advice("hero", "4", advice_text="卡牌优先影焰补斩杀线。")

    # Global insights CRUD
    ins1 = store.upsert_global_insight(
        category="item_priority",
        title="重伤小件节奏法则",
        content="800G小重伤在首件成装前先买出即可，不必裸合大重伤。",
        related_hero_ids=["157"],
        related_item_ids=["3916", "3123", "3076"],
        related_augment_ids=["1002"],
    )
    ins2 = store.upsert_global_insight(
        insight_id="ins_temp",
        category="trap_item",
        title="待删除",
        content="临时测试",
    )
    assert store.delete_global_insight(ins2.insight_id) is True
    assert store.delete_global_insight("nonexistent") is False

    # Progress stats check
    stats = store.get_progress_stats()
    assert stats["special_total"] == 92
    assert stats["hero_total"] == 173
    assert stats["special_confirmed"] == 1
    assert stats["special_rewritten"] == 1
    assert stats["hero_tweaked"] == 1
    assert stats["global_insights_count"] == 1
    assert stats["total_dwell_ms"] == 12500

    # Crash-safe reload from disk
    reloaded = CalibrationLoggerStore(ws_dir, offline_baseline)
    assert reloaded.state.session_id == store.state.session_id
    assert reloaded.state.expert_profile.nickname == "测试高分玩家"
    assert reloaded.get_or_init_entry("special_augment", "1002").calibrated_slots[0].items[0].item_id == "3089"
    assert reloaded.get_or_init_entry("special_augment", "1002").total_dwell_ms == 12500
    assert reloaded.get_or_init_entry("hero", "4").advice_text == "卡牌优先影焰补斩杀线。"
    assert len(reloaded.state.global_insights) == 1
    assert reloaded.state.global_insights[0].insight_id == ins1.insight_id

    # Verify JSONL log lines are valid UTF-8 JSON objects
    events_lines = [
        json.loads(line)
        for line in reloaded.events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    event_types = {ev["event_type"] for ev in events_lines}
    assert {
        "session_started",
        "update_expert_profile",
        "open_target",
        "search",
        "replace_slot_item",
        "add_parallel_item",
        "move_item_within_slot",
        "toggle_force_flag",
        "swap_slots",
        "remove_slot_item",
        "set_trap_items",
        "update_advice",
        "mark_confirmed_as_is",
        "reset_target_to_baseline",
        "upsert_global_insight",
        "delete_global_insight",
        "dwell",
    }.issubset(event_types)

    # Export feedback zip and verify SHA-256 manifest + diff payload
    zip_out = reloaded.export_feedback_zip(tmp_path / "out" / "feedback.zip")
    assert zip_out.is_file()
    with zipfile.ZipFile(zip_out, "r") as zf:
        names = set(zf.namelist())
        assert names == {
            "manifest.json",
            "calibration_state.json",
            "calibration_events.jsonl",
            "summary_readable.md",
        }
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        for fname, meta in manifest["files"].items():
            blob = zf.read(fname)
            assert hashlib.sha256(blob).hexdigest() == meta["sha256"]
            assert len(blob) == meta["size"]

        exported_state = json.loads(zf.read("calibration_state.json").decode("utf-8"))
        assert "diff" in exported_state["special_entries"]["1002"]
        assert exported_state["special_entries"]["1002"]["diff"]["changed"] is True
        assert "diff" in exported_state["special_entries"]["3163"]
        assert exported_state["special_entries"]["3163"]["diff"]["changed"] is False
        assert "diff" in exported_state["hero_entries"]["4"]

        summary_md = zf.read("summary_readable.md").decode("utf-8")
        assert "1002 尖端发明家" in summary_md
        assert "4 崔斯特" in summary_md
        assert "重伤小件节奏法则" in summary_md
        assert "win_rate" not in summary_md
        assert "胜率" not in summary_md


def test_corrupt_state_backup_and_confirm_noop_on_changed(
    offline_baseline, tmp_path: Path
) -> None:
    ws_dir = tmp_path / "ws_corrupt"
    ws_dir.mkdir()
    corrupt_raw = "{broken_json: [1, 2,"
    (ws_dir / "calibration_state.json").write_text(corrupt_raw, encoding="utf-8")

    store = CalibrationLoggerStore(ws_dir, offline_baseline)
    assert store.corrupt_backup_path is not None
    assert store.corrupt_backup_path.is_file()
    assert store.corrupt_backup_path.name.startswith("calibration_state.corrupt.")
    assert store.corrupt_backup_path.read_text(encoding="utf-8") == corrupt_raw
    assert store.recovery_warning
    assert store.corrupt_backup_path.name in store.recovery_warning

    events = [
        json.loads(line)
        for line in store.events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    recovery_events = [ev for ev in events if ev.get("event_type") == "state_recovery_backup"]
    assert len(recovery_events) == 1
    assert recovery_events[0]["error_type"] == "JSONDecodeError"
    assert recovery_events[0]["backup_file"] == store.corrupt_backup_path.name

    # Confirming an already-modified build must be a no-op (no edit_count bump or ambiguous event).
    changed_entry = store.replace_slot_item("special_augment", "3163", 1, 0, "3107")
    assert changed_entry.status == "tweaked"
    edits_before = changed_entry.edit_count
    lines_before = len(store.events_path.read_text(encoding="utf-8").splitlines())

    after_noop = store.mark_confirmed_as_is("special_augment", "3163")
    assert after_noop.status == "tweaked"
    assert after_noop.edit_count == edits_before
    assert len(store.events_path.read_text(encoding="utf-8").splitlines()) == lines_before
