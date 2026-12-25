from backend.Repositories.doctor_repository import DoctorRepository


class DoctorService:
    def __init__(self, session):
        self.doctor_repository = DoctorRepository(session)

    def get_doctor_by_id(self, doctor_id):
        return self.doctor_repository.get_doctor_by_id(doctor_id)

    def get_doctors_by_department(self, department_id):
        return self.doctor_repository.get_doctors_by_department(department_id)

    def get_all_doctors(self):
        return self.doctor_repository.get_all_doctors()

    def find_doctors_by_name(self, name):
        return self.doctor_repository.find_by_name(name)