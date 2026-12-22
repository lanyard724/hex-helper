"""End-to-end integration tests for v1.7.1 Quantitative Combat & Tempo Engine on 16.24 bundled seed."""

from __future__ import annotations

from pathlib import Path

from hex_helper.data.provider import DatasetDescriptor
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.models import PlayerLiveInfo
from hex_helper.scoring.build_synergy import normalize_item_id
from hex_helper.scoring.matchup_optimizer import (
    MR_DEFENSE_ITEMS,
    PROFILE_COUNTER_ITEMS,
    build_next_buy_plan,
    infer_unified_hero_profile,
    optimize_next_items,
)
from hex_helper.scoring.quant_combat_math import WITS_END_NATURAL_WHITELIST_HERO_IDS

ROOT = Path(__file__).resolve().parents[1]
SEED_ROOT = ROOT / "build" / "bundled_seed"
SEED_1624 = SEED_ROOT / "datasets" / "16.24" / "normal"


def _load_1624_store() -> DataStore:
    static = StaticAssetsManager(SEED_ROOT, proxy_url="")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor("16.24", "normal", "常规", "patches/16.24/normal", "seed", False),
        SEED_1624,
    )
    return store


def _heavy_ap_enemies() -> list[PlayerLiveInfo]:
    return [
        PlayerLiveInfo("e1", "辛德拉", "Syndra", "CHAOS", False, 14, 7, 3, 6, ("6655", "4645", "3089")),
        PlayerLiveInfo("e2", "维克托", "Viktor", "CHAOS", False, 14, 6, 3, 7, ("2503", "6653", "3135")),
        PlayerLiveInfo("e3", "泽拉斯", "Xerath", "CHAOS", False, 14, 5, 2, 9, ("6655", "4628", "3089")),
        PlayerLiveInfo("e4", "拉克丝", "Lux", "CHAOS", False, 13, 4, 4, 8, ("3118", "4646", "4645")),
        PlayerLiveInfo("e5", "奥恩", "Ornn", "CHAOS", False, 13, 2, 5, 9, ("2502", "3083")),
    ]


def _heavy_armor_enemies() -> list[PlayerLiveInfo]:
    return [
        PlayerLiveInfo("e1", "墨菲特", "Malphite", "CHAOS", False, 15, 5, 2, 6, ("3075", "3110", "3143")),
        PlayerLiveInfo("e2", "奥恩", "Ornn", "CHAOS", False, 15, 3, 2, 8, ("3068", "3110", "3143")),
        PlayerLiveInfo("e3", "拉莫斯", "Rammus", "CHAOS", False, 15, 4, 3, 7, ("3075", "2502", "3143")),
        PlayerLiveInfo("e4", "金克丝", "Jinx", "CHAOS", False, 14, 6, 4, 5, ("3032", "3031")),
        PlayerLiveInfo("e5", "璐璐", "Lulu", "CHAOS", False, 14, 1, 3, 12, ("6617", "3504")),
    ]


def test_3091_removed_from_generic_counter_pools_and_zero_leak_across_non_whitelist_heavy_ap() -> None:
    assert "3091" not in MR_DEFENSE_ITEMS
    for prof, items in PROFILE_COUNTER_ITEMS.items():
        assert "3091" not in items, f"3091 still in PROFILE_COUNTER_ITEMS[{prof}]"

    store = _load_1624_store()
    enemies = _heavy_ap_enemies()
    ad_allies = [
        PlayerLiveInfo("a1", "凯特琳", "Caitlyn", "ORDER", False, 13, 5, 4, 6, ("3032",)),
        PlayerLiveInfo("a2", "金克丝", "Jinx", "ORDER", False, 13, 4, 4, 6, ("3032",)),
        PlayerLiveInfo("a3", "盖伦", "Garen", "ORDER", False, 13, 4, 5, 5, ("6333",)),
        PlayerLiveInfo("a4", "阿利斯塔", "Alistar", "ORDER", False, 13, 2, 5, 11, ("3050",)),
    ]

    # Non-whitelist heroes that previously leaked 3091 in heavy AP lobbies
    for hid, starter in [("51", "3032"), ("81", "3078"), ("80", "6692"), ("98", "2502"), ("78", "3083"), ("893", "4646")]:
        assert hid not in WITS_END_NATURAL_WHITELIST_HERO_IDS
        _, recs = optimize_next_items(store, hid, (starter,), 3300.0, (), ad_allies, enemies, limit=8)
        top5 = [normalize_item_id(r.item_id) for r in recs[:5]]
        assert "3091" not in top5, f"Hero {hid} leaked 3091 into Top-5: {top5}"


def test_heavy_ap_tank_prioritizes_2504_kaenic_over_8020_when_ally_ap_low() -> None:
    store = _load_1624_store()
    enemies = _heavy_ap_enemies()
    ad_allies = [
        PlayerLiveInfo("a1", "凯特琳", "Caitlyn", "ORDER", False, 13, 5, 4, 6, ("3032",)),
        PlayerLiveInfo("a2", "金克丝", "Jinx", "ORDER", False, 13, 4, 4, 6, ("3032",)),
        PlayerLiveInfo("a3", "德莱厄斯", "Darius", "ORDER", False, 13, 4, 5, 5, ("6333",)),
        PlayerLiveInfo("a4", "墨菲特", "Malphite", "ORDER", False, 13, 2, 5, 11, ("3050",)),
    ]

    # Poppy (78) with 1 item vs heavy AP and 0 AP allies -> 2504 Kaenic strictly beats 8020 Abyssal
    _, recs_poppy = optimize_next_items(store, "78", ("3083",), 3300.0, (), ad_allies, enemies, limit=12, collect_breakdown=True)
    by_id = {normalize_item_id(r.item_id): (i, r) for i, r in enumerate(recs_poppy)}
    assert "2504" in by_id
    pos_2504, r_2504 = by_id["2504"]
    assert pos_2504 <= 2, f"Expected 2504 in Top-3 on Poppy vs heavy AP, got rank {pos_2504}: {[r.item_id for r in recs_poppy[:6]]}"
    if "8020" in by_id:
        assert r_2504.score > by_id["8020"][1].score

    # Mundo (36, self-sustain) vs heavy AP -> both 2504 and 3065 stay top tier, beating 8020
    _, recs_mundo = optimize_next_items(store, "36", ("3083",), 3300.0, (), ad_allies, enemies, limit=12)
    m_ids = [normalize_item_id(r.item_id) for r in recs_mundo]
    assert "2504" in m_ids[:4]
    assert "3065" in m_ids[:4]
    if "8020" in m_ids:
        assert m_ids.index("2504") < m_ids.index("8020")


def test_high_armor_ad_prioritizes_percent_pen_over_bork_and_cleans_irelia_starter() -> None:
    store = _load_1624_store()
    enemies = _heavy_armor_enemies()
    allies = [
        PlayerLiveInfo("a1", "拉克丝", "Lux", "ORDER", False, 14, 5, 4, 8, ("2503",)),
        PlayerLiveInfo("a2", "阿利斯塔", "Alistar", "ORDER", False, 14, 2, 5, 12, ("3050",)),
    ]

    # Irelia (39) at 1 item vs 3 armor tanks -> 3036/6694 outranks 3153 BORK
    _, recs_ir = optimize_next_items(store, "39", ("3074",), 3300.0, (), allies, enemies, limit=12, collect_breakdown=True)
    ir_ids = [normalize_item_id(r.item_id) for r in recs_ir]
    assert "3036" in ir_ids[:5]
    if "3153" in ir_ids:
        assert ir_ids.index("3036") < ir_ids.index("3153")

    # Irelia at 0 items -> starter favors 3074/6333/2517 over 3153/3078
    _, recs_ir0 = optimize_next_items(store, "39", (), 3300.0, (), allies, [], limit=6)
    assert recs_ir0[0].item_id in ("3074", "6333", "2517")


def test_role_denoising_rescues_malphite_tank_and_ashe_ad_and_ally_tank_utility() -> None:
    store = _load_1624_store()
    assert infer_unified_hero_profile("14", store) == "TANK"
    assert infer_unified_hero_profile("51", store) == "AD"
    assert infer_unified_hero_profile("22", store, my_items=("3032",)) == "AD"
    assert store.get_hero("54") is not None

    # Alistar (12) with squishy AS carries & enemy divers -> 3050/2524/3109/3190 appear in Top-5, not forced 3084 #1
    allies = [
        PlayerLiveInfo("a1", "金克丝", "Jinx", "ORDER", False, 10, 4, 3, 4, ()),
        PlayerLiveInfo("a2", "凯特琳", "Caitlyn", "ORDER", False, 10, 3, 3, 5, ()),
        PlayerLiveInfo("a3", "辛德拉", "Syndra", "ORDER", False, 10, 4, 2, 4, ()),
        PlayerLiveInfo("a4", "拉克丝", "Lux", "ORDER", False, 10, 2, 3, 7, ()),
    ]
    divers = [
        PlayerLiveInfo("e1", "劫", "Zed", "CHAOS", False, 10, 5, 3, 3, ()),
        PlayerLiveInfo("e2", "卡特琳娜", "Katarina", "CHAOS", False, 10, 5, 4, 3, ()),
        PlayerLiveInfo("e3", "艾瑞莉娅", "Irelia", "CHAOS", False, 10, 4, 3, 4, ()),
    ]
    _, recs_ali = optimize_next_items(store, "12", (), 3000.0, (), allies, divers, limit=6, game_time=360.0)
    ali_top5 = [normalize_item_id(r.item_id) for r in recs_ali[:5]]
    assert any(iid in ali_top5[:3] for iid in ("3050", "2524", "3109", "3190")), f"Alistar missing utility tank item in Top-3: {ali_top5}"
    assert ali_top5[0] != "3084"

    # DL-05 preservation: Alistar WITH 1152 Steel Your Heart still locks 3084 first
    _, recs_1152 = optimize_next_items(store, "12", (), 3300.0, ("1152",), allies, divers, limit=6)
    assert normalize_item_id(recs_1152[0].item_id) == "3084"
    plan_1152 = build_next_buy_plan(store, "12", (), 3300.0, recs_1152, selected_augments=("1152",))
    assert plan_1152 is not None and normalize_item_id(plan_1152.target.item_id) == "3084"


