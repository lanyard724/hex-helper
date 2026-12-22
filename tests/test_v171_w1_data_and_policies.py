"""Unit tests for v1.7.1 Track 1A leaf policies and 92-entry text consistency."""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hex_helper.data.special_builds import BUNDLED_DB_PATH
from hex_helper.scoring.plan_reconcile_rules import (
    SELF_STACKING_HERO_IDS,
    compute_locked_norm_bonus,
    should_purge_zero_credit_decayed_lock,
    should_skip_1204_overhaul_for_crit_hero,
    should_switch_lock_for_sunk_advantage,
)
from hex_helper.scoring.snowball_policy import (
    PURE_SNOWBALL_AUGMENT_IDS,
    SNOWBALL_SPELL_IDS,
    evaluate_snowball_availability,
    has_snowball_spell,
)

ROOT = Path(__file__).resolve().parents[1]
AUDIT_SCRIPT = ROOT / "scripts" / "audit_special_builds_92.py"


class _FakeStore:
    def __init__(self, stats_by_id: dict[str, dict[str, float]]) -> None:
        self._stats = stats_by_id

    def get_item_info(self, item_id: str) -> SimpleNamespace | None:
        stats = self._stats.get(str(item_id))
        if stats is None:
            return None
        return SimpleNamespace(stats=stats)


def test_leaf_modules_do_not_import_orchestrators() -> None:
    for rel in (
        "src/hex_helper/scoring/plan_reconcile_rules.py",
        "src/hex_helper/scoring/snowball_policy.py",
    ):
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "matchup_optimizer" not in node.module
                assert node.module != "hex_helper.app"
                assert not node.module.startswith("hex_helper.app.")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert "matchup_optimizer" not in alias.name
                    assert alias.name != "hex_helper.app"


def test_self_stacking_hero_ids_contract() -> None:
    assert SELF_STACKING_HERO_IDS == frozenset(
        {"901", "45", "75", "235", "136", "203", "412", "50"}
    )


def test_should_switch_lock_for_sunk_advantage_heartsteel_warmog_guards() -> None:
    # Dual belts without Warmog completed: 3083 <-> 3084 must stay exempt unless 1152 is present
    assert should_switch_lock_for_sunk_advantage(
        "3083", 900, False, "3084", 1800, False, my_items=("1011", "1011")
    ) == (False, "")
    assert should_switch_lock_for_sunk_advantage(
        "3084", 900, False, "3083", 1800, False, my_items=("1011", "1011")
    ) == (False, "")

    # Lifted when Warmog (3083) is already completed (unambiguous Heartsteel sunk credit)
    ok_hs, reason_hs = should_switch_lock_for_sunk_advantage(
        "3083", 900, False, "3084", 1800, False, my_items=("3083", "1011", "1011")
    )
    assert ok_hs is True and reason_hs

    # Lifted when Steel Your Heart (1152) is selected
    ok_1152, reason_1152 = should_switch_lock_for_sunk_advantage(
        "3083", 900, False, "3084", 1800, False, my_items=("1011", "1011"), selected_augments=("1152",)
    )
    assert ok_1152 is True and reason_1152

    # Unrelated old lock (6665 Jak'Sho 900G) vs Warmog (3083 1800G) MUST switch
    ok_jak, reason_jak = should_switch_lock_for_sunk_advantage(
        "6665", 900, False, "3083", 1800, False, my_items=("1011", "1011")
    )
    assert ok_jak is True and reason_jak


def test_should_switch_lock_for_sunk_advantage_thresholds() -> None:
    assert should_switch_lock_for_sunk_advantage(
        "", 0, False, "3089", 1600, True, my_items=()
    ) == (False, "")
    assert should_switch_lock_for_sunk_advantage(
        "3003", 0, False, "3040", 1800, True, my_items=()
    ) == (False, "")

    ok_1200, _ = should_switch_lock_for_sunk_advantage(
        "3089", 600, False, "6653", 1200, False, my_items=()
    )
    assert ok_1200 is True
    assert should_switch_lock_for_sunk_advantage(
        "3089", 700, False, "6653", 1200, False, my_items=()
    ) == (False, "")
    assert should_switch_lock_for_sunk_advantage(
        "3089", 400, False, "6653", 1100, False, my_items=()
    ) == (False, "")

    ok_1600, _ = should_switch_lock_for_sunk_advantage(
        "3089", 1000, False, "6653", 1600, False, my_items=()
    )
    assert ok_1600 is True

    ok_buy_now, _ = should_switch_lock_for_sunk_advantage(
        "3089", 400, False, "6653", 800, True, my_items=()
    )
    assert ok_buy_now is True
    assert should_switch_lock_for_sunk_advantage(
        "3089", 400, False, "6653", 400, True, my_items=()
    ) == (False, "")


