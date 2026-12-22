"""Unit tests for v1.7.1 W1-2/W1-3 combat math guards in quant_combat_math."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hex_helper.data.provider import ItemStaticInfo
from hex_helper.scoring import quant_combat_math as qcm

ROOT = Path(__file__).resolve().parents[1]
DDRAGON_ITEMS_PATH = ROOT / "build" / "bundled_seed" / "static" / "ddragon_items.json"

_ITEM_CATALOG: dict[str, ItemStaticInfo] = {
    "3116": ItemStaticInfo(
        "3116",
        "瑞莱的冰晶节杖",
        2600,
        ("Health", "SpellDamage", "Slow"),
        {"FlatHPPoolMod": 400.0, "FlatMagicDamageMod": 65.0},
        "",
        "complete_equipment",
    ),
    "6653": ItemStaticInfo(
        "6653",
        "兰德里的折磨",
        3000,
        ("Health", "SpellDamage"),
        {"FlatHPPoolMod": 300.0, "FlatMagicDamageMod": 60.0},
        "",
        "complete_equipment",
    ),
    "6657": ItemStaticInfo(
        "6657",
        "时光之杖",
        2600,
        ("Health", "HealthRegen", "SpellDamage", "Mana", "ManaRegen"),
        {"FlatMPPoolMod": 500.0, "FlatHPPoolMod": 350.0, "FlatMagicDamageMod": 45.0},
        "",
        "complete_equipment",
    ),
    "4629": ItemStaticInfo(
        "4629",
        "星界驱驰",
        3000,
        ("Health", "SpellDamage", "NonbootsMovement", "AbilityHaste"),
        {"FlatHPPoolMod": 350.0, "FlatMagicDamageMod": 70.0, "PercentMovementSpeedMod": 0.04},
        "",
        "complete_equipment",
    ),
    "4633": ItemStaticInfo(
        "4633",
        "裂隙制造者",
        3100,
        ("Health", "SpellDamage", "CooldownReduction", "SpellVamp"),
        {"FlatHPPoolMod": 350.0, "FlatMagicDamageMod": 70.0},
        "",
        "complete_equipment",
    ),
    "3152": ItemStaticInfo(
        "3152",
        "海克斯科技火箭腰带",
        2650,
        ("Health", "SpellDamage", "Active", "CooldownReduction", "NonbootsMovement", "AbilityHaste"),
        {"FlatHPPoolMod": 350.0, "FlatMagicDamageMod": 60.0},
        "",
        "complete_equipment",
    ),
    "3065": ItemStaticInfo(
        "3065",
        "振奋盔甲",
        2700,
        ("Health", "SpellBlock", "HealthRegen", "CooldownReduction", "AbilityHaste"),
        {"FlatSpellBlockMod": 50.0, "FlatHPPoolMod": 400.0},
        "",
        "complete_equipment",
    ),
    "2504": ItemStaticInfo(
        "2504",
        "败魔",
        2900,
        ("Health", "SpellBlock", "HealthRegen"),
        {"FlatSpellBlockMod": 80.0, "FlatHPPoolMod": 400.0},
        "",
        "complete_equipment",
    ),
    "2502": ItemStaticInfo(
        "2502",
        "无终恨意",
        2800,
        ("Health", "Armor", "CooldownReduction", "AbilityHaste"),
        {"FlatHPPoolMod": 400.0, "FlatArmorMod": 50.0},
        "",
        "complete_equipment",
    ),
    "3087": ItemStaticInfo(
        "3087",
        "斯塔缇克电刃",
        3000,
        ("Damage", "AttackSpeed", "SpellDamage", "OnHit", "NonbootsMovement"),
        {
            "FlatMagicDamageMod": 45.0,
            "FlatPhysicalDamageMod": 45.0,
            "PercentAttackSpeedMod": 0.30,
            "PercentMovementSpeedMod": 0.04,
        },
        "",
        "complete_equipment",
    ),
    "4645": ItemStaticInfo(
        "4645",
        "影焰",
        3200,
        ("SpellDamage", "MagicPenetration"),
        {"FlatMagicDamageMod": 110.0},
        "",
        "complete_equipment",
    ),
    "2510": ItemStaticInfo(
        "2510",
        "黄昏与黎明",
        3100,
        ("Health", "AttackSpeed", "SpellDamage", "OnHit", "AbilityHaste"),
        {"FlatHPPoolMod": 300.0, "FlatMagicDamageMod": 60.0, "PercentAttackSpeedMod": 0.20},
        "",
        "complete_equipment",
    ),
    "6672": ItemStaticInfo(
        "6672",
        "海妖杀手",
        3000,
        ("Damage", "AttackSpeed", "OnHit", "NonbootsMovement"),
        {"FlatPhysicalDamageMod": 45.0, "PercentAttackSpeedMod": 0.40, "PercentMovementSpeedMod": 0.04},
        "",
        "complete_equipment",
    ),
    "3031": ItemStaticInfo(
        "3031",
        "无尽之刃",
        3500,
        ("CriticalStrike", "Damage"),
        {"FlatCritChanceMod": 0.25, "FlatPhysicalDamageMod": 75.0},
        "",
        "complete_equipment",
    ),
    "3153": ItemStaticInfo(
        "3153",
        "破败王者之刃",
        3200,
        ("Damage", "AttackSpeed", "LifeSteal", "Slow", "OnHit"),
        {"FlatPhysicalDamageMod": 40.0, "PercentAttackSpeedMod": 0.25, "PercentLifeStealMod": 0.10},
        "",
        "complete_equipment",
    ),
    "3155": ItemStaticInfo(
        "3155",
        "海克斯饮魔刀",
        1300,
        ("Damage", "SpellBlock"),
        {"FlatSpellBlockMod": 25.0, "FlatPhysicalDamageMod": 25.0},
        "",
        "component",
    ),
}


class _StubItemStore:
    def __init__(self, items: dict[str, ItemStaticInfo]) -> None:
        self._items = items

    def get_item_info(self, item_id: str | int) -> ItemStaticInfo:
        iid = str(item_id).strip()
        if iid in self._items:
            return self._items[iid]
        return ItemStaticInfo(iid, f"装备#{iid}", 0, (), {}, "", "")


def test_public_exports_include_v171_w1_helpers() -> None:
    for name in (
        "is_mage_hp_ap_item",
        "classify_hybrid_damage_lean",
        "compute_armor_ehp_decay_factor",
        "compute_mr_ehp_decay_factor",
    ):
        assert name in qcm.__all__
        assert callable(getattr(qcm, name))


def test_is_mage_hp_ap_item_distinguishes_mage_items_from_tanks() -> None:
    assert qcm.is_mage_hp_ap_item(None) is False

    for mage_id in ("3116", "6653", "6657", "4629", "4633", "3152"):
        assert qcm.is_mage_hp_ap_item(_ITEM_CATALOG[mage_id]) is True, mage_id

    for tank_id in ("3065", "2504", "2502"):
        assert qcm.is_mage_hp_ap_item(_ITEM_CATALOG[tank_id]) is False, tank_id

    # Pure AP item without HP, dual-resistance AP item, component, and boots must return False
    assert qcm.is_mage_hp_ap_item(_ITEM_CATALOG["4645"]) is False
    resist_ap = ItemStaticInfo(
        "999001",
        "护甲AP测试装",
        3000,
        ("Health", "SpellDamage", "Armor"),
        {"FlatMagicDamageMod": 60.0, "FlatHPPoolMod": 200.0, "FlatArmorMod": 20.0},
        "",
        "complete_equipment",
    )
    mr_ap = ItemStaticInfo(
        "999002",
        "魔抗AP测试装",
        3000,
        ("Health", "SpellDamage", "SpellBlock"),
        {"FlatMagicDamageMod": 60.0, "FlatHPPoolMod": 200.0, "FlatSpellBlockMod": 30.0},
        "",
        "complete_equipment",
    )
    component_hp_ap = ItemStaticInfo(
        "999003",
        "爆裂魔杖测试件",
        1100,
        ("Health", "SpellDamage"),
        {"FlatMagicDamageMod": 40.0, "FlatHPPoolMod": 150.0},
        "",
        "component",
    )
    boots_hp_ap = ItemStaticInfo(
        "999004",
        "法师靴测试",
        2500,
        ("Boots", "Health", "SpellDamage"),
        {"FlatMagicDamageMod": 50.0, "FlatHPPoolMod": 200.0},
        "",
        "complete_equipment",
    )
    assert qcm.is_mage_hp_ap_item(resist_ap) is False
    assert qcm.is_mage_hp_ap_item(mr_ap) is False
    assert qcm.is_mage_hp_ap_item(component_hp_ap) is False
    assert qcm.is_mage_hp_ap_item(boots_hp_ap) is False

    # Cross-check key catalog stats against bundled DDragon seed when present
    if DDRAGON_ITEMS_PATH.exists():
        dd = json.loads(DDRAGON_ITEMS_PATH.read_text(encoding="utf-8"))["data"]
        for iid in ("3116", "6653", "6657", "4629", "4633", "3152", "3065", "2504", "2502", "3087", "4645", "2510"):
            raw = dd[iid]
            dd_info = ItemStaticInfo(
                iid,
                raw["name"],
                int(raw["gold"]["total"]),
                tuple(raw.get("tags", ())),
                dict(raw.get("stats", {})),
                "",
                "complete_equipment",
            )
            assert qcm.is_mage_hp_ap_item(dd_info) == qcm.is_mage_hp_ap_item(_ITEM_CATALOG[iid]), iid


def test_classify_hybrid_damage_lean_cases() -> None:
    store = _StubItemStore(_ITEM_CATALOG)

    assert qcm.classify_hybrid_damage_lean(None, ("3087", "4645", "2510")) == "MIXED"
    assert qcm.classify_hybrid_damage_lean(store, ()) == "MIXED"
    assert qcm.classify_hybrid_damage_lean(store, ("0", "", "3065")) == "MIXED"

    # Kai'Sa Statikk (3087) + Shadowflame (4645) + Dusk and Dawn (2510) -> AP
    assert qcm.classify_hybrid_damage_lean(store, ("3087", "4645", "2510")) == "AP"
    # 6-digit Mayhem variants and integer IDs normalize cleanly
    assert qcm.classify_hybrid_damage_lean(store, (223087, "224645", 222510)) == "AP"

    # Pure AD build -> AD
    assert qcm.classify_hybrid_damage_lean(store, ("6672", "3031", "3153")) == "AD"
    assert qcm.classify_hybrid_damage_lean(store, ("3087", "6672", "3031")) == "AD"

    # Mixed builds (neither AP>=max(80,1.6*AD) nor AD>=max(60,1.2*AP)) -> MIXED
    assert qcm.classify_hybrid_damage_lean(store, ("3087", "2510", "6672")) == "MIXED"
    assert qcm.classify_hybrid_damage_lean(store, ("4645", "3031")) == "MIXED"
    # Stat-ratio threshold: 155 AP vs 90 AD (155 >= 90*1.6=144) -> AP
    assert qcm.classify_hybrid_damage_lean(store, ("3087", "4645", "6672")) == "AP"
    # Stat-ratio fallback with single pure item
    assert qcm.classify_hybrid_damage_lean(store, ("4645",)) == "AP"
    assert qcm.classify_hybrid_damage_lean(store, ("3031",)) == "AD"
    assert qcm.classify_hybrid_damage_lean(store, ("3087",)) == "MIXED"


def test_pen_vs_bork_shred_adjustment_hybrid_ap_lean_gate() -> None:
    common = dict(
        profile="HYBRID",
        hero_id="145",
        enemy_armor_score=2.5,
        enemy_hp_score=3.2,
        enemy_tank_count=2,
        owned_complete_count=2,
        has_high_armor_tank=True,
    )

    for iid in ("3033", "3036", "6694", "3071", "3035", "3153"):
        assert qcm.compute_pen_vs_bork_shred_adjustment(
            item_id=iid, owned_item_lean="AP", **common
        ) == (0.0, "", ""), iid
        assert qcm.compute_pen_vs_bork_shred_adjustment(
            item_id=iid, owned_item_lean=" ap ", **common
        ) == (0.0, "", ""), iid

    # AD / MIXED / default empty lean keep normal physical shred adjustment
    for lean in ("", "AD", "MIXED"):
        d_3033, _, tag_3033 = qcm.compute_pen_vs_bork_shred_adjustment(
            item_id="3033", owned_item_lean=lean, **common
        )
        d_3036, _, tag_3036 = qcm.compute_pen_vs_bork_shred_adjustment(
            item_id="3036", owned_item_lean=lean, **common
        )
        assert d_3033 >= 3.6 and tag_3033 == "打坦对策", lean
        assert d_3036 >= 3.6 and tag_3036 == "打坦对策", lean

    # Explicit allows_ad_on_ap overrides lean gate
    d_override, _, _ = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="3036", owned_item_lean="AP", allows_ad_on_ap=True, **common
    )
    assert d_override >= 3.6

    # Magic burn (6653) remains allowed for AP-leaning HYBRID
    d_liandry, _, tag_liandry = qcm.compute_pen_vs_bork_shred_adjustment(
        item_id="6653", owned_item_lean="AP", **common
    )
    assert d_liandry == pytest.approx(3.8) and tag_liandry == "打坦对策"


def test_resistance_ehp_decay_curves_and_emergency_floors() -> None:
    for fn in (qcm.compute_armor_ehp_decay_factor, qcm.compute_mr_ehp_decay_factor):
        assert fn(-2, profile="TANK") == pytest.approx(1.00)
        assert fn(0, profile="TANK") == pytest.approx(1.00)
        assert fn(1, profile="TANK") == pytest.approx(0.75)
        assert fn(2, profile="TANK") == pytest.approx(0.40)
        assert fn(3, profile="TANK") == pytest.approx(0.15)
        assert fn(4, profile="TANK") == pytest.approx(0.08)
        assert fn(6, profile="tank") == pytest.approx(0.08)

        assert fn(1, profile="TANK", survival_emergency=True) == pytest.approx(0.75)
        assert fn(2, profile="TANK", survival_emergency=True) == pytest.approx(0.40)
        assert fn(3, profile="TANK", survival_emergency=True) == pytest.approx(0.25)
        assert fn(4, profile="TANK", survival_emergency=True) == pytest.approx(0.25)

        for prof in ("AD", "AP", "HYBRID", "SUPPORT", ""):
            assert fn(0, profile=prof) == pytest.approx(1.00)
            assert fn(1, profile=prof) == pytest.approx(0.20)
            assert fn(2, profile=prof) == pytest.approx(0.08)
            assert fn(4, profile=prof) == pytest.approx(0.08)
            assert fn(0, profile=prof, survival_emergency=True) == pytest.approx(1.00)
            assert fn(1, profile=prof, survival_emergency=True) == pytest.approx(0.35)
            assert fn(2, profile=prof, survival_emergency=True) == pytest.approx(0.15)
            assert fn(3, profile=prof, survival_emergency=True) == pytest.approx(0.15)


def test_mr_ehp_tier_adjustment_applies_owned_mr_decay() -> None:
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

    # Default owned_mr_count=0 preserves prior output exactly
    d_default, c_default, _, _ = qcm.compute_mr_ehp_tier_adjustment(
        item_id="2504", profile="TANK", hero_id="12", **common_heavy
    )
    tank_deltas = [
        qcm.compute_mr_ehp_tier_adjustment(
            item_id="2504",
            profile="TANK",
            hero_id="12",
            owned_mr_count=cnt,
            **common_heavy,
        )[0]
        for cnt in (0, 1, 2, 3, 4)
    ]
    assert d_default == pytest.approx(4.8) and c_default is True
    assert tank_deltas == [
        pytest.approx(4.8),
        pytest.approx(round(4.8 * 0.75, 2)),
        pytest.approx(round(4.8 * 0.40, 2)),
        pytest.approx(round(4.8 * 0.15, 2)),
        pytest.approx(round(4.8 * 0.08, 2)),
    ]
    assert tank_deltas[0] > tank_deltas[1] > tank_deltas[2] > tank_deltas[3] > tank_deltas[4]

    # Tank emergency floor at >=3 MR items
    d_tank_em3 = qcm.compute_mr_ehp_tier_adjustment(
        item_id="2504",
        profile="TANK",
        hero_id="12",
        owned_mr_count=3,
        **{**common_heavy, "survival_emergency": True},
    )[0]
    assert d_tank_em3 == pytest.approx(round((4.8 + 1.5) * 0.25, 2))

    # AD already holding Hexdrinker (1 MR item): Mercurial Scimitar (3139) decays to 0.20x
    d_qss_0 = qcm.compute_mr_ehp_tier_adjustment(
        item_id="3139",
        profile="AD",
        hero_id="51",
        owned_mr_count=0,
        **common_heavy,
    )[0]
    d_qss_1 = qcm.compute_mr_ehp_tier_adjustment(
        item_id="3139",
        profile="AD",
        hero_id="51",
        owned_mr_count=1,
        **common_heavy,
    )[0]
    assert d_qss_0 == pytest.approx(2.8)
    assert d_qss_1 == pytest.approx(round(2.8 * 0.20, 2))
    assert d_qss_1 / d_qss_0 == pytest.approx(0.20)

    # 3091 and 3053 remain hard-blocked regardless of owned_mr_count
    for blocked in ("3091", "3053"):
        assert qcm.compute_mr_ehp_tier_adjustment(
            item_id=blocked,
            profile="AD",
            hero_id="51",
            owned_mr_count=2,
            **common_heavy,
        ) == (0.0, False, "", "")
