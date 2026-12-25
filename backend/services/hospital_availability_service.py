from backend.Repositories.hospital_closure_repository import HospitalClosureRepository
from backend.Repositories.hospital_hours_repository import HospitalHoursRepository


class HospitalAvailabilityService:
    """Opening hours and closure days of a hospital."""

    def __init__(self, session):
        self.hours_repository = HospitalHoursRepository(session)
        self.closure_repository = HospitalClosureRepository(session)

    def get_weekly_hours(self, hospital_id):
        return self.hours_repository.get_weekly_hours(hospital_id)

    def get_closures(self, hospital_id):
        return self.closure_repository.get_by_hospital(hospital_id)