def test_store_static_profile_no_longer_miscounts_malphite_or_ashe_as_ap_ally() -> None:
    store = _load_1624_store()
    from hex_helper.scoring.threat_analyzer import count_team_ap_champions

    allies = [
        PlayerLiveInfo("a1", "赛恩", "Sion", "ORDER", False, 10, 1, 2, 5, ()),
        PlayerLiveInfo("a2", "艾希", "Ashe", "ORDER", False, 10, 3, 2, 4, ("3032",)),
    ]
    assert count_team_ap_champions(store, allies, "78", "TANK") == 0


def test_count_team_ap_excludes_enchanter_and_crit_ad_with_hybrid_crit_item() -> None:
    """Enchanter supports (3504 Ardent) and crit/AS AD carries (3046+3430+3302) must NOT inflate ally_ap_count."""
    store = _load_1624_store()
    from hex_helper.scoring.threat_analyzer import count_team_ap_champions

    allies = [
        PlayerLiveInfo("a1", "永恩", "Yone", "ORDER", False, 13, 12, 6, 14, ("3046", "3430", "3302")),
        PlayerLiveInfo("a2", "烈娜塔 · 戈拉斯克", "Renata", "ORDER", False, 13, 3, 5, 25, ("2526", "3222", "3504")),
        PlayerLiveInfo("a3", "图奇", "Twitch", "ORDER", False, 13, 10, 7, 12, ("3032", "3031", "4403")),
        PlayerLiveInfo("a4", "费德提克", "Fiddlesticks", "ORDER", False, 13, 9, 5, 18, ("3089", "4645", "3118")),
    ]
    assert count_team_ap_champions(store, allies, "412", "TANK") == 1


def test_amumu_3ap_allies_heavy_ap_elevates_abyssal_and_tracks_breakdown() -> None:
    """With 3 true AP allies + heavy AP enemies, Amumu(32) promotes 8020 into Top-2 and logs tank_utility/tempo_curve."""
    store = _load_1624_store()
    allies = [
        PlayerLiveInfo("a1", "梅尔", "Mel", "ORDER", False, 13, 8, 4, 12, ("2503", "4645", "3089")),
        PlayerLiveInfo("a2", "兰博", "Rumble", "ORDER", False, 13, 7, 5, 11, ("6653", "3089", "3135")),
        PlayerLiveInfo("a3", "伊芙琳", "Evelynn", "ORDER", False, 13, 9, 4, 9, ("3089", "4646", "3100")),
        PlayerLiveInfo("a4", "厄加特", "Urgot", "ORDER", False, 13, 5, 6, 10, ("3084", "3083", "2501")),
    ]
    enemies = [
        PlayerLiveInfo("e1", "莉莉娅", "Lillia", "CHAOS", False, 13, 8, 5, 11, ("6653", "4633", "3116")),
        PlayerLiveInfo("e2", "阿萝拉", "Aurora", "CHAOS", False, 13, 9, 4, 10, ("3118", "4645", "3089")),
        PlayerLiveInfo("e3", "墨菲特", "Malphite", "CHAOS", False, 13, 6, 6, 12, ("3118", "4645", "4646")),
        PlayerLiveInfo("e4", "奎桑提", "KSante", "CHAOS", False, 13, 4, 5, 10, ("2502", "3075")),
        PlayerLiveInfo("e5", "贾克斯", "Jax", "CHAOS", False, 13, 6, 5, 8, ("3078", "6610")),
    ]
    _, recs = optimize_next_items(
        store, "32", (), 3300.0, (), allies, enemies, limit=6, game_time=300.0, collect_breakdown=True
    )
    top2 = [normalize_item_id(r.item_id) for r in recs[:2]]
    assert "8020" in top2
    r8020 = next(r for r in recs if normalize_item_id(r.item_id) == "8020")
    assert r8020.score_breakdown is not None
    assert r8020.score_breakdown["tank_utility"] > 0.0
    assert "tempo_curve" in r8020.score_breakdown


