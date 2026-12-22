"""Tests for v1.6.1 Track 1A: Bundled Augment Short Mechanics & Audited Augment Axes."""

from __future__ import annotations

import json
from pathlib import Path

from hex_helper.data.augment_combos import VALID_MECHANIC_AXES, get_augment_combo_db
from hex_helper.data.augment_mechanics import (
    BUNDLED_MECHANICS_PATH,
    get_augment_short_mechanic,
    get_augment_short_mechanics_map,
)
from hex_helper.data.provider import AugmentInfo, DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.scoring.augment_combo import _NAME_AXIS_KEYWORDS, evaluate_picker_combos, infer_augment_axes

REPO_ROOT = Path(__file__).resolve().parents[1]
AUGMENTS_SEED_PATH = REPO_ROOT / "build" / "bundled_seed" / "datasets" / "16.23" / "normal" / "augments.json"
COMBOS_JSON_PATH = REPO_ROOT / "src" / "hex_helper" / "assets" / "augment_combos.json"

_FORBIDDEN_FILLER = ("强力海克斯", "推荐选取", "必拿", "神卡", "版本答案")


def test_all_237_short_mechanics_present_valid_and_zero_filler() -> None:
    assert BUNDLED_MECHANICS_PATH.is_file()
    raw = json.loads(BUNDLED_MECHANICS_PATH.read_text(encoding="utf-8"))
    assert raw["schema_version"] == "1.0"
    assert raw["patch"] == "26.24"
    assert "CommunityDragon" in raw["source"]

    augs = json.loads(AUGMENTS_SEED_PATH.read_text(encoding="utf-8"))
    assert len(augs) == 237

    mmap = get_augment_short_mechanics_map()
    assert len(mmap) == 238
    assert set(augs.keys()).issubset(set(mmap.keys()))
    assert set(mmap.keys()) - set(augs.keys()) == {"2134"}
    assert get_augment_short_mechanics_map.cache_info().maxsize == 1

    for aid, text in mmap.items():
        nm = augs.get(aid, {}).get("name", aid)
        assert isinstance(text, str) and text.strip() == text and text
        assert 4 <= len(text) <= 20, f"{aid} ({nm}) length {len(text)}: {text!r}"
        assert len(text) <= 18, f"{aid} ({nm}) exceeds 18 chars ({len(text)}): {text!r}"
        for filler in _FORBIDDEN_FILLER:
            assert filler not in text, f"{aid} contains filler {filler!r}: {text!r}"

    assert "召唤师技" in mmap["2134"] and "急速加导弹" in mmap["2134"]
    assert "槽位急速" in mmap["3060"] and "极速" not in mmap["2134"] and "极速" not in mmap["3060"]
    assert "固定/额外AD" in mmap["3018"]
    assert "15%" in mmap["2143"]

    # Required authoritative entries
    assert "耗蓝获1.5s自保盾" in mmap["3051"]
    assert "血破50%击退并群奶" in mmap["3039"]
    assert "普攻技能叠层魔伤回血" in mmap["3116"]
    assert "强化攻击/技能范围增伤" in mmap["2111"]
    assert "友我" not in mmap["1301"]
    assert mmap["1301"] == "周期落星护体让己方短暂无敌"
    assert mmap["3078"].count("加速") == 0
    assert mmap["3078"] == "放技能后下次普攻附魔伤并获移速"


def test_get_augment_short_mechanic_truncation_and_missing_ids() -> None:
    assert get_augment_short_mechanic("3051") == get_augment_short_mechanics_map()["3051"]
    assert get_augment_short_mechanic(3051) == get_augment_short_mechanics_map()["3051"]
    assert get_augment_short_mechanic("999999") == ""
    assert get_augment_short_mechanic("") == ""
    assert get_augment_short_mechanic("3051", max_len=0) == ""
    assert get_augment_short_mechanic("3051", max_len=-3) == ""

    trunc = get_augment_short_mechanic("2111", max_len=5)
    assert 1 <= len(trunc) <= 5
    assert "..." not in trunc
    assert not trunc.endswith("/")
    assert get_augment_short_mechanics_map()["2111"].startswith(trunc)


