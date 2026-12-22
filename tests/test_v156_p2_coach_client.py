"""Tests for Track W1-E (P2-1 + P2-5) client coach prompts, payloads, grounding, and 3-lane workers."""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from hex_helper.bridge.protocol import CoachAdvicePayload, CoachRequestPayload
from hex_helper.cloud.client import CloudAdviseStats, CloudCoachError, CloudCoachWorker, CloudGatewayClient
from hex_helper.cloud.session_store import DpapiSessionStore
from hex_helper.coach.gemini_coach import (
    COACH_RESPONSE_SCHEMA,
    COACH_SYSTEM_INSTRUCTION,
    MIDGAME_PIVOT_PROMPT,
    MIDGAME_RESPONSE_SCHEMA,
    OPENING_BRIEF_PROMPT,
    OPENING_RESPONSE_SCHEMA,
    PICKER_ARBITER_PROMPT,
    PICKER_FAST_SYSTEM_INSTRUCTION,
    PICKER_RESPONSE_SCHEMA,
    GeminiCoachClient,
    GeminiCoachWorker,
    _build_game_start_high_snr_payload,
    _build_midgame_high_snr_payload,
    build_coach_prompt_payload,
    build_high_snr_prompt_payload,
    build_picker_fast_prompt_payload,
    ground_coach_advice,
    select_prompt_and_schema,
)
from hex_helper.data.provider import CoreBuild, DatasetDescriptor, HeroStat, ItemStaticInfo
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore


def _make_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache")
    static.items = {
        "6655": ItemStaticInfo(item_id="6655", name="卢登的伙伴", gold=2850, tags=("Intellect",), category="complete_equipment"),
        "3089": ItemStaticInfo(item_id="3089", name="灭世者的死亡之帽", gold=3600, tags=("SpellDamage",), category="complete_equipment"),
        "3135": ItemStaticInfo(item_id="3135", name="虚空之杖", gold=3000, tags=("MagicPenetration",), category="complete_equipment"),
        "3165": ItemStaticInfo(item_id="3165", name="莫雷洛秘典", gold=2200, tags=("SpellDamage",), category="complete_equipment"),
        "3084": ItemStaticInfo(item_id="3084", name="心之钢", gold=3000, tags=("Health",), category="complete_equipment"),
        "3083": ItemStaticInfo(item_id="3083", name="狂徒铠甲", gold=3100, tags=("Health",), category="complete_equipment"),
        "3065": ItemStaticInfo(item_id="3065", name="振奋盔甲", gold=2700, tags=("SpellBlock",), category="complete_equipment"),
        "3036": ItemStaticInfo(item_id="3036", name="多米尼克领主的致意", gold=3000, tags=("Damage", "ArmorPenetration"), category="complete_equipment"),
        "6696": ItemStaticInfo(item_id="6696", name="公理圆弧", gold=3000, tags=("Damage",), category="complete_equipment"),
        "3118": ItemStaticInfo(item_id="3118", name="残疫", gold=2700, tags=("SpellDamage",), category="complete_equipment"),
        "223118": ItemStaticInfo(item_id="223118", name="残疫", gold=2700, tags=("SpellDamage",), category="complete_equipment"),
        "3050": ItemStaticInfo(item_id="3050", name="基克的聚合", gold=2200, tags=("Armor",), category="complete_equipment"),
        "2512": ItemStaticInfo(item_id="2512", name="猎魔人弩箭", gold=2800, tags=("AttackSpeed",), category="complete_equipment"),
        "3073": ItemStaticInfo(item_id="3073", name="海克斯注力刚壁", gold=3000, tags=("AttackSpeed",), category="complete_equipment"),
        "3111": ItemStaticInfo(item_id="3111", name="水银之靴", gold=1200, tags=("Boots",), category="boots"),
        "2139": ItemStaticInfo(item_id="2139", name="巫术合剂", gold=500, tags=("Consumable",), category="elixir"),
    }
    store = DataStore(static)
    store.descriptor = DatasetDescriptor("26.23", "normal", "常规", "datasets/26.23/normal", "2026-12-01", True)
    store._heroes["99"] = HeroStat("99", "拉克丝", "光辉女郎", 200000, 108000, 0.54, 0.09, 10, False)
    store._heroes["222"] = HeroStat("222", "金克丝", "暴走萝莉", 180000, 93600, 0.52, 0.08, 12, False)
    store._core_builds["99"] = [
        CoreBuild(items=("6655", "3118", "3089"), ordered=True, games=1500, wins=825, win_rate=0.55, pick_rate=0.22),
        CoreBuild(items=("6655", "6696", "3165"), ordered=True, games=900, wins=477, win_rate=0.53, pick_rate=0.14),
    ]
    return store


