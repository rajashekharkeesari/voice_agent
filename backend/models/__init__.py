"""Importing this package registers every ORM model on Base.metadata."""

from backend.models.departments import Department
from backend.models.doctors import Doctor
from backend.models.patients import Patient
from backend.models.appointments import Appointment
from backend.models.doctor_slot import DoctorSlot
from backend.models.doctor_schedules import DoctorSchedules
from backend.models.doctor_leaves import DoctorLeaves
from backend.models.hospital_hours import HospitalHours
from backend.models.hospital_details import HospitalService
from backend.models.hospital_closures import HospitalClosures
from backend.models.user import User
from backend.models.integration_config import IntegrationConfig
from backend.models.agent_profile import AgentProfile, KnowledgeEntry
from backend.models.audit_log import AuditLog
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
from backend.models.channel_number import ChannelNumber
from backend.models.custom_tool import CustomTool
from backend.models.outbound_campaign import CampaignRunLog, OutboundCampaign
from backend.models.call_state import CallState
from backend.models.caller_profile import CallerProfile
from backend.models.callback_request import CallbackRequest
from backend.models.voice_session import SessionTurn, VoiceSession

__all__ = [
    "Department",
    "Doctor",
    "Patient",
    "Appointment",
    "DoctorSlot",
    "DoctorSchedules",
    "DoctorLeaves",
    "HospitalHours",
    "HospitalService",
    "HospitalClosures",
    "User",
    "IntegrationConfig",
    "AgentProfile",
    "KnowledgeEntry",
    "AuditLog",
    "Business",
    "BusinessHours",
    "BusinessClosure",
    "Category",
    "Resource",
    "Service",
    "Slot",
    "Contact",
    "Booking",
    "CatalogItem",
    "ChannelNumber",
    "CustomTool",
    "OutboundCampaign",
    "CampaignRunLog",
    "CallState",
    "CallerProfile",
    "CallbackRequest",
    "VoiceSession",
    "SessionTurn",
]
