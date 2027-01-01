from backend.models.hospital_closures import HospitalClosures


class HospitalClosureRepository:
    def __init__(self, session):
        self.session = session

    def get_by_hospital(self, hospital_id):
        return (
            self.session.query(HospitalClosures)
            .filter(HospitalClosures.hospital_id == hospital_id)
            .order_by(HospitalClosures.closure_day)
            .all()
        )