def _import_server_gateway():
    server_dir = str(Path(__file__).resolve().parents[1] / "server")
    if server_dir not in sys.path:
        sys.path.insert(0, server_dir)
    from hex_server import coach_gateway as srv_gw

    return srv_gw


def test_symmetric_prompts_and_schemas_match_server():
    srv = _import_server_gateway()

    assert COACH_SYSTEM_INSTRUCTION == srv.COACH_SYSTEM_INSTRUCTION
    assert len(COACH_SYSTEM_INSTRUCTION) <= 1000
    for kw in (
        "选1004禁推6696/3118/3050/2512/3073",
        "思考直切核心",
        "冗长自检",
        "allow_overhaul=false",
        "仅锁slot1/locked_next_item",
        "2-5格可插队",
        "lobby_scout",
    ):
        assert kw in COACH_SYSTEM_INSTRUCTION

    assert PICKER_FAST_SYSTEM_INSTRUCTION == srv.PICKER_FAST_SYSTEM_INSTRUCTION
    assert COACH_RESPONSE_SCHEMA == srv.COACH_RESPONSE_SCHEMA
    assert PICKER_ARBITER_PROMPT == srv.PICKER_ARBITER_PROMPT
    assert OPENING_BRIEF_PROMPT == srv.OPENING_BRIEF_PROMPT
    assert MIDGAME_PIVOT_PROMPT == srv.MIDGAME_PIVOT_PROMPT
    assert PICKER_RESPONSE_SCHEMA == srv.PICKER_RESPONSE_SCHEMA
    assert OPENING_RESPONSE_SCHEMA == srv.OPENING_RESPONSE_SCHEMA
    assert MIDGAME_RESPONSE_SCHEMA == srv.MIDGAME_RESPONSE_SCHEMA

    assert select_prompt_and_schema("augment_picking") == (PICKER_ARBITER_PROMPT, PICKER_RESPONSE_SCHEMA)
    assert select_prompt_and_schema("game_start") == (OPENING_BRIEF_PROMPT, OPENING_RESPONSE_SCHEMA)
    assert select_prompt_and_schema("death_enemy_build_changed") == (MIDGAME_PIVOT_PROMPT, MIDGAME_RESPONSE_SCHEMA)
    assert select_prompt_and_schema("") == (MIDGAME_PIVOT_PROMPT, MIDGAME_RESPONSE_SCHEMA)


