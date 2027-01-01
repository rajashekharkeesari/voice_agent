"""Phase 4-6 tests: secret encryption/masking, tenant rate limits, audit log, generic lookup replies, STT keyterms."""

from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.db.connection import Base
from backend.models.user import User
from backend.nodes.lookup_reply import render_generic_lookup_reply
from backend.pipecat.speech_gate import build_agent_keyterms
from backend.services.audit_service import list_audit_events, log_audit_event
from backend.services.security import decrypt_secret, encrypt_secret, mask_config_dict
from backend.services.tenant_limits import TenantRateLimiter


def _sqlite_ctx():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)

    class _Ctx:
        def __enter__(self):
            self.db = Session()
            return self.db

        def __exit__(self, *args):
            self.db.close()

    return Session, _Ctx


def test_secret_encryption_and_masking():
    raw = "super-secret-token-123"
    enc = encrypt_secret(raw)
    assert enc.startswith("enc:v1:") and raw not in enc
    assert decrypt_secret(enc) == raw
    assert encrypt_secret(enc) == enc  # idempotent

    masked = mask_config_dict({"phone_number_id": "12345", "access_token": raw, "verify_token": ""})
    assert masked == {"phone_number_id": "12345", "access_token": "set", "verify_token": ""}


def test_tenant_rate_limiter_isolated():
    lim = TenantRateLimiter(max_per_window=2, window_seconds=60)
    assert lim.allow(1, now=0.0) is True
    assert lim.allow(1, now=1.0) is True
    assert lim.allow(1, now=2.0) is False  # tenant 1 throttled
    assert lim.allow(2, now=2.0) is True   # tenant 2 unaffected
    assert lim.allow(1, now=65.0) is True  # window expired


def test_audit_log_tenant_isolation():
    Session, Ctx = _sqlite_ctx()
    with Session() as db:
        u1 = User(email="a1@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
        u2 = User(email="b1@example.com", password_hash="x", created_at="2027-01-01T00:00:00+00:00")
        db.add_all([u1, u2])
        db.commit()
        oid1, oid2 = u1.id, u2.id

    with patch("backend.services.audit_service.get_session", side_effect=Ctx):
        log_audit_event(owner_id=oid1, actor_user_id=oid1, action="agent.create", resource_type="agent", resource_id=10, summary="Created Maya")
        log_audit_event(owner_id=oid2, actor_user_id=oid2, action="tool.delete", resource_type="tool", resource_id=20, summary="Deleted webhook")
        logs1 = list_audit_events(oid1)
        logs2 = list_audit_events(oid2)
    assert len(logs1) == 1 and logs1[0]["action"] == "agent.create"
    assert len(logs2) == 1 and logs2[0]["action"] == "tool.delete"


def test_generic_lookup_replies_use_template_vocabulary():
    salon_res = render_generic_lookup_reply(
        "list_resources",
        {"success": True, "resources": [{"name": "Riya"}, {"name": "Aarav"}]},
        business_type="salon",
        language="en-IN",
    )
    assert "stylist" in salon_res.lower() and "Riya" in salon_res and "doctor" not in salon_res.lower()

    est_res = render_generic_lookup_reply(
        "search_catalog",
        {"success": True, "items": [{"title": "Greenview 3 BHK"}]},
        business_type="real_estate",
        language="en-IN",
    )
    assert "Greenview 3 BHK" in est_res and "site visit" in est_res.lower()

    found_hi = render_generic_lookup_reply(
        "list_resources",
        {"success": True, "resources": [{"name": "Riya"}]},
        business_type="salon",
        language="hi-IN",
    )
    assert "स्टाइलिस्ट" in found_hi


def test_agent_keyterms_isolated_by_business_type():
    salon_terms = build_agent_keyterms(owner_id=None, business_name="Glow Salon", business_type="salon")
    assert "Glow Salon" in salon_terms
    assert "Hair" in salon_terms
    assert "Cardiology" not in salon_terms