def test_thresh_unowned_fun_core_survives_emergency_heavy_ap_damping() -> None:
    """Thresh with 1181+1353+3083 keeps unowned 3181 in Top-2 and drops false 8020 on 1-AP team even vs 16-kill AP carry."""
    store = _load_1624_store()
    allies = [
        PlayerLiveInfo("a1", "永恩", "Yone", "ORDER", False, 13, 10, 6, 14, ("3046", "3430", "3302")),
        PlayerLiveInfo("a2", "烈娜塔 · 戈拉斯克", "Renata", "ORDER", False, 13, 3, 5, 25, ("2526", "3222", "3504")),
        PlayerLiveInfo("a3", "图奇", "Twitch", "ORDER", False, 13, 10, 7, 12, ("3032", "3031", "4403")),
        PlayerLiveInfo("a4", "费德提克", "Fiddlesticks", "ORDER", False, 13, 9, 5, 18, ("3089", "4645", "3118")),
    ]
    enemies = [
        PlayerLiveInfo("e1", "卡尔萨斯", "Karthus", "CHAOS", False, 13, 8, 12, 20, ("3118", "3089", "3135", "2503")),
        PlayerLiveInfo("e2", "奥瑞利安索尔", "AurelionSol", "CHAOS", False, 13, 16, 6, 18, ("6657", "3116", "6653")),
        PlayerLiveInfo("e3", "莫甘娜", "Morgana", "CHAOS", False, 13, 6, 10, 22, ("2503", "6653", "3116")),
        PlayerLiveInfo("e4", "孙悟空", "MonkeyKing", "CHAOS", False, 13, 10, 12, 14, ("3078", "6333")),
        PlayerLiveInfo("e5", "乌迪尔", "Udyr", "CHAOS", False, 13, 9, 10, 15, ("3135", "6653", "4645", "3089")),
    ]
    _, recs = optimize_next_items(
        store, "412", ("3083",), 3300.0, ("1004", "1353", "2132", "1181"), allies, enemies, limit=6, game_time=480.0
    )
    top3 = [normalize_item_id(r.item_id) for r in recs[:3]]
    top4 = [normalize_item_id(r.item_id) for r in recs[:4]]
    # With 1181+1353+3083, unowned HP-scaling core (3084/3748/3181) survives emergency heavy-AP damping and drops false 8020 on 1-AP team
    assert any(iid in top3 for iid in ("3084", "3748", "3181"))
    assert "8020" not in top4


def test_counter_pools_contain_zero_aram_unavailable_items() -> None:
    """Every complete item in client counter pools must exist in real 16.24 ARAM item stats (zero 3026 ghost items)."""
    from hex_helper.scoring import matchup_optimizer as mo

    store = _load_1624_store()
    seed_totals: dict[str, int] = {}
    for hid in store._heroes:
        for iid, rec in store.get_hero_item_recs(hid).items():
            seed_totals[iid] = seed_totals.get(iid, 0) + rec.games

    valid_cheap_or_mayhem_items = {"3123", "3916", "3140", "4011"}  # 3 cheap counter components + Mayhem Sword of Blossoming Dawn
    pool_ids: set[str] = set(mo.ARMOR_DEFENSE_ITEMS) | set(mo.MR_DEFENSE_ITEMS) | set(mo.SHIELD_BREAK_ITEMS)
    for items in mo.PROFILE_COUNTER_ITEMS.values():
        pool_ids.update(items)

    ghosts = [iid for iid in sorted(pool_ids) if iid not in valid_cheap_or_mayhem_items and seed_totals.get(iid, 0) == 0]
    assert ghosts == [], f"ARAM-unavailable items leaked into counter pools: {ghosts}"
    assert "3026" not in pool_ids


def test_caitlyn_no_3026_and_bt_ahead_of_ranged_dd_slot2() -> None:
    """Caitlyn(51) with 1 item must never see banned 3026 and must not let ranged 6333 jump ahead of 3072 via melee tempo."""
    store = _load_1624_store()
    allies = [
        PlayerLiveInfo("a1", "潘森", "Pantheon", "ORDER", False, 13, 6, 5, 10, ("6697", "6333")),
        PlayerLiveInfo("a2", "拉克丝", "Lux", "ORDER", False, 13, 7, 4, 12, ("6655", "4645")),
        PlayerLiveInfo("a3", "塔莉垭", "Taliyah", "ORDER", False, 13, 5, 4, 11, ("2503", "4645")),
        PlayerLiveInfo("a4", "梅尔", "Mel", "ORDER", False, 13, 6, 4, 10, ("2503", "3089")),
    ]
    enemies = [
        PlayerLiveInfo("e1", "卑尔维斯", "Belveth", "CHAOS", False, 13, 8, 5, 8, ("3153", "6672")),
        PlayerLiveInfo("e2", "沃利贝尔", "Volibear", "CHAOS", False, 13, 6, 6, 9, ("3084", "2502")),
        PlayerLiveInfo("e3", "崔丝塔娜", "Tristana", "CHAOS", False, 13, 7, 5, 7, ("3031", "6676")),
        PlayerLiveInfo("e4", "吉格斯", "Ziggs", "CHAOS", False, 13, 6, 4, 12, ("2503", "6653")),
        PlayerLiveInfo("e5", "奈德丽", "Nidalee", "CHAOS", False, 13, 5, 5, 11, ("6655", "4645")),
    ]
    _, recs = optimize_next_items(
        store, "51", ("6676",), 3300.0, ("1048", "1138", "2087", "1047"), allies, enemies, limit=8, game_time=480.0
    )
    ids = [normalize_item_id(r.item_id) for r in recs]
    assert "3026" not in ids
    assert "6333" not in ids[:4]
    assert "3072" in ids[:4]
    if "6333" in ids:
        assert ids.index("3072") < ids.index("6333")

    # Heavy AD lobby (85% AD) must NOT let ranged Caitlyn or Jinx put melee-biased 6333 ahead of Infinity Edge / BT
    heavy_ad_enemies = [
        PlayerLiveInfo("e1", "劫", "Zed", "CHAOS", False, 13, 12, 4, 6, ("6697", "3142", "6694")),
        PlayerLiveInfo("e2", "金克丝", "Jinx", "CHAOS", False, 13, 9, 4, 7, ("3032", "3031", "3085")),
        PlayerLiveInfo("e3", "德莱文", "Draven", "CHAOS", False, 13, 8, 5, 6, ("6676", "3031")),
        PlayerLiveInfo("e4", "潘森", "Pantheon", "CHAOS", False, 13, 7, 5, 8, ("6697", "6333")),
        PlayerLiveInfo("e5", "蕾欧娜", "Leona", "CHAOS", False, 13, 2, 6, 15, ("2502", "3075")),
    ]
    _, recs_ad_cait = optimize_next_items(
        store, "51", ("6676",), 3300.0, (), allies, heavy_ad_enemies, limit=6, game_time=480.0
    )
    ids_ad_cait = [normalize_item_id(r.item_id) for r in recs_ad_cait]
    assert ids_ad_cait[0] != "6333" and "6333" not in ids_ad_cait[:4]
    assert "3031" in ids_ad_cait[:3]