def test_gemini_client_advise_routes_3_scenes_and_restores_picker_comps(tmp_path: Path):
    store = _make_store(tmp_path)
    calls: list[dict] = []

    class _FakeInteractions:
        def create(self, **kwargs):
            calls.append(kwargs)
            body = {
                "pick_slot": 1,
                "action": "pick",
                "augment_pick_advice": "选2号位",
                "opening_brief": {"enemy_threat": "敌劫切后", "augment_goal": "追双生", "opening_buy": "1400遗失"},
                "next_items": [{"item_id": "6655", "name": "卢登的伙伴", "priority": "下件必出", "reason": "清线"}],
                "build_path": ["卢登的伙伴"],
                "next_augment_goal": "双生",
                "tactical_summary": "拉扯消耗",
                "swap_sell_id": "",
            }
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(body, ensure_ascii=False),
                usage=SimpleNamespace(total_tokens=200, total_thought_tokens=20, total_output_tokens=80),
            )

    client = GeminiCoachClient(
        client_factory=lambda *_: SimpleNamespace(interactions=_FakeInteractions(), close=lambda: None)
    )
    allies = [{"champion": "拉克丝"}, {"champion": "盖伦"}, {"champion": "蕾欧娜"}]
    enemies = [{"champion": "劫"}, {"champion": "艾克"}]

    # 1. augment_picking normal & fast_picker paths both restore enemy_champs/ally_champs
    req_pick = CoachRequestPayload(
        request_id="pick-1",
        trigger_reason="augment_picking",
        timestamp="2026-12-01T00:00:00Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "gold": 500},
        offered_augments=[{"id": "101", "name": "亮出你的剑"}, {"id": "102", "name": "双生守护"}],
        allies=allies,
        enemies=enemies,
    )
    advice_pick, _ = client.advise(req_pick, store, api_key="k1", use_fast_picker_payload=True)
    assert calls[0]["system_instruction"] == PICKER_ARBITER_PROMPT
    assert calls[0]["response_format"]["schema"] == PICKER_RESPONSE_SCHEMA
    sent_pick_json = json.loads(calls[0]["input"].split("\n", 1)[1])
    assert "enemy_champs" in sent_pick_json and any("劫" in c for c in sent_pick_json["enemy_champs"])
    assert "ally_champs" in sent_pick_json and not any("拉克丝" in c for c in sent_pick_json["ally_champs"])
    assert advice_pick.pick_slot == 1
    assert advice_pick.action == "pick"
    assert advice_pick.offered_card_ids == ("101", "102")

    # 2. game_start uses OPENING prompt + schema
    req_gs = CoachRequestPayload(
        request_id="gs-1",
        trigger_reason="game_start",
        timestamp="2026-12-01T00:00:01Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "gold": 1400},
        allies=allies,
        enemies=enemies,
    )
    client.advise(req_gs, store, api_key="k1")
    assert calls[1]["system_instruction"] == OPENING_BRIEF_PROMPT
    assert calls[1]["response_format"]["schema"] == OPENING_RESPONSE_SCHEMA

    # 3. midgame uses MIDGAME prompt + schema
    req_mid = CoachRequestPayload(
        request_id="mid-1",
        trigger_reason="death_item_changed",
        timestamp="2026-12-01T00:00:02Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "gold": 1800, "items": ["卢登的伙伴"]},
        allies=allies,
        enemies=enemies,
    )
    client.advise(req_mid, store, api_key="k1")
    assert calls[2]["system_instruction"] == MIDGAME_PIVOT_PROMPT
    assert calls[2]["response_format"]["schema"] == MIDGAME_RESPONSE_SCHEMA