def test_should_purge_zero_credit_decayed_lock() -> None:
    # Expired stacker purged when 0G sunk and rank >= 2 or < 0
    assert should_purge_zero_credit_decayed_lock(
        "3084", 0, 2, my_items=(), owned_complete_count=2, selected_augments=(), store=None, is_expired_stacker=True
    ) == (True, "0沉没过期叠层旧锁退场")
    assert should_purge_zero_credit_decayed_lock(
        "3084", 0, -1, my_items=(), owned_complete_count=2, selected_augments=(), store=None, is_expired_stacker=True
    ) == (True, "0沉没过期叠层旧锁退场")

    # Retained if ranked top-2, has sunk gold, or empty lock
    assert should_purge_zero_credit_decayed_lock(
        "3084", 0, 1, my_items=(), owned_complete_count=2, selected_augments=(), store=None, is_expired_stacker=True
    ) == (False, "")
    assert should_purge_zero_credit_decayed_lock(
        "3084", 900, 3, my_items=(), owned_complete_count=2, selected_augments=(), store=None, is_expired_stacker=True
    ) == (False, "")
    assert should_purge_zero_credit_decayed_lock(
        "", 0, 3, my_items=(), owned_complete_count=2, selected_augments=(), store=None, is_expired_stacker=True
    ) == (False, "")

    # Late Lost Chapter starter purged unless holding 3802 or exempt augment
    assert should_purge_zero_credit_decayed_lock(
        "6655", 0, 2, my_items=(), owned_complete_count=3, selected_augments=(), store=None, is_expired_stacker=False
    ) == (True, "0沉没后期章节旧锁退场")
    assert should_purge_zero_credit_decayed_lock(
        "6655", 0, 2, my_items=("3802",), owned_complete_count=3, selected_augments=(), store=None, is_expired_stacker=False
    ) == (False, "")
    assert should_purge_zero_credit_decayed_lock(
        "6655", 0, 2, my_items=(), owned_complete_count=3, selected_augments=("1056",), store=None, is_expired_stacker=False
    ) == (False, "")
    assert should_purge_zero_credit_decayed_lock(
        "6655", 0, 2, my_items=(), owned_complete_count=1, selected_augments=(), store=None, is_expired_stacker=False
    ) == (False, "")
    assert should_purge_zero_credit_decayed_lock(
        "3089", 0, 2, my_items=(), owned_complete_count=3, selected_augments=(), store=None, is_expired_stacker=False
    ) == (False, "")


def test_compute_locked_norm_bonus_tiers() -> None:
    assert compute_locked_norm_bonus(800, 1600, False, False, False) == 0.0
    assert compute_locked_norm_bonus(900, 1500, True, False, False) == 0.6
    assert compute_locked_norm_bonus(600, 1200, False, False, False) == 1.0
    assert compute_locked_norm_bonus(0, 0, False, False, True) == 1.6
    assert compute_locked_norm_bonus(400, 400, False, False, True) == 5.2
    assert compute_locked_norm_bonus(400, 900, True, False, False) == 5.2


def test_should_skip_1204_overhaul_for_crit_hero() -> None:
    store = _FakeStore({"9999": {"FlatCritChanceMod": 0.25}, "1111": {"FlatCritChanceMod": 0.0}})
    assert should_skip_1204_overhaul_for_crit_hero("222", ("3031",), store) is False
    assert should_skip_1204_overhaul_for_crit_hero("901", ("1111",), store) is False
    for iid in ("3032", "223032", "1018", "3508", "3031", "6676"):
        assert should_skip_1204_overhaul_for_crit_hero("901", (iid,), None) is True
    assert should_skip_1204_overhaul_for_crit_hero("235", ("9999",), store) is True
    assert should_skip_1204_overhaul_for_crit_hero("235", ("229999",), store) is True


