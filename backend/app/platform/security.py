"""Phase 6 Security, RBAC, Untrusted Content Sanitization, Secret Redaction & Immutable Audit Log."""
from __future__ import annotations

import html
import json
import re
import secrets
from dataclasses import dataclass
from enum import Enum
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import config
from app.platform.models import PlatformAuditEvent


class RBACRole(str, Enum):
    ANALYST = "ANALYST"
    OPERATOR = "OPERATOR"
    APPROVER = "APPROVER"
    ADMIN = "ADMIN"


class Permission(str, Enum):
    READ = "READ"
    RETRY_PARTITION = "RETRY_PARTITION"
    PAPER_CONTROL = "PAPER_CONTROL"
    RUN_BACKTEST = "RUN_BACKTEST"
    PROPOSE_CONFIG = "PROPOSE_CONFIG"
    PROMOTE_CONFIG = "PROMOTE_CONFIG"
    RUN_ORCHESTRATOR = "RUN_ORCHESTRATOR"
    VIEW_AUDIT = "VIEW_AUDIT"
    ADMIN_MANAGE = "ADMIN_MANAGE"


# STRICTLY PAPER-ONLY: ZERO live broker order permissions exist anywhere in this matrix!
ROLE_PERMISSIONS: dict[RBACRole, frozenset[Permission]] = {
    RBACRole.ANALYST: frozenset({Permission.READ, Permission.RUN_BACKTEST}),
    RBACRole.OPERATOR: frozenset(
        {
            Permission.READ,
            Permission.RETRY_PARTITION,
            Permission.PAPER_CONTROL,
            Permission.RUN_BACKTEST,
            Permission.RUN_ORCHESTRATOR,
            Permission.PROPOSE_CONFIG,
            Permission.VIEW_AUDIT,
        }
    ),
    RBACRole.APPROVER: frozenset(
        {
            Permission.READ,
            Permission.RUN_BACKTEST,
            Permission.PROPOSE_CONFIG,
            Permission.PROMOTE_CONFIG,
            Permission.VIEW_AUDIT,
        }
    ),
    RBACRole.ADMIN: frozenset(Permission),
}


@dataclass(frozen=True)
class ActorContext:
    actor: str
    role: RBACRole
    correlation_id: str


_SECRET_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.I),
    re.compile(r"((?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*['\"]?)([^'\"\s,;]+)", re.I),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
)

_SCRIPT_TAG_RE = re.compile(r"<\s*script[^>]*>.*?<\s*/\s*script\s*>", re.I | re.S)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def redact_secrets(text: str | None) -> str | None:
    if text is None:
        return None
    out = str(text)
    out = _SECRET_PATTERNS[0].sub(r"\1[REDACTED]", out)
    out = _SECRET_PATTERNS[1].sub(r"\1[REDACTED]", out)
    out = _SECRET_PATTERNS[2].sub("[REDACTED_JWT]", out)
    return out


def redact_payload(obj: Any) -> Any:
    """Recursively redact secrets/tokens from dicts/lists before audit logging or API emission."""
    if obj is None:
        return None
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(tok in kl for tok in ("token", "secret", "password", "api_key", "authorization", "credential")):
                cleaned[str(k)] = "[REDACTED]"
            else:
                cleaned[str(k)] = redact_payload(v)
        return cleaned
    if isinstance(obj, (list, tuple)):
        return [redact_payload(x) for x in obj]
    return obj


def sanitize_untrusted_text(raw: str | None, *, max_length: int = 2000) -> str:
    """Sanitize untrusted news/filing strings to prevent XSS/script injection and bound size."""
    if not raw:
        return ""
    stripped = _SCRIPT_TAG_RE.sub("", str(raw))
    stripped = _HTML_TAG_RE.sub("", stripped)
    escaped = html.escape(stripped.strip(), quote=True)
    return escaped[:max_length]


