"""Unit tests for scoped device pairing, role permissions, and anti-proxy guards."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

PKG_DIR = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "alice_tv_control"
)


def _load_pairing():
    pkg_name = "alice_tv_control_pairing_pkg"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(PKG_DIR)]  # type: ignore[attr-defined]
        sys.modules[pkg_name] = pkg
    full = f"{pkg_name}.pairing"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PKG_DIR / "pairing.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


pairing = _load_pairing()


def test_proxy_headers_block_lan_no_auth_bypass() -> None:
    # Direct private LAN with allow_lan_no_auth=True succeeds
    ok_direct = pairing.authorize_request(
        "192.168.31.104",
        None,
        "global-secret",
        allow_lan_no_auth=True,
        headers={"Host": "192.168.31.30:8123"},
    )
    assert ok_direct.ok is True
    assert ok_direct.method == "lan_no_auth"

    # Reverse-proxy forwarding headers must block allow_lan_no_auth even from 127.0.0.1
    for hdr_name, hdr_val in (
        ("X-Forwarded-For", "8.8.8.8"),
        ("x-real-ip", "1.2.3.4"),
        ("Forwarded", "for=8.8.8.8"),
        ("CF-Connecting-IP", "8.8.8.8"),
    ):
        denied = pairing.authorize_request(
            "127.0.0.1",
            None,
            "global-secret",
            allow_lan_no_auth=True,
            headers={hdr_name: hdr_val},
        )
        assert denied.ok is False, f"{hdr_name} should block unauthenticated LAN access"

    # Valid scoped device token still works behind a proxy
    dev_tok = pairing.generate_device_token()
    devices = {"dev_1": {"name": "Tablet", "role": "view", "token_hash": pairing.hash_device_token(dev_tok)}}
    allowed_tok = pairing.authorize_request(
        "127.0.0.1",
        dev_tok,
        None,
        devices,
        allow_lan_no_auth=True,
        headers={"X-Forwarded-For": "8.8.8.8"},
    )
    assert allowed_tok.ok is True
    assert allowed_tok.role == "view"
    assert allowed_tok.device_id == "dev_1"
    assert allowed_tok.method == "device_token"


def test_role_hierarchy_and_revocation() -> None:
    assert pairing.role_allows("view", "view") is True
    assert pairing.role_allows("view", "ptz") is False
    assert pairing.role_allows("view", "admin") is False
    assert pairing.role_allows("ptz", "view") is True
    assert pairing.role_allows("ptz", "ptz") is True
    assert pairing.role_allows("ptz", "admin") is False
    assert pairing.role_allows("admin", "admin") is True

    tok = pairing.generate_device_token()
    h = pairing.hash_device_token(tok)
    assert tok not in h  # plaintext is never stored in record hash

    devices = {"dev_a": {"name": "Kiosk", "role": "ptz", "token_hash": h}}
    assert pairing.authorize_request("8.8.8.8", tok, None, devices, allow_lan_no_auth=False).ok is True
    # Revoking removes device record -> immediate 403
    devices.pop("dev_a")
    assert pairing.authorize_request("8.8.8.8", tok, None, devices, allow_lan_no_auth=False).ok is False


def test_tv_six_digit_pairing_lifecycle() -> None:
    store = pairing.PairingStore()
    pending = store.start_tv_pairing("Mi Box S", "192.168.31.120", area_id="gostinaia", now=100.0)
    assert len(pending.code_digits) == 6 and pending.code_digits.isdigit()
    assert pending.code_display == f"{pending.code_digits[:3]}-{pending.code_digits[3:]}"

    # Wrong poll secret must be rejected
    assert store.poll_tv_pairing(pending.code_digits, "wrong-secret", now=105.0)["status"] == "invalid"
    assert store.poll_tv_pairing(pending.code_display, pending.poll_secret, now=105.0)["status"] == "pending"

    approved = store.approve_tv_pairing(
        pending.code_display, name="Гостиная ТВ", area_id="gostinaia", role="ptz", now=110.0
    )
    assert approved is not None
    dev_id, rec = approved
    assert dev_id.startswith("dev_")
    assert rec["name"] == "Гостиная ТВ"
    assert rec["role"] == "ptz"
    assert "token" not in rec  # only SHA-256 token_hash persisted

    # Single-use pickup: first poll returns token, second poll sees burned/expired
    first = store.poll_tv_pairing(pending.code_digits, pending.poll_secret, now=111.0)
    assert first["status"] == "approved"
    assert first["token"].startswith("atv_")
    assert pairing.hash_device_token(first["token"]) == rec["token_hash"]

    second = store.poll_tv_pairing(pending.code_digits, pending.poll_secret, now=112.0)
    assert second["status"] == "expired"
    assert "token" not in second


def test_qr_one_time_exchange_and_panel_session() -> None:
    store = pairing.PairingStore()
    grant = store.create_qr_pairing(name="Планшет кухня", area_id="kukhnia", role="view", now=200.0)
    assert store.get_qr_grant_by_ticket(grant.qr_ticket, now=201.0) is not None

    link = pairing.build_pair_deep_link("http://10.0.0.10:8123/", grant.exchange_code, grant.area_id)
    assert link.startswith("alicecam://pair?")
    assert "kukhnia" in link

    exchanged = store.exchange_qr_code(grant.exchange_code, device_name="Honor Pad", remote_ip="10.0.0.25", now=205.0)
    assert exchanged is not None
    dev_id, rec, raw_tok = exchanged
    assert rec["role"] == "view"
    assert rec["name"] == "Honor Pad"
    assert pairing.hash_device_token(raw_tok) == rec["token_hash"]

    # Ticket and exchange code are burned immediately after first exchange
    assert store.get_qr_grant_by_ticket(grant.qr_ticket, now=206.0) is None
    assert store.exchange_qr_code(grant.exchange_code, now=206.0) is None

    # Panel session token authorizes admin without LAN bypass
    p_tok = store.issue_panel_session_token(now=300.0)
    auth = pairing.authorize_request(
        "8.8.8.8",
        p_tok,
        None,
        allow_lan_no_auth=False,
        panel_session_tokens=store.active_panel_tokens(now=305.0),
    )
    assert auth.ok is True
    assert auth.role == "admin"
    assert auth.method == "panel_session"

    views_text = (PKG_DIR / "camera_views.py").read_text(encoding="utf-8")
    assert "fetchWithAuth" in views_text
    assert 'querySelector("home-assistant")' in views_text
    assert 'localStorage.getItem("hassTokens")' in views_text
    assert "secure=_is_https_request(request)" in views_text

