from backend.models.hospital_hours import HospitalHours


class HospitalHoursRepository:
    def __init__(self, session):
        self.session = session

    def get_weekly_hours(self, hospital_id):
        return (
            self.session.query(HospitalHours)
            .filter(HospitalHours.hospital_id == hospital_id)
            .order_by(HospitalHours.id)
            .all()
        )