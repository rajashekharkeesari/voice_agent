from sqlalchemy import Column, Date, ForeignKey, Index, Integer, String, Time

from backend.db.connection import Base


class DoctorSlot(Base):
    __tablename__ = "doctor_slots"
    __table_args__ = (
        Index("idx_doctor_slots_lookup", "doctor_id", "date", "status"),
        Index("idx_doctor_slots_date_status", "date", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(Integer, ForeignKey("doctors.id"), nullable=False)
    date = Column(Date, nullable=False)
    start_time = Column(Time, nullable=False)
    end_time = Column(Time, nullable=False)
    status = Column(String, nullable=False, default= "available")  # e.g., "available", "booked"