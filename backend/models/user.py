from sqlalchemy import Column, Integer, String

from backend.db.connection import Base


class User(Base):
    """Account for a hospital/business owner who creates and manages voice agents."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, nullable=False, unique=True, index=True)
    phone = Column(String, default="")
    hospital_name = Column(String, default="")
    full_name = Column(String, default="")
    password_hash = Column(String, nullable=False)
    created_at = Column(String, nullable=False)  # ISO time, UTC
