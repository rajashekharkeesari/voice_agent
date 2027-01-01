from backend.models.departments import Department


class DepartmentRepository:
    def __init__(self, session):
        self.session = session

    def get_all_departments(self):
        return self.session.query(Department).order_by(Department.name).all()