def test_1004_stripping_picker_v2_and_lobby_scout_payloads(tmp_path: Path):
    store = _make_store(tmp_path)
    no_ult_sel = [{"id": "1004", "name": "回归基本功", "rarity": "gold"}]
    local_recs = [
        {"item_id": "226696", "name": "公理圆弧", "effective_cost": 3000, "reasons": ["大招缩减"]},
        {"item_id": "3118", "name": "残疫", "effective_cost": 2700, "reasons": ["大招燃烧"]},
        {"item_id": "6655", "name": "卢登的伙伴", "effective_cost": 2850, "reasons": ["清线"]},
        {"item_id": "3089", "name": "灭世者的死亡之帽", "effective_cost": 3600, "reasons": ["法强"]},
    ]
    special_builds = [
        {"id": "1004", "name": "回归基本功", "force_items": ["6655"], "avoid_note": "禁6696/3118"},
        {"id": "9999", "name": "未选特流", "force_items": ["3084"]},
    ]

    # Legacy payload (high_snr=False) strips 1004-forbidden IDs everywhere
    req_legacy = CoachRequestPayload(
        request_id="leg-1",
        trigger_reason="death_item_changed",
        timestamp="2026-12-01T00:00:00Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "gold": 1800, "match_mode": "aram"},
        selected_augments=no_ult_sel,
        local_engine_top_items=local_recs,
    )
    legacy_payload = build_coach_prompt_payload(req_legacy, store, high_snr=False)
    for bad_id in ("6696", "3118", "223118", "3050", "2512", "3073"):
        assert bad_id not in legacy_payload["item_glossary"]
    assert all(
        "6696" not in str(b) and "3118" not in str(b)
        for b in legacy_payload["hero_big_data_top_builds"]
    )
    assert all(
        rec["item_id"] not in {"226696", "6696", "3118"}
        for rec in legacy_payload["local_engine_top_items"]
    )

    # Game-start and Midgame High-SNR strip 1004 items + keep local_hard_guards + scout keys + isolated special_augment_builds
    req_mid = CoachRequestPayload(
        request_id="mid-1004",
        trigger_reason="death_item_changed",
        timestamp="2026-12-01T00:00:00Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "gold": 1500, "match_mode": "aram", "aram_mod": "伤害-15%"},
        selected_augments=no_ult_sel,
        special_augment_builds=special_builds,
        local_engine_top_items=local_recs,
        committed_build_plan={
            "selected_archetype": "AP",
            "local_hard_guards": {"forbid_slot1": ["3089"], "warmog_hp_gap": 450, "forbid_augment_items": ["6696"]},
        },
        lobby_scout={
            "top_enemy_champion": "劫",
            "top_enemy_rating": 1850,
            "team_elo_gap": -120,
            "enemy_weak_link": "提莫",
            "unrated_enemy_count": 1,
            "puuid": "secret-pii",
            "summoner_name": "SecretPlayer",
        },
    )
    p_mid = _build_midgame_high_snr_payload(req_mid, store)
    assert p_mid["hero_static"].get("match_mode") == "aram"
    assert p_mid["hero_static"].get("aram_mod")
    for bad_id in ("6696", "3118", "223118", "3050", "2512", "3073"):
        assert bad_id not in p_mid["item_glossary"]
    assert all("6696" not in s and "3118" not in s and "残疫" not in s and "公理圆弧" not in s for s in p_mid["hero_big_data_top_builds"])
    assert all(not line.startswith(("6696|", "226696|", "3118|")) for line in p_mid["local_engine_top_items"])
    assert [sp["name"] for sp in p_mid["special_augment_builds"]] == ["回归基本功"]
    assert p_mid["committed_build_plan"]["local_hard_guards"]["warmog_hp_gap"] == 450
    assert p_mid["lobby_scout"]["team_elo_gap"] == -120
    assert p_mid["lobby_scout"]["enemy_weak_link"] == "提莫"
    assert p_mid["lobby_scout"]["unrated_enemy_count"] == 1
    assert "puuid" not in p_mid["lobby_scout"] and "summoner_name" not in p_mid["lobby_scout"]

    req_gs = CoachRequestPayload(
        request_id="gs-1004",
        trigger_reason="game_start",
        timestamp="2026-12-01T00:00:00Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "gold": 1400, "match_mode": "aram", "aram_mod": "承伤+10%"},
        selected_augments=no_ult_sel,
        local_engine_top_items=local_recs,
        committed_build_plan={
            "selected_archetype": "AP",
            "local_hard_guards": {"forbid_slot1": ["3089"], "warmog_hp_gap": 300},
        },
    )
    p_gs = _build_game_start_high_snr_payload(req_gs, store)
    assert p_gs["hero_static"]["match_mode"] == "aram"
    assert p_gs["committed_build_plan"]["local_hard_guards"]["warmog_hp_gap"] == 300
    assert all("6696" not in line and "3118" not in line for line in p_gs["local_engine_top_items"])
    assert "6696" not in p_gs["item_glossary"] and "3118" not in p_gs["item_glossary"]

    # Picker fast payload V2: restores enemy_champs/ally_champs, propagates local_reroll_advise & isolates special_augment_builds
    req_pick = CoachRequestPayload(
        request_id="pk-v2",
        trigger_reason="augment_picking",
        timestamp="2026-12-01T00:00:00Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "match_mode": "aram", "aram_mod": "伤害-15%"},
        selected_augments=[{"id": "1004", "name": "回归基本功", "rarity": "gold"}],
        offered_augments=[{"id": "101", "name": "卡A", "hex_score": 82.0, "is_local_best": True}],
        special_augment_builds=special_builds,
        augment_combo_context={"local_reroll_advise": True},
        allies=[{"champion": "拉克丝"}, {"champion": "盖伦", "aram_mod": "承伤-10%"}],
        enemies=[{"champion": "劫", "aram_mod": "伤害+10%"}, {"champion": "艾克"}],
    )
    p_pick = build_high_snr_prompt_payload(req_pick, store)
    assert p_pick["hero_static"]["match_mode"] == "aram"
    assert p_pick["local_reroll_advise"] is True
    assert [sp["name"] for sp in p_pick["special_augment_builds"]] == ["回归基本功"]
    assert any("盖伦" in a and "承伤-10%" in a for a in p_pick["ally_champs"])
    assert not any("拉克丝" in a for a in p_pick["ally_champs"])
    assert any("劫" in e and "伤害+10%" in e for e in p_pick["enemy_champs"])

    p_pick_compact = build_picker_fast_prompt_payload(req_pick, store, compact_comp=True)
    assert "enemy_champs" not in p_pick_compact and "ally_champs" not in p_pick_compact


