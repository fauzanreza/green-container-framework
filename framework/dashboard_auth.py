# framework/dashboard_auth.py
# OWASP-aligned Authentication, RBAC (viewer vs admin), TOTP MFA (RFC 6238),
# and Audit Logging for HECF Dashboard — 100% Python Standard Library.

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from functools import wraps


def _pbkdf2_hash(password: str, salt: bytes, iterations: int = 120_000) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iter_s, salt_b64, dk_b64 = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iter_s))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def generate_totp(secret_b32: str, for_time: float = None, step: int = 30, digits: int = 6) -> str:
    """Generate RFC 6238 TOTP code using HMAC-SHA1 (stdlib only)."""
    t = time.time() if for_time is None else float(for_time)
    counter = int(t // step)
    # Pad Base32 secret if unpadded
    normalized = secret_b32.strip().upper().replace(" ", "")
    padding = (-len(normalized)) % 8
    key = base64.b32decode(normalized + ("=" * padding))
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10 ** digits)).zfill(digits)


def verify_totp(secret_b32: str, code: str, for_time: float = None, step: int = 30, window: int = 1) -> bool:
    """Verify RFC 6238 TOTP code with ±window time-step tolerance."""
    if not secret_b32 or not code:
        return False
    code_clean = str(code).strip()
    if not code_clean.isdigit():
        return False
    base_t = time.time() if for_time is None else float(for_time)
    for offset in range(-window, window + 1):
        expected = generate_totp(secret_b32, for_time=base_t + offset * step, step=step)
        if hmac.compare_digest(code_clean, expected):
            return True
    return False


class DashboardAuthManager:
    """
    Lightweight Auth + RBAC + TOTP MFA + JSONL Audit Logger.
    Roles:
      - viewer: read-only access to telemetry endpoints
      - admin:  read + write access to configuration endpoints (requires MFA)
    """

    def __init__(self, audit_log_path: str = None):
        self.secret_key = os.getenv("HECF_AUTH_SECRET_KEY") or secrets.token_hex(32)
        self.token_ttl_s = int(os.getenv("HECF_AUTH_TOKEN_TTL_S", "3600"))
        self.mfa_required = os.getenv("HECF_MFA_REQUIRED", "true").lower() == "true"
        self.public_read = os.getenv("HECF_DASHBOARD_PUBLIC_READ", "true").lower() == "true"
        self.audit_log_path = audit_log_path or os.getenv(
            "HECF_AUDIT_LOG_PATH",
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dashboard_audit.log"),
        )

        # Initialize default users from environment variables
        admin_user = os.getenv("HECF_ADMIN_USER", "admin")
        admin_pass = os.getenv("HECF_ADMIN_PASSWORD", "hecf-admin-change-me")
        # Default Base32 secret (for dev/test; override via HECF_ADMIN_TOTP_SECRET in production)
        admin_totp = os.getenv("HECF_ADMIN_TOTP_SECRET", "JBSWY3DPEHPK3PXP")

        viewer_user = os.getenv("HECF_VIEWER_USER", "viewer")
        viewer_pass = os.getenv("HECF_VIEWER_PASSWORD", "hecf-viewer-change-me")

        self.users = {
            admin_user: {
                "username": admin_user,
                "password_hash": _pbkdf2_hash(admin_pass, secrets.token_bytes(16)),
                "role": "admin",
                "totp_secret": admin_totp,
            },
            viewer_user: {
                "username": viewer_user,
                "password_hash": _pbkdf2_hash(viewer_pass, secrets.token_bytes(16)),
                "role": "viewer",
                "totp_secret": None,
            },
        }
        self._revoked_tokens = set()

    def authenticate(self, username: str, password: str) -> dict | None:
        user = self.users.get(username)
        if not user:
            return None
        if not verify_password(password, user["password_hash"]):
            return None
        return {
            "username": user["username"],
            "role": user["role"],
            "has_mfa": bool(user.get("totp_secret")),
        }

    def verify_user_mfa(self, username: str, totp_code: str) -> bool:
        user = self.users.get(username)
        if not user or not user.get("totp_secret"):
            return False
        return verify_totp(user["totp_secret"], totp_code)

    def issue_token(self, username: str, role: str, mfa_verified: bool = False) -> str:
        payload = {
            "sub": username,
            "role": role,
            "mfa": bool(mfa_verified),
            "exp": int(time.time()) + self.token_ttl_s,
            "jti": secrets.token_hex(8),
        }
        payload_b64 = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
        sig = hmac.new(self.secret_key.encode("utf-8"), payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload_b64}.{sig}"

    def verify_token(self, token: str) -> dict | None:
        if not token or "." not in token or token in self._revoked_tokens:
            return None
        try:
            payload_b64, sig = token.rsplit(".", 1)
            expected_sig = hmac.new(
                self.secret_key.encode("utf-8"), payload_b64.encode("utf-8"), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(sig, expected_sig):
                return None
            payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode()).decode())
            if payload.get("exp", 0) < int(time.time()):
                return None
            return payload
        except Exception:
            return None

    def revoke_token(self, token: str):
        if token:
            self._revoked_tokens.add(token)

    def record_audit(
        self,
        actor: str,
        role: str,
        action: str,
        resource: str,
        status: str,
        remote_addr: str = "",
        before=None,
        after=None,
    ):
        entry = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "actor": actor or "anonymous",
            "role": role or "none",
            "remote_addr": remote_addr,
            "action": action,
            "resource": resource,
            "status": status,
            "before": before,
            "after": after,
        }
        try:
            with open(self.audit_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    def read_audit_logs(self, limit: int = 100) -> list[dict]:
        if not os.path.isfile(self.audit_log_path):
            return []
        entries = []
        try:
            with open(self.audit_log_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            entries.append(json.loads(line))
                        except json.JSONDecodeError:
                            pass
        except OSError:
            return []
        return entries[-limit:]