def test_naked_slot1_warmog_blocked_on_thresh_and_leona_single_as_no_bandlepipes() -> None:
    """Slot-1 naked 3083 (<2000 bonus HP) never outranks 3084/6664 on 0-item Thresh; 1361 prioritizes 6664 over 3068 vs 80% AP."""
    store = _load_1624_store()
    # Thresh 0 items with 1361 (no HP augment) vs heavy AP
    allies_th = [
        PlayerLiveInfo("a1", "诺提勒斯", "Nautilus", "ORDER", False, 9, 2, 3, 6, ()),
        PlayerLiveInfo("a2", "佐伊", "Zoe", "ORDER", False, 9, 4, 2, 5, ()),
        PlayerLiveInfo("a3", "泽丽", "Zeri", "ORDER", False, 9, 5, 2, 4, ()),
        PlayerLiveInfo("a4", "格雷福斯", "Graves", "ORDER", False, 9, 3, 3, 5, ()),
    ]
    enemies_th = [
        PlayerLiveInfo("e1", "维克托", "Viktor", "CHAOS", False, 9, 4, 2, 5, ("2503",)),
        PlayerLiveInfo("e2", "萨勒芬妮", "Seraphine", "CHAOS", False, 9, 2, 2, 8, ("3118",)),
        PlayerLiveInfo("e3", "赵信", "XinZhao", "CHAOS", False, 9, 4, 3, 5, ("6610",)),
        PlayerLiveInfo("e4", "费德提克", "Fiddlesticks", "CHAOS", False, 9, 4, 2, 6, ("3118",)),
        PlayerLiveInfo("e5", "辛吉德", "Singed", "CHAOS", False, 9, 3, 4, 5, ("6653",)),
    ]
    th_th, recs_th = optimize_next_items(
        store, "412", (), 3300.0, ("3264", "1361", "1333", "2077"), allies_th, enemies_th, limit=6, game_time=240.0
    )
    ids_th = [normalize_item_id(r.item_id) for r in recs_th]
    assert ids_th[0] == "6664"
    assert "3083" not in ids_th[:4]
    plan_th = build_next_buy_plan(
        store, "412", (), 3300.0, recs_th, threat=th_th, game_time=240.0, selected_augments=("3264", "1361", "1333", "2077")
    )
    assert plan_th is not None and normalize_item_id(plan_th.target.item_id) == "6664"
    assert plan_th.remaining_build_ids[:2] == ("6664", "3068")

    # Leona 0 items with only 1 AS carry ally (Lucian) vs 80% AD -> 2524 not injected, 2502 in Top-2
    allies_leo = [
        PlayerLiveInfo("a1", "维迦", "Veigar", "ORDER", False, 10, 4, 3, 6, ()),
        PlayerLiveInfo("a2", "纳尔", "Gnar", "ORDER", False, 10, 3, 3, 5, ()),
        PlayerLiveInfo("a3", "卢锡安", "Lucian", "ORDER", False, 10, 5, 3, 4, ()),
        PlayerLiveInfo("a4", "瑞兹", "Ryze", "ORDER", False, 10, 4, 3, 5, ()),
    ]
    enemies_leo = [
        PlayerLiveInfo("e1", "泽丽", "Zeri", "CHAOS", False, 10, 6, 3, 4, ("3032",)),
        PlayerLiveInfo("e2", "凯隐", "Kayn", "CHAOS", False, 10, 5, 4, 5, ("6697",)),
        PlayerLiveInfo("e3", "塔姆", "TahmKench", "CHAOS", False, 10, 2, 3, 8, ("3084",)),
        PlayerLiveInfo("e4", "赛娜", "Senna", "CHAOS", False, 10, 4, 3, 7, ("6676",)),
        PlayerLiveInfo("e5", "厄运小姐", "MissFortune", "CHAOS", False, 10, 5, 3, 6, ("6676",)),
    ]
    _, recs_leo = optimize_next_items(
        store, "89", (), 3300.0, ("1401", "1028", "2077"), allies_leo, enemies_leo, limit=6, game_time=300.0
    )
    ids_leo = [normalize_item_id(r.item_id) for r in recs_leo]
    assert "2524" not in ids_leo[:4]
    assert "3083" not in ids_leo[:3]
    assert "2502" in ids_leo[:2]