def test_audited_augment_axes_and_name_fallback_cleanup(tmp_path: Path) -> None:
    augs = json.loads(AUGMENTS_SEED_PATH.read_text(encoding="utf-8"))
    combos_raw = json.loads(COMBOS_JSON_PATH.read_text(encoding="utf-8"))
    axes_map = combos_raw["augment_axes"]
    assert set(augs.keys()).issubset(set(axes_map.keys()))
    assert set(axes_map.keys()) - set(augs.keys()) == {"2134"}
    assert axes_map["2134"] == ["HASTE_LOOP", "MOBILITY_DASH"]
    for aid, axes in axes_map.items():
        assert isinstance(axes, list) and len(axes) >= 1, f"{aid} missing axes"
        for ax in axes:
            assert ax in VALID_MECHANIC_AXES, f"{aid} invalid axis {ax!r}"

    # Key required cleanups
    assert axes_map["3039"] == ["UTILITY_SUSTAIN"]
    assert "SHIELD_HEAL" not in axes_map["3039"]
    assert axes_map["3051"] == ["UTILITY_SUSTAIN"]
    assert "SHIELD_HEAL" not in axes_map["3051"]
    assert axes_map["3116"] == ["AUTO_ONHIT", "AP_SPELL"]
    assert "MOBILITY_DASH" not in axes_map["3116"]

    # Spot-check other audited axis fixes
    assert axes_map["3048"] == ["AD_ATTACK", "AUTO_ONHIT"]
    assert axes_map["3049"] == ["TANK_HP"]
    assert axes_map["3060"] == ["AP_SPELL", "AD_ATTACK"]
    assert axes_map["3085"] == ["AD_ATTACK", "AUTO_ONHIT"]
    assert axes_map["3172"] == ["HASTE_LOOP"]
    assert axes_map["3173"] == ["ULT_CYCLE", "HASTE_LOOP"]
    assert axes_map["2103"] == ["AP_SPELL", "AD_ATTACK"]
    assert axes_map["2127"] == ["GAMBLE_HIGHROLL"]
    assert axes_map["2132"] == ["AP_SPELL", "UTILITY_SUSTAIN"]
    assert axes_map["1068"] == ["HASTE_LOOP"]
    assert axes_map["1388"] == ["HASTE_LOOP"]
    assert axes_map["1138"] == ["UTILITY_SUSTAIN"]
    assert "SHIELD_HEAL" not in axes_map["1018"]
    assert "SHIELD_HEAL" not in axes_map["1020"]
    assert "SHIELD_HEAL" not in axes_map["1180"]
    assert "SHIELD_HEAL" not in axes_map["1332"]
    assert "SHIELD_HEAL" not in axes_map["2043"]
    assert "SHIELD_HEAL" not in axes_map["1314"]

    cdb = get_augment_combo_db()
    assert cdb.get_axes("1068") == ("HASTE_LOOP",)
    assert cdb.get_axes("1388") == ("HASTE_LOOP",)
    assert cdb.get_axes("1138") == ("UTILITY_SUSTAIN",)
    assert cdb.get_axes("3039") == ("UTILITY_SUSTAIN",)
    assert cdb.get_axes("3051") == ("UTILITY_SUSTAIN",)
    assert cdb.get_axes("3116") == ("AUTO_ONHIT", "AP_SPELL")

    # _NAME_AXIS_KEYWORDS / fallback on synthetic unknown IDs must NOT classify 蓝色屏障 / 拯救 as SHIELD_HEAL
    shield_heal_kws = next(kws for kws, ax in _NAME_AXIS_KEYWORDS if ax == "SHIELD_HEAL")
    assert "屏障" not in shield_heal_kws
    assert "拯救" not in shield_heal_kws

    store = DataStore(StaticAssetsManager(tmp_path))
    store._augments["999001"] = AugmentInfo("999001", "蓝色屏障", "silver")
    store._augments["999002"] = AugmentInfo("999002", "拯救", "gold")
    assert "SHIELD_HEAL" not in infer_augment_axes(store, "999001")
    assert "SHIELD_HEAL" not in infer_augment_axes(store, "999002")


def _load_bundled_1623_store() -> DataStore:
    seed_dir = REPO_ROOT / "build" / "bundled_seed"
    static = StaticAssetsManager(seed_dir, fetcher=lambda u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor(
            patch="16.23",
            mode="normal",
            mode_label="常规",
            path="patches/16.23/normal",
            snapshot_at="bundled_seed",
            bands=True,
        ),
        seed_dir / "datasets" / "16.23" / "normal",
    )
    return store


def test_universal_haste_and_omnivamp_no_false_conflict_on_picker() -> None:
    store = _load_bundled_1623_store()
    haste_offers = [
        (0, store.get_augment("1068")),
        (1, store.get_augment("1388")),
    ]
    # AD champions (Ezreal 81, Riven 92, Aatrox 266) and TANK champion (Leona 89)
    for hid, owned_items in (("81", ("3078",)), ("92", ("6692",)), ("266", ("6692",)), ("89", ("3084",))):
        verdict = evaluate_picker_combos(store, hid, (), owned_items, haste_offers, round_index=2)
        for card in verdict.cards:
            assert card.verdict != "conflict", f"False conflict for hero {hid} on {card.augment_id}: {card}"
            assert card.combo_delta >= 0.0, f"Unexpected negative delta for hero {hid} on {card.augment_id}: {card}"

    # AP champion (Lux 99) offered universal omnivamp 1138 (渴血)
    ap_verdict = evaluate_picker_combos(
        store,
        "99",
        (),
        ("6655",),
        [(0, store.get_augment("1138"))],
        round_index=2,
    )
    assert ap_verdict.cards[0].verdict != "conflict", f"False conflict for Lux 99 on 1138: {ap_verdict.cards[0]}"
    assert ap_verdict.cards[0].combo_delta >= 0.0