def test_ground_coach_advice_1004_slot1_warmog_and_picker_no_elixir(tmp_path: Path):
    store = _make_store(tmp_path)

    # 1) 1004 blocks forbidden items + forbid_slot1 blocks 3089 at 0 completes + warmog_hp_gap blocks 3083
    req = CoachRequestPayload(
        request_id="g-1",
        trigger_reason="death_item_changed",
        timestamp="2026-12-01T00:00:00Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "items": []},
        selected_augments=[{"id": "1004", "name": "回归基本功"}],
        committed_build_plan={
            "owned_complete": [],
            "local_hard_guards": {"forbid_slot1": ["3089"], "warmog_hp_gap": 450},
        },
    )
    stats: dict[str, int] = {}
    advice = ground_coach_advice(
        {
            "next_items": [
                {"item_id": "6696", "name": "公理圆弧", "priority": "下件必出", "reason": "1004禁"},
                {"item_id": "223118", "name": "残疫", "priority": "次选", "reason": "1004禁"},
                {"item_id": "3089", "name": "灭世者的死亡之帽", "priority": "下件必出", "reason": "禁止第一件"},
                {"item_id": "3083", "name": "狂徒铠甲", "priority": "下件必出", "reason": "血量不足"},
                {"item_id": "6655", "name": "卢登的伙伴", "priority": "下件必出", "reason": "合格第一件"},
            ],
            "build_path": ["公理圆弧", "灭世者的死亡之帽", "卢登的伙伴", "狂徒铠甲", "莫雷洛秘典"],
            "tactical_summary": "稳住发育",
            "swap_sell_id": "3050",
        },
        req,
        store,
        stats_out=stats,
    )
    assert [it.item_id for it in advice.next_items] == ["6655"]
    assert advice.build_path == ["卢登的伙伴", "狂徒铠甲", "莫雷洛秘典"]
    assert advice.swap_sell_id == "3050"
    assert stats["mutually_exclusive_blocked"] >= 3
    assert stats["invalid_route_blocked"] >= 3

    # With >=1 owned complete, 3089 is allowed at index 0
    req_slot2 = CoachRequestPayload(
        request_id="g-2",
        trigger_reason="death_item_changed",
        timestamp="2026-12-01T00:00:00Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "items": ["卢登的伙伴"]},
        committed_build_plan={"owned_complete": ["卢登的伙伴"]},
    )
    advice2 = ground_coach_advice(
        {
            "next_items": [{"item_id": "3089", "name": "灭世者的死亡之帽", "priority": "下件必出", "reason": "第2件帽"}],
            "build_path": ["灭世者的死亡之帽"],
            "tactical_summary": "拉高爆发",
        },
        req_slot2,
        store,
    )
    assert [it.item_id for it in advice2.next_items] == ["3089"]
    assert advice2.build_path == ["灭世者的死亡之帽"]

    # augment_picking at full build with empty next_items must NOT synthesize elixir
    req_pick_full = CoachRequestPayload(
        request_id="g-pick-full",
        trigger_reason="augment_picking",
        timestamp="2026-12-01T00:00:00Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝", "gold": 800},
        offered_augments=[{"id": "101", "name": "卡A"}, {"id": "102", "name": "卡B"}],
        committed_build_plan={"is_full_build": True, "owned_complete": ["6655", "3089", "3135", "3165", "3065", "3083"]},
    )
    advice_pick = ground_coach_advice(
        {"pick_slot": "0", "action": "PICK", "augment_pick_advice": "选卡A", "next_items": [], "build_path": [], "tactical_summary": "团战拉扯"},
        req_pick_full,
        store,
    )
    assert advice_pick.next_items == []
    assert advice_pick.pick_slot == 0
    assert advice_pick.action == "pick"
    assert advice_pick.offered_card_ids == ("101", "102")