def test_ap_profile_blocks_tank_aura_items_like_knights_vow_3109() -> None:
    """Zero-AP tank aura items (3109/3050/2524/3190) must never leak into AP mage profile (e.g. AP Blitzcrank with 1030+3059)."""
    store = _load_1624_store()
    allies = [
        PlayerLiveInfo("a1", "墨菲特", "Malphite", "ORDER", False, 10, 2, 3, 6, ()),
        PlayerLiveInfo("a2", "卡尔萨斯", "Karthus", "ORDER", False, 10, 4, 4, 7, ("3118",)),
        PlayerLiveInfo("a3", "彗", "Hwei", "ORDER", False, 10, 5, 2, 6, ("2503",)),
        PlayerLiveInfo("a4", "亚索", "Yasuo", "ORDER", False, 10, 4, 4, 5, ("3032",)),
    ]
    enemies = [
        PlayerLiveInfo("e1", "维克托", "Viktor", "CHAOS", False, 10, 5, 3, 6, ("2503",)),
        PlayerLiveInfo("e2", "拉克丝", "Lux", "CHAOS", False, 10, 4, 3, 7, ("6655",)),
        PlayerLiveInfo("e3", "辛德拉", "Syndra", "CHAOS", False, 10, 5, 2, 5, ("3118",)),
        PlayerLiveInfo("e4", "德莱文", "Draven", "CHAOS", False, 10, 4, 4, 4, ("6676",)),
        PlayerLiveInfo("e5", "蕾欧娜", "Leona", "CHAOS", False, 10, 1, 5, 10, ("2502",)),
    ]
    _, recs = optimize_next_items(
        store, "53", (), 3300.0, ("1373", "1030", "3059", "1333"), allies, enemies, limit=6, game_time=240.0
    )
    ids = [normalize_item_id(r.item_id) for r in recs]
    assert not (set(ids) & {"3109", "3050", "2524", "3190"})
    # Slot-1 6653 (-2.0%p on Blitzcrank) must NOT overpower 3118 with unscaled +3.80 tank_shred
    assert ids[0] != "6653"


def test_heavy_ap_lobby_suppresses_single_ad_armor_tag_on_trundle() -> None:
    """In a >=65% AP lobby, single AD enemy must NOT grant armor_defense/+防AD tag to 6333 at Slot 1."""
    store = _load_1624_store()
    allies = [
        PlayerLiveInfo("a1", "纳尔", "Gnar", "ORDER", False, 7, 1, 2, 3, ()),
        PlayerLiveInfo("a2", "赫卡里姆", "Hecarim", "ORDER", False, 7, 2, 2, 2, ()),
        PlayerLiveInfo("a3", "努努和威朗普", "Nunu", "ORDER", False, 7, 1, 2, 4, ()),
        PlayerLiveInfo("a4", "潘森", "Pantheon", "ORDER", False, 7, 2, 1, 2, ()),
    ]
    enemies = [
        PlayerLiveInfo("e1", "阿狸", "Ahri", "CHAOS", False, 7, 2, 1, 3, ("3089",)),
        PlayerLiveInfo("e2", "兰博", "Rumble", "CHAOS", False, 7, 2, 2, 3, ("4645",)),
        PlayerLiveInfo("e3", "孙悟空", "MonkeyKing", "CHAOS", False, 7, 2, 1, 2, ("4645",)),
        PlayerLiveInfo("e4", "韦鲁斯", "Varus", "CHAOS", False, 7, 5, 1, 2, ("3087",)),
        PlayerLiveInfo("e5", "德莱厄斯", "Darius", "CHAOS", False, 7, 1, 2, 1, ("6676",)),
    ]
    _, recs = optimize_next_items(
        store, "48", (), 3300.0, ("1004", "1333"), allies, enemies, limit=6, game_time=180.0, collect_breakdown=True
    )
    r6333 = next((r for r in recs if normalize_item_id(r.item_id) == "6333"), None)
    if r6333 is not None and r6333.score_breakdown is not None:
        assert r6333.score_breakdown["armor_defense"] == 0.0
        assert r6333.score_breakdown["tempo_curve"] == 0.0
        assert "防AD" not in r6333.tags