def _configured_role_tokens() -> dict[RBACRole, str]:
    tokens: dict[RBACRole, str] = {}
    if getattr(config, "RBAC_ADMIN_TOKEN", ""):
        tokens[RBACRole.ADMIN] = config.RBAC_ADMIN_TOKEN
    elif getattr(config, "INGESTION_ADMIN_TOKEN", ""):
        tokens[RBACRole.ADMIN] = config.INGESTION_ADMIN_TOKEN
    if getattr(config, "RBAC_APPROVER_TOKEN", ""):
        tokens[RBACRole.APPROVER] = config.RBAC_APPROVER_TOKEN
    if getattr(config, "RBAC_OPERATOR_TOKEN", ""):
        tokens[RBACRole.OPERATOR] = config.RBAC_OPERATOR_TOKEN
    if getattr(config, "RBAC_ANALYST_TOKEN", ""):
        tokens[RBACRole.ANALYST] = config.RBAC_ANALYST_TOKEN
    return tokens


def resolve_actor_and_authorize(
    required_permission: Permission,
    *,
    x_role_token: str | None = None,
    x_admin_token: str | None = None,
    x_actor: str | None = None,
    x_actor_role: str | None = None,
    x_correlation_id: str | None = None,
    is_mutation: bool = True,
) -> ActorContext:
    """Authenticate actor & verify RBAC permission. Fails closed whenever tokens are configured or in non-dev env."""
    corr = (x_correlation_id or "").strip() or uuid4().hex[:16]
    tokens = _configured_role_tokens()
    supplied_token = (x_role_token or x_admin_token or "").strip()
    env = getattr(config, "APP_ENV", "development").strip().lower()
    is_dev_like = env in {"local", "development", "dev", "test"}

    resolved_role: RBACRole | None = None

    if tokens:
        # Tokens configured: MUST present a valid matching token for mutations (and protected reads like audit)
        if supplied_token:
            for role, expected in tokens.items():
                if secrets.compare_digest(supplied_token, expected):
                    resolved_role = role
                    break
            if resolved_role is None:
                raise HTTPException(status_code=403, detail="Invalid RBAC token supplied.")
        elif is_mutation or required_permission == Permission.VIEW_AUDIT:
            raise HTTPException(status_code=401, detail="Authentication token required (`X-Role-Token` or `X-Admin-Token`).")
        else:
            resolved_role = RBACRole.ANALYST
    else:
        # No static tokens configured: non-dev environments MUST fail closed for mutations!
        if not is_dev_like and (is_mutation or required_permission == Permission.VIEW_AUDIT):
            raise HTTPException(
                status_code=503,
                detail="RBAC tokens must be configured in staging/production-like-paper environments.",
            )
        if is_mutation and not (x_actor or "").strip():
            raise HTTPException(status_code=401, detail="Authenticated `X-Actor` header required for mutation operations.")
        raw_role = (x_actor_role or ("OPERATOR" if is_mutation else "ANALYST")).strip().upper()
        try:
            resolved_role = RBACRole(raw_role)
        except ValueError:
            raise HTTPException(status_code=403, detail=f"Unknown RBAC role '{raw_role}'.")

    actor_name = (x_actor or "").strip()
    if is_mutation and not actor_name:
        raise HTTPException(status_code=401, detail="Authenticated `X-Actor` header required for mutation operations.")
    if not actor_name:
        actor_name = f"ANON_{resolved_role.value}"

    if required_permission not in ROLE_PERMISSIONS[resolved_role]:
        raise HTTPException(
            status_code=403,
            detail=f"Role '{resolved_role.value}' lacks required permission '{required_permission.value}'.",
        )

    return ActorContext(actor=actor_name, role=resolved_role, correlation_id=corr)


def record_audit_event(
    session: Session,
    *,
    ctx: ActorContext,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    before: Any = None,
    after: Any = None,
    reason: str | None = None,
    status: str = "SUCCESS",
) -> PlatformAuditEvent:
    """Append an immutable, secret-redacted audit entry to `platform_audit_events`."""
    ev = PlatformAuditEvent(
        correlation_id=ctx.correlation_id,
        actor=ctx.actor,
        actor_role=ctx.role.value,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        before_json=json.dumps(redact_payload(before), default=str) if before is not None else None,
        after_json=json.dumps(redact_payload(after), default=str) if after is not None else None,
        reason=redact_secrets(reason),
        status=status,
    )
    session.add(ev)
    session.flush()
    return ev
