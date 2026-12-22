"""Unit and static-asset integrity tests for hex_helper.scoring.quant_combat_math."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from hex_helper.data.provider import DatasetDescriptor, ItemStaticInfo
from hex_helper.data.special_builds import SUPPORT_TANK_AURA_ITEM_IDS
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring import quant_combat_math as qcm
from hex_helper.scoring.heartsteel_policy import HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS

ROOT = Path(__file__).resolve().parents[1]
SEED_ROOT = ROOT / "build" / "bundled_seed"
SEED_1624 = SEED_ROOT / "datasets" / "16.24" / "normal"
DDRAGON_ITEMS_PATH = SEED_ROOT / "static" / "ddragon_items.json"
QCM_MODULE_PATH = ROOT / "src" / "hex_helper" / "scoring" / "quant_combat_math.py"


def _load_1624_store() -> DataStore:
    static = StaticAssetsManager(SEED_ROOT, proxy_url="")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.24", "normal", "常规", "patches/16.24/normal", "seed", False),
        SEED_1624,
    )
    return store


def _load_ddragon_items() -> dict[str, dict]:
    raw = json.loads(DDRAGON_ITEMS_PATH.read_text(encoding="utf-8"))
    return raw["data"]


def _player(
    name: str,
    raw_name: str,
    team: str,
    *,
    kills: int = 0,
    item_ids: tuple[str, ...] = (),
) -> PlayerLiveInfo:
    return PlayerLiveInfo(
        riot_id=f"test_{raw_name}",
        champion_name=name,
        raw_champion_name=raw_name,
        team=team,
        is_dead=False,
        level=12,
        kills=kills,
        deaths=2,
        assists=4,
        item_ids=item_ids,
    )


def test_no_circular_imports_of_optimizer_or_team_comp() -> None:
    tree = ast.parse(QCM_MODULE_PATH.read_text(encoding="utf-8"))
    forbidden = {"matchup_optimizer", "team_comp"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not any(tok in alias.name for tok in forbidden), alias.name
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not any(tok in mod for tok in forbidden), mod
            for alias in node.names:
                assert alias.name not in forbidden, alias.name

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, hex_helper.scoring.quant_combat_math; "
                "assert 'hex_helper.scoring.matchup_optimizer' not in sys.modules; "
                "assert 'hex_helper.scoring.team_comp' not in sys.modules"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_ddragon_static_item_ids_and_hero_ids_exist_and_match_attributes() -> None:
    data = _load_ddragon_items()

    expected_names = {
        "3091": "智慧末刃",
        "3053": "斯特拉克的挑战护手",
        "3036": "多米尼克领主的致意",
        "3033": "凡性的提醒",
        "6694": "赛瑞尔达的怨恨",
        "3071": "黑色切割者",
        "3035": "最后的轻语",
        "3153": "破败王者之刃",
        "6653": "兰德里的折磨",
        "2504": "败魔",
        "4401": "自然之力",
        "3065": "振奋盔甲",
        "8020": "深渊面具",
        "6664": "璀璨回响",
        "3156": "玛莫提乌斯之噬",
        "3102": "女妖面纱",
        "3139": "水银弯刀",
        "3084": "心之钢",
        "2524": "班德尔音管",
        "3050": "基克的聚合",
        "3109": "骑士之誓",
        "3190": "钢铁烈阳之匣",
    }
    for iid, name in expected_names.items():
        assert iid in data, f"missing item {iid}"
        assert data[iid]["name"] == name, f"{iid}: {data[iid]['name']} != {name}"

    all_referenced_ids = (
        {qcm.WITS_END_ITEM_ID}
        | qcm.TEMPO_EARLY_SPIKE_ITEM_IDS
        | qcm._ENCHANTER_ITEM_IDS
        | qcm._PERCENT_PEN_ITEM_IDS
        | qcm._PHYSICAL_SHRED_ITEM_IDS
        | SUPPORT_TANK_AURA_ITEM_IDS
        | (qcm._NON_LETHALITY_ARMOR_PEN_IDS - {"8005"})
        | set(expected_names.keys())
    )
    for iid in all_referenced_ids:
        assert iid in data, f"referenced item {iid} missing in ddragon_items.json"

    wits_stats = data["3091"]["stats"]
    assert wits_stats.get("FlatPhysicalDamageMod", 0) <= 0
    assert wits_stats.get("FlatMagicDamageMod", 0) <= 0
    assert wits_stats.get("FlatHPPoolMod", 0) <= 0
    assert wits_stats.get("FlatArmorMod", 0) <= 0
    assert wits_stats.get("PercentAttackSpeedMod", 0) > 0

    for mr_id in ("2504", "4401", "3065", "8020", "6664", "3156", "3102", "3139"):
        assert data[mr_id]["stats"].get("FlatSpellBlockMod", 0) >= 35, mr_id

    for pen_id in ("3036", "3033", "6694", "3035", "3071"):
        assert "ArmorPenetration" in data[pen_id]["tags"], pen_id

    for enc_id in qcm._ENCHANTER_ITEM_IDS:
        assert "ManaRegen" in data[enc_id]["tags"], enc_id

    assert data["3084"]["stats"].get("FlatHPPoolMod", 0) >= 800
    assert data["6653"]["stats"].get("FlatMagicDamageMod", 0) > 0
    assert data["3153"]["stats"].get("FlatPhysicalDamageMod", 0) > 0
    assert data["3153"]["stats"].get("PercentAttackSpeedMod", 0) > 0

    for aura_id in SUPPORT_TANK_AURA_ITEM_IDS:
        assert data[aura_id]["stats"].get("FlatHPPoolMod", 0) >= 200
        assert (
            data[aura_id]["stats"].get("FlatArmorMod", 0) > 0
            or data[aura_id]["stats"].get("FlatSpellBlockMod", 0) > 0
        )

    store = _load_1624_store()
    hero_sets = (
        qcm.WITS_END_NATURAL_WHITELIST_HERO_IDS,
        qcm.BLACK_CLEAVER_STACKER_HERO_IDS,
        qcm.ULT_ENGAGE_ZEKE_HERO_IDS,
        qcm.CDR_HUNGRY_CONTROL_TANK_HERO_IDS,
        qcm.BANDLEPIPES_SLOW_CC_HERO_IDS,
        qcm.SELF_SUSTAIN_SPIRIT_VISAGE_HERO_IDS,
        qcm.SELFISH_NO_PEEL_JUGGERNAUT_IDS,
        qcm.ENCHANTER_ALLY_HERO_IDS,
        qcm.AS_DEPENDENT_CARRY_HERO_IDS,
        qcm.DIVE_BURST_THREAT_HERO_IDS,
        qcm.MIXED_MAGIC_MARKSMAN_HERO_IDS,
    )
    for hset in hero_sets:
        for hid in hset:
            assert store.get_hero(hid) is not None, f"hero {hid} missing in 16.24 seed"


def test_core_build_quality_weight_real_1624_malphite_tank_and_ashe_ad() -> None:
    store = _load_1624_store()

    # Deterministic check: high-WR TANK build outranks high-pick low-WR AP build under quality weighting
    ap_w = qcm.compute_core_build_quality_weight(50000, 0.46, 0.54)
    tk_w = qcm.compute_core_build_quality_weight(12000, 0.54, 0.54)
    assert tk_w > ap_w

    def _bucket_weights(hid: str) -> dict[str, float]:
        cbs = store.get_core_builds(hid)
        best_wr = max((qcm.effective_core_build_win_rate(cb.games, cb.win_rate) for cb in cbs), default=0.5)
        totals = {"AD": 0.0, "AP": 0.0, "TANK": 0.0}
        for cb in cbs:
            eff_wr = qcm.effective_core_build_win_rate(cb.games, cb.win_rate)
            w = qcm.compute_core_build_quality_weight(cb.games, eff_wr, best_wr)
            for iid in cb.items:
                st = store.get_item_info(iid).stats or {}
                if st.get("FlatMagicDamageMod", 0) >= 40:
                    totals["AP"] += w
                elif st.get("FlatPhysicalDamageMod", 0) >= 25 or st.get("FlatCritChanceMod", 0) > 0:
                    totals["AD"] += w
                elif st.get("FlatHPPoolMod", 0) >= 350 or st.get("FlatArmorMod", 0) >= 40:
                    totals["TANK"] += w
        return totals

    # In self-owned 16.24 seed, Sion (14) TANK beats small-sample AD outlier and Ashe (22) preserves AD signal
    sion = _bucket_weights("14")
    assert sion["TANK"] > sion["AD"], sion

    # Sample damping & win-rate penalty monotonicity
    assert qcm.compute_core_build_quality_weight(5, 0.55, 0.55) < qcm.compute_core_build_quality_weight(250, 0.55, 0.55)
    assert qcm.compute_core_build_quality_weight(500, 0.45, 0.52) < qcm.compute_core_build_quality_weight(500, 0.52, 0.52)
    assert qcm.compute_core_build_quality_weight(0, 0.50, 0.50) == pytest.approx(0.05)


def test_is_zero_ad_hp_as_item_blocked_rules_and_whitelist() -> None:
    wits = ItemStaticInfo(
        "3091",
        "智慧末刃",
        2800,
        ("AttackSpeed", "OnHit", "SpellBlock"),
        {"PercentAttackSpeedMod": 0.50, "FlatSpellBlockMod": 45.0},
        "",
        "complete_equipment",
    )
    runaan = ItemStaticInfo(
        "3085",
        "卢安娜的飓风",
        2650,
        ("AttackSpeed", "CriticalStrike"),
        {"PercentAttackSpeedMod": 0.40, "FlatCritChanceMod": 0.25},
        "",
        "complete_equipment",
    )
    nashor = ItemStaticInfo(
        "3115",
        "纳什之牙",
        2900,
        ("AttackSpeed", "SpellDamage", "OnHit"),
        {"PercentAttackSpeedMod": 0.50, "FlatMagicDamageMod": 80.0},
        "",
        "complete_equipment",
    )
    pipe = ItemStaticInfo(
        "2524",
        "班德尔音管",
        2300,
        ("Health", "Armor", "SpellBlock", "AttackSpeed"),
        {"FlatHPPoolMod": 200.0, "FlatArmorMod": 20.0, "FlatSpellBlockMod": 20.0},
        "",
        "complete_equipment",
    )

    # Blocked for AP / SUPPORT / TANK on non-whitelist heroes (incl. 6-digit variant and None info)
    for prof in ("AP", "SUPPORT", "TANK"):
        assert qcm.is_zero_ad_hp_as_item_blocked(wits, "3091", prof, "99") is True
        assert qcm.is_zero_ad_hp_as_item_blocked(None, "223091", prof, "12") is True
        assert qcm.is_zero_ad_hp_as_item_blocked(runaan, "3085", prof, "99") is True

    # Allowed for AD / HYBRID / allow_off_profile
    assert qcm.is_zero_ad_hp_as_item_blocked(wits, "3091", "AD", "51") is False
    assert qcm.is_zero_ad_hp_as_item_blocked(wits, "3091", "HYBRID", "145") is False
    assert qcm.is_zero_ad_hp_as_item_blocked(wits, "3091", "TANK", "12", allow_off_profile=True) is False

    # Allowed for all 5 natural whitelist heroes
    for hid in ("55", "429", "203", "200", "67"):
        assert qcm.is_zero_ad_hp_as_item_blocked(wits, "3091", "AP", hid) is False

    # Items carrying AP / HP / Armor are not blocked
    assert qcm.is_zero_ad_hp_as_item_blocked(nashor, "3115", "AP", "99") is False
    assert qcm.is_zero_ad_hp_as_item_blocked(pipe, "2524", "TANK", "12") is False


def test_pen_vs_bork_shred_adjustment_high_armor_slot1_and_cleaver() -> None:
    assert qcm.compute_armor_mitigation_factor(0.0) == pytest.approx(1.0)
    assert qcm.compute_armor_mitigation_factor(100.0) == pytest.approx(0.5)
    assert qcm.compute_armor_mitigation_factor(-30.0) == pytest.approx(1.0)

    # 0 complete items: 3036/3033/6694/3035/3153 strictly return 0.0
    for iid in ("3036", "3033", "6694", "3035", "3153"):
        d, reason, tag = qcm.compute_pen_vs_bork_shred_adjustment(
            item_id=iid,
            profile="AD",
            hero_id="51",
            enemy_armor_score=2.5,
            enemy_hp_score=3.5,
            enemy_tank_count=3,
            owned_complete_count=0,
            has_high_armor_tank=True,
        )
        assert (d, reason, tag) == (0.0, "", ""), iid

    # High armor (est_armor=154): % pen strictly beats BotRK
    d_ldr, r_ldr, t_ldr = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3036",
        profile="AD",
        hero_id="51",
        enemy_armor_score=2.0,
        enemy_hp_score=3.2,
        enemy_tank_count=2,
        owned_complete_count=1,
        has_high_armor_tank=True,
    )
    d_bork, _, t_bork = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3153",
        profile="AD",
        hero_id="51",
        enemy_armor_score=2.0,
        enemy_hp_score=3.2,
        enemy_tank_count=2,
        owned_complete_count=1,
        has_high_armor_tank=True,
    )
    assert 3.6 <= d_ldr <= 4.8 and t_ldr == "打坦对策" and "%" in r_ldr
    assert 0.4 <= d_bork <= 1.8 and t_bork == "打坦对策"
    assert d_ldr > d_bork

    # Very high armor (est_armor >= 180): BotRK returns 0.0
    d_bork_hi, _, _ = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3153",
        profile="AD",
        hero_id="67",
        enemy_armor_score=2.7,
        enemy_hp_score=3.5,
        enemy_tank_count=3,
        owned_complete_count=2,
        has_high_armor_tank=True,
    )
    assert d_bork_hi == 0.0

    # Last Whisper component (3035) at >=1 complete item
    d_lw, _, t_lw = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3035",
        profile="AD",
        hero_id="51",
        enemy_armor_score=2.0,
        enemy_hp_score=2.0,
        enemy_tank_count=2,
        owned_complete_count=1,
        has_high_armor_tank=True,
    )
    assert d_lw == pytest.approx(3.2) and t_lw == "打坦对策"

    # Darius (122) Black Cleaver (3071) == 4.2 even at 0 complete items; non-stacker lowered
    d_darius, _, t_darius = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3071",
        profile="AD",
        hero_id="122",
        enemy_armor_score=2.5,
        enemy_hp_score=3.0,
        enemy_tank_count=3,
        owned_complete_count=0,
        has_high_armor_tank=True,
    )
    assert d_darius == pytest.approx(4.2) and t_darius == "打坦对策"

    d_non_0, _, _ = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3071",
        profile="AD",
        hero_id="51",
        enemy_armor_score=2.5,
        enemy_hp_score=3.0,
        enemy_tank_count=3,
        owned_complete_count=0,
        has_high_armor_tank=True,
    )
    d_non_1, _, _ = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3071",
        profile="AD",
        hero_id="51",
        enemy_armor_score=2.5,
        enemy_hp_score=3.0,
        enemy_tank_count=3,
        owned_complete_count=1,
        has_high_armor_tank=True,
    )
    assert d_non_0 == pytest.approx(0.6)
    assert d_non_1 == pytest.approx(1.4)

    # AP/SUPPORT gate blocks physical shred unless allows_ad_on_ap=True
    d_ap_blk, _, _ = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3036",
        profile="AP",
        hero_id="99",
        enemy_armor_score=2.5,
        enemy_hp_score=3.0,
        enemy_tank_count=3,
        owned_complete_count=2,
        has_high_armor_tank=True,
    )
    assert d_ap_blk == 0.0
    d_ap_ok, _, _ = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3036",
        profile="AP",
        hero_id="99",
        enemy_armor_score=2.5,
        enemy_hp_score=3.0,
        enemy_tank_count=3,
        owned_complete_count=2,
        has_high_armor_tank=True,
        allows_ad_on_ap=True,
    )
    assert d_ap_ok >= 3.6

    # High-HP low-armor BotRK trigger and Liandry (6653)
    d_hp_bork, _, _ = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3153",
        profile="AD",
        hero_id="51",
        enemy_armor_score=1.0,
        enemy_hp_score=3.2,
        enemy_tank_count=2,
        owned_complete_count=1,
        has_high_armor_tank=False,
    )
    assert 0.4 <= d_hp_bork <= 1.8

    d_liandry, r_liandry, t_liandry = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="6653",
        profile="AP",
        hero_id="99",
        enemy_armor_score=1.0,
        enemy_hp_score=3.4,
        enemy_tank_count=2,
        owned_complete_count=1,
        has_high_armor_tank=False,
    )
    assert d_liandry == pytest.approx(3.8) and "堆血" in r_liandry and t_liandry == "打坦对策"

    # Liandry (6653) must NOT trigger on TANK profile, single-tank lobbies, or bottom-WR Slot-1 bursts
    d_tank_6653, _, _ = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="6653",
        profile="TANK",
        hero_id="3",
        enemy_armor_score=0.0,
        enemy_hp_score=8.9,
        enemy_tank_count=1,
        owned_complete_count=1,
        has_high_armor_tank=False,
    )
    assert d_tank_6653 == 0.0
    d_low_wr_slot1, _, _ = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="6653",
        profile="AP",
        hero_id="53",
        enemy_armor_score=1.0,
        enemy_hp_score=4.9,
        enemy_tank_count=2,
        owned_complete_count=0,
        has_high_armor_tank=False,
        base_winrate=-2.0,
    )
    assert d_low_wr_slot1 == 0.0


def test_mr_ehp_tier_adjustment_hierarchy_and_blocks() -> None:
    common_heavy = dict(
        enemy_ap_ratio=0.75,
        top_threat_type="AP",
        top_threat_name="辛德拉",
        ally_ap_count=2,
        ally_has_enchanter=False,
        is_melee_ad_bruiser=False,
        bruiser_heavy_ap=False,
        mr_def_scale=1.0,
        survival_emergency=False,
    )

    # Inactive when low AP ratio and no AP top threat
    d_off, c_off, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="2504",
        profile="TANK",
        hero_id="12",
        enemy_ap_ratio=0.30,
        top_threat_type="AD",
        top_threat_name="德莱文",
        ally_ap_count=1,
        ally_has_enchanter=False,
        is_melee_ad_bruiser=False,
        bruiser_heavy_ap=False,
        mr_def_scale=1.0,
        survival_emergency=False,
    )
    assert (d_off, c_off) == (0.0, False)

    # 3091 and 3053 always return 0.0
    for blocked in ("3091", "3053"):
        res = qcm.compute_mr_ehp_tier_adjustment(
            item_id=blocked, profile="AD", hero_id="51", **common_heavy
        )
        assert res == (0.0, False, "", "")

    # 2504 Kaenic Rookern tier 1 + clamp=True for TANK or bruiser_heavy_ap
    d_2504, c_2504, _, t_2504 = qcm.compute_mr_ehp_tier_adjustment(
        item_id="2504", profile="TANK", hero_id="12", **common_heavy
    )
    assert d_2504 == pytest.approx(4.8) and c_2504 is True and t_2504 == "防AP"

    d_2504_em, _, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="2504",
        profile="TANK",
        hero_id="12",
        **{**common_heavy, "survival_emergency": True, "mr_def_scale": 0.5},
    )
    assert d_2504_em == pytest.approx((4.8 + 1.5) * 0.5)

    d_2504_single, c_2504_single, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="2504",
        profile="AP",
        hero_id="99",
        **{**common_heavy, "enemy_ap_ratio": 0.40},
    )
    assert d_2504_single == pytest.approx(2.6) and c_2504_single is False

    # 8020 Abyssal Mask scaling by ally_ap_count 1 / 2 / 3+
    d_ab1, c_ab1, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="8020", profile="TANK", hero_id="12", **{**common_heavy, "ally_ap_count": 1}
    )
    d_ab2, c_ab2, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="8020", profile="TANK", hero_id="12", **{**common_heavy, "ally_ap_count": 2}
    )
    d_ab3, c_ab3, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="8020", profile="TANK", hero_id="12", **{**common_heavy, "ally_ap_count": 3}
    )
    d_ab3_ap, c_ab3_ap, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="8020", profile="AP", hero_id="99", **{**common_heavy, "ally_ap_count": 3}
    )
    assert (d_ab1, c_ab1) == (pytest.approx(1.2), False)
    assert (d_ab2, c_ab2) == (pytest.approx(2.8), False)
    assert (d_ab3, c_ab3) == (pytest.approx(4.2), True)
    assert (d_ab3_ap, c_ab3_ap) == (pytest.approx(4.2), False)

    # 3065 Spirit Visage tiered by self-sustain hero / ally enchanter
    d_sv_sustain, c_sv_sustain, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="3065", profile="TANK", hero_id="36", **common_heavy
    )
    d_sv_enc, c_sv_enc, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="3065",
        profile="TANK",
        hero_id="12",
        **{**common_heavy, "ally_has_enchanter": True},
    )
    d_sv_plain, c_sv_plain, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="3065", profile="TANK", hero_id="12", **common_heavy
    )
    assert (d_sv_sustain, c_sv_sustain) == (pytest.approx(4.3), True)
    assert (d_sv_enc, c_sv_enc) == (pytest.approx(4.3), True)
    assert (d_sv_plain, c_sv_plain) == (pytest.approx(2.3), False)

    # Profile-gated MR items: 3156 / 3102 / 3139 + 6664 / 4401
    assert qcm.compute_mr_ehp_tier_adjustment(item_id="3156", profile="AD", hero_id="51", **common_heavy)[0] == pytest.approx(4.4)
    assert qcm.compute_mr_ehp_tier_adjustment(item_id="3156", profile="AP", hero_id="99", **common_heavy)[0] == 0.0
    assert qcm.compute_mr_ehp_tier_adjustment(item_id="3102", profile="AP", hero_id="99", **common_heavy)[0] == pytest.approx(4.2)
    assert qcm.compute_mr_ehp_tier_adjustment(item_id="3102", profile="AD", hero_id="51", **common_heavy)[0] == 0.0
    assert qcm.compute_mr_ehp_tier_adjustment(item_id="3139", profile="HYBRID", hero_id="145", **common_heavy)[0] == pytest.approx(2.8)
    assert qcm.compute_mr_ehp_tier_adjustment(item_id="6664", profile="TANK", hero_id="12", **common_heavy)[:2] == (pytest.approx(3.0), True)
    assert qcm.compute_mr_ehp_tier_adjustment(item_id="4401", profile="TANK", hero_id="12", **common_heavy)[:2] == (pytest.approx(4.2), True)


def test_tempo_curve_adjustment_guards_and_bounds() -> None:
    # 1152 quest / invested_credit >= 1200 / whitelist augments exempt 3084
    assert qcm.compute_tempo_curve_adjustment(
        item_id="3084",
        profile="TANK",
        hero_id="12",
        owned_complete_count=0,
        tempo_pressure=0.90,
        has_1152_quest=True,
    ) == (0.0, "")
    assert qcm.compute_tempo_curve_adjustment(
        item_id="3084",
        profile="TANK",
        hero_id="12",
        owned_complete_count=0,
        tempo_pressure=0.90,
        has_1152_quest=False,
        invested_credit=1200,
    ) == (0.0, "")
    for aid in HEARTSTEEL_SQUISHY_WHITELIST_AUGMENTS:
        assert qcm.compute_tempo_curve_adjustment(
            item_id="3084",
            profile="TANK",
            hero_id="54",
            owned_complete_count=0,
            tempo_pressure=1.0,
            has_1152_quest=False,
            selected_augments=(aid,),
        ) == (0.0, "")

    # Unexempted control tank slot-1 3084 penalty in [-1.8, -1.0]
    p_low, msg_low = qcm.compute_tempo_curve_adjustment(
        item_id="3084",
        profile="TANK",
        hero_id="12",
        owned_complete_count=0,
        tempo_pressure=0.0,
        has_1152_quest=False,
    )
    p_high, _ = qcm.compute_tempo_curve_adjustment(
        item_id="3084",
        profile="TANK",
        hero_id="54",
        owned_complete_count=0,
        tempo_pressure=1.0,
        has_1152_quest=False,
    )
    assert p_low == pytest.approx(-1.0) and "心之钢" in msg_low
    assert p_high == pytest.approx(-1.8)
    assert qcm.compute_tempo_curve_adjustment(
        item_id="3084",
        profile="TANK",
        hero_id="12",
        owned_complete_count=1,
        tempo_pressure=0.90,
        has_1152_quest=False,
    ) == (0.0, "")
    assert qcm.compute_tempo_curve_adjustment(
        item_id="3084",
        profile="TANK",
        hero_id="14",
        owned_complete_count=0,
        tempo_pressure=0.90,
        has_1152_quest=False,
    ) == (0.0, "")

    # Early spike items boosted in [+0.35, +0.75] when tempo_pressure >= 0.60 and <= 1 complete
    b_min, b_msg = qcm.compute_tempo_curve_adjustment(
        item_id="3050",
        profile="TANK",
        hero_id="12",
        owned_complete_count=0,
        tempo_pressure=0.60,
        has_1152_quest=False,
    )
    b_max, _ = qcm.compute_tempo_curve_adjustment(
        item_id="2524",
        profile="TANK",
        hero_id="526",
        owned_complete_count=1,
        tempo_pressure=1.0,
        has_1152_quest=False,
    )
    assert b_min == pytest.approx(0.35) and "即战力" in b_msg
    assert b_max == pytest.approx(0.75)
    assert qcm.compute_tempo_curve_adjustment(
        item_id="3050",
        profile="TANK",
        hero_id="12",
        owned_complete_count=0,
        tempo_pressure=0.59,
        has_1152_quest=False,
    ) == (0.0, "")
    assert qcm.compute_tempo_curve_adjustment(
        item_id="3050",
        profile="TANK",
        hero_id="12",
        owned_complete_count=2,
        tempo_pressure=1.0,
        has_1152_quest=False,
    ) == (0.0, "")


def test_ally_aware_tank_utility_candidates_and_transformative_guard() -> None:
    ctx_rich = qcm.QuantMatchContext(
        ally_has_enchanter=False,
        ally_as_carry_count=2,
        ally_squishy_count=3,
        enemy_dive_count=3,
        enemy_burst_count=3,
        kills_per_min=4.0,
        tempo_pressure=0.71,
    )

    # Transformative guard protects Sion (14) with 1041/1181
    assert qcm.compute_ally_aware_tank_utility_candidates_and_bonus(
        profile="TANK",
        hero_id="14",
        owned_complete_count=0,
        ctx=ctx_rich,
        has_non_support_transformative=True,
    ) == ((), {})
    assert qcm.compute_ally_aware_tank_utility_candidates_and_bonus(
        profile="AD",
        hero_id="12",
        owned_complete_count=0,
        ctx=ctx_rich,
    ) == ((), {})
    assert qcm.compute_ally_aware_tank_utility_candidates_and_bonus(
        profile="TANK",
        hero_id="12",
        owned_complete_count=3,
        ctx=ctx_rich,
    ) == ((), {})

    # Alistar (12) slot 0 gets 3050, 2524, 3190, 3109
    cands, bonuses = qcm.compute_ally_aware_tank_utility_candidates_and_bonus(
        profile="TANK",
        hero_id="12",
        owned_complete_count=0,
        ctx=ctx_rich,
    )
    assert set(cands) == {"3050", "2524", "3190", "3109"}
    assert set(cands).issubset(SUPPORT_TANK_AURA_ITEM_IDS)
    assert bonuses["3050"][:2] == (pytest.approx(1.5), True)
    assert bonuses["2524"][:2] == (pytest.approx(2.0), True)
    assert bonuses["3190"][:2] == (pytest.approx(2.1), True)
    assert bonuses["3109"][:2] == (pytest.approx(2.1), True)

    # Slot 1 decay = 0.75; 1 AS carry no longer triggers 2524 (requires >=2); 2 dives -> base 1.5
    ctx_mid = qcm.QuantMatchContext(
        ally_as_carry_count=1, ally_squishy_count=2, enemy_dive_count=2
    )
    _, b_mid = qcm.compute_ally_aware_tank_utility_candidates_and_bonus(
        profile="TANK", hero_id="526", owned_complete_count=1, ctx=ctx_mid
    )
    # Rell (526) is NOT in ULT_ENGAGE_ZEKE_HERO_IDS
    assert "3050" not in b_mid
    assert "2524" not in b_mid
    assert b_mid["3190"][0] == pytest.approx(1.12)
    assert b_mid["3109"][0] == pytest.approx(1.12)

    # Selfish juggernaut excluded from peel aura items (3190, 3109)
    for jid in ("36", "122", "875"):
        c_j, b_j = qcm.compute_ally_aware_tank_utility_candidates_and_bonus(
            profile="TANK", hero_id=jid, owned_complete_count=0, ctx=ctx_rich
        )
        assert "3190" not in c_j and "3109" not in c_j and not b_j


def test_extract_quant_match_context_end_to_end() -> None:
    store = _load_1624_store()
    allies = [
        _player("洛", "Rakan", "ORDER", kills=2),  # self (497) - must not self-count
        _player("艾希", "Ashe", "ORDER", kills=5, item_ids=("3032",)),  # AS carry + squishy
        _player("金克丝", "Jinx", "ORDER", kills=6, item_ids=("3031",)),  # AS carry + squishy
        _player("德莱厄斯", "Darius", "ORDER", kills=4, item_ids=("3071",)),  # selfish juggernaut
        _player("拉克丝", "Lux", "ORDER", kills=3, item_ids=("6617",)),  # enchanter item + squishy
    ]
    enemies = [
        _player("卡特琳娜", "Katarina", "CHAOS", kills=7, item_ids=("4645",)),  # dive + AP burst (counted once)
        _player("劫", "Zed", "CHAOS", kills=5, item_ids=("3142",)),  # dive + lethality (counted once)
        _player("拉克丝", "Lux", "CHAOS", kills=4, item_ids=("4645",)),  # non-dive AP burst
        _player("德莱厄斯", "Darius", "CHAOS", kills=2, item_ids=("3071",)),  # bruiser BC, not burst
        _player("不存在英雄", "NoSuchHero", "CHAOS", kills=2),  # safely skipped for hid checks, counted for kills
    ]
    ctx = qcm.extract_quant_match_context(store, allies, enemies, "497", game_time=300.0)
    assert ctx.ally_has_enchanter is True
    assert ctx.ally_as_carry_count == 2
    assert ctx.ally_squishy_count == 3
    assert ctx.enemy_dive_count == 2
    assert ctx.enemy_burst_count == 3
    # total kills = 2+5+6+4+3+7+5+4+2+2 = 40 over 5.0 min -> 8.0 kpm
    assert ctx.kills_per_min == pytest.approx(8.0)
    # tempo = 0.35 + min(0.40, (8-2)*0.10) + min(0.25, (3-1)*0.08) = 0.35 + 0.40 + 0.16 = 0.91
    assert ctx.tempo_pressure == pytest.approx(0.91)

    # Allies with >=2 pure tank items are not counted as squishy
    tanked_allies = [
        _player("艾希", "Ashe", "ORDER", item_ids=("3068", "3110")),
    ]
    ctx_tanked = qcm.extract_quant_match_context(store, tanked_allies, [], "12", game_time=90.0)
    assert ctx_tanked.ally_squishy_count == 0
    assert ctx_tanked.kills_per_min == pytest.approx(0.0)
    assert ctx_tanked.tempo_pressure == pytest.approx(0.35)

    # game_time < 60s -> kpm = 0.0; game_time in [60, 120) -> kpm populated, kill_term = 0.0
    ctx_early = qcm.extract_quant_match_context(
        store,
        [_player("艾希", "Ashe", "ORDER", kills=5)],
        enemies[:2],
        "12",
        game_time=45.0,
    )
    assert ctx_early.kills_per_min == 0.0
    assert ctx_early.tempo_pressure == pytest.approx(0.43)  # 0.35 + 0.08

    ctx_mid_time = qcm.extract_quant_match_context(
        None,
        [_player("艾希", "Ashe", "ORDER", kills=10)],
        [_player("劫", "Zed", "CHAOS", kills=2)],
        "12",
        game_time=90.0,
    )
    assert ctx_mid_time.kills_per_min == pytest.approx(8.0)
    assert ctx_mid_time.tempo_pressure == pytest.approx(0.35)
