from backend.models.hospital_details import HospitalService


class HospitalRepository:
    """Reads from the Hospital table (model class: HospitalService)."""

    def __init__(self, session):
        self.session = session

    def get_by_id(self, hospital_id):
        return self.session.get(HospitalService, hospital_id)

    def get_all(self):
        return (
            self.session.query(HospitalService)
            .order_by(HospitalService.Hospital_name)
            .all()
        )