def test_hybrid_profile_blocks_support_tank_aura_items() -> None:
    """HYBRID profile must block zero-damage tank aura items (3109/3050/2524/3190) in both helper and optimizer."""
    from hex_helper.scoring.matchup_optimizer import _is_item_off_active_profile

    store = _load_1624_store()
    for iid in ("3109", "3050", "2524", "3190"):
        assert _is_item_off_active_profile(store, iid, "HYBRID", hero_id="145") is True
    # Live optimize_next_items check on Kai'Sa (145) in HYBRID profile (with AP+AD items)
    allies = [
        PlayerLiveInfo("a1", "蕾欧娜", "Leona", "ORDER", False, 11, 2, 3, 8, ("2502",)),
        PlayerLiveInfo("a2", "金克丝", "Jinx", "ORDER", False, 11, 5, 3, 5, ("3032",)),
        PlayerLiveInfo("a3", "艾希", "Ashe", "ORDER", False, 11, 4, 3, 7, ("3032",)),
        PlayerLiveInfo("a4", "阿狸", "Ahri", "ORDER", False, 11, 5, 2, 6, ("3118",)),
    ]
    enemies = [
        PlayerLiveInfo("e1", "拉克丝", "Lux", "CHAOS", False, 11, 4, 3, 7, ("6655",)),
        PlayerLiveInfo("e2", "维克托", "Viktor", "CHAOS", False, 11, 5, 3, 5, ("2503",)),
        PlayerLiveInfo("e3", "布里茨", "Blitzcrank", "CHAOS", False, 11, 2, 4, 8, ("3118",)),
        PlayerLiveInfo("e4", "厄运小姐", "MissFortune", "CHAOS", False, 11, 5, 4, 4, ("6676",)),
        PlayerLiveInfo("e5", "墨菲特", "Malphite", "CHAOS", False, 11, 2, 4, 9, ("3068",)),
    ]
    _, recs = optimize_next_items(
        store, "145", ("3124", "3115"), 3300.0, ("1004",), allies, enemies, limit=8, game_time=540.0
    )
    ids = [normalize_item_id(r.item_id) for r in recs]
    assert not (set(ids) & {"3109", "3050", "2524", "3190"})


def test_slot1_carry_def_scale_blocks_naked_banshee_3102_rush_on_ap_malphite() -> None:
    """At 0 complete items, AP carries must not receive reactive MR defense bonuses that vault 3102 over 3118."""
    store = _load_1624_store()
    allies = [
        PlayerLiveInfo("a1", "布里茨", "Blitzcrank", "ORDER", False, 7, 1, 2, 4, ()),
        PlayerLiveInfo("a2", "卡尔萨斯", "Karthus", "ORDER", False, 7, 2, 2, 3, ()),
        PlayerLiveInfo("a3", "彗", "Hwei", "ORDER", False, 7, 2, 1, 4, ()),
        PlayerLiveInfo("a4", "凯特琳", "Caitlyn", "ORDER", False, 7, 3, 2, 2, ()),
    ]
    enemies = [
        PlayerLiveInfo("e1", "克格莫", "KogMaw", "CHAOS", False, 7, 4, 2, 2, ("3003",)),
        PlayerLiveInfo("e2", "嘉文四世", "JarvanIV", "CHAOS", False, 7, 3, 3, 4, ("6698",)),
        PlayerLiveInfo("e3", "瑟提", "Sett", "CHAOS", False, 7, 3, 2, 3, ("3084",)),
        PlayerLiveInfo("e4", "阿利斯塔", "Alistar", "CHAOS", False, 7, 1, 2, 5, ("6664",)),
        PlayerLiveInfo("e5", "泽拉斯", "Xerath", "CHAOS", False, 7, 2, 2, 4, ("4646",)),
    ]
    _, recs = optimize_next_items(
        store, "54", (), 3300.0, ("1129", "1088"), allies, enemies, limit=6, game_time=180.0, collect_breakdown=True
    )
    ids = [normalize_item_id(r.item_id) for r in recs]
    assert ids[0] == "3118"
    r3102 = next((r for r in recs if normalize_item_id(r.item_id) == "3102"), None)
    if r3102 is not None and r3102.score_breakdown is not None:
        assert r3102.score_breakdown["mr_defense"] == 0.0