def test_cloud_coach_worker_3lane_non_interference_priority_and_cancel(tmp_path: Path):
    store = _make_store(tmp_path)
    gate = threading.Event()
    started: list[str] = []
    release_picker = threading.Event()
    results: list[CoachAdvicePayload] = []
    done = threading.Event()

    class _FakeCloudClient:
        def advise(self, req: CoachRequestPayload, _store, *, tier: str = "a"):
            started.append(req.request_id)
            if req.request_id == "pk-1":
                release_picker.wait(timeout=2.0)
            elif not gate.is_set():
                gate.wait(timeout=2.0)
            return (
                CoachAdvicePayload(
                    request_id=req.request_id,
                    tactical_summary=req.trigger_reason,
                ),
                CloudAdviseStats(tier=tier, model="fake", thinking_level="low", latency_ms=10),
            )

    def _on_advice(adv: CoachAdvicePayload, _stats: CloudAdviseStats):
        results.append(adv)
        if adv.request_id == "mid-2":
            done.set()

    worker = CloudCoachWorker(client=_FakeCloudClient(), on_advice=_on_advice)  # type: ignore[arg-type]
    try:
        # Start picker request and hold it in-flight
        worker.submit(
            CoachRequestPayload("pk-1", "augment_picking", "t", "26.23", {}),
            store,
        )
        time.sleep(0.05)
        assert worker.has_inflight_trigger("augment_picking") is True

        # Queue midgame v1, midgame v2 (same-lane supersedes mid-1), and opening
        worker.submit(CoachRequestPayload("mid-1", "death_item_changed", "t", "26.23", {}), store)
        worker.submit(CoachRequestPayload("mid-2", "death_item_changed", "t", "26.23", {}), store)
        worker.submit(CoachRequestPayload("open-1", "game_start", "t", "26.23", {}), store)
        assert worker.has_inflight_trigger("augment_picking") is True
        assert worker.has_inflight_trigger("death_item_changed") is True
        assert worker.has_inflight_trigger("game_start") is True

        # Release picker + gate -> pk-1 MUST complete (not superseded by midgame!), then open-1 (priority over midgame), then mid-2 (mid-1 dropped)
        gate.set()
        release_picker.set()
        assert done.wait(timeout=3.0)
        assert [a.request_id for a in results] == ["pk-1", "open-1", "mid-2"]
        assert "mid-1" not in started

        # Lane-scoped cancel_pending: cancel midgame only, preserve picker
        gate.clear()
        release_picker.clear()
        results.clear()
        started.clear()
        worker.submit(CoachRequestPayload("pk-keep", "augment_picking", "t", "26.23", {}), store)
        time.sleep(0.05)
        worker.submit(CoachRequestPayload("mid-drop", "death_item_changed", "t", "26.23", {}), store)
        dropped = worker.cancel_pending({"death_item_changed"})
        assert dropped == 1
        assert worker.has_inflight_trigger("augment_picking") is True
        assert worker.has_inflight_trigger("death_item_changed") is False
        gate.set()
        release_picker.set()
        time.sleep(0.1)
        assert [a.request_id for a in results] == ["pk-keep"]
    finally:
        gate.set()
        release_picker.set()
        worker.stop()


