r"""Multi-tenant outbound reminder campaigns & cron runner.

Supports every domain (hospital, clinic, dental, diagnostic lab, salon,
real estate site visits, service desk) over WhatsApp, Voice Call, or Both.

Cron usage on EC2 (runs every hour on the hour):
    0 * * * * cd ~/voice_agent && docker compose exec -T backend python -m backend.services.outbound_campaigns
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from loguru import logger

from backend.db.connection import get_session
from backend.models.agent_profile import AgentProfile
from backend.models.appointments import Appointment
from backend.models.business import Booking, Business, Contact, Resource, Slot
from backend.models.doctors import Doctor
from backend.models.outbound_campaign import CampaignRunLog, OutboundCampaign
from backend.models.patients import Patient
from backend.services.notifications import send_custom_whatsapp
from backend.services.telephony import place_outbound_reminder

_BOOKING_LABELS = {
    "hospital": "appointment",
    "clinic": "clinic visit",
    "dental": "dental appointment",
    "diagnostic_lab": "lab test",
    "salon": "salon booking",
    "real_estate": "property site visit",
    "service_desk": "service request",
    "customer_support": "follow-up",
}


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _local_now(tz_name: str = "Asia/Kolkata") -> datetime:
    try:
        return datetime.now(ZoneInfo(tz_name))
    except Exception:
        return datetime.now(timezone.utc)


def _format_message(
    campaign: OutboundCampaign,
    *,
    contact_name: str,
    resource_name: str,
    business_name: str,
    when_text: str,
    booking_label: str,
) -> str:
    tpl = (campaign.message_template or "").strip()
    if tpl:
        try:
            return tpl.format(
                contact_name=contact_name,
                resource_name=resource_name,
                business_name=business_name,
                when_text=when_text,
                booking_label=booking_label,
            )
        except Exception:
            pass
    who = f" with {resource_name}" if resource_name else ""
    return (
        f"Hi {contact_name}, this is a reminder for your {booking_label}{who} "
        f"at {business_name} on {when_text}. Please reply or call us to reschedule."
    )


def find_campaign_targets(db, campaign: OutboundCampaign, *, target_date: date | None = None) -> list[dict]:
    """Return upcoming confirmed/scheduled bookings for this campaign's owner & agent."""
    agent = db.get(AgentProfile, campaign.agent_id)
    if agent is None or agent.owner_id != campaign.owner_id:
        return []
    pack = (agent.domain_pack or agent.business_type or "generic").lower()
    booking_label = _BOOKING_LABELS.get(pack, "booking")
    business_name = agent.business_name or "our team"

    biz = (
        db.query(Business)
        .filter(Business.owner_id == campaign.owner_id, Business.agent_id == agent.id)
        .first()
    )
    tz_name = biz.timezone if biz and biz.timezone else "Asia/Kolkata"
    when_day = target_date or (_local_now(tz_name).date() + timedelta(days=max(0, int(campaign.days_ahead or 0))))

    targets: list[dict] = []
    if biz is not None:
        rows = (
            db.query(Booking, Contact, Resource, Slot)
            .join(Contact, Contact.id == Booking.contact_id)
            .outerjoin(Resource, Resource.id == Booking.resource_id)
            .outerjoin(Slot, Slot.id == Booking.slot_id)
            .filter(
                Booking.owner_id == campaign.owner_id,
                Booking.business_id == biz.id,
                Booking.status.in_(["confirmed", "scheduled", "Scheduled", "Confirmed"]),
            )
            .all()
        )
        for bk, contact, res, slot in rows:
            bk_date = slot.date if slot and slot.date else None
            if bk_date != when_day:
                continue
            time_str = slot.start_time.strftime("%I:%M %p") if slot and slot.start_time else ""
            when_text = f"{bk_date.strftime('%a, %d %b')} {time_str}".strip()
            targets.append({
                "booking_id": bk.id,
                "contact_name": contact.name or "there",
                "phone": contact.phone_number or "",
                "resource_name": res.name if res else "",
                "business_name": business_name,
                "when_text": when_text,
                "booking_label": booking_label,
                "appointment_date": f"{bk_date.isoformat()} {time_str}".strip(),
            })

    # Legacy hospital Appointment fallback when generic table has no rows
    if not targets and pack in ("hospital", "clinic"):
        rows = (
            db.query(Appointment, Patient, Doctor)
            .join(Patient, Patient.id == Appointment.patient_id)
            .join(Doctor, Doctor.id == Appointment.doctor_id)
            .filter(Appointment.status == "Scheduled")
            .all()
        )
        for appt, patient, doctor in rows:
            if appt.appointment_date.date() != when_day:
                continue
            when_text = appt.appointment_date.strftime("%a, %d %b at %I:%M %p")
            targets.append({
                "booking_id": appt.id,
                "contact_name": patient.name or "there",
                "phone": patient.phone_number or "",
                "resource_name": doctor.name or "",
                "business_name": business_name,
                "when_text": when_text,
                "booking_label": booking_label,
                "appointment_date": appt.appointment_date.isoformat(),
            })
    return targets


