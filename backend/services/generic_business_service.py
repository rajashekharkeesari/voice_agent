"""Tenant-scoped generic business service (backing generic MCP tools for all verticals).

Every method requires `owner_id` and enforces ownership inside the service layer so
one tenant can never read, book, move, or cancel another tenant's records.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from backend.models.business import (
    Booking,
    Business,
    BusinessClosure,
    BusinessHours,
    CatalogItem,
    Category,
    Contact,
    Resource,
    Service,
    Slot,
)
from backend.models.callback_request import CallbackRequest
from backend.services.name_match import skeleton
from backend.services.phone_number import normalize_phone


def _require_owner(owner_id: int | None) -> int:
    if owner_id is None:
        raise PermissionError("owner_id is required for generic business operations")
    return int(owner_id)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _format_inr(amount: float | int | None) -> str:
    val = float(amount or 0)
    if val >= 10_000_000:
        return f"₹{val / 10_000_000:.2f}".rstrip("0").rstrip(".") + " crore"
    if val >= 100_000:
        return f"₹{val / 100_000:.2f}".rstrip("0").rstrip(".") + " lakh"
    if val == int(val):
        return f"₹{int(val):,}"
    return f"₹{val:,.2f}"


class GenericBusinessService:
    def __init__(self, db, *, owner_id: int, agent_id: int | None = None):
        self.db = db
        self.owner_id = _require_owner(owner_id)
        self.agent_id = agent_id

    def _business(self) -> Business | None:
        q = self.db.query(Business).filter(Business.owner_id == self.owner_id)
        if self.agent_id is not None:
            found = q.filter(Business.agent_id == self.agent_id).first()
            if found is not None:
                return found
        return q.order_by(Business.id.asc()).first()

    def get_business_info(self) -> dict:
        biz = self._business()
        if biz is None:
            return {"success": False, "message": "Business not found."}
        hours = (
            self.db.query(BusinessHours)
            .filter(BusinessHours.owner_id == self.owner_id, BusinessHours.business_id == biz.id)
            .all()
        )
        closures = (
            self.db.query(BusinessClosure)
            .filter(BusinessClosure.owner_id == self.owner_id, BusinessClosure.business_id == biz.id)
            .all()
        )
        return {
            "success": True,
            "business": {
                "id": biz.id,
                "name": biz.name,
                "business_type": biz.business_type,
                "timezone": biz.timezone,
                "currency": biz.currency,
            },
            "hours": [
                {
                    "day": h.day_of_week,
                    "open": h.is_open,
                    "opening_time": h.opening_time.strftime("%H:%M") if h.opening_time else "",
                    "closing_time": h.closing_time.strftime("%H:%M") if h.closing_time else "",
                }
                for h in hours
            ],
            "closures": [{"date": c.closure_day.isoformat(), "reason": c.reason} for c in closures],
        }

    def list_categories(self) -> dict:
        q = self.db.query(Category).filter(Category.owner_id == self.owner_id)
        biz = self._business()
        if self.agent_id is not None and biz is not None:
            q = q.filter(Category.business_id == biz.id)
        rows = q.order_by(Category.name).all()
        return {"success": True, "categories": [{"id": r.id, "name": r.name} for r in rows]}

    def list_resources(self, category: str = "") -> dict:
        q = self.db.query(Resource).filter(Resource.owner_id == self.owner_id)
        biz = self._business()
        if self.agent_id is not None and biz is not None:
            q = q.filter(Resource.business_id == biz.id)
        if category:
            cat_ids = [
                c.id
                for c in self.db.query(Category)
                .filter(Category.owner_id == self.owner_id, Category.name.ilike(f"%{category.strip()}%"))
                .all()
            ]
            q = q.filter(Resource.category_id.in_(cat_ids)) if cat_ids else q.filter(Resource.id == -1)
        rows = q.order_by(Resource.name).all()
        if not rows and category:
            # Category mismatch (e.g. real estate agent assigned to "3 BHK Apartment" queried as "Villa"):
            # safely fall back to all resources belonging to this exact tenant business.
            fq = self.db.query(Resource).filter(Resource.owner_id == self.owner_id)
            if self.agent_id is not None and biz is not None:
                fq = fq.filter(Resource.business_id == biz.id)
            rows = fq.order_by(Resource.name).all()
        return {
            "success": True,
            "resources": [
                {"id": r.id, "name": r.name, "category_id": r.category_id, "resource_type": r.resource_type}
                for r in rows
            ],
        }

    def find_resource(self, name: str) -> dict:
        target = skeleton(name)
        q = self.db.query(Resource).filter(Resource.owner_id == self.owner_id)
        biz = self._business()
        if self.agent_id is not None and biz is not None:
            q = q.filter(Resource.business_id == biz.id)
        rows = q.all()
        matches = [
            {"id": r.id, "name": r.name, "category_id": r.category_id}
            for r in rows
            if (name or "").strip().lower() in r.name.lower() or (target and target in skeleton(r.name))
        ]
        return {"success": True, "resources": matches}

    def list_services(self, category: str = "") -> dict:
        q = self.db.query(Service).filter(Service.owner_id == self.owner_id)
        biz = self._business()
        if self.agent_id is not None and biz is not None:
            q = q.filter(Service.business_id == biz.id)
        if category:
            cat_ids = [
                c.id
                for c in self.db.query(Category)
                .filter(Category.owner_id == self.owner_id, Category.name.ilike(f"%{category.strip()}%"))
                .all()
            ]
            q = q.filter(Service.category_id.in_(cat_ids)) if cat_ids else q.filter(Service.id == -1)
        rows = q.order_by(Service.name).all()
        return {
            "success": True,
            "services": [
                {"id": s.id, "name": s.name, "duration_minutes": s.duration_minutes, "price": s.price, "currency": "INR", "price_display": _format_inr(s.price)}
                for s in rows
            ],
        }

    def list_available_slots(self, resource_id: int, target_date) -> dict:
        res = self.db.get(Resource, resource_id)
        if res is None or res.owner_id != self.owner_id:
            # Guard against the LLM passing a CatalogItem.id (e.g. a real estate listing)
            # instead of the site-visit agent's Resource.id: safely fall back only to this
            # exact tenant business's own first resource.
            biz = self._business()
            if biz is not None:
                res = (
                    self.db.query(Resource)
                    .filter(Resource.owner_id == self.owner_id, Resource.business_id == biz.id)
                    .order_by(Resource.id)
                    .first()
                )
        if res is None or res.owner_id != self.owner_id:
            return {"success": False, "message": "Resource not found."}
        slots = (
            self.db.query(Slot)
            .filter(
                Slot.owner_id == self.owner_id,
                Slot.resource_id == res.id,
                Slot.date == target_date,
                Slot.status == "available",
            )
            .order_by(Slot.start_time)
            .all()
        )
        return {
            "success": True,
            "resource_id": res.id,
            "resource_name": res.name,
            "date": target_date.isoformat(),
            "slots": [
                {
                    "slot_id": s.id,
                    "time": s.start_time.strftime("%H:%M"),
                    "end_time": s.end_time.strftime("%H:%M"),
                }
                for s in slots
            ],
        }

    def _contact_payload(self, c: Contact) -> dict:
        from backend.models.caller_profile import CallerProfile

        payload = {"id": c.id, "name": c.name, "phone_number": c.phone_number}
        prof = (
            self.db.query(CallerProfile)
            .filter(CallerProfile.owner_id == self.owner_id, CallerProfile.phone_number == c.phone_number)
            .first()
        )
        if prof is not None:
            try:
                last_slots = json.loads(prof.last_slots_json or "{}")
                if not isinstance(last_slots, dict):
                    last_slots = {}
            except (TypeError, ValueError):
                last_slots = {}
            payload["last_profile"] = {
                "last_language": prof.last_language or "",
                "last_call_type": prof.last_call_type or "",
                "last_resource_name": prof.last_resource_name or "",
                "last_booking_status": prof.last_booking_status or "",
                "last_slots": last_slots,
                "last_seen_at": prof.last_seen_at or "",
            }
        return payload

    def save_caller_profile(self, *, contact_id: int | None = None, phone_number: str = "", profile: dict) -> bool:
        """Persist compact end-of-call preferences/history in the dedicated caller_profiles table."""
        from backend.models.caller_profile import CallerProfile

        if not profile:
            return False
        digits = normalize_phone(phone_number) if phone_number else ""
        c = None
        if contact_id:
            row = self.db.get(Contact, int(contact_id))
            if row is not None and row.owner_id == self.owner_id:
                c = row
                if not digits:
                    digits = row.phone_number
        if c is None and len(digits) == 10:
            c = (
                self.db.query(Contact)
                .filter(Contact.owner_id == self.owner_id, Contact.phone_number == digits)
                .first()
            )
        if len(digits) != 10:
            return False

        prof = (
            self.db.query(CallerProfile)
            .filter(CallerProfile.owner_id == self.owner_id, CallerProfile.phone_number == digits)
            .first()
        )
        if prof is None:
            prof = CallerProfile(owner_id=self.owner_id, contact_id=c.id if c else None, phone_number=digits)
            self.db.add(prof)
        elif c is not None:
            prof.contact_id = c.id

        if profile.get("last_language"):
            prof.last_language = str(profile["last_language"])
        if profile.get("last_call_type"):
            prof.last_call_type = str(profile["last_call_type"])
        if profile.get("last_resource_name"):
            prof.last_resource_name = str(profile["last_resource_name"])
        if profile.get("last_booking_status"):
            prof.last_booking_status = str(profile["last_booking_status"])
        if profile.get("last_seen_at"):
            prof.last_seen_at = str(profile["last_seen_at"])
        if isinstance(profile.get("last_slots"), dict) and profile["last_slots"]:
            try:
                prev_slots = json.loads(prof.last_slots_json or "{}")
                if not isinstance(prev_slots, dict):
                    prev_slots = {}
            except (TypeError, ValueError):
                prev_slots = {}
            prev_slots.update({k: v for k, v in profile["last_slots"].items() if v not in (None, "", [], {})})
            prof.last_slots_json = json.dumps(prev_slots)

        self.db.commit()
        return True

    def identify_contact(self, phone_number: str, name: str = "", *, require_name: bool = True) -> dict:
        digits = normalize_phone(phone_number)
        if len(digits) != 10:
            return {"found": False, "reason": "invalid_phone"}
        rows = (
            self.db.query(Contact)
            .filter(Contact.owner_id == self.owner_id, Contact.phone_number == digits)
            .all()
        )
        if not rows:
            return {"found": False, "reason": "no_phone_match"}
        if not require_name or not name:
            return {"found": True, "contact": self._contact_payload(rows[0])}
        wanted = skeleton(name)
        for c in rows:
            if wanted and (wanted in skeleton(c.name) or skeleton(c.name) in wanted):
                return {"found": True, "contact": self._contact_payload(c)}
        return {"found": False, "reason": "name_mismatch"}

    def register_contact(self, phone_number: str, name: str = "", extra: dict | None = None) -> dict:
        digits = normalize_phone(phone_number)
        if len(digits) != 10:
            return {"success": False, "message": "Phone number must have 10 digits."}
        existing = (
            self.db.query(Contact)
            .filter(Contact.owner_id == self.owner_id, Contact.phone_number == digits)
            .first()
        )
        if existing is not None:
            return {"success": True, "contact": {"id": existing.id, "name": existing.name, "phone_number": existing.phone_number}}
        biz = self._business()
        row = Contact(
            owner_id=self.owner_id,
            business_id=biz.id if biz else None,
            name=(name or "").strip(),
            phone_number=digits,
            extra_json=json.dumps(extra or {}),
        )
        self.db.add(row)
        self.db.commit()
        return {"success": True, "contact": {"id": row.id, "name": row.name, "phone_number": row.phone_number}}

    def get_contact_bookings(self, contact_id: int) -> dict:
        contact = self.db.get(Contact, contact_id)
        if contact is None or contact.owner_id != self.owner_id:
            return {"success": False, "message": "Contact not found."}
        rows = (
            self.db.query(Booking)
            .filter(Booking.owner_id == self.owner_id, Booking.contact_id == contact_id, Booking.status == "Scheduled")
            .order_by(Booking.booking_date)
            .all()
        )
        return {
            "success": True,
            "bookings": [
                {
                    "id": b.id,
                    "resource_id": b.resource_id,
                    "slot_id": b.slot_id,
                    "booking_date": b.booking_date.isoformat(),
                    "status": b.status,
                }
                for b in rows
            ],
        }

    def create_booking(self, contact_id: int, resource_id: int, slot_id: int, booking_dt: datetime, call_id: str = "") -> dict:
        contact = self.db.get(Contact, contact_id)
        res = self.db.get(Resource, resource_id)
        slot = self.db.get(Slot, slot_id)
        if not contact or contact.owner_id != self.owner_id:
            return {"success": False, "message": "Contact not found."}
        if not res or res.owner_id != self.owner_id:
            return {"success": False, "message": "Resource not found."}
        if not slot or slot.owner_id != self.owner_id or slot.resource_id != resource_id:
            return {"success": False, "message": "Slot not found."}
        if slot.status != "available":
            return {"success": False, "message": "Slot is already booked."}
        slot.status = "booked"
        row = Booking(
            owner_id=self.owner_id,
            business_id=res.business_id,
            agent_id=self.agent_id,
            contact_id=contact_id,
            resource_id=resource_id,
            slot_id=slot_id,
            booking_date=booking_dt,
            status="Scheduled",
            created_by_call=call_id,
        )
        self.db.add(row)
        self.db.commit()
        return {"success": True, "booking": {"id": row.id, "slot_id": slot.id, "status": row.status}}

    def reschedule_booking(self, booking_id: int, new_slot_id: int, new_dt: datetime) -> dict:
        booking = self.db.get(Booking, booking_id)
        if booking is None or booking.owner_id != self.owner_id:
            return {"success": False, "message": "Booking not found."}
        new_slot = self.db.get(Slot, new_slot_id)
        if new_slot is None or new_slot.owner_id != self.owner_id:
            return {"success": False, "message": "New slot not found."}
        if new_slot.status != "available":
            return {"success": False, "message": "New slot is already booked."}
        if booking.slot_id:
            old_slot = self.db.get(Slot, booking.slot_id)
            if old_slot and old_slot.owner_id == self.owner_id:
                old_slot.status = "available"
        new_slot.status = "booked"
        booking.slot_id = new_slot.id
        booking.resource_id = new_slot.resource_id
        booking.booking_date = new_dt
        self.db.commit()
        return {"success": True, "booking": {"id": booking.id, "slot_id": new_slot.id, "status": booking.status}}

    def cancel_booking(self, booking_id: int) -> dict:
        booking = self.db.get(Booking, booking_id)
        if booking is None or booking.owner_id != self.owner_id:
            return {"success": False, "message": "Booking not found."}
        booking.status = "Cancelled"
        if booking.slot_id:
            slot = self.db.get(Slot, booking.slot_id)
            if slot and slot.owner_id == self.owner_id:
                slot.status = "available"
        self.db.commit()
        return {"success": True, "status": booking.status}

    def cancel_all_bookings(self, contact_id: int) -> dict:
        contact = self.db.get(Contact, contact_id)
        if contact is None or contact.owner_id != self.owner_id:
            return {"success": False, "message": "Contact not found."}
        rows = (
            self.db.query(Booking)
            .filter(Booking.owner_id == self.owner_id, Booking.contact_id == contact_id, Booking.status == "Scheduled")
            .all()
        )
        for booking in rows:
            booking.status = "Cancelled"
            if booking.slot_id:
                slot = self.db.get(Slot, booking.slot_id)
                if slot and slot.owner_id == self.owner_id:
                    slot.status = "available"
        self.db.commit()
        return {"success": True, "cancelled_count": len(rows)}

    def search_catalog(self, query: str = "", locality: str = "", category: str = "", max_price: float | None = None) -> dict:
        """Search tenant catalog (e.g. real estate listings); returns at most 3 results."""
        q = self.db.query(CatalogItem).filter(CatalogItem.owner_id == self.owner_id)
        if self.agent_id is not None:
            q = q.filter(CatalogItem.agent_id == self.agent_id)
        if locality:
            q = q.filter(CatalogItem.locality.ilike(f"%{locality.strip()}%"))
        if category:
            cat_term = category.strip().lower()
            if len(cat_term) > 3 and cat_term.endswith("s"):
                cat_term = cat_term[:-1]
            q = q.filter(CatalogItem.category.ilike(f"%{cat_term}%"))
        if max_price is not None:
            q = q.filter(CatalogItem.price <= float(max_price))
        rows = q.all()
        locality_relaxed = False
        if not rows and locality:
            # City-level query (e.g. "Hyderabad") won't match neighborhood locality ("Gachibowli"):
            # retry strictly within this tenant/agent without the locality filter.
            rq = self.db.query(CatalogItem).filter(CatalogItem.owner_id == self.owner_id)
            if self.agent_id is not None:
                rq = rq.filter(CatalogItem.agent_id == self.agent_id)
            if category:
                cat_term = category.strip().lower()
                if len(cat_term) > 3 and cat_term.endswith("s"):
                    cat_term = cat_term[:-1]
                rq = rq.filter(CatalogItem.category.ilike(f"%{cat_term}%"))
            if max_price is not None:
                rq = rq.filter(CatalogItem.price <= float(max_price))
            rows = rq.all()
            locality_relaxed = bool(rows)
        if query:
            needle = query.strip().lower()
            needle_stem = needle[:-1] if len(needle) > 3 and needle.endswith("s") else needle
            rows = [
                r for r in rows
                if needle in f"{r.title} {r.locality} {r.category} {r.description}".lower()
                or needle_stem in f"{r.title} {r.locality} {r.category} {r.description}".lower()
            ]
        rows = rows[:3]
        biz = self._business()
        visit_res = None
        if biz is not None:
            visit_res = (
                self.db.query(Resource)
                .filter(Resource.owner_id == self.owner_id, Resource.business_id == biz.id)
                .order_by(Resource.id)
                .first()
            )
        out: dict = {
            "success": True,
            "items": [
                {
                    "id": r.id,
                    "title": r.title,
                    "locality": r.locality,
                    "category": r.category,
                    "price": r.price,
                    "currency": "INR",
                    "price_display": _format_inr(r.price) if r.price else "",
                    "description": r.description,
                }
                for r in rows
            ],
        }
        if locality_relaxed:
            out["locality_note"] = f"No exact match for '{locality.strip()}'; showing available options nearby."
        if visit_res is not None:
            out["site_visit_resource_id"] = visit_res.id
            out["site_visit_resource_name"] = visit_res.name
        return out

    def create_callback(self, name: str, phone_number: str, reason: str = "", preferred_time: str = "") -> dict:
        row = CallbackRequest(
            owner_id=self.owner_id,
            agent_id=self.agent_id,
            name=(name or "").strip(),
            phone_number=(phone_number or "").strip(),
            reason=(reason or "").strip(),
            preferred_time=(preferred_time or "").strip(),
            status="pending",
            created_at=_now_iso(),
        )
        self.db.add(row)
        self.db.commit()
        return {"success": True, "callback_id": row.id, "status": row.status}

    def check_open_now(self) -> dict:
        """Check if the business is open right now based on timezone, hours, and closures."""
        from zoneinfo import ZoneInfo

        biz = self._business()
        if biz is None:
            return {"success": False, "message": "Business not found."}
        try:
            now = datetime.now(ZoneInfo(biz.timezone or "Asia/Kolkata"))
        except Exception:
            now = datetime.now(timezone.utc)
        today = now.date()
        current_time = now.time().replace(tzinfo=None)

        closure = (
            self.db.query(BusinessClosure)
            .filter(
                BusinessClosure.owner_id == self.owner_id,
                BusinessClosure.business_id == biz.id,
                BusinessClosure.closure_day == today,
            )
            .first()
        )
        if closure is not None:
            return {
                "success": True,
                "is_open": False,
                "reason": closure.reason or "Closed today",
                "date": today.isoformat(),
                "current_time": now.strftime("%H:%M"),
            }

        day_name = today.strftime("%A")
        hours = (
            self.db.query(BusinessHours)
            .filter(
                BusinessHours.owner_id == self.owner_id,
                BusinessHours.business_id == biz.id,
                BusinessHours.day_of_week.ilike(day_name),
            )
            .first()
        )
        if hours is None or not hours.is_open or not hours.opening_time or not hours.closing_time:
            return {
                "success": True,
                "is_open": False,
                "reason": f"Closed on {day_name}",
                "date": today.isoformat(),
                "current_time": now.strftime("%H:%M"),
            }
        is_open = hours.opening_time <= current_time <= hours.closing_time
        return {
            "success": True,
            "is_open": is_open,
            "day": day_name,
            "date": today.isoformat(),
            "current_time": now.strftime("%H:%M"),
            "opening_time": hours.opening_time.strftime("%H:%M"),
            "closing_time": hours.closing_time.strftime("%H:%M"),
        }

    def get_booking_details(self, booking_id: int) -> dict:
        """Fetch details of a single owned booking."""
        booking = self.db.get(Booking, booking_id)
        if booking is None or booking.owner_id != self.owner_id:
            return {"success": False, "message": "Booking not found."}
        resource = self.db.get(Resource, booking.resource_id) if booking.resource_id else None
        contact = self.db.get(Contact, booking.contact_id) if booking.contact_id else None
        return {
            "success": True,
            "booking": {
                "id": booking.id,
                "status": booking.status,
                "booking_date": booking.booking_date.isoformat() if booking.booking_date else "",
                "resource_id": booking.resource_id,
                "resource_name": resource.name if resource and resource.owner_id == self.owner_id else "",
                "contact_id": booking.contact_id,
                "contact_name": contact.name if contact and contact.owner_id == self.owner_id else "",
                "slot_id": booking.slot_id,
            },
        }

    def update_contact(self, contact_id: int, name: str = "", notes: str = "") -> dict:
        """Update an owned contact's name or notes."""
        contact = self.db.get(Contact, contact_id)
        if contact is None or contact.owner_id != self.owner_id:
            return {"success": False, "message": "Contact not found."}
        if name.strip():
            contact.name = name.strip()
        if notes.strip():
            existing = {}
            if contact.extra_json:
                try:
                    existing = json.loads(contact.extra_json)
                except (TypeError, ValueError):
                    existing = {}
            existing["notes"] = notes.strip()
            contact.extra_json = json.dumps(existing)
        self.db.commit()
        return {"success": True, "contact": {"id": contact.id, "name": contact.name, "phone_number": contact.phone_number}}

    def join_waitlist(self, name: str, phone_number: str, preferred_date: str = "", resource_name: str = "") -> dict:
        """Add the caller to the waitlist (stored as a tagged pending CallbackRequest)."""
        phone = normalize_phone(phone_number)
        if len(phone) != 10:
            return {"success": False, "message": "Please provide a valid 10-digit phone number."}
        parts = ["[Waitlist]"]
        if resource_name.strip():
            parts.append(f"For {resource_name.strip()}")
        if preferred_date.strip():
            parts.append(f"on {preferred_date.strip()}")
        reason = " ".join(parts)
        row = CallbackRequest(
            owner_id=self.owner_id,
            agent_id=self.agent_id,
            name=(name or "Caller").strip() or "Caller",
            phone_number=phone,
            reason=reason,
            preferred_time=(preferred_date or "").strip(),
            status="pending",
            created_at=_now_iso(),
        )
        self.db.add(row)
        self.db.commit()
        return {"success": True, "waitlist_id": row.id, "status": "waitlisted", "reason": reason}