def test_destiny_3081_retires_special_template_once_first_legendary_owned_on_brand() -> None:
    """Once >=1 legendary is owned, 3081 must retire its generic 8010/4629/3139 template so Brand keeps 6653 #1 and drops 4629."""
    store = _load_1624_store()
    allies = [
        PlayerLiveInfo("a1", "奈德丽", "Nidalee", "ORDER", False, 14, 7, 6, 12, ("6655", "4645", "3089")),
        PlayerLiveInfo("a2", "加里奥", "Galio", "ORDER", False, 14, 5, 7, 15, ("3084", "3083", "4633")),
        PlayerLiveInfo("a3", "古拉加斯", "Gragas", "ORDER", False, 14, 6, 6, 14, ("6655", "4646", "3089")),
        PlayerLiveInfo("a4", "菲奥娜", "Fiora", "ORDER", False, 14, 8, 7, 9, ("3074", "6610", "6333")),
    ]
    enemies = [
        PlayerLiveInfo("e1", "派克", "Pyke", "CHAOS", False, 14, 9, 4, 10, ("6697", "6699", "6696")),
        PlayerLiveInfo("e2", "塔姆", "TahmKench", "CHAOS", False, 14, 9, 7, 13, ("3084", "2510", "3083")),
        PlayerLiveInfo("e3", "拉克丝", "Lux", "CHAOS", False, 14, 4, 9, 14, ("6655", "4645", "3089")),
        PlayerLiveInfo("e4", "德莱文", "Draven", "CHAOS", False, 14, 16, 9, 9, ("6676", "3031", "3033")),
        PlayerLiveInfo("e5", "婕拉", "Zyra", "CHAOS", False, 14, 7, 9, 15, ("2503", "3165", "6653")),
    ]
    _, recs = optimize_next_items(
        store,
        "63",
        ("4646", "2503"),
        3300.0,
        ("3081", "1205", "1194", "3079"),
        allies,
        enemies,
        limit=6,
        game_time=660.0,
        collect_breakdown=True,
    )
    ids = [normalize_item_id(r.item_id) for r in recs]
    assert "4629" not in ids[:4], f"Generic 3081 item 4629 must not leak into Brand Top-4: {ids[:4]}"
    assert "3089" in ids[:4], f"Brand core 3089 should return to Top-4 after 3081 retires: {ids[:4]}"
    assert "6653" in ids[:6] or "4645" in ids[:3]
    for r in recs[:6]:
        assert not any("首件传说装绑定" in t for t in r.tags)
        assert r.score_breakdown["destiny_synergy"] == 0.0

    # Isolated 3081-only check with >=1 legendary owned: must be 100% identical to selected_augments=()
    _, recs_3081_only = optimize_next_items(
        store,
        "63",
        ("4646", "2503"),
        3300.0,
        ("3081",),
        allies,
        enemies,
        limit=6,
        game_time=660.0,
        collect_breakdown=True,
    )
    _, recs_no_aug = optimize_next_items(
        store,
        "63",
        ("4646", "2503"),
        3300.0,
        (),
        allies,
        enemies,
        limit=6,
        game_time=660.0,
        collect_breakdown=True,
    )
    assert [(r.item_id, r.score) for r in recs_3081_only] == [(r.item_id, r.score) for r in recs_no_aug]
    for r in recs_3081_only:
        assert r.score_breakdown["destiny_synergy"] == 0.0
        assert r.score_breakdown["augment_synergy"] == 0.0


def test_shadowflame_4645_has_zero_legacy_shield_cut_while_serpents_fang_keeps_it() -> None:
    """Modern 4645 Shadowflame has Cinderbloom (<40% HP crit) and zero anti-shield passive; only 6695 gets shield_cut."""
    store = _load_1624_store()
    shield_enemies = [
        PlayerLiveInfo("e1", "塔姆", "TahmKench", "CHAOS", False, 14, 6, 4, 12, ("3084", "3083")),
        PlayerLiveInfo("e2", "拉克丝", "Lux", "CHAOS", False, 14, 5, 5, 14, ("6655", "3089")),
        PlayerLiveInfo("e3", "卡尔玛", "Karma", "CHAOS", False, 14, 4, 4, 16, ("6617", "3107")),
        PlayerLiveInfo("e4", "璐璐", "Lulu", "CHAOS", False, 14, 2, 5, 18, ("6617", "3504")),
        PlayerLiveInfo("e5", "金克丝", "Jinx", "CHAOS", False, 14, 10, 6, 8, ("3032", "3031")),
    ]
    thr_ap, recs_ap = optimize_next_items(
        store, "63", ("4646", "2503"), 3300.0, (), (), shield_enemies, limit=12, game_time=660.0, collect_breakdown=True
    )
    assert thr_ap.enemy_shield_score >= 3.0
    r4645 = next((r for r in recs_ap if normalize_item_id(r.item_id) == "4645"), None)
    if r4645 is not None and r4645.score_breakdown is not None:
        assert r4645.score_breakdown["shield_cut"] == 0.0
        assert not any("护盾" in rsn for rsn in r4645.reasons)

    # AD Serpent's Fang (6695) still triggers shield_cut normally
    _, recs_ad = optimize_next_items(
        store, "238", ("6697",), 3300.0, (), (), shield_enemies, limit=8, game_time=540.0, collect_breakdown=True
    )
    r6695 = next((r for r in recs_ad if normalize_item_id(r.item_id) == "6695"), None)
    assert r6695 is not None and r6695.score_breakdown["shield_cut"] >= 4.8