def run_campaign(campaign_id: int, *, owner_id: int | None = None) -> dict:
    """Execute one OutboundCampaign immediately and persist CampaignRunLog rows."""
    with get_session() as db:
        campaign = db.get(OutboundCampaign, campaign_id)
        if campaign is None or (owner_id is not None and campaign.owner_id != owner_id):
            return {"error": "Campaign not found", "count": 0, "results": []}

        channels = ["whatsapp", "voice"] if campaign.channel == "both" else [campaign.channel or "whatsapp"]
        targets = find_campaign_targets(db, campaign)
        results: list[dict] = []

        for item in targets:
            msg = _format_message(
                campaign,
                contact_name=item["contact_name"],
                resource_name=item["resource_name"],
                business_name=item["business_name"],
                when_text=item["when_text"],
                booking_label=item["booking_label"],
            )
            for ch in channels:
                if ch == "whatsapp":
                    res = send_custom_whatsapp(item["phone"], msg)
                    status = "sent" if res.get("success") else "failed"
                    detail = str(res.get("provider") or res.get("message") or "")
                else:
                    res = place_outbound_reminder(
                        to_phone=item["phone"],
                        message=msg,
                        appointment_id=item["booking_id"],
                        appointment_date=item["appointment_date"],
                    )
                    ok = bool(res.get("success") or res.get("queued") or res.get("mode") == "dry_run")
                    status = "dry_run" if res.get("mode") == "dry_run" else ("sent" if ok else "failed")
                    detail = str(res.get("message") or res.get("status") or "")

                db.add(CampaignRunLog(
                    campaign_id=campaign.id,
                    owner_id=campaign.owner_id,
                    agent_id=campaign.agent_id,
                    booking_id=item["booking_id"],
                    channel=ch,
                    recipient_phone=item["phone"],
                    recipient_name=item["contact_name"],
                    status=status,
                    detail=detail,
                    created_at=_now_utc_iso(),
                ))
                results.append({
                    "booking_id": item["booking_id"],
                    "channel": ch,
                    "phone": item["phone"],
                    "status": status,
                    "detail": detail,
                })

        campaign.last_run_at = _now_utc_iso()
        campaign.last_run_count = len(results)
        campaign.last_run_status = "ok" if all(r["status"] != "failed" for r in results) else "partial"
        db.commit()

        logger.info(
            "Campaign #{} ({}) ran: {} deliveries via {}",
            campaign.id, campaign.name, len(results), campaign.channel,
        )
        return {
            "campaign_id": campaign.id,
            "channel": campaign.channel,
            "count": len(results),
            "targets": len(targets),
            "results": results,
        }


def run_due_campaigns() -> dict:
    """Cron entrypoint: execute enabled campaigns whose cron_time hour matches now (IST) and haven't run today."""
    now_local = _local_now("Asia/Kolkata")
    cur_hour = f"{now_local.hour:02d}"
    today_prefix = now_local.date().isoformat()
    due_ids: list[int] = []

    with get_session() as db:
        campaigns = db.query(OutboundCampaign).filter(OutboundCampaign.enabled == True).all()  # noqa: E712
        for c in campaigns:
            c_hour = (c.cron_time or "09:00").split(":")[0].zfill(2)
            already_ran_today = (c.last_run_at or "").startswith(today_prefix)
            if c_hour == cur_hour and not already_ran_today:
                due_ids.append(c.id)

    outcomes = [run_campaign(cid) for cid in due_ids]
    return {"checked_hour": cur_hour, "ran": len(outcomes), "outcomes": outcomes}


if __name__ == "__main__":
    print(run_due_campaigns())
