from sqlalchemy import or_

from backend.models.patients import Patient


class PatientRepository:
    def __init__(self, session):
        self.session = session

    def get_patient_by_phone(self, *phone_numbers):
        """The first patient with any of these numbers (e.g. the digits and the text as given)."""
        return (
            self.session.query(Patient)
            .filter(Patient.phone_number.in_([p for p in phone_numbers if p]))
            .order_by(Patient.id)
            .first()
        )

    def find_by_name(self, *names):
        """Case-insensitive partial match on any of these names (e.g. two spellings)."""
        patterns = [f"%{name.strip()}%" for name in names if name and name.strip()]
        if not patterns:
            return []
        return (
            self.session.query(Patient)
            .filter(or_(*[Patient.name.ilike(pattern) for pattern in patterns]))
            .order_by(Patient.name)
            .all()
        )

    def create_patient(self, name, age, phone_number):
        patient = Patient(name=name, age=age, phone_number=phone_number)
        self.session.add(patient)
        self.session.commit()
        self.session.refresh(patient)
        return patient