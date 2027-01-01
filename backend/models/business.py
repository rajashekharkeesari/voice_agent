"""Generic multi-tenant business domain model (keeps legacy hospital tables intact)."""

from sqlalchemy import Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, Time

from backend.db.connection import Base


class Business(Base):
    __tablename__ = "businesses"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=True, index=True)
    name = Column(String, nullable=False)
    business_type = Column(String, nullable=False, default="hospital", index=True)
    timezone = Column(String, nullable=False, default="Asia/Kolkata")
    currency = Column(String, nullable=False, default="INR")
    default_language = Column(String, nullable=False, default="en-IN")
    legacy_source = Column(String, default="")  # e.g. "hospital:1" for reversible migration


class BusinessHours(Base):
    __tablename__ = "business_hours"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=False, index=True)
    day_of_week = Column(String, nullable=False)
    opening_time = Column(Time, nullable=False)
    closing_time = Column(Time, nullable=False)
    is_open = Column(Boolean, nullable=False, default=True)
    legacy_source = Column(String, default="")


class BusinessClosure(Base):
    __tablename__ = "business_closures"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=False, index=True)
    closure_day = Column(Date, nullable=False)
    reason = Column(String, nullable=False)
    legacy_source = Column(String, default="")


class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    legacy_source = Column(String, default="")


class Resource(Base):
    __tablename__ = "resources"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=False, index=True)
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=True, index=True)
    name = Column(String, nullable=False)
    resource_type = Column(String, default="staff")  # staff | room | listing
    metadata_json = Column(Text, default="{}")
    legacy_source = Column(String, default="")


class Service(Base):
    __tablename__ = "services"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=False, index=True)
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=True, index=True)
    name = Column(String, nullable=False)
    duration_minutes = Column(Integer, default=30)
    price = Column(Float, default=0.0)
    description = Column(Text, default="")
    legacy_source = Column(String, default="")


class Slot(Base):
    __tablename__ = "slots"
    __table_args__ = (
        Index("idx_slots_resource_date", "resource_id", "date", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=False, index=True)
    resource_id = Column(Integer, ForeignKey("resources.id"), nullable=False, index=True)
    service_id = Column(Integer, ForeignKey("services.id"), nullable=True)
    date = Column(Date, nullable=False)
    start_time = Column(Time, nullable=False)
    end_time = Column(Time, nullable=False)
    status = Column(String, nullable=False, default="available")
    capacity = Column(Integer, nullable=False, default=1)
    legacy_source = Column(String, default="")


class Contact(Base):
    __tablename__ = "contacts"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=True, index=True)
    name = Column(String, nullable=False, default="")
    phone_number = Column(String, nullable=False, default="", index=True)
    extra_json = Column(Text, default="{}")  # e.g. {"age": 30}
    legacy_source = Column(String, default="")


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        Index("idx_bookings_contact_dt", "contact_id", "booking_date"),
        Index("idx_bookings_owner_status", "owner_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=True, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=True, index=True)
    contact_id = Column(Integer, ForeignKey("contacts.id"), nullable=False)
    resource_id = Column(Integer, ForeignKey("resources.id"), nullable=False)
    service_id = Column(Integer, ForeignKey("services.id"), nullable=True)
    slot_id = Column(Integer, ForeignKey("slots.id"), nullable=True)
    booking_date = Column(DateTime, nullable=False)
    status = Column(String, nullable=False, default="Scheduled")
    notes = Column(Text, default="")
    created_by_call = Column(String, default="")
    legacy_source = Column(String, default="")


class CatalogItem(Base):
    """Generic searchable item (real estate listings, lab tests, support articles/services)."""

    __tablename__ = "catalog_items"
    __table_args__ = (
        Index("idx_catalog_owner_type", "owner_id", "item_type"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    business_id = Column(Integer, ForeignKey("businesses.id"), nullable=True, index=True)
    agent_id = Column(Integer, ForeignKey("agent_profiles.id"), nullable=True, index=True)
    item_type = Column(String, nullable=False, default="item")  # listing | test | service | article
    title = Column(String, nullable=False)
    locality = Column(String, default="")
    category = Column(String, default="")
    price = Column(Float, nullable=True)
    metadata_json = Column(Text, default="{}")
    description = Column(Text, default="")
