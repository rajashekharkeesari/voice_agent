"""Generic tenant-scoped MCP tools (usable by any business template).

Every tool validates `owner_id` in the service layer and rejects calls without it.
Legacy hospital tool names continue to work unchanged alongside these generic tools.
"""

from __future__ import annotations

from datetime import datetime

from backend.db.connection import get_session
from backend.services.generic_business_service import GenericBusinessService


def _svc(owner_id: int | None, agent_id: int | None = None):
    if owner_id is None:
        return None, {"success": False, "message": "Missing tenant context (owner_id)."}
    return (owner_id, agent_id), None


def register_generic_tools(mcp) -> None:
    """Register generic vertical-neutral MCP tools onto the FastMCP server."""

    @mcp.tool()
    def get_business_info(owner_id: int | None = None, agent_id: int | None = None):
        """Get business hours, closures, and general info for the active business."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).get_business_info()

    @mcp.tool()
    def list_categories(owner_id: int | None = None, agent_id: int | None = None):
        """List categories (departments, service groups, or property types)."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).list_categories()

    @mcp.tool()
    def list_resources(category: str = "", owner_id: int | None = None, agent_id: int | None = None):
        """List resources (doctors, stylists, technicians, or listings)."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).list_resources(category)

    @mcp.tool()
    def find_resource(name: str, owner_id: int | None = None, agent_id: int | None = None):
        """Find a resource by name."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).find_resource(name)

    @mcp.tool()
    def list_services(category: str = "", owner_id: int | None = None, agent_id: int | None = None):
        """List bookable services with duration and price."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).list_services(category)

    @mcp.tool()
    def list_generic_slots(resource_id: int, date: str, owner_id: int | None = None, agent_id: int | None = None):
        """List available slots for a resource on a YYYY-MM-DD date."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        try:
            day = datetime.strptime(date, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return {"success": False, "message": "Invalid date. Use YYYY-MM-DD."}
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).list_available_slots(resource_id, day)

    @mcp.tool()
    def identify_contact(phone_number: str, name: str = "", owner_id: int | None = None, agent_id: int | None = None):
        """Identify a returning contact (patient, client, or lead) by phone number (and optional name)."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).identify_contact(
                phone_number, name, require_name=bool(name)
            )

    @mcp.tool()
    def register_contact(phone_number: str, name: str = "", owner_id: int | None = None, agent_id: int | None = None):
        """Register a new contact (patient, client, or lead)."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).register_contact(phone_number, name)

    @mcp.tool()
    def get_contact_bookings(contact_id: int, owner_id: int | None = None, agent_id: int | None = None):
        """List upcoming bookings for an owned contact."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).get_contact_bookings(contact_id)

    @mcp.tool()
    def create_booking(
        contact_id: int,
        resource_id: int,
        slot_id: int,
        booking_date: str,
        owner_id: int | None = None,
        agent_id: int | None = None,
    ):
        """Create a booking (appointment, session, or site visit) after caller confirmation."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        try:
            dt = datetime.fromisoformat(booking_date)
        except (TypeError, ValueError):
            return {"success": False, "message": "Invalid booking_date. Use ISO YYYY-MM-DD."}
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).create_booking(
                contact_id, resource_id, slot_id, dt
            )

    @mcp.tool()
    def reschedule_booking(
        booking_id: int,
        new_slot_id: int,
        new_booking_date: str,
        owner_id: int | None = None,
        agent_id: int | None = None,
    ):
        """Move an owned booking to a new slot."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        try:
            dt = datetime.fromisoformat(new_booking_date)
        except (TypeError, ValueError):
            return {"success": False, "message": "Invalid new_booking_date."}
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).reschedule_booking(
                booking_id, new_slot_id, dt
            )

    @mcp.tool()
    def cancel_booking(booking_id: int, owner_id: int | None = None, agent_id: int | None = None):
        """Cancel an owned booking."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).cancel_booking(booking_id)

    @mcp.tool()
    def cancel_all_bookings(contact_id: int, owner_id: int | None = None, agent_id: int | None = None):
        """Cancel all upcoming bookings for an owned contact."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).cancel_all_bookings(contact_id)

    @mcp.tool()
    def search_catalog(
        query: str = "",
        locality: str = "",
        category: str = "",
        max_price: float | None = None,
        owner_id: int | None = None,
        agent_id: int | None = None,
    ):
        """Search tenant catalog (real estate listings, tests, or support items); returns at most 3."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).search_catalog(
                query=query, locality=locality, category=category, max_price=max_price
            )

    @mcp.tool()
    def create_callback(
        name: str,
        phone_number: str,
        reason: str = "",
        preferred_time: str = "",
        owner_id: int | None = None,
        agent_id: int | None = None,
    ):
        """Create a callback or support ticket for the caller."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).create_callback(
                name, phone_number, reason, preferred_time
            )

    @mcp.tool()
    def check_open_now(owner_id: int | None = None, agent_id: int | None = None):
        """Check whether the business is open right now based on hours, closures, and timezone."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).check_open_now()

    @mcp.tool()
    def get_booking_details(booking_id: int, owner_id: int | None = None, agent_id: int | None = None):
        """Get status and details for a single owned booking."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).get_booking_details(booking_id)

    @mcp.tool()
    def update_contact(
        contact_id: int,
        name: str = "",
        notes: str = "",
        owner_id: int | None = None,
        agent_id: int | None = None,
    ):
        """Update an owned contact's name or notes."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).update_contact(contact_id, name, notes)

    @mcp.tool()
    def join_waitlist(
        name: str,
        phone_number: str,
        preferred_date: str = "",
        resource_name: str = "",
        owner_id: int | None = None,
        agent_id: int | None = None,
    ):
        """Add the caller to the waitlist when requested slots are full."""
        ctx, err = _svc(owner_id, agent_id)
        if err:
            return err
        with get_session() as db:
            return GenericBusinessService(db, owner_id=ctx[0], agent_id=ctx[1]).join_waitlist(
                name, phone_number, preferred_date, resource_name
            )

    @mcp.tool()
    def send_whatsapp_message(
        phone_number: str,
        message: str,
        owner_id: int | None = None,
        agent_id: int | None = None,
    ):
        """Send a short WhatsApp follow-up message (directions, summary, or link) to the caller."""
        _, err = _svc(owner_id, agent_id)
        if err:
            return err
        from backend.services.notifications import send_custom_whatsapp

        return send_custom_whatsapp(phone_number, message)
