"""Unit and UI tests for paid-only QQ community group unlock (v1.5.2.2)."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

import hex_helper.edition as edition_mod
from hex_helper.config import AppConfig
from hex_helper.ui.account_dialogs import (
    COMMUNITY_GROUP_LOCK_REASON,
    CommunityGroupDialog,
    is_paid_community_unlocked,
    resolve_community_qq_group,
)
from hex_helper.ui.lookup_window import LookupWindow


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_paid_community_unlock_predicates_and_resolution() -> None:
    for locked_wallet in (
        None,
        {},
        {"id": 10, "username": "free_user", "role": "user", "status": "active", "balance_credits": 450, "total_recharged_fen": 0},
        {"id": 11, "username": "gift_user", "role": "user", "status": "active", "balance_credits": 1450, "total_recharged_fen": 0},
        {"id": 12, "username": "banned_vip", "role": "user", "status": "banned", "total_recharged_fen": 500},
    ):
        assert is_paid_community_unlocked(locked_wallet) is False
        assert resolve_community_qq_group(locked_wallet) == ""

    for unlocked_wallet in (
        {"id": 20, "username": "vip5", "role": "user", "status": "active", "total_recharged_fen": 500},
        {"id": 21, "username": "order_only", "role": "user", "status": "active", "total_recharged_fen": 0, "paid_order_count": 1},
        {"id": 1, "username": "admin", "role": "admin", "status": "active", "total_recharged_fen": 0},
    ):
        assert is_paid_community_unlocked(unlocked_wallet) is True
        assert resolve_community_qq_group(unlocked_wallet) == "1136073852"

    override_wallet = {
        "id": 30,
        "username": "override_user",
        "role": "user",
        "status": "active",
        "total_recharged_fen": 0,
        "community_group_unlocked": True,
        "community_qq_group": "999999999",
    }
    assert is_paid_community_unlocked(override_wallet) is True
    assert resolve_community_qq_group(override_wallet) == "999999999"


def test_community_group_dialog_states_and_clipboard(qapp: QApplication) -> None:
    # 1. Logged-out state hides group number, explains rationale, offers login CTA
    dlg_guest = CommunityGroupDialog(None, username="", logged_in=False)
    try:
        assert dlg_guest.unlocked is False
        assert "1136073852" not in dlg_guest.group_number_lbl.text()
        assert "1136073852" not in dlg_guest.account_status_lbl.text()
        assert "没有注册门槛" in dlg_guest.reason_body_lbl.text()
        assert "刷群攻击" in dlg_guest.reason_body_lbl.text()
        assert dlg_guest.reason_body_lbl.text() == COMMUNITY_GROUP_LOCK_REASON
        assert dlg_guest.copy_btn is None
        assert dlg_guest.unlock_action_btn is not None
        dlg_guest.unlock_action_btn.click()
        qapp.processEvents()
        assert dlg_guest.requested_action == "login"
    finally:
        dlg_guest.close()

    # 2. Logged-in unpaid user hides group number (and hides recharge CTA while payments are suspended)
    dlg_free = CommunityGroupDialog(
        {"id": 5, "username": "free_player", "role": "user", "status": "active", "balance_credits": 1450, "total_recharged_fen": 0},
        username="free_player",
        logged_in=True,
    )
    try:
        assert dlg_free.unlocked is False
        assert "1136073852" not in dlg_free.group_number_lbl.text()
        if edition_mod.PAYMENT_AND_REG_SUSPENDED:
            assert dlg_free.unlock_action_btn is None
        else:
            assert dlg_free.unlock_action_btn is not None
            dlg_free.unlock_action_btn.click()
            qapp.processEvents()
            assert dlg_free.requested_action == "recharge"
    finally:
        dlg_free.close()

    # 3. Banned paid user stays locked with no recharge CTA
    dlg_banned = CommunityGroupDialog(
        {"id": 6, "username": "bad_user", "role": "user", "status": "banned", "total_recharged_fen": 990},
        username="bad_user",
        logged_in=True,
    )
    try:
        assert dlg_banned.unlocked is False
        assert "1136073852" not in dlg_banned.group_number_lbl.text()
        assert dlg_banned.unlock_action_btn is None
    finally:
        dlg_banned.close()

    # 4. Paid user reveals exact QQ group number and copies to clipboard
    dlg_paid = CommunityGroupDialog(
        {"id": 7, "username": "vip_player", "role": "user", "status": "active", "total_recharged_fen": 500},
        username="vip_player",
        logged_in=True,
    )
    try:
        assert dlg_paid.unlocked is True
        assert "1136073852" in dlg_paid.group_number_lbl.text()
        assert "没有注册门槛" in dlg_paid.reason_body_lbl.text()
        assert dlg_paid.copy_btn is not None
        dlg_paid.copy_btn.click()
        qapp.processEvents()
        cb = QApplication.clipboard()
        assert cb is not None and cb.text() == "1136073852"
        assert "1136073852" in dlg_paid.copy_status_lbl.text()
    finally:
        dlg_paid.close()


def test_lookup_window_community_group_entry_layout_and_live_unlock(qapp: QApplication) -> None:
    prev_ed = edition_mod._COMPILED_EDITION
    try:
        edition_mod._COMPILED_EDITION = "commercial"
        lw = LookupWindow(AppConfig())
        lw.resize(940, 610)
        lw._switch_page(2, force=True)
        lw.show()
        qapp.processEvents()

        assert lw.community_group_btn is not None
        assert lw.account_group_btn is not None

        # Free user -> masked badge
        lw.set_account_state(
            "free_tester",
            {"id": 9, "balance_credits": 450, "total_recharged_fen": 0, "ai_cutoff": False, "ai_enabled": True},
        )
        qapp.processEvents()
        assert "1136073852" not in lw.account_group_btn.text()
        assert "付费解锁" in lw.account_group_btn.text()

        # Paid recharge -> live unlock without restart
        lw.set_account_state(
            "vip_tester",
            {"id": 9, "balance_credits": 5450, "total_recharged_fen": 500, "ai_cutoff": False, "ai_enabled": True},
        )
        qapp.processEvents()
        assert "1136073852" in lw.account_group_btn.text()

        # Zero overlap on footer buttons and account user row at minimum 940x610 size
        footer_btns = [b for b in (lw.cal_btn, lw.feedback_btn, lw.community_group_btn, lw.footer_coach_btn) if b.isVisible()]
        for i in range(len(footer_btns)):
            for j in range(i + 1, len(footer_btns)):
                assert not footer_btns[i].geometry().intersects(footer_btns[j].geometry())

        assert not lw.account_user_lbl.geometry().intersects(lw.account_group_btn.geometry())
        lw.hide()
        lw.close()
    finally:
        edition_mod._COMPILED_EDITION = prev_ed
