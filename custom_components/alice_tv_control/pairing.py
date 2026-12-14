"""Scoped device pairing, role-based authorization, and anti-proxy guards."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import ipaddress
import re
import secrets
import time
from typing import Any
from urllib.parse import urlencode

DEVICE_ROLE_VIEW = "view"
DEVICE_ROLE_PTZ = "ptz"
DEVICE_ROLE_ADMIN = "admin"
VALID_DEVICE_ROLES: tuple[str, ...] = (
    DEVICE_ROLE_VIEW,
    DEVICE_ROLE_PTZ,
    DEVICE_ROLE_ADMIN,
)

_ROLE_RANK = {
    DEVICE_ROLE_VIEW: 1,
    DEVICE_ROLE_PTZ: 2,
    DEVICE_ROLE_ADMIN: 3,
}

PAIRING_TTL_SECONDS = 180.0
PICKUP_TTL_SECONDS = 60.0
PANEL_SESSION_TTL_SECONDS = 43200.0
MAX_PENDING_PAIRINGS = 20

PROXY_HEADERS: frozenset[str] = frozenset(
    {"x-forwarded-for", "forwarded", "cf-connecting-ip", "x-real-ip"}
)


def hash_device_token(token: str) -> str:
    """Return SHA-256 hex digest of a scoped device token."""
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def generate_device_token() -> str:
    """Generate a high-entropy scoped device token with `atv_` prefix."""
    return "atv_" + secrets.token_urlsafe(32)


def has_proxy_headers(headers: Mapping[str, str] | None) -> bool:
    """Return True if any reverse-proxy forwarding header is present and non-empty."""
    if not headers:
        return False
    for k, v in headers.items():
        if str(k).strip().lower() in PROXY_HEADERS and str(v or "").strip():
            return True
    return False


def is_private_lan_ip(remote_ip: str | None) -> bool:
    """Return True if `remote_ip` is a private, loopback, or link-local address."""
    if not remote_ip:
        return False
    clean_ip = remote_ip.strip().split("%", 1)[0]
    try:
        addr = ipaddress.ip_address(clean_ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_private or addr.is_loopback or addr.is_link_local)


def role_allows(role: str, required: str) -> bool:
    """Check whether `role` satisfies `required` permission level."""
    return _ROLE_RANK.get(str(role or "").strip().lower(), 0) >= _ROLE_RANK.get(
        str(required or "").strip().lower(), 99
    )


@dataclass(frozen=True)
class AuthResult:
    """Result of authorizing an incoming TV camera HTTP/WS request."""

    ok: bool
    role: str = ""
    device_id: str | None = None
    method: str = ""


def authorize_request(
    remote_ip: str | None,
    provided_token: str | None,
    expected_global_token: str | None,
    paired_devices: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    allow_lan_no_auth: bool = False,
    headers: Mapping[str, str] | None = None,
    panel_session_tokens: Sequence[str] | None = None,
) -> AuthResult:
    """Authorize request via panel session, scoped device token, legacy token, or direct LAN."""
    prov = (provided_token or "").strip()
    if prov:
        for p_tok in panel_session_tokens or ():
            if p_tok and hmac.compare_digest(prov, p_tok):
                return AuthResult(True, DEVICE_ROLE_ADMIN, None, "panel_session")

        prov_hash = hash_device_token(prov)
        if paired_devices:
            for dev_id, rec in paired_devices.items():
                if not isinstance(rec, Mapping):
                    continue
                rec_hash = str(rec.get("token_hash") or "").strip()
                if rec_hash and hmac.compare_digest(prov_hash, rec_hash):
                    role = str(rec.get("role") or DEVICE_ROLE_PTZ).strip().lower()
                    if role not in _ROLE_RANK:
                        role = DEVICE_ROLE_PTZ
                    return AuthResult(True, role, str(dev_id), "device_token")

        exp = (expected_global_token or "").strip()
        if exp and hmac.compare_digest(prov, exp):
            return AuthResult(True, DEVICE_ROLE_ADMIN, None, "access_token")

    if allow_lan_no_auth and not has_proxy_headers(headers) and is_private_lan_ip(remote_ip):
        return AuthResult(True, DEVICE_ROLE_ADMIN, None, "lan_no_auth")

    return AuthResult(False)


def build_pair_deep_link(ha_url: str, code: str, area_id: str = "") -> str:
    """Build `alicecam://pair?ha_url=...&code=...` one-time pairing URI."""
    params: dict[str, str] = {
        "ha_url": (ha_url or "").strip().rstrip("/"),
        "code": (code or "").strip(),
    }
    clean_area = (area_id or "").strip()
    if clean_area:
        params["area"] = clean_area
    return f"alicecam://pair?{urlencode(params)}"


@dataclass
class PendingTvPairing:
    """Short-lived 6-digit TV pairing request awaiting admin approval."""

    code_digits: str
    code_display: str
    poll_secret: str
    device_name: str
    remote_ip: str
    area_id: str
    expires_at: float
    approved_payload: dict[str, Any] | None = None
    pickup_expires_at: float = 0.0


@dataclass
class QrPairingGrant:
    """Short-lived single-use QR / voice deep-link pairing grant."""

    qr_ticket: str
    exchange_code: str
    name: str
    area_id: str
    role: str
    expires_at: float


class PairingStore:
    """In-memory TTL store for TV 6-digit pairing, one-time QR grants, and panel sessions."""

    def __init__(self) -> None:
        self._tv_pending: dict[str, PendingTvPairing] = {}
        self._qr_by_code: dict[str, QrPairingGrant] = {}
        self._qr_by_ticket: dict[str, QrPairingGrant] = {}
        self._panel_sessions: dict[str, float] = {}

    def _prune(self, now: float | None = None) -> float:
        cur = time.monotonic() if now is None else now
        for code in list(self._tv_pending):
            item = self._tv_pending[code]
            deadline = item.pickup_expires_at if item.approved_payload is not None else item.expires_at
            if cur >= deadline:
                self._tv_pending.pop(code, None)

        for code in list(self._qr_by_code):
            grant = self._qr_by_code[code]
            if cur >= grant.expires_at:
                self._qr_by_code.pop(code, None)
                self._qr_by_ticket.pop(grant.qr_ticket, None)

        for tok in list(self._panel_sessions):
            if cur >= self._panel_sessions[tok]:
                self._panel_sessions.pop(tok, None)

        return cur

    def start_tv_pairing(
        self,
        device_name: str,
        remote_ip: str,
        area_id: str = "",
        *,
        now: float | None = None,
    ) -> PendingTvPairing:
        cur = self._prune(now)
        if len(self._tv_pending) >= MAX_PENDING_PAIRINGS:
            oldest = min(self._tv_pending, key=lambda k: self._tv_pending[k].expires_at)
            self._tv_pending.pop(oldest, None)

        code_digits = ""
        for _ in range(10):
            cand = f"{secrets.randbelow(1_000_000):06d}"
            if cand not in self._tv_pending:
                code_digits = cand
                break
        if not code_digits:
            code_digits = f"{secrets.randbelow(1_000_000):06d}"

        entry = PendingTvPairing(
            code_digits=code_digits,
            code_display=f"{code_digits[:3]}-{code_digits[3:]}",
            poll_secret=secrets.token_urlsafe(24),
            device_name=(device_name or "Android TV").strip()[:80] or "Android TV",
            remote_ip=(remote_ip or "").strip()[:64],
            area_id=(area_id or "").strip()[:64],
            expires_at=cur + PAIRING_TTL_SECONDS,
        )
        self._tv_pending[code_digits] = entry
        return entry

    def list_pending_tv(self, *, now: float | None = None) -> list[PendingTvPairing]:
        self._prune(now)
        return [
            item
            for item in sorted(self._tv_pending.values(), key=lambda x: x.expires_at)
            if item.approved_payload is None
        ]

    def approve_tv_pairing(
        self,
        code: str,
        *,
        name: str | None = None,
        area_id: str | None = None,
        role: str = DEVICE_ROLE_PTZ,
        now: float | None = None,
    ) -> tuple[str, dict[str, Any]] | None:
        cur = self._prune(now)
        digits = re.sub(r"\D", "", str(code or ""))
        item = self._tv_pending.get(digits)
        if item is None or item.approved_payload is not None or cur >= item.expires_at:
            return None

        clean_role = str(role or DEVICE_ROLE_PTZ).strip().lower()
        if clean_role not in _ROLE_RANK:
            clean_role = DEVICE_ROLE_PTZ
        clean_name = (name if name is not None else item.device_name).strip()[:80] or "Android TV"
        clean_area = (area_id if area_id is not None else item.area_id).strip()[:64]

        device_id = f"dev_{secrets.token_hex(4)}"
        raw_token = generate_device_token()
        record: dict[str, Any] = {
            "name": clean_name,
            "area_id": clean_area,
            "role": clean_role,
            "token_hash": hash_device_token(raw_token),
            "remote_ip": item.remote_ip,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        item.approved_payload = {
            "status": "approved",
            "token": raw_token,
            "device_id": device_id,
            "area_id": clean_area,
            "role": clean_role,
        }
        item.pickup_expires_at = cur + PICKUP_TTL_SECONDS
        return device_id, record

    def reject_tv_pairing(self, code: str, *, now: float | None = None) -> bool:
        self._prune(now)
        digits = re.sub(r"\D", "", str(code or ""))
        return self._tv_pending.pop(digits, None) is not None

    def poll_tv_pairing(
        self,
        code: str,
        poll_secret: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        cur = self._prune(now)
        digits = re.sub(r"\D", "", str(code or ""))
        item = self._tv_pending.get(digits)
        if item is None:
            return {"status": "expired"}
        if not poll_secret or not hmac.compare_digest(poll_secret, item.poll_secret):
            return {"status": "invalid"}
        if item.approved_payload is not None:
            if cur >= item.pickup_expires_at:
                self._tv_pending.pop(digits, None)
                return {"status": "expired"}
            payload = dict(item.approved_payload)
            # Single-use token pickup: burn immediately so token cannot be polled twice
            self._tv_pending.pop(digits, None)
            return payload
        if cur >= item.expires_at:
            self._tv_pending.pop(digits, None)
            return {"status": "expired"}
        return {"status": "pending"}

    def create_qr_pairing(
        self,
        *,
        name: str = "Экран камер",
        area_id: str = "",
        role: str = DEVICE_ROLE_PTZ,
        ttl: float = PAIRING_TTL_SECONDS,
        now: float | None = None,
    ) -> QrPairingGrant:
        cur = self._prune(now)
        clean_role = str(role or DEVICE_ROLE_PTZ).strip().lower()
        if clean_role not in _ROLE_RANK:
            clean_role = DEVICE_ROLE_PTZ
        grant = QrPairingGrant(
            qr_ticket=secrets.token_urlsafe(18),
            exchange_code=secrets.token_urlsafe(18),
            name=(name or "Экран камер").strip()[:80] or "Экран камер",
            area_id=(area_id or "").strip()[:64],
            role=clean_role,
            expires_at=cur + max(10.0, float(ttl)),
        )
        self._qr_by_code[grant.exchange_code] = grant
        self._qr_by_ticket[grant.qr_ticket] = grant
        return grant

    def get_qr_grant_by_ticket(
        self, qr_ticket: str, *, now: float | None = None
    ) -> QrPairingGrant | None:
        self._prune(now)
        return self._qr_by_ticket.get((qr_ticket or "").strip())

    def exchange_qr_code(
        self,
        exchange_code: str,
        *,
        device_name: str = "",
        remote_ip: str = "",
        now: float | None = None,
    ) -> tuple[str, dict[str, Any], str] | None:
        cur = self._prune(now)
        code = (exchange_code or "").strip()
        grant = self._qr_by_code.pop(code, None)
        if grant is None:
            return None
        self._qr_by_ticket.pop(grant.qr_ticket, None)
        if cur >= grant.expires_at:
            return None

        device_id = f"dev_{secrets.token_hex(4)}"
        raw_token = generate_device_token()
        clean_name = (device_name or "").strip()[:80] or grant.name
        record: dict[str, Any] = {
            "name": clean_name,
            "area_id": grant.area_id,
            "role": grant.role,
            "token_hash": hash_device_token(raw_token),
            "remote_ip": (remote_ip or "").strip()[:64],
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        return device_id, record, raw_token

    def issue_panel_session_token(
        self, *, ttl: float = PANEL_SESSION_TTL_SECONDS, now: float | None = None
    ) -> str:
        cur = self._prune(now)
        if len(self._panel_sessions) >= 64:
            oldest = min(self._panel_sessions, key=self._panel_sessions.__getitem__)
            self._panel_sessions.pop(oldest, None)
        tok = "psess_" + secrets.token_urlsafe(32)
        self._panel_sessions[tok] = cur + max(60.0, float(ttl))
        return tok

    def active_panel_tokens(self, *, now: float | None = None) -> list[str]:
        self._prune(now)
        return list(self._panel_sessions.keys())