def test_gemini_coach_worker_3lane_concurrency_priority_and_cancel(tmp_path: Path):
    store = _make_store(tmp_path)
    mid_started = threading.Event()
    mid_release = threading.Event()
    advices: list[CoachAdvicePayload] = []
    superseded_ids: list[str] = []
    both_done = threading.Event()

    class _FakeGeminiClient:
        def close(self) -> None:
            return None

        def advise(self, req: CoachRequestPayload, _store, **_kwargs):
            if req.request_id.startswith("mid"):
                mid_started.set()
                mid_release.wait(timeout=2.0)
            return (
                CoachAdvicePayload(request_id=req.request_id, tactical_summary=req.trigger_reason),
                SimpleNamespace(model="gemini-4-hydrogen", thinking_level="low", latency_ms=10),
            )

    def _on_advice(adv: CoachAdvicePayload, _stats):
        advices.append(adv)
        if any(a.request_id == "pk-1" for a in advices) and any(a.request_id == "mid-1" for a in advices):
            both_done.set()

    worker = GeminiCoachWorker(
        client=_FakeGeminiClient(),  # type: ignore[arg-type]
        on_advice=_on_advice,
        on_superseded=lambda req, _s: superseded_ids.append(req.request_id),
        max_workers=2,
    )
    try:
        # Hold midgame in lane "midgame"; picker lane runs concurrently without blocking or cancelling mid-1
        worker.submit(
            CoachRequestPayload("mid-1", "manual_f6", "t", "26.23", {}),
            store,
            api_key="k",
            model="m",
            thinking_level="low",
            proxy_url="",
        )
        assert mid_started.wait(timeout=2.0)
        worker.submit(
            CoachRequestPayload("pk-1", "augment_picking", "t", "26.23", {}),
            store,
            api_key="k",
            model="m",
            thinking_level="minimal",
            proxy_url="",
        )
        time.sleep(0.1)
        # pk-1 finishes even BEFORE mid_release!
        assert [a.request_id for a in advices] == ["pk-1"]
        mid_release.set()
        assert both_done.wait(timeout=2.0)
        assert superseded_ids == []

        # Lane-scoped cancel_pending: cancel only opening without cancelling midgame
        mid_started.clear()
        mid_release.clear()
        advices.clear()
        worker.submit(
            CoachRequestPayload("mid-2", "manual_f6", "t", "26.23", {}),
            store,
            api_key="k",
            model="m",
            thinking_level="low",
            proxy_url="",
        )
        assert mid_started.wait(timeout=2.0)
        worker.submit(
            CoachRequestPayload("open-cancel", "game_start", "t", "26.23", {}),
            store,
            api_key="k",
            model="m",
            thinking_level="low",
            proxy_url="",
        )
        assert worker.cancel_pending({"game_start"}) == 1
        assert worker.has_inflight_trigger("manual_f6") is True
        assert worker.has_inflight_trigger("game_start") is False
        mid_release.set()
        time.sleep(0.1)
        assert [a.request_id for a in advices] == ["mid-2"]
    finally:
        mid_release.set()
        worker.stop()


