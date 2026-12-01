"""Unit and UI tests for the one-time 1,000-credit milestone gratitude dialog (v1.5.2.1)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from hex_helper.config import AppConfig, load_config, save_config
from hex_helper.ui.account_dialogs import (
    MILESTONE_100_GIFT_CREDITS,
    MILESTONE_100_GIFT_ELIGIBLE_USER_IDS,
    MILESTONE_100_GIFT_NOTICE_ID,
    MilestoneGiftDialog,
    build_milestone_gift_notice_key,
    should_show_milestone_gift_notice,
)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_config_acknowledged_notices_roundtrip_and_dedup(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig.from_dict(
        {
            "acknowledged_notices": [
                "  milestone_100_gift_20261129:u44  ",
                "",
                "milestone_100_gift_20261129:u44",
                "other_notice",
            ]
        }
    )
    assert cfg.acknowledged_notices == [
        "milestone_100_gift_20261129:u44",
        "other_notice",
    ]
    save_config(cfg, cfg_path)
    loaded = load_config(cfg_path)
    assert loaded.acknowledged_notices == cfg.acknowledged_notices


def test_should_show_milestone_gift_notice_eligibility() -> None:
    assert len(MILESTONE_100_GIFT_ELIGIBLE_USER_IDS) == 39

    for uid in (3, 5, 45):
        eligible, key = should_show_milestone_gift_notice(
            {"id": uid, "username": f"u{uid}", "role": "user", "status": "active"},
            [],
        )
        assert eligible is True
        assert key == build_milestone_gift_notice_key(uid)

        # Already acknowledged -> suppressed
        eligible_after, key_after = should_show_milestone_gift_notice(
            {"id": uid, "username": f"u{uid}", "role": "user", "status": "active"},
            [key],
        )
        assert eligible_after is False
        assert key_after == key

    # Skipped accounts (admin, banned smoke tests, test hh* accounts) & future registrations
    for skipped_wallet in (
        {"id": 1, "username": "admin", "role": "admin", "status": "active"},
        {"id": 2, "username": "smoke_7e5ac67b", "role": "user", "status": "banned"},
        {"id": 4, "username": "https_smoke_1f51c78b", "role": "user", "status": "banned"},
        {"id": 9, "username": "hhmd27prlr", "role": "user", "status": "active"},
        {"id": 10, "username": "hhpbbh5hla", "role": "user", "status": "active"},
        {"id": 11, "username": "hhrcs9bdem", "role": "user", "status": "active"},
        {"id": 46, "username": "new_user", "role": "user", "status": "active"},
        {"id": 100, "username": "future_user", "role": "user", "status": "active"},
    ):
        eligible, _ = should_show_milestone_gift_notice(skipped_wallet, [])
        assert eligible is False

    # Global notice ID fallback also suppresses
    eligible_bare, _ = should_show_milestone_gift_notice(
        {"id": 45, "role": "user", "status": "active"},
        [MILESTONE_100_GIFT_NOTICE_ID],
    )
    assert eligible_bare is False


def test_milestone_gift_dialog_renders_and_accepts(qapp: QApplication) -> None:
    dlg = MilestoneGiftDialog(
        "月莹理",
        gift_credits=MILESTONE_100_GIFT_CREDITS,
        current_balance=7152.482,
        tier="auto",
    )
    try:
        assert "百人里程碑回馈" in dlg.windowTitle()
        assert "1,000 积分" in dlg.badge_lbl.text()
        body = dlg.body_lbl.text()
        assert "月莹理" in body
        assert "16 个版本" in body
        assert "100 位" in body
        assert "1,000 积分" in body
        assert "7,152 积分" in body
        dlg.ok_btn.click()
        qapp.processEvents()
        assert dlg.result() == dlg.DialogCode.Accepted
    finally:
        dlg.close()
