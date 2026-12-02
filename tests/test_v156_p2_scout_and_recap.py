"""Regression tests for P2-5 P0-3/P0-4: LobbyScout unrated/450 cleanup, ChampSelect 10-bench & band forwarding, and 4-template Recap ai_highlight."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QLabel

from hex_helper.aram_elo.protocol import hash_puuid
from hex_helper.data.provider import CoreBuild, DatasetDescriptor, HeroStat, ItemStaticInfo
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import DataStore
from hex_helper.game.lobby_scout import scout_lobby_readonly
from hex_helper.game.models import ChampSelectState
from hex_helper.ui.champ_select_ui import ChampSelectOverlay
from hex_helper.ui.match_recap_card import (
    RECAP_TEMPLATE_ORDER,
    MatchRecapData,
    render_match_recap_image,
)


def _qt_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _count_pixel_diffs(img_a: QImage, img_b: QImage) -> int:
    assert img_a.size() == img_b.size()
    diffs = 0
    for y in range(0, img_a.height(), 2):
        for x in range(0, img_a.width(), 2):
            if img_a.pixelColor(x, y) != img_b.pixelColor(x, y):
                diffs += 1
    return diffs


def _count_web_orange_hits(img: QImage) -> int:
    hits = 0
    for y in range(0, img.height(), 4):
        for x in range(0, img.width(), 4):
            c = img.pixelColor(x, y)
            if abs(c.red() - 255) <= 12 and abs(c.green() - 90) <= 12 and abs(c.blue() - 31) <= 12:
                hits += 1
    return hits


def _make_store(tmp_path: Path) -> DataStore:
    static = StaticAssetsManager(tmp_path / "cache")
    static.items = {
        "6655": ItemStaticInfo("6655", "卢登的伙伴", 2850, ("SpellDamage",), {"FlatMagicDamageMod": 100.0}, "", "complete_equipment"),
        "3084": ItemStaticInfo("3084", "心之钢", 3000, ("Health",), {"FlatHPPoolMod": 900.0, "FlatArmorMod": 40.0}, "", "complete_equipment"),
        "3031": ItemStaticInfo("3031", "无尽之刃", 3400, ("Damage", "CriticalStrike"), {"FlatPhysicalDamageMod": 70.0, "FlatCritChanceMod": 0.25}, "", "complete_equipment"),
    }
    store = DataStore(static)
    store.descriptor = DatasetDescriptor("16.23", "normal", "常规", "patches/16.23/normal", "2026-12-01", True)
    heroes = {
        "1": HeroStat("1", "黑暗之女", "安妮", 50000, 26000, 0.52, 0.04, 15, False),
        "2": HeroStat("2", "狂战士", "奥拉夫", 50000, 25000, 0.50, 0.04, 30, False),
        "3": HeroStat("3", "正义巨像", "加里奥", 50000, 25500, 0.51, 0.04, 22, False),
        "4": HeroStat("4", "卡牌大师", "崔斯特", 50000, 24500, 0.49, 0.04, 40, False),
        "5": HeroStat("5", "德邦总管", "赵信", 50000, 26500, 0.53, 0.05, 10, False),
        "6": HeroStat("6", "无畏战车", "厄加特", 50000, 27000, 0.54, 0.05, 8, False),
        "7": HeroStat("7", "诡术妖姬", "乐芙兰", 50000, 24000, 0.48, 0.04, 55, False),
        "8": HeroStat("8", "猩红收割者", "弗拉基米尔", 50000, 25750, 0.515, 0.04, 18, False),
        "9": HeroStat("9", "远古恐惧", "费德提克", 50000, 26250, 0.525, 0.04, 12, False),
        "10": HeroStat("10", "正义天使", "凯尔", 50000, 27500, 0.55, 0.05, 4, False),
        "11": HeroStat("11", "无极剑圣", "易", 50000, 25250, 0.505, 0.04, 26, False),
        "12": HeroStat("12", "牛头酋长", "阿利斯塔", 50000, 25800, 0.516, 0.04, 16, False),
        "13": HeroStat("13", "符文法师", "瑞兹", 50000, 24800, 0.496, 0.04, 44, False),
        "14": HeroStat("14", "亡灵战神", "赛恩", 50000, 26800, 0.536, 0.05, 9, False),
        "15": HeroStat("15", "战争女神", "希维尔", 50000, 25900, 0.518, 0.04, 14, False),
    }
    store._heroes = heroes
    store._has_high_band = True
    store._high_heroes = {
        hid: HeroStat(
            hid,
            h.name,
            h.title,
            2000,
            1160 if hid == "7" else int(round(2000 * h.win_rate)),
            0.58 if hid == "7" else h.win_rate,
            h.pick_rate,
            1 if hid == "7" else h.rank,
            False,
        )
        for hid, h in heroes.items()
    }
    for hid in heroes:
        item = "3084" if hid in ("3", "12", "14") else ("3031" if hid in ("5", "11", "15") else "6655")
        store._core_builds[hid] = [CoreBuild((item,), True, 5000, 2600, 0.52, 0.3)]
    return store


def test_lobby_scout_strips_450_marks_unrated_and_computes_zero_pii_context(tmp_path: Path) -> None:
    store = _make_store(tmp_path)

    class _MixedLobbyLcu:
        def get_current_summoner(self) -> dict[str, Any]:
            return {"puuid": "ally-1"}

        def get_gameflow_session(self) -> dict[str, Any]:
            return {
                "gameData": {
                    "teamOne": [
                        {"puuid": "ally-1", "summonerName": "SecretAllyOne", "championId": 5},
                        {"puuid": "ally-2", "summonerName": "SecretAllyTwo", "championId": 10},
                    ],
                    "teamTwo": [
                        {"puuid": "enemy-carry", "summonerName": "SecretEnemyCarry", "championId": 6},
                        {"puuid": "enemy-weak", "summonerName": "SecretEnemyWeak", "championId": 7},
                        {"puuid": "enemy-450", "summonerName": "SecretClassicAram", "championId": 1},
                        {"puuid": "enemy-hidden", "summonerName": "SecretHidden", "championId": 2},
                    ],
                }
            }

        def get_ranked_stats(self, puuid: str) -> dict[str, Any] | None:
            return {
                "ally-1": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "DIAMOND", "division": "II"}}},
                "ally-2": None,
                "enemy-carry": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "MASTER", "division": "I"}}},
                "enemy-weak": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "SILVER", "division": "IV"}}},
                "enemy-450": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "GOLD", "division": "I"}}},
                "enemy-hidden": {"queueMap": {"RANKED_SOLO_5x5": {"tier": "EMERALD", "division": "I"}}},
            }.get(puuid)

        def get_match_history(self, puuid: str, count: int = 15) -> list[dict[str, Any]]:
            if puuid == "ally-1":
                return [
                    {"gameId": 1000 + i, "queueId": 2400, "gameMode": "KIWI", "participants": [{"stats": {"win": True, "kills": 12, "deaths": 4, "assists": 14}}]}
                    for i in range(8)
                ]
            if puuid == "ally-2":
                # Unranked SR tier, but played real 2400 Mayhem -> neutral 2000 baseline (never 0 or 1900 fake unrated)
                return [
                    {"gameId": 1100 + i, "queueId": 2400, "gameMode": "MAYHEM", "participants": [{"stats": {"win": i < 4, "kills": 9, "deaths": 5, "assists": 12}}]}
                    for i in range(5)
                ]
            if puuid == "enemy-carry":
                return [
                    {"gameId": 2000 + i, "queueId": 2400, "gameMode": "KIWI", "participants": [{"stats": {"win": True, "kills": 14, "deaths": 3, "assists": 12}}]}
                    for i in range(10)
                ]
            if puuid == "enemy-weak":
                return [
                    {"gameId": 2000 + i, "queueId": 2400, "gameMode": "KIWI", "participants": [{"stats": {"win": False, "kills": 2, "deaths": 11, "assists": 4}}]}
                    for i in range(4)
                ]
            if puuid == "enemy-450":
                # Classic ARAM 450 with gameMode="ARAM" (and even spoofed "KIWI") must NEVER be counted!
                return [
                    {"gameId": 3000 + i, "queueId": 450, "gameMode": "ARAM", "participants": [{"stats": {"win": True, "kills": 15, "deaths": 2, "assists": 20}}]}
                    for i in range(8)
                ] + [
                    {"gameId": 3100, "queueId": 450, "gameMode": "KIWI", "participants": [{"stats": {"win": True, "kills": 20, "deaths": 1, "assists": 20}}]}
                ]
            return []

    snap = scout_lobby_readonly(_MixedLobbyLcu(), store=store, pace_s=0.0)  # type: ignore[arg-type]
    assert snap is not None

    c_ally2 = next(c for c in snap.my_team if c.puuid == "ally-2")
    assert c_ally2.is_unrated is False
    assert 1200 <= c_ally2.hex_rating <= 4200

    c_450 = next(c for c in snap.enemy_team if c.puuid == "enemy-450")
    assert c_450.aram_games == 0
    assert c_450.hex_rating == 0
    assert c_450.is_unrated is True

    c_hidden = next(c for c in snap.enemy_team if c.puuid == "enemy-hidden")
    assert c_hidden.hidden_history is True
    assert c_hidden.hex_rating == 0
    assert c_hidden.is_unrated is True
    assert c_hidden.rank_label == "暂无评分"

    c_carry = next(c for c in snap.enemy_team if c.puuid == "enemy-carry")
    c_weak = next(c for c in snap.enemy_team if c.puuid == "enemy-weak")
    assert c_carry.premade_group != "" and c_carry.premade_group == c_weak.premade_group
    assert snap.top_enemy_card is not None and snap.top_enemy_card.puuid == "enemy-carry"

    ctx = snap.to_coach_context()
    assert ctx["top_enemy_champion"] == "无畏战车"
    assert ctx["top_enemy_rating"] == c_carry.hex_rating
    assert ctx["unrated_enemy_count"] == 2  # enemy-450 + enemy-hidden
    expected_my_avg = sum(c.hex_rating for c in snap.my_team if not c.is_unrated) / 2.0
    expected_en_avg = (c_carry.hex_rating + c_weak.hex_rating) / 2.0
    assert ctx["team_elo_gap"] == int(round(expected_my_avg - expected_en_avg))
    assert "enemy_weak_link" in ctx
    assert "诡术妖姬" in ctx["enemy_weak_link"]
    assert "4连败" in ctx["enemy_weak_link"]

    serialized = json.dumps(ctx, ensure_ascii=False)
    for pii in ("puuid", "ally-1", "ally-2", "enemy-carry", "enemy-weak", "enemy-450", "enemy-hidden", "SecretAllyOne", "SecretEnemyCarry", "SecretClassicAram", "SecretHidden"):
        assert pii not in serialized


def test_lobby_scout_never_promotes_unrated_to_top_enemy_and_accepts_elo_lookup(tmp_path: Path) -> None:
    store = _make_store(tmp_path)

    class _OnlyHiddenAnd450EnemyLcu:
        def get_gameflow_session(self) -> dict[str, Any]:
            return {
                "gameData": {
                    "teamOne": [{"puuid": "ally-h", "summonerName": "AllyHidden", "championId": 1}],
                    "teamTwo": [
                        {"puuid": "en-h", "summonerName": "EnemyHidden", "championId": 2},
                        {"puuid": "en-450", "summonerName": "Enemy450", "championId": 3},
                    ],
                }
            }

        def get_ranked_stats(self, _puuid: str) -> dict[str, Any]:
            return {"queueMap": {"RANKED_SOLO_5x5": {"tier": "CHALLENGER", "division": "I"}}}

        def get_match_history(self, puuid: str, count: int = 15) -> list[dict[str, Any]]:
            if puuid == "en-450":
                return [{"gameId": 5001, "queueId": 450, "gameMode": "ARAM", "participants": [{"stats": {"win": True, "kills": 10, "deaths": 1, "assists": 10}}]}]
            return []

    snap_unrated = scout_lobby_readonly(_OnlyHiddenAnd450EnemyLcu(), store=store, my_puuid="ally-h", pace_s=0.0)  # type: ignore[arg-type]
    assert snap_unrated is not None
    assert snap_unrated.mvp_card is None
    assert snap_unrated.top_enemy_card is None
    assert snap_unrated.mvp_lead_gap == 0
    ctx_unrated = snap_unrated.to_coach_context()
    assert ctx_unrated["top_enemy_champion"] == ""
    assert ctx_unrated["top_enemy_rating"] == 0
    assert ctx_unrated["ally_mvp_champion"] == ""
    assert ctx_unrated["ally_mvp_rating"] == 0
    assert ctx_unrated["unrated_enemy_count"] == 2
    assert ctx_unrated["team_elo_gap"] == 0
    assert "enemy_weak_link" not in ctx_unrated

    # Server HexElo lookup via sha256 puuid_hash promotes rated hidden player cleanly without leaking weak_link == top_enemy
    elo_lookup = {
        hash_puuid("en-h"): {"rated": True, "rating": 3480, "games": 28},
        hash_puuid("ally-h"): {"is_rated": True, "display_rating": 3120, "games_count": 19},
    }
    snap_rated = scout_lobby_readonly(
        _OnlyHiddenAnd450EnemyLcu(),  # type: ignore[arg-type]
        store=store,
        my_puuid="ally-h",
        pace_s=0.0,
        elo_lookup=elo_lookup,
    )
    assert snap_rated is not None
    assert snap_rated.mvp_card is not None and snap_rated.mvp_card.hex_rating == 3480
    assert snap_rated.top_enemy_card is not None and snap_rated.top_enemy_card.hex_rating == 3480
    assert snap_rated.mvp_lead_gap == 360
    ctx_rated = snap_rated.to_coach_context()
    assert ctx_rated["top_enemy_champion"] == "狂战士"
    assert ctx_rated["top_enemy_rating"] == 3480
    assert ctx_rated["ally_mvp_champion"] == "黑暗之女"
    assert ctx_rated["ally_mvp_rating"] == 3120
    assert ctx_rated["unrated_enemy_count"] == 1
    assert ctx_rated["team_elo_gap"] == -360
    assert "enemy_weak_link" not in ctx_rated


def test_champ_select_renders_all_10_bench_champions_and_forwards_band_mode(tmp_path: Path) -> None:
    app = _qt_app()
    store = _make_store(tmp_path)

    bench_ids = ("6", "7", "8", "9", "10", "11", "12", "13", "14", "15")
    state = ChampSelectState(
        queue_id=2400,
        game_mode="KIWI",
        is_mayhem=True,
        my_hero_id="1",
        team_hero_ids=("1", "2", "3", "4", "5"),
        bench_hero_ids=bench_ids,
    )
    ov = ChampSelectOverlay()
    try:
        ov.update_state(state, store, data_band_mode="high")
        app.processEvents()

        row_texts = [lbl.text() for lbl in ov.rows_body.findChildren(QLabel)]
        assert any("备战席 · 可立即换取 (10)" in t for t in row_texts)
        for hid in bench_ids:
            hname = store._heroes[hid].name
            assert any(hname == t for t in row_texts), f"Missing bench hero {hname}"
        # Hero 7 (诡术妖姬) uses 58.0% high-band winrate instead of 48.0% all-band winrate
        assert any("58.0%" in t for t in row_texts)
        assert "高分5%" in ov.patch_lbl.text()
    finally:
        ov.close()
        app.processEvents()


def test_match_recap_all_4_templates_visibly_render_ai_highlight_without_web_orange(tmp_path: Path) -> None:
    _qt_app()

    def _stub_icon(name: str, color: str) -> str:
        p = tmp_path / f"{name}.png"
        im = QImage(48, 48, QImage.Format.Format_ARGB32)
        im.fill(QColor(color))
        assert im.save(str(p), "PNG")
        return str(p)

    base_kw: dict[str, Any] = dict(
        hero_id="145",
        hero_name="卡莎",
        hero_alias="Kaisa",
        hero_icon_path=_stub_icon("hero_145", "#0AC8B9"),
        won=1,
        kda="16/4/24",
        duration_s=1040,
        team_kills="50 : 38",
        is_first_prismatic=True,
        augments=(
            ("双刀流", "prismatic"),
            ("踢踏舞", "prismatic"),
            ("物法皆修", "gold"),
            ("灵巧", "silver"),
        ),
        augment_icon_paths=tuple(_stub_icon(f"aug_{i}", "#C8AA6E") for i in range(4)),
        combo_title="双刀流特效机关枪 · 满配成型",
        combo_completed=True,
        item_entries=tuple(
            (nm, _stub_icon(f"it_{i}", "#3B82F6"))
            for i, nm in enumerate(("海妖杀手", "鬼索的狂暴之刃", "破败王者之刃", "卢安娜的飓风", "死亡之舞", "狂战士胫甲"))
        ),
        final_stats={"ad": 480.0, "ap": 320.0, "hp": 4200.0, "ah": 115.0, "armor": 165.0, "mr": 140.0, "as": 2.75, "ms": 445.0},
        damage_dealt=74500,
        damage_share=0.36,
        damage_taken=38200,
        heal_and_shield=16400,
        gold_earned=21400,
        kill_participation=0.80,
        match_score=14.6,
        rating_grade="S+",
        mvp_badge="MVP",
        dataset_patch="26.23",
    )

    hl = "第12分钟果断补出死亡之舞顶住刺客爆发，末波团战双刀流收割四杀定胜局。"
    for tpl_id in RECAP_TEMPLATE_ORDER:
        img_empty = render_match_recap_image(MatchRecapData(**base_kw, ai_highlight=""), template=tpl_id)
        img_ws = render_match_recap_image(MatchRecapData(**base_kw, ai_highlight="   \n  "), template=tpl_id)
        img_hl = render_match_recap_image(MatchRecapData(**base_kw, ai_highlight=hl), template=tpl_id)

        assert img_ws.bits().tobytes() == img_empty.bits().tobytes()
        diff_px = _count_pixel_diffs(img_empty, img_hl)
        assert diff_px > 20, f"Template {tpl_id} did not visibly render ai_highlight (diff={diff_px})"
        assert _count_web_orange_hits(img_hl) == 0

        # Ensure fallback mode (no final_stats, no items) also renders ai_highlight cleanly
        img_fb_empty = render_match_recap_image(
            MatchRecapData(hero_id="145", hero_name="卡莎", won=0, kda="4/8/10", ai_highlight=""),
            template=tpl_id,
        )
        img_fb_hl = render_match_recap_image(
            MatchRecapData(hero_id="145", hero_name="卡莎", won=0, kda="4/8/10", ai_highlight=hl),
            template=tpl_id,
        )
        assert _count_pixel_diffs(img_fb_empty, img_fb_hl) > 20
        assert _count_web_orange_hits(img_fb_hl) == 0

        # Preserve diagonal_hologram dark center gutter at x=548..558, y=384..462
        if tpl_id == "diagonal_hologram":
            gutter_bright = 0
            for y in range(384, 462, 3):
                for x in (548, 550, 556, 558):
                    c = img_hl.pixelColor(x, y)
                    luma = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
                    if luma > 75.0:
                        gutter_bright += 1
            assert gutter_bright == 0
