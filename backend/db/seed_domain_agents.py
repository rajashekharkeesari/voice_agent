r"""Idempotent seeder for sample agents & rich DB data across all 8 Domain Packs.

Usage:
    .\voice_agent\Scripts\python.exe -m backend.db.seed_domain_agents

Creates (if missing, never duplicates):
- Demo owner account (demo@carevoice.local)
- 1 AgentProfile per domain pack (pinned to v1, use_builtin_db=True)
- Business, BusinessHours (Mon-Sat 09:00-20:00, Sun closed)
- Categories, Resources, Services, Slots (next 3 days for booking packs),
  CatalogItems, and KnowledgeEntries (for BM25 retrieval).
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, time, timedelta, timezone

from backend.db.connection import get_session, init_db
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
from backend.models.user import User
from backend.services.domain_pack import load_pack

SAMPLE_AGENTS: list[dict] = [
    {"pack_id": "hospital", "business_name": "Sunrise Multispeciality Hospital", "agent_name": "Maya"},
    {"pack_id": "clinic", "business_name": "CareFirst Family Clinic", "agent_name": "Ananya"},
    {"pack_id": "dental", "business_name": "PearlSmile Dental Studio", "agent_name": "Meera"},
    {"pack_id": "diagnostic_lab", "business_name": "HealthCheck Diagnostic Lab", "agent_name": "Kavya"},
    {"pack_id": "salon", "business_name": "Glow Unisex Salon & Spa", "agent_name": "Riya"},
    {"pack_id": "real_estate", "business_name": "Skyline Estates", "agent_name": "Priya"},
    {"pack_id": "customer_support", "business_name": "QuickCart Customer Support", "agent_name": "Neha"},
    {"pack_id": "service_desk", "business_name": "Apex IT & Service Desk", "agent_name": "Aarav"},
]

_EXTRA_RESOURCES = {
    "hospital": [("Dr. Arjun Mehta", "Cardiology"), ("Dr. Priya Nair", "Cardiology"), ("Dr. Ananya Sharma", "General Medicine")],
    "clinic": [("Dr. Rahul Verma", "General Medicine")],
    "dental": [("Dr. Meera Iyer", "General Dentistry"), ("Dr. Vikram Rao", "Orthodontics")],
    "diagnostic_lab": [("Sample Collection Bay 1", "Blood Tests")],
    "salon": [("Riya", "Hair"), ("Aarav", "Grooming")],
    "real_estate": [("Karan Malhotra", "3 BHK Apartment")],
    "customer_support": [],
    "service_desk": [("Tech Support L1", "IT Helpdesk")],
}

_EXTRA_CATALOG = {
    "real_estate": [
        {"item_type": "listing", "title": "Greenview 3 BHK", "locality": "Gachibowli", "category": "3 BHK Apartment", "price": 12500000, "description": "1850 sq ft, ready to move, gated community."},
        {"item_type": "listing", "title": "Lakefront 2 BHK", "locality": "Kondapur", "category": "2 BHK Apartment", "price": 7800000, "description": "1220 sq ft, lake view, near metro station."},
        {"item_type": "listing", "title": "Palm Meadows Villa", "locality": "Jubilee Hills", "category": "Villa", "price": 32000000, "description": "3400 sq ft duplex villa with private garden."},
    ],
    "diagnostic_lab": [
        {"item_type": "test", "title": "Complete Blood Count (CBC)", "locality": "Main Lab", "category": "Blood Tests", "price": 350, "description": "No fasting required; report in 6 hours."},
        {"item_type": "test", "title": "Full Body Health Checkup", "locality": "Main Lab", "category": "Packages", "price": 1999, "description": "10-12 hours fasting required; 65+ parameters."},
    ],
    "customer_support": [
        {"item_type": "article", "title": "Refund Policy", "locality": "", "category": "policy", "price": 0, "description": "Full refund within 7 days of delivery for unused items."},
        {"item_type": "article", "title": "Order Tracking", "locality": "", "category": "faq", "price": 0, "description": "Share your order reference to check live delivery status."},
    ],
}

_DEFAULT_HOURS = [
    ("Monday", True), ("Tuesday", True), ("Wednesday", True),
    ("Thursday", True), ("Friday", True), ("Saturday", True),
    ("Sunday", False),
]
_DEFAULT_SLOT_TIMES = [
    (time(9, 0), time(9, 30)),
    (time(10, 0), time(10, 30)),
    (time(11, 0), time(11, 30)),
    (time(14, 0), time(14, 30)),
    (time(16, 0), time(16, 30)),
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get_or_create_owner(db, email: str, password: str | None = None) -> User:
    from backend.services.auth_service import hash_password

    raw_pw = password or os.getenv("DEMO_OWNER_PASSWORD", "Demo@1234")
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        user = User(
            email=email,
            password_hash=hash_password(raw_pw),
            full_name="Demo Platform Owner",
            hospital_name="CareVoice Demo Workspace",
            created_at=_now_iso(),
        )
        db.add(user)
        db.flush()
    elif user.password_hash == "demo_seeded_account_reset_before_prod":
        user.password_hash = hash_password(raw_pw)
        db.flush()
    return user


def seed_all_domain_agents(
    db,
    *,
    owner_email: str = "demo@carevoice.local",
    owner_password: str | None = None,
    start_date: date | None = None,
) -> dict:
    """Idempotently seed all 8 sample agents and their domain DB data."""
    owner = _get_or_create_owner(db, owner_email, password=owner_password)
    base_day = start_date or (date.today() + timedelta(days=1))
    summary = {"owner_id": owner.id, "agents_created": 0, "agents_existing": 0, "domains": []}

    for item in SAMPLE_AGENTS:
        pid = item["pack_id"]
        pack = load_pack(pid, 1)

        agent = (
            db.query(AgentProfile)
            .filter(AgentProfile.owner_id == owner.id, AgentProfile.domain_pack == pid)
            .first()
        )
        if agent is None:
            agent = AgentProfile(
                owner_id=owner.id,
                business_name=item["business_name"],
                agent_name=item["agent_name"],
                business_type=pid,
                domain_pack=pid,
                pack_version=1,
                greeting_text=f"Hello! Thank you for calling {item['business_name']}. I'm {item['agent_name']}. How can I help you today?",
                custom_instructions=pack.prompt_blocks.get("flow", ""),
                voice=pack.persona.get("voice", "Avinash"),
                is_active=(pid == "hospital"),
                is_default=(pid == "hospital"),
                use_builtin_db=True,
                persona_json=json.dumps(pack.persona),
                created_at=_now_iso(),
            )
            db.add(agent)
            db.flush()
            summary["agents_created"] += 1
        else:
            summary["agents_existing"] += 1

        biz = db.query(Business).filter(Business.owner_id == owner.id, Business.agent_id == agent.id).first()
        if biz is None:
            biz = Business(
                owner_id=owner.id,
                agent_id=agent.id,
                name=item["business_name"],
                business_type=pid,
                timezone="Asia/Kolkata",
                currency="INR",
                default_language="en-IN",
            )
            db.add(biz)
            db.flush()

        # Hours
        if db.query(BusinessHours).filter(BusinessHours.owner_id == owner.id, BusinessHours.business_id == biz.id).count() == 0:
            for day_name, is_open in _DEFAULT_HOURS:
                db.add(BusinessHours(
                    owner_id=owner.id,
                    business_id=biz.id,
                    day_of_week=day_name,
                    opening_time=time(9, 0),
                    closing_time=time(20, 0),
                    is_open=is_open,
                ))

        # Categories
        cat_map: dict[str, Category] = {}
        existing_cats = db.query(Category).filter(Category.owner_id == owner.id, Category.business_id == biz.id).all()
        for c in existing_cats:
            cat_map[c.name] = c
        for cname in pack.starter_data.get("categories") or []:
            if cname not in cat_map:
                cat = Category(owner_id=owner.id, business_id=biz.id, name=cname)
                db.add(cat)
                db.flush()
                cat_map[cname] = cat

        # Resources
        res_map: dict[str, Resource] = {}
        for r in db.query(Resource).filter(Resource.owner_id == owner.id, Resource.business_id == biz.id).all():
            res_map[r.name] = r
        seed_res = list(pack.starter_data.get("resources") or [])
        for rname, cname in _EXTRA_RESOURCES.get(pid, []):
            if not any((x.get("name") == rname) for x in seed_res):
                seed_res.append({"name": rname, "category": cname})
        for rdef in seed_res:
            rname = rdef.get("name", "").strip()
            if rname and rname not in res_map:
                cname = rdef.get("category", "")
                cat = cat_map.get(cname)
                res = Resource(
                    owner_id=owner.id,
                    business_id=biz.id,
                    category_id=cat.id if cat else None,
                    name=rname,
                    resource_type="listing" if pid == "real_estate" else "staff",
                )
                db.add(res)
                db.flush()
                res_map[rname] = res

        # Services
        existing_svcs = {s.name for s in db.query(Service).filter(Service.owner_id == owner.id, Service.business_id == biz.id).all()}
        for sdef in pack.starter_data.get("services") or []:
            sname = sdef.get("name", "").strip()
            if sname and sname not in existing_svcs:
                db.add(Service(
                    owner_id=owner.id,
                    business_id=biz.id,
                    name=sname,
                    duration_minutes=int(sdef.get("duration_minutes", 30)),
                    price=float(sdef.get("price", 0.0)),
                ))

        # Slots (3 upcoming days for every resource of booking packs, idempotent per resource)
        if pack.has_bookings and res_map:
            for res in res_map.values():
                if db.query(Slot).filter(Slot.owner_id == owner.id, Slot.resource_id == res.id).count() == 0:
                    for offset in range(3):
                        sday = base_day + timedelta(days=offset)
                        for st, en in _DEFAULT_SLOT_TIMES:
                            db.add(Slot(
                                owner_id=owner.id,
                                business_id=biz.id,
                                resource_id=res.id,
                                date=sday,
                                start_time=st,
                                end_time=en,
                                status="available",
                                capacity=1,
                            ))

        # Catalog items
        existing_cat_items = {c.title for c in db.query(CatalogItem).filter(CatalogItem.owner_id == owner.id, CatalogItem.business_id == biz.id).all()}
        seed_catalog = list(pack.starter_data.get("catalog") or []) + _EXTRA_CATALOG.get(pid, [])
        for cdef in seed_catalog:
            title = cdef.get("title", "").strip()
            if title and title not in existing_cat_items:
                existing_cat_items.add(title)
                db.add(CatalogItem(
                    owner_id=owner.id,
                    business_id=biz.id,
                    agent_id=agent.id,
                    item_type=cdef.get("item_type", "item"),
                    title=title,
                    locality=cdef.get("locality", ""),
                    category=cdef.get("category", ""),
                    price=float(cdef.get("price", 0.0)),
                    description=cdef.get("description", ""),
                ))

        # Knowledge entries
        existing_kb = {k.title for k in db.query(KnowledgeEntry).filter(KnowledgeEntry.agent_id == agent.id).all()}
        seed_kb = list(pack.starter_data.get("knowledge") or [])
        seed_kb.append({
            "category": "faq",
            "title": "Opening Hours",
            "content": f"{item['business_name']} is open Monday to Saturday from 9:00 AM to 8:00 PM.",
        })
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

        summary["domains"].append(pid)

    db.commit()
    return summary


if __name__ == "__main__":
    init_db()
    with get_session() as session:
        result = seed_all_domain_agents(session)
        print(json.dumps(result, indent=2))
