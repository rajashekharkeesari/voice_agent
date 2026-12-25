from backend.models.doctors import Doctor


class DoctorRepository:
    def __init__(self, session):
        self.session = session

    def get_doctor_by_id(self, doctor_id):
        return self.session.query(Doctor).filter(Doctor.id == doctor_id).first()

    def get_doctors_by_department(self, department_id):
        return (
            self.session.query(Doctor)
            .filter(Doctor.department_id == department_id)
            .order_by(Doctor.name)
            .all()
        )

    def find_by_name(self, name):
        """Case-insensitive partial match on the doctor name (e.g. "smith")."""
        pattern = f"%{(name or '').strip()}%"
        return (
            self.session.query(Doctor)
            .filter(Doctor.name.ilike(pattern))
            .order_by(Doctor.name)
            .all()
        )

    def get_all_doctors(self):
        return self.session.query(Doctor).order_by(Doctor.name).all()