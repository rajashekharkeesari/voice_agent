from sqlalchemy import Column, ForeignKey, Integer, String, Text, UniqueConstraint

from backend.db.connection import Base


class CallerProfile(Base):
    """Dedicated returning-caller memory table (per tenant + phone number)."""

    __tablename__ = "caller_profiles"
    __table_args__ = (
        UniqueConstraint("owner_id", "phone_number", name="uq_caller_profiles_owner_phone"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    contact_id = Column(Integer, ForeignKey("contacts.id"), nullable=True, index=True)
    phone_number = Column(String, nullable=False, index=True)

    last_language = Column(String, default="")
    last_call_type = Column(String, default="")
    last_resource_name = Column(String, default="")
    last_booking_status = Column(Text, default="")
    last_slots_json = Column(Text, default="{}")
    last_seen_at = Column(String, default="")
