"""V1.6.3 Task 1 & Task 2 regression tests: 16.24 equipment denominator, static roles/defense, and 26.23 cleanup."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from hex_helper.data.dataset_sync import OPTIONAL_DATASET_FILES
from hex_helper.data.provider import DatasetDescriptor, HeroStat, ItemRecStat
from hex_helper.data.recap_models import (
    MatchRecapData,
    match_recap_from_dict,
    match_recap_to_dict,
    meta_parts,
)
from hex_helper.data.special_builds import BUNDLED_DB_PATH, SpecialAugmentDatabase
from hex_helper.data.static_assets import StaticAssetsManager
from hex_helper.data.store import (
    DataStore,
    _parse_equipment_rec_hero_games,
    _resolve_equipment_rec_hero_games,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
BUNDLED_SEED_ROOT = REPO_ROOT / "build" / "bundled_seed"
BUNDLED_1624_NORMAL = BUNDLED_SEED_ROOT / "datasets" / "16.24" / "normal"
ASSETS_DIR = REPO_ROOT / "src" / "hex_helper" / "assets"


def _load_1624_store(seed_dir: Path, *, cache_dir: Path | None = None) -> DataStore:
    static = StaticAssetsManager(cache_dir or seed_dir, fetcher=lambda u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store.load_from_dir(
        DatasetDescriptor(
            patch="16.24",
            mode="normal",
            mode_label="常规",
            path="patches/16.24/normal",
            snapshot_at="2026-12-13T11:00:00+08:00",
            bands=True,
            seq=27,
        ),
        seed_dir / "datasets" / "16.24" / "normal",
    )
    return store


def test_optional_dataset_files_include_equipment_denominators() -> None:
    assert "hero_items_raw.json" in OPTIONAL_DATASET_FILES
    assert "equipment_recommendation_heroes.json" in OPTIONAL_DATASET_FILES
    assert "equipment_heroes.json" in OPTIONAL_DATASET_FILES


def test_resolve_equipment_rec_hero_games_helper_and_parser() -> None:
    recs = {
        "3084": ItemRecStat("3084", 5677299, 3140610, 0.553187, False),
        "3083": ItemRecStat("3083", 4483760, 2472993, 0.551544, False),
    }
    assert _resolve_equipment_rec_hero_games(639255, recs, 5851707) == 5851707
    assert _resolve_equipment_rec_hero_games(639255, recs, 0) == 5677299
    assert _resolve_equipment_rec_hero_games(9000000, recs, 0) == 9000000
    assert _resolve_equipment_rec_hero_games(0, None, 0) == 1

    assert _parse_equipment_rec_hero_games({"223": {"games": 5851707}}) == {"223": 5851707}
    assert _parse_equipment_rec_hero_games([{"heroId": "223", "games": 12345}]) == {"223": 12345}
    assert _parse_equipment_rec_hero_games({"heroes": [{"hero_id": 54, "games": 9876}]}) == {"54": 9876}


def test_1624_bundled_seed_all_173_heroes_pr_le_1_and_missing_sidecar_fallback(tmp_path: Path) -> None:
    erh_path = BUNDLED_1624_NORMAL / "equipment_recommendation_heroes.json"
    assert erh_path.is_file()

    # 1. With equipment_recommendation_heroes.json present in bundled 16.24/normal
    store = _load_1624_store(BUNDLED_SEED_ROOT)
    heroes = store.all_heroes()
    assert len(heroes) == 173

    tahm = store.get_hero("223")
    assert tahm is not None
    tahm_equip_g = store.get_equipment_rec_hero_games("223")
    expected_erh = json.loads(erh_path.read_text(encoding="utf-8"))["223"]["games"]
    assert tahm_equip_g == expected_erh
    assert tahm_equip_g != tahm.games
    assert store.has_high_augments() is True
    tahm_recs = store.get_hero_item_recs("223")
    assert tahm_recs["3084"].games / tahm_equip_g <= 1.0

    for h in heroes:
        denom = store.get_equipment_rec_hero_games(h.hero_id)
        assert denom > 0
        recs = store.get_hero_item_recs(h.hero_id)
        for iid, rec in recs.items():
            pr = rec.games / denom
            assert pr <= 1.0 + 1e-9, f"Hero {h.hero_id} item {iid} PR inflated: {pr:.4f}"

    # Tank Engine (1353) gating evaluates PR with real equipment denominator without amplification
    db = SpecialAugmentDatabase(bundled_path=BUNDLED_DB_PATH, user_override_path=tmp_path / "none.json")
    sp_tahm = db.resolve_for_hero(store, "1353", "223")
    assert sp_tahm is not None and "3084" in sp_tahm.force_items

    # 2. Missing equipment_recommendation_heroes.json falls back cleanly without 14.3x amplification
    fb_seed = tmp_path / "seed_no_erh"
    shutil.copytree(BUNDLED_SEED_ROOT / "static", fb_seed / "static")
    fb_ds = fb_seed / "datasets" / "16.24" / "normal"
    fb_ds.mkdir(parents=True, exist_ok=True)
    for json_file in BUNDLED_1624_NORMAL.glob("*.json"):
        if json_file.name in {"equipment_recommendation_heroes.json", "equipment_heroes.json"}:
            continue
        shutil.copy2(json_file, fb_ds / json_file.name)

    store_fb = _load_1624_store(fb_seed, cache_dir=tmp_path / "cache_fb")
    fb_tahm_denom = store_fb.get_equipment_rec_hero_games("223")
    fb_tahm_max = max(r.games for r in store_fb.get_hero_item_recs("223").values())
    assert fb_tahm_denom >= fb_tahm_max
    for h in store_fb.all_heroes():
        denom = store_fb.get_equipment_rec_hero_games(h.hero_id)
        for iid, rec in store_fb.get_hero_item_recs(h.hero_id).items():
            assert (rec.games / denom) <= 1.0 + 1e-9, f"Fallback hero {h.hero_id} item {iid} PR > 1.0"


def test_static_assets_hero_roles_and_defense_cover_all_173_heroes() -> None:
    static = StaticAssetsManager(BUNDLED_SEED_ROOT, fetcher=lambda u: b"{}")
    static.load_cached()
    heroes_1624 = json.loads((BUNDLED_1624_NORMAL / "heroes.json").read_text(encoding="utf-8"))

    assert len(heroes_1624) == 173
    assert len(static.hero_roles) >= 173
    assert len(static.hero_defense) >= 173

    for hid in heroes_1624:
        roles = static.hero_roles.get(hid)
        assert isinstance(roles, tuple) and len(roles) >= 1, f"Missing hero_roles for {hid}"
        assert all(isinstance(r, str) and r and r == r.lower() for r in roles)
        defense = static.hero_defense.get(hid)
        assert isinstance(defense, int) and 0 <= defense <= 10, f"Invalid hero_defense for {hid}: {defense}"

    assert "tank" in static.hero_roles["54"]
    assert static.hero_defense["54"] >= 7
    assert "marksman" in static.hero_roles["222"]
    assert static.hero_defense["222"] <= 4


def test_assets_zero_2623_and_2134_surge_field_integrity() -> None:
    sig_text = (ASSETS_DIR / "hero_signature_builds.json").read_text(encoding="utf-8")
    assert "26.23" not in sig_text
    assert "16.23" not in sig_text
    sig_json = json.loads(sig_text)
    assert sig_json["patch"] == "26.24 (16.24)"
    assert len(sig_json["heroes"]) == 173

    sp_text = (ASSETS_DIR / "special_augment_builds.json").read_text(encoding="utf-8")
    assert "26.23" not in sp_text
    assert "16.23" not in sp_text
    sp_json = json.loads(sp_text)
    sp_by_id = {str(e["id"]): e for e in sp_json["archetypes"]}
    assert "2134" not in sp_by_id
    assert sp_by_id["3081"]["mechanic"] == "绑定特定传说成装大幅提升其综合强度(按全英雄实测胜率择优)"

    short_mech = json.loads((ASSETS_DIR / "augment_short_mechanics.json").read_text(encoding="utf-8"))
    assert "2134" in short_mech.get("mechanics", {}) and short_mech["mechanics"]["2134"]

    combos = json.loads((ASSETS_DIR / "augment_combos.json").read_text(encoding="utf-8"))
    assert "2134" in combos.get("augment_axes", {}) and len(combos["augment_axes"]["2134"]) >= 1


def test_preflight_setup_wizard_recap_and_lookup_zero_2623(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QApplication, QLabel
    from hex_helper.config import AppConfig
    from hex_helper.game.lol_locator import LolInstallInfo
    from hex_helper.setup import preflight
    from hex_helper.ui.lookup_window import LookupWindow
    from hex_helper.ui.setup_wizard import SetupWizardDialog

    monkeypatch.setenv("HEX_HELPER_DATA_DIR", str(tmp_path / "appdata"))
    app = QApplication.instance() or QApplication([])

    # 1. Preflight positive checks (both seeded and missing-seed paths) must emit zero "26.23"
    seed_dir = tmp_path / "bundled_seed"
    ds_seed = seed_dir / "datasets" / "16.24" / "normal"
    ds_seed.mkdir(parents=True)
    (ds_seed / "heroes.json").write_text('{"1": {}}', encoding="utf-8")
    (ds_seed / "hero_augments.json").write_text('{"1": {}}', encoding="utf-8")
    lol_root = tmp_path / "LoL"
    (lol_root / "LeagueClient").mkdir(parents=True)
    (lol_root / "LeagueClient" / "LeagueClient.exe").write_bytes(b"MZ")
    (lol_root / "LeagueClient" / "lockfile").write_text("LeagueClient:1:2:pw:https", encoding="utf-8")
    fake_lol = LolInstallInfo(lol_root, lol_root / "LeagueClient", lol_root / "LeagueClient" / "lockfile", "scan")

    monkeypatch.setattr(preflight, "check_vcredist_x64", lambda: (True, "VC ok"))
    monkeypatch.setattr(preflight, "check_winrt_zh_ocr", lambda: (True, "OCR ok"))
    monkeypatch.setattr(preflight, "detect_primary_lol_install", lambda **kw: fake_lol)

    rep_ok = preflight.run_windows_preflight(AppConfig(), tmp_path / "data_ok", seed_dir_override=seed_dir)
    for item in rep_ok.items:
        assert "26.23" not in item.label
        assert "26.23" not in item.detail
        assert "26.23" not in item.fix_hint

    empty_seed = tmp_path / "empty_seed"
    empty_seed.mkdir()
    rep_empty = preflight.run_windows_preflight(AppConfig(), tmp_path / "data_empty", seed_dir_override=empty_seed)
    for item in rep_empty.items:
        assert "26.23" not in item.label
        assert "26.23" not in item.detail
        assert "26.23" not in item.fix_hint

    # 2. SetupWizardDialog rendered QLabels must emit zero "26.23"
    wizard = SetupWizardDialog(AppConfig(), rep_ok, tmp_path / "data_ok")
    wizard_texts = [lbl.text() for lbl in wizard.findChildren(QLabel)]
    assert wizard_texts
    assert all("26.23" not in t for t in wizard_texts), f"Found 26.23 in wizard: {wizard_texts}"
    wizard.close()

    # 3. LookupWindow static labels must contain zero "26.23"
    lw = LookupWindow(cfg=AppConfig())
    lw_texts = [lbl.text() for lbl in lw.findChildren(QLabel)]
    lw_texts.extend([lw.mode_normal_btn.text(), lw.mode_prism_btn.text()])
    assert all("26.23" not in t for t in lw_texts), f"Found 26.23 in LookupWindow labels"
    lw.close()
    app.processEvents()

    # 4. Recap models & templates default fallback is "26.24" while preserving explicit dataset_patch
    from hex_helper.ui.match_recap_card import render_match_recap_image

    rec = MatchRecapData(hero_id="145", hero_name="卡莎")
    assert rec.dataset_patch == "26.24"
    assert match_recap_to_dict(MatchRecapData(hero_id="145", hero_name="卡莎", dataset_patch=""))["dataset_patch"] == "26.24"
    deserialized = match_recap_from_dict({"hero_id": "145", "hero_name": "卡莎"})
    assert deserialized is not None and deserialized.dataset_patch == "26.24"
    assert "PATCH 26.24" in meta_parts(MatchRecapData(hero_id="145", hero_name="卡莎", dataset_patch=""))
    assert "PATCH 26.99" in meta_parts(MatchRecapData(hero_id="145", hero_name="卡莎", dataset_patch="26.99"))

    empty_patch_data = MatchRecapData(hero_id="145", hero_name="卡莎", kda="10/2/12", dataset_patch="")
    for tpl in ("editorial_glass", "c01_artbook_spread", "p03_magazine_cover"):
        img = render_match_recap_image(empty_patch_data, template=tpl)
        assert not img.isNull()

    for rel in (
        "src/hex_helper/data/recap_models.py",
        "src/hex_helper/ui/recap_templates_collector.py",
        "src/hex_helper/ui/recap_templates_new.py",
        "src/hex_helper/setup/preflight.py",
        "src/hex_helper/ui/setup_wizard.py",
    ):
        assert "26.23" not in (REPO_ROOT / rel).read_text(encoding="utf-8"), f"Found 26.23 in {rel}"
    for line in (REPO_ROOT / "src/hex_helper/ui/match_recap_card.py").read_text(encoding="utf-8").splitlines():
        if "dataset_patch" in line:
            assert "26.23" not in line
    for line in (REPO_ROOT / "src/hex_helper/ui/lookup_window.py").read_text(encoding="utf-8").splitlines():
        if "QLabel(" in line or "HextechModeTab(" in line or "db.patch" in line or "parts.append" in line:
            assert "26.23" not in line, f"Found 26.23 in lookup_window UI line: {line}"


def test_equipment_heroes_secondary_fallback_when_primary_missing_or_empty(tmp_path: Path) -> None:
    """When equipment_recommendation_heroes.json is missing or empty {}, fallback loads equipment_heroes.json."""
    for idx, write_empty_primary in enumerate((False, True)):
        seed_dir = tmp_path / f"seed_eq_fb_{idx}"
        shutil.copytree(BUNDLED_SEED_ROOT / "static", seed_dir / "static")
        ds_dir = seed_dir / "datasets" / "16.24" / "normal"
        ds_dir.mkdir(parents=True, exist_ok=True)
        for jf in ("heroes.json", "augments.json", "hero_augments.json", "hero_item_recommendations.json"):
            shutil.copy2(BUNDLED_1624_NORMAL / jf, ds_dir / jf)
        if write_empty_primary:
            (ds_dir / "equipment_recommendation_heroes.json").write_text("{}", encoding="utf-8")
        (ds_dir / "equipment_heroes.json").write_text(
            json.dumps({"223": {"games": 5851707}}), encoding="utf-8"
        )

        hi_dir = ds_dir / "bands" / "high"
        hi_dir.mkdir(parents=True, exist_ok=True)
        (hi_dir / "heroes.json").write_text(
            json.dumps({"223": {"name": "塔姆", "title": "河流之王", "games": 100000, "wins": 53000, "win_rate": 0.53}}),
            encoding="utf-8",
        )
        (hi_dir / "hero_item_recommendations.json").write_text(
            json.dumps({"223": {"3084": {"games": 1050000, "wins": 577500, "win_rate": 0.55}}}),
            encoding="utf-8",
        )
        if write_empty_primary:
            (hi_dir / "equipment_recommendation_heroes.json").write_text("{}", encoding="utf-8")
        (hi_dir / "equipment_heroes.json").write_text(
            json.dumps({"223": {"games": 1200000}}), encoding="utf-8"
        )

        store = _load_1624_store(seed_dir, cache_dir=tmp_path / f"cache_eq_fb_{idx}")
        assert store.get_equipment_rec_hero_games("223", band_mode="all") == 5851707
        assert store.get_equipment_rec_hero_games("223", band_mode="high") == 1200000
        hl_denom = store.get_equipment_rec_hero_games("223", band_mode="blended")
        assert hl_denom == int(round(0.5 * 5851707 + 0.5 * 1200000))
        recs_hi = store.get_hero_item_recs("223", band_mode="high")
        assert "3084" in recs_hi and recs_hi["3084"].games > 0


def test_get_hero_item_recs_handles_missing_hero_stat_with_equipment_denominator(tmp_path: Path) -> None:
    """get_hero_item_recs must not raise AttributeError when all_hero or hi_hero is None with nonzero equip denom."""
    static = StaticAssetsManager(tmp_path / "cache", fetcher=lambda _u: b"{}")
    static.load_cached()
    store = DataStore(static)
    store._has_high_band = True
    store._has_high_items = True
    store._item_recs["999"] = {"3084": ItemRecStat("3084", 100000, 54000, 0.54, False)}
    store._high_item_recs["999"] = {"3084": ItemRecStat("3084", 40000, 22400, 0.56, False)}
    store._equipment_rec_hero_games["999"] = 500000
    store._high_equipment_rec_hero_games["999"] = 100000

    # 1. Both all_hero and hi_hero missing while both independent equipment denominators > 0
    recs_both_none = store.get_hero_item_recs("999", high_weight=0.6)
    assert "3084" in recs_both_none and recs_both_none["3084"].games > 0
    assert 0.54 < recs_both_none["3084"].win_rate < 0.56

    # 2. Only all_hero missing
    store._high_heroes["999"] = HeroStat("999", "测试", "Test", 20000, 11000, 0.55, 0.05, 50)
    recs_all_none = store.get_hero_item_recs("999", high_weight=0.6)
    assert "3084" in recs_all_none and recs_all_none["3084"].games > 0

    # 3. Only hi_hero missing
    del store._high_heroes["999"]
    store._heroes["999"] = HeroStat("999", "测试", "Test", 80000, 42000, 0.525, 0.05, 50)
    recs_hi_none = store.get_hero_item_recs("999", high_weight=0.6)
    assert "3084" in recs_hi_none and recs_hi_none["3084"].games > 0