def test_cloud_gateway_client_read_timeout_vs_connect_timeout_and_worker_logging(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls: list[tuple[str, str]] = []
    mode = {"exc_cls": httpx.ReadTimeout}

    def _handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        exc_cls = mode["exc_cls"]
        raise exc_cls("simulated transport failure", request=request)

    client = CloudGatewayClient(
        base_url="https://cloud.test",
        session_store=DpapiSessionStore(tmp_path / "sess.bin"),
        http_client_factory=lambda base, timeout: httpx.Client(
            base_url=base, transport=httpx.MockTransport(_handler), timeout=timeout
        ),
    )
    client._session = {
        "access_token": "tok-secret-session-9988",
        "refresh_token": "rt-secret-refresh-7766",
        "username": "Alan",
    }

    req = CoachRequestPayload(
        request_id="req-net-1",
        trigger_reason="manual_f6",
        timestamp="2026-12-01T00:00:00Z",
        dataset_patch="26.23",
        my_hero={"hero_id": "99", "name": "拉克丝"},
    )

    # ReadTimeout / WriteTimeout / PoolTimeout -> CLOUD_TIMEOUT (no GET retry)
    for timeout_cls in (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout):
        calls.clear()
        mode["exc_cls"] = timeout_cls
        with pytest.raises(CloudCoachError) as exc_info:
            client.advise(req, None, tier="a")
        assert exc_info.value.code == "CLOUD_TIMEOUT"
        assert exc_info.value.status_code == 0
        assert "超时" in exc_info.value.message

    calls.clear()
    mode["exc_cls"] = httpx.ReadTimeout
    with pytest.raises(CloudCoachError) as get_timeout:
        client.get_me()
    assert get_timeout.value.code == "CLOUD_TIMEOUT"
    assert len(calls) == 1

    # ConnectTimeout -> NETWORK_ERROR (POST: 1 attempt; GET: 1 reconnect retry = 2 attempts)
    calls.clear()
    mode["exc_cls"] = httpx.ConnectTimeout
    with pytest.raises(CloudCoachError) as post_conn_err:
        client.advise(req, None, tier="a")
    assert post_conn_err.value.code == "NETWORK_ERROR"
    assert len(calls) == 1

    calls.clear()
    with pytest.raises(CloudCoachError) as get_conn_err:
        client.get_me()
    assert get_conn_err.value.code == "NETWORK_ERROR"
    assert len(calls) == 2

    # CloudCoachWorker emits sanitized WARNING logs for NETWORK_ERROR, CLOUD_TIMEOUT, 429, 502, unexpected errors
    scripted = [
        CloudCoachError("NETWORK_ERROR", 0, "网络连接失败：Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.sig123456 tok-secret-session-9988"),
        CloudCoachError("CLOUD_TIMEOUT", 0, "云端 AI 响应超时，请稍后重试"),
        CloudCoachError("COACH_REQUEST_IN_FLIGHT", 429, "上一条仍在处理"),
        CloudCoachError("COACH_REQUEST_IN_FLIGHT", 429, "上一条仍在处理"),
        CloudCoachError("UPSTREAM_AI_ERROR", 502, "upstream key sk-1234567890abcdef123456 failed"),
        RuntimeError("unexpected crash with AIzaSyDummySecretKey1234567890abcd"),
    ]
    seen_errors: list[str] = []
    step_done = threading.Event()

    class _ErrClient:
        _lock = client._lock
        _session = client._session

        def advise(self, r: CoachRequestPayload, _st, *, tier: str = "a"):
            raise scripted.pop(0)

    def _on_error(rid: str, err: str) -> None:
        seen_errors.append(f"{rid}:{err}")
        step_done.set()

    worker = CloudCoachWorker(client=_ErrClient(), on_error=_on_error)  # type: ignore[arg-type]
    try:
        with caplog.at_level(logging.WARNING, logger="hex_helper.cloud.client"):
            for i, rid in enumerate(["req-net", "req-to", "req-429", "req-502", "req-unexp"]):
                step_done.clear()
                worker.submit(
                    CoachRequestPayload(rid, f"manual_f6_{i}", "t", "26.23", {}),
                    None,
                )
                assert step_done.wait(timeout=4.0), f"Timed out waiting for {rid}"
    finally:
        worker.stop()

    warn_text = "\n".join(r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)
    assert "req=req-net, code=NETWORK_ERROR, status=0" in warn_text
    assert "req=req-to, code=CLOUD_TIMEOUT, status=0" in warn_text
    assert "req=req-429, code=COACH_REQUEST_IN_FLIGHT, status=429" in warn_text
    assert "req=req-502, code=UPSTREAM_AI_ERROR, status=502" in warn_text
    assert "req=req-unexp, code=UNEXPECTED_ERROR, status=0" in warn_text
    for leaked_secret in (
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.sig123456",
        "tok-secret-session-9988",
        "sk-1234567890abcdef123456",
        "AIzaSyDummySecretKey1234567890abcd",
    ):
        assert leaked_secret not in warn_text
