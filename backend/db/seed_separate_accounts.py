r"""Idempotent seeder creating 8 separate login accounts — one per domain pack.

Each account gets:
- Its own User login
- 1 default AgentProfile pinned to its domain pack v1 (use_builtin_db=True so all
  built-in domain MCP tools are automatically enabled)
- 1 sample domain-specific CustomTool (disabled by default so live calls don't hit
  placeholder URLs; ready to point at a real webhook and toggle ON)
- Business, BusinessHours (Mon-Sat 09:00-20:00, Sun closed)
- Categories, Resources, Services, Slots (next 3 days per resource for booking packs)
- CatalogItems (listings, lab tests, help articles)
- KnowledgeEntries (pack starter KB + Opening Hours, Location & Parking, Policy)

Usage:
    .\voice_agent\Scripts\python.exe -m backend.db.seed_separate_accounts
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, time, timedelta, timezone

from backend.db.connection import get_session, init_db
from backend.db.seed_domain_agents import (
    _DEFAULT_HOURS,
    _DEFAULT_SLOT_TIMES,
    _EXTRA_CATALOG,
    _EXTRA_RESOURCES,
)
from backend.models.agent_profile import AgentProfile, KnowledgeEntry
from backend.models.business import (
    Business,
    BusinessHours,
    CatalogItem,
    Category,
    Resource,
    Service,
    Slot,
)
from backend.models.custom_tool import CustomTool
from backend.models.user import User
from backend.services.domain_pack import load_pack

SEPARATE_ACCOUNTS: list[dict] = [
    {
        "pack_id": "hospital",
        "email": "hospital@carevoice.local",
        "full_name": "Sunrise Hospital Admin",
        "business_name": "Sunrise Multispeciality Hospital",
        "agent_name": "Maya",
        "location": "Main Road opposite Central Park, Hyderabad. Free basement parking for OPD visitors.",
        "policy": "Cancellations or rescheduling are free up to 2 hours before the appointment.",
        "custom_tool": {
            "name": "check_bed_availability",
            "description": "Check live ICU or general ward bed availability from hospital HMS.",
            "method": "GET",
            "url": "https://example.com/api/hospital/beds",
            "parameters": [{"name": "ward", "type": "string", "description": "Ward name (general/icu/private)", "required": False}],
            "risk_class": "read",
        },
    },
    {
        "pack_id": "clinic",
        "email": "clinic@carevoice.local",
        "full_name": "CareFirst Clinic Admin",
        "business_name": "CareFirst Family Clinic",
        "agent_name": "Ananya",
        "location": "Plot 12, Jubilee Enclave, Madhapur, Hyderabad. Street parking available.",
        "policy": "Follow-up visits within 7 days are ₹200. Please arrive 10 minutes early.",
        "custom_tool": {
            "name": "check_lab_report_status",
            "description": "Check whether a patient's clinic lab report is ready.",
            "method": "GET",
            "url": "https://example.com/api/clinic/report-status",
            "parameters": [{"name": "report_id", "type": "string", "description": "Lab report ID", "required": True}],
            "risk_class": "read",
        },
    },
    {
        "pack_id": "dental",
        "email": "dental@carevoice.local",
        "full_name": "PearlSmile Dental Admin",
        "business_name": "PearlSmile Dental Studio",
        "agent_name": "Meera",
        "location": "2nd Floor, Aura Plaza, Banjara Hills Road No. 12, Hyderabad.",
        "policy": "Free rescheduling up to 4 hours before your dental slot.",
        "custom_tool": {
            "name": "check_insurance_eligibility",
            "description": "Verify dental insurance coverage by policy number.",
            "method": "GET",
            "url": "https://example.com/api/dental/insurance",
            "parameters": [{"name": "policy_no", "type": "string", "description": "Insurance policy number", "required": True}],
            "risk_class": "read",
        },
    },
    {
        "pack_id": "diagnostic_lab",
        "email": "lab@carevoice.local",
        "full_name": "HealthCheck Lab Admin",
        "business_name": "HealthCheck Diagnostic Lab",
        "agent_name": "Kavya",
        "location": "Ground Floor, Metro Tower, Ameerpet, Hyderabad. Home sample collection within 10 km.",
        "policy": "Fasting blood tests require 10-12 hours of fasting. Reports are shared online within 6-24 hours.",
        "custom_tool": {
            "name": "get_sample_report_link",
            "description": "Fetch the secure download link for a completed diagnostic report.",
            "method": "GET",
            "url": "https://example.com/api/lab/report-link",
            "parameters": [{"name": "sample_id", "type": "string", "description": "Sample reference ID", "required": True}],
            "risk_class": "read",
        },
    },
    {
        "pack_id": "salon",
        "email": "salon@carevoice.local",
        "full_name": "Glow Salon Manager",
        "business_name": "Glow Unisex Salon & Spa",
        "agent_name": "Riya",
        "location": "1st Floor, Trendz Arcade, Hitech City, Hyderabad. Valet parking available.",
        "policy": "Please cancel or reschedule at least 2 hours in advance to avoid a ₹200 no-show fee.",
        "custom_tool": {
            "name": "check_membership_points",
            "description": "Look up a client's loyalty points balance by phone number.",
            "method": "GET",
            "url": "https://example.com/api/salon/loyalty",
            "parameters": [{"name": "phone", "type": "string", "description": "10-digit mobile number", "required": True}],
            "risk_class": "read",
        },
    },
    {
        "pack_id": "real_estate",
        "email": "realestate@carevoice.local",
        "full_name": "Skyline Estates Admin",
        "business_name": "Skyline Estates",
        "agent_name": "Priya",
        "location": "Suite 404, Cyber Heights, Gachibowli, Hyderabad.",
        "policy": "Free site visits Monday to Saturday. Zero brokerage on select ready-to-move projects.",
        "custom_tool": {
            "name": "calculate_emi_estimate",
            "description": "Calculate approximate monthly home loan EMI for a property price.",
            "method": "GET",
            "url": "https://example.com/api/realestate/emi",
            "parameters": [
                {"name": "loan_amount", "type": "number", "description": "Loan amount in INR", "required": True},
                {"name": "years", "type": "number", "description": "Tenure in years", "required": False},
            ],
            "risk_class": "read",
        },
    },
    {
        "pack_id": "customer_support",
        "email": "support@carevoice.local",
        "full_name": "QuickCart Support Lead",
        "business_name": "QuickCart Customer Support",
        "agent_name": "Neha",
        "location": "Online support desk covering all orders across India.",
        "policy": "Full refund within 7 days of delivery for unused items with original packaging.",
        "custom_tool": {
            "name": "track_order_status",
            "description": "Fetch live delivery status for a QuickCart order reference.",
            "method": "GET",
            "url": "https://example.com/api/support/orders/track",
            "parameters": [{"name": "order_ref", "type": "string", "description": "Order ID", "required": True}],
            "risk_class": "read",
        },
    },
    {
        "pack_id": "service_desk",
        "email": "servicedesk@carevoice.local",
        "full_name": "Apex IT Desk Admin",
        "business_name": "Apex IT & Service Desk",
        "agent_name": "Aarav",
        "location": "Building B, Floor 3, Apex Tech Park (remote support also available).",
        "policy": "Priority-1 outages are escalated immediately. Standard IT requests are resolved within 24 business hours.",
        "custom_tool": {
            "name": "check_ticket_status",
            "description": "Look up the live status of an IT service desk ticket.",
            "method": "GET",
            "url": "https://example.com/api/servicedesk/tickets/status",
            "parameters": [{"name": "ticket_id", "type": "string", "description": "Ticket ID", "required": True}],
            "risk_class": "read",
        },
    },
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def seed_separate_accounts(db, *, password: str | None = None, start_date: date | None = None) -> list[dict]:
    """Idempotently create 8 separate owner accounts with 1 agent, tools, KB & DB data each."""
    from backend.services.auth_service import hash_password

    raw_pw = password or os.getenv("SEED_ACCOUNT_PASSWORD", "Test@1234")
    base_day = start_date or (date.today() + timedelta(days=1))
    results: list[dict] = []

    for item in SEPARATE_ACCOUNTS:
        pid = item["pack_id"]
        email = item["email"]
        pack = load_pack(pid, 1)

        # 1) Separate User account
        user = db.query(User).filter(User.email == email).first()
        user_created = False
        if user is None:
            user = User(
                email=email,
                password_hash=hash_password(raw_pw),
                full_name=item["full_name"],
                hospital_name=item["business_name"],
                created_at=_now_iso(),
            )
            db.add(user)
            db.flush()
            user_created = True

        # 2) 1 AgentProfile pinned to domain pack v1 (default & active for this owner)
        agent = (
            db.query(AgentProfile)
            .filter(AgentProfile.owner_id == user.id, AgentProfile.domain_pack == pid)
            .first()
        )
        agent_created = False
        if agent is None:
            agent = AgentProfile(
                owner_id=user.id,
                business_name=item["business_name"],
                agent_name=item["agent_name"],
                business_type=pid,
                domain_pack=pid,
                pack_version=1,
                greeting_text=(
                    f"Hello! Thank you for calling {item['business_name']}. "
                    f"I'm {item['agent_name']}. How can I help you today?"
                ),
                custom_instructions=pack.prompt_blocks.get("flow", ""),
                voice=pack.persona.get("voice", "Avinash"),
                is_active=True,
                is_default=True,
                use_builtin_db=True,
                persona_json=json.dumps(pack.persona),
                created_at=_now_iso(),
            )
            db.add(agent)
            db.flush()
            agent_created = True

        # 3) Business + BusinessHours
        biz = db.query(Business).filter(Business.owner_id == user.id, Business.agent_id == agent.id).first()
        if biz is None:
            biz = Business(
                owner_id=user.id,
                agent_id=agent.id,
                name=item["business_name"],
                business_type=pid,
                timezone="Asia/Kolkata",
                currency="INR",
                default_language="en-IN",
            )
            db.add(biz)
            db.flush()

        if db.query(BusinessHours).filter(BusinessHours.owner_id == user.id, BusinessHours.business_id == biz.id).count() == 0:
            for day_name, is_open in _DEFAULT_HOURS:
                db.add(BusinessHours(
                    owner_id=user.id,
                    business_id=biz.id,
                    day_of_week=day_name,
                    opening_time=time(9, 0),
                    closing_time=time(20, 0),
                    is_open=is_open,
                ))

        # 4) Categories
        cat_map: dict[str, Category] = {}
        for c in db.query(Category).filter(Category.owner_id == user.id, Category.business_id == biz.id).all():
            cat_map[c.name] = c
        for cname in pack.starter_data.get("categories") or []:
            if cname not in cat_map:
                cat = Category(owner_id=user.id, business_id=biz.id, name=cname)
                db.add(cat)
                db.flush()
                cat_map[cname] = cat

        # 5) Resources
        res_map: dict[str, Resource] = {}
        for r in db.query(Resource).filter(Resource.owner_id == user.id, Resource.business_id == biz.id).all():
            res_map[r.name] = r
        seed_res = list(pack.starter_data.get("resources") or [])
        for rname, cname in _EXTRA_RESOURCES.get(pid, []):
            if not any((x.get("name") == rname) for x in seed_res):
                seed_res.append({"name": rname, "category": cname})
        for rdef in seed_res:
            rname = rdef.get("name", "").strip()
            if rname and rname not in res_map:
                cat = cat_map.get(rdef.get("category", ""))
                res = Resource(
                    owner_id=user.id,
                    business_id=biz.id,
                    category_id=cat.id if cat else None,
                    name=rname,
                    resource_type="listing" if pid == "real_estate" else "staff",
                )
                db.add(res)
                db.flush()
                res_map[rname] = res

        # 6) Services
        existing_svcs = {s.name for s in db.query(Service).filter(Service.owner_id == user.id, Service.business_id == biz.id).all()}
        for sdef in pack.starter_data.get("services") or []:
            sname = sdef.get("name", "").strip()
            if sname and sname not in existing_svcs:
                db.add(Service(
                    owner_id=user.id,
                    business_id=biz.id,
                    name=sname,
                    duration_minutes=int(sdef.get("duration_minutes", 30)),
                    price=float(sdef.get("price", 0.0)),
                ))

        # 7) Slots (3 upcoming days × 5 slots per resource for booking packs)
        if pack.has_bookings and res_map:
            for res in res_map.values():
                if db.query(Slot).filter(Slot.owner_id == user.id, Slot.resource_id == res.id).count() == 0:
                    for offset in range(3):
                        sday = base_day + timedelta(days=offset)
                        for st, en in _DEFAULT_SLOT_TIMES:
                            db.add(Slot(
                                owner_id=user.id,
                                business_id=biz.id,
                                resource_id=res.id,
                                date=sday,
                                start_time=st,
                                end_time=en,
                                status="available",
                                capacity=1,
                            ))

        # 8) Catalog items
        existing_cat_items = {c.title for c in db.query(CatalogItem).filter(CatalogItem.owner_id == user.id, CatalogItem.business_id == biz.id).all()}
        seed_catalog = list(pack.starter_data.get("catalog") or []) + _EXTRA_CATALOG.get(pid, [])
        for cdef in seed_catalog:
            title = cdef.get("title", "").strip()
            if title and title not in existing_cat_items:
                existing_cat_items.add(title)
                db.add(CatalogItem(
                    owner_id=user.id,
                    business_id=biz.id,
                    agent_id=agent.id,
                    item_type=cdef.get("item_type", "item"),
                    title=title,
                    locality=cdef.get("locality", ""),
                    category=cdef.get("category", ""),
                    price=float(cdef.get("price", 0.0)),
                    description=cdef.get("description", ""),
                ))

        # 9) Knowledge entries
        existing_kb = {k.title for k in db.query(KnowledgeEntry).filter(KnowledgeEntry.agent_id == agent.id).all()}
        seed_kb = list(pack.starter_data.get("knowledge") or []) + [
            {
                "category": "faq",
                "title": "Opening Hours",
                "content": f"{item['business_name']} is open Monday to Saturday from 9:00 AM to 8:00 PM. Closed on Sundays.",
            },
            {
                "category": "directions",
                "title": "Location & Parking",
                "content": item["location"],
            },
            {
                "category": "policy",
                "title": "Booking & Cancellation Policy",
                "content": item["policy"],
            },
        ]
        for kdef in seed_kb:
            title = kdef.get("title", "").strip()
            if title and title not in existing_kb:
                existing_kb.add(title)
                db.add(KnowledgeEntry(
                    agent_id=agent.id,
                    title=title,
                    category=kdef.get("category", "faq"),
                    content=kdef.get("content", ""),
                    created_at=_now_iso(),
                ))

        # 10) Sample domain-specific CustomTool (disabled by default so live calls don't hit placeholder URL)
        ct_def = item.get("custom_tool")
        if ct_def:
            exists_ct = (
                db.query(CustomTool)
                .filter(CustomTool.agent_id == agent.id, CustomTool.name == ct_def["name"])
                .first()
            )
            if exists_ct is None:
                db.add(CustomTool(
                    agent_id=agent.id,
                    name=ct_def["name"],
                    description=ct_def["description"],
                    method=ct_def["method"],
                    url=ct_def["url"],
                    headers_json="{}",
                    parameters_json=json.dumps(ct_def["parameters"]),
                    timeout_seconds=10,
                    risk_class=ct_def["risk_class"],
                    enabled=False,
                    created_at=_now_iso(),
                ))

        results.append({
            "pack_id": pid,
            "email": email,
            "password": raw_pw,
            "owner_id": user.id,
            "user_created": user_created,
            "agent_id": agent.id,
            "agent_name": item["agent_name"],
            "business_name": item["business_name"],
            "agent_created": agent_created,
            "builtin_tools_count": len(pack.enabled_tools or ()),
            "custom_tool": ct_def["name"] if ct_def else "",
            "resources": len(res_map),
            "slots": db.query(Slot).filter(Slot.owner_id == user.id, Slot.business_id == biz.id).count(),
            "catalog": db.query(CatalogItem).filter(CatalogItem.owner_id == user.id, CatalogItem.business_id == biz.id).count(),
            "kb": db.query(KnowledgeEntry).filter(KnowledgeEntry.agent_id == agent.id).count(),
        })

    db.commit()
    return results


if __name__ == "__main__":
    init_db()
    with get_session() as session:
        rows = seed_separate_accounts(session)
        print(json.dumps(rows, indent=2))