def test_snowball_policy_contract() -> None:
    assert SNOWBALL_SPELL_IDS == frozenset({"32", "39"})
    assert PURE_SNOWBALL_AUGMENT_IDS == frozenset({"1329", "1358", "1392", "2088"})

    assert has_snowball_spell(None) is None
    assert has_snowball_spell(()) is None
    assert has_snowball_spell(["", {"displayName": "  "}]) is None

    for spells in (
        ["雪球", "闪现"],
        ["标记", "治疗"],
        ["冲刺"],
        ["32", "4"],
        ["39"],
        [{"id": 32}, {"id": 4}],
        [{"spell_id": "39"}],
        [{"rawDisplayName": "SummonerSnowball"}],
        [{"name": "Mark"}],
    ):
        assert has_snowball_spell(spells) is True

    for spells in (
        ["闪现", "点燃"],
        [{"id": "4"}, {"displayName": "Heal"}],
        [{"rawDisplayName": "SummonerFlash", "displayName": "闪现"}],
    ):
        assert has_snowball_spell(spells) is False

    for aid in ("1329", "1358", "1392", "2088"):
        assert evaluate_snowball_availability(aid, ["闪现", "点燃"]) == (
            -35.0,
            "未带雪球",
            "未携带雪球召唤师技能，该强化无法触发",
        )
        assert evaluate_snowball_availability(aid, ["雪球", "闪现"]) == (0.0, "", "")
        assert evaluate_snowball_availability(aid, None) == (0.0, "", "")
    assert evaluate_snowball_availability("1015", ["闪现", "点燃"]) == (0.0, "", "")


@pytest.mark.parametrize(
    ("aid", "forbidden_sub", "required_sub", "field"),
    [
        ("3059", "尽早挂女神之泪合炽天使", "黯炎火炬", "playstyle_tip"),
        ("1002", "CD砍半", "勿跨定位硬补心之钢或无终恨意", "playstyle_tip"),
        ("1029", "触发破败/纳什/咒刃", "勿硬补破败", "playstyle_tip"),
        ("1092", "优先出带装备伤害或灼烧特效", "切勿跨定位硬塞AP灼烧装", "playstyle_tip"),
        ("1015", "影焰/深渊", "勿绑振奋", "playstyle_tip"),
        ("1048", "堆高法强/暴击", "勿硬补无尽或毁坏仪式", "playstyle_tip"),
        ("3058", "出高面板AD装备", "攻速特效装止损", "playstyle_tip"),
        ("3063", "战士半肉", "不会变肉", "playstyle_tip"),
        ("1204", "TODO", "自身被动叠层英雄已走暴击曲线时不强行覆盖", "avoid_note"),
    ],
)
def test_special_92_nine_entries_tip_and_avoid_consistency(
    aid: str,
    forbidden_sub: str,
    required_sub: str,
    field: str,
) -> None:
    data = json.loads(BUNDLED_DB_PATH.read_text(encoding="utf-8"))
    by_id = {str(e["id"]): e for e in data["archetypes"]}
    entry = by_id[aid]
    txt = str(entry.get(field) or "")
    assert forbidden_sub not in txt
    assert required_sub in txt
    if aid == "3059":
        assert "大帽" in txt
        assert "大天使" in txt
    if aid == "1015":
        assert len(str(entry["avoid_note"])) <= 90
        assert "2000额外血" in txt and "月石" in txt
    if aid == "3063":
        assert "忌出心之钢" in txt


def test_special_92_edits_survive_calibrate_all_92_idempotency() -> None:
    spec = importlib.util.spec_from_file_location("audit_special_builds_92", AUDIT_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    raw = json.loads(BUNDLED_DB_PATH.read_text(encoding="utf-8"))
    recal, _ = mod.calibrate_all_92(raw, mod.FLYWHEEL_DB_DEFAULT)
    assert recal == raw
