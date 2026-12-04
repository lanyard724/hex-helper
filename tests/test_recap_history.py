"""Tests for local-only ARAM: Mayhem FIFO-20 recap history store & controller integration."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtWidgets import QApplication

from hex_helper.data.recap_history import (
    MAX_RECAP_HISTORY,
    MIN_RECAP_DURATION_S,
    RecapHistoryStore,
    get_recap_history_path,
    is_eligible_mayhem_recap,
)
from hex_helper.data.recap_models import MatchRecapData


def _qt_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _sample_recap(
    *,
    hero_id: str = "145",
    hero_name: str = "卡莎",
    duration_s: int = 920,
    game_id: int = 1001,
    queue_id: int = 2400,
    kda: str = "15/4/18",
) -> MatchRecapData:
    return MatchRecapData(
        hero_id=hero_id,
        hero_name=hero_name,
        won=1,
        kda=kda,
        duration_s=duration_s,
        team_kills="45:32",
        augments=(("双刀流", "gold"), ("炼狱契约", "prismatic")),
        item_entries=(("鬼索的狂暴之刃", ""),),
        damage_dealt=42000,
        damage_share=0.31,
        gold_earned=16200,
        player_name="阿岚#CN1",
        game_id=game_id,
        queue_id=queue_id,
    )


def test_history_path_respects_hex_helper_data_dir(tmp_path: Path, monkeypatch) -> None:
    custom_dir = tmp_path / "isolated_hex"
    monkeypatch.setenv("HEX_HELPER_DATA_DIR", str(custom_dir))
    assert get_recap_history_path() == custom_dir / "recap_history.json"


def test_mayhem_queue_and_duration_gate(tmp_path: Path) -> None:
    store = RecapHistoryStore(tmp_path / "recap_history.json")
    base = _sample_recap(duration_s=MIN_RECAP_DURATION_S, queue_id=0)

    for bad_qid in (0, 420, 450, 1700, 9999):
        bad_rec = _sample_recap(duration_s=MIN_RECAP_DURATION_S, queue_id=bad_qid, game_id=5000 + bad_qid)
        assert not is_eligible_mayhem_recap(bad_rec, is_non_mayhem=False, queue_id=bad_qid)
        assert store.append_match(bad_rec, is_non_mayhem=False, queue_id=bad_qid, game_id=5000 + bad_qid) is None

    # Explicit non-mayhem queue_id rejects even if recap payload carries stale 2400
    assert not is_eligible_mayhem_recap(_sample_recap(duration_s=MIN_RECAP_DURATION_S, queue_id=2400), is_non_mayhem=False, queue_id=450)
    assert store.append_match(base, is_non_mayhem=True, queue_id=2400, game_id=5001) is None

    short = _sample_recap(duration_s=179, game_id=5002, queue_id=2400)
    assert not is_eligible_mayhem_recap(short, is_non_mayhem=False, queue_id=2400)
    assert store.append_match(short, is_non_mayhem=False, queue_id=2400, game_id=5002) is None

    empty_hero = MatchRecapData(hero_id="", hero_name="", duration_s=600, queue_id=2400)
    assert store.append_match(empty_hero, is_non_mayhem=False, queue_id=2400, game_id=5003) is None
    assert len(store.entries) == 0

    for idx, qid in enumerate((2400, 2401, 2402), start=1):
        ent = store.append_match(
            _sample_recap(game_id=6000 + idx, queue_id=qid),
            is_non_mayhem=False,
            queue_id=qid,
            game_id=6000 + idx,
            played_at_ms=1_733_000_000_000 + idx * 1000,
        )
        assert ent is not None
        assert ent.queue_id == qid
    assert len(store.entries) == 3

    # Reload from disk verifies filter persists & non-mayhem entries injected into JSON are skipped
    reloaded = RecapHistoryStore(tmp_path / "recap_history.json")
    assert [e.queue_id for e in reloaded.entries] == [2402, 2401, 2400]


def test_fifo_20_eviction_dedup_update_delete_clear(tmp_path: Path) -> None:
    hp = tmp_path / "recap_history.json"
    store = RecapHistoryStore(hp)

    for i in range(1, 26):
        store.append_match(
            _sample_recap(hero_id=str(100 + i), game_id=10_000 + i, kda=f"{i}/2/10"),
            is_non_mayhem=False,
            queue_id=2400,
            game_id=10_000 + i,
            played_at_ms=1_733_100_000_000 + i * 10_000,
        )

    assert len(store.entries) == MAX_RECAP_HISTORY == 20
    gids = [e.game_id for e in store.entries]
    assert gids[0] == 10_025
    assert gids[-1] == 10_006
    assert all(old not in gids for old in (10_001, 10_002, 10_003, 10_004, 10_005))

    # Dedup on existing game_id replaces & promotes cleanly without exceeding 20
    dup = store.append_match(
        _sample_recap(hero_id="110", game_id=10_010, kda="30/1/12"),
        is_non_mayhem=False,
        queue_id=2400,
        game_id=10_010,
        played_at_ms=1_733_200_000_000,
    )
    assert dup is not None
    assert len(store.entries) == 20
    assert store.entries[0].game_id == 10_010
    assert store.entries[0].recap.kda == "30/1/12"
    assert sum(1 for e in store.entries if e.game_id == 10_010) == 1

    # Update hydrated icon paths preserving metadata
    refreshed = MatchRecapData(**{**dup.recap.__dict__, "skin_center_path": "C:/fake/center.jpg"})
    assert store.update_entry_recap(dup.entry_id, refreshed) is True
    assert store.entries[0].recap.skin_center_path == "C:/fake/center.jpg"

    # Delete entry persists across reload
    assert store.delete_entry(dup.entry_id) is True
    reloaded = RecapHistoryStore(hp)
    assert len(reloaded.entries) == 19
    assert all(e.entry_id != dup.entry_id for e in reloaded.entries)

    # Clear persists across reload
    reloaded.clear()
    assert RecapHistoryStore(hp).entries == ()


def test_corrupt_json_fallback_and_thread_safety(tmp_path: Path) -> None:
    hp = tmp_path / "recap_history.json"
    hp.write_text("{not valid json!!!", encoding="utf-8")
    store = RecapHistoryStore(hp)
    assert store.entries == ()

    def _push(idx: int) -> None:
        store.append_match(
            _sample_recap(game_id=20_000 + idx, hero_name=f"英雄{idx}"),
            is_non_mayhem=False,
            queue_id=2400,
            game_id=20_000 + idx,
            played_at_ms=1_733_300_000_000 + idx,
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(_push, range(1, 31)))

    final = RecapHistoryStore(hp)
    assert len(final.entries) == 20


def test_controller_startup_unlock_without_lcu_backfill(tmp_path: Path, monkeypatch) -> None:
    _qt_app()
    monkeypatch.setenv("HEX_HELPER_DATA_DIR", str(tmp_path))

    from hex_helper.app import HexHelperController
    from hex_helper.config import AppConfig
    from hex_helper.ui.lookup_window import LookupWindow

    # Seed local file directly
    seed_store = RecapHistoryStore()
    ent = seed_store.append_match(
        _sample_recap(hero_id="145", hero_name="卡莎", game_id=8888, queue_id=2400),
        is_non_mayhem=False,
        queue_id=2400,
        game_id=8888,
    )
    assert ent is not None

    ctrl = HexHelperController.__new__(HexHelperController)
    ctrl.cfg = AppConfig()
    ctrl._last_recap_data = None
    ctrl._active_recap_entry_id = ""
    ctrl._active_recap_dialog = None
    ctrl._recap_history = RecapHistoryStore()
    ctrl._recap_icon_fetching = set()
    ctrl.store = type("DummyStore", (), {"static": None})()
    ctrl.lookup_window = LookupWindow(AppConfig())

    class ForbiddenLcu:
        def __getattr__(self, name: str):
            raise AssertionError(f"LCU history must never be queried on startup: {name}")

    ctrl.lcu = ForbiddenLcu()
    assert not ctrl.lookup_window.recap_btn.isEnabled()

    assert ctrl._restore_recap_from_local_history() is True
    assert ctrl.lookup_window.recap_btn.isEnabled()
    assert ctrl._last_recap_data is not None and ctrl._last_recap_data.hero_name == "卡莎"

    # Deleting the sole entry re-locks recap_btn cleanly
    ctrl._on_delete_recap_history(ent.entry_id)
    assert not ctrl.lookup_window.recap_btn.isEnabled()
    assert ctrl._last_recap_data is None
