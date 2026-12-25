from backend.db.connection import get_session
from backend.Repositories.department_repository import DepartmentRepository
from backend.services.doctor_service import DoctorService


def _department_names(db) -> dict:
    """Map department id -> department name."""
    return {d.id: d.name for d in DepartmentRepository(db).get_all_departments()}


def _doctor_dict(doctor, department_names: dict) -> dict:
    """Doctor record for the model. It includes the department NAME, so the
    model never has to guess what a department_id means."""
    return {
        "id": doctor.id,
        "name": doctor.name,
        "department_id": doctor.department_id,
        "department": department_names.get(doctor.department_id, "Unknown"),
    }


def _doctors_response(db, doctors) -> dict:
    names = _department_names(db)
    return {"success": True, "doctors": [_doctor_dict(d, names) for d in doctors]}


def register_doctor_tools(mcp):
    @mcp.tool()
    def list_departments():
        """List the hospital's departments (id and name). Use the id with
        get_doctors_by_department, e.g. to find all cardiologists."""
        with get_session() as db:
            departments = DepartmentRepository(db).get_all_departments()
            return {
                "success": True,
                "departments": [{"id": d.id, "name": d.name} for d in departments],
            }

    @mcp.tool()
    def get_doctor_by_id(doctor_id: int):
        """Get a doctor using the doctor ID."""
        with get_session() as db:
            doctor = DoctorService(db).get_doctor_by_id(doctor_id)
            if not doctor:
                return {"success": False, "message": "Doctor not found."}
            return {
                "success": True,
                "doctor": _doctor_dict(doctor, _department_names(db)),
            }

    @mcp.tool()
    def get_doctors_by_department(department_id: int):
        """Get all doctors belonging to a department."""
        with get_session() as db:
            doctors = DoctorService(db).get_doctors_by_department(department_id)
            return _doctors_response(db, doctors)

    @mcp.tool()
    def get_all_doctors():
        """Get all doctors in the hospital."""
        with get_session() as db:
            return _doctors_response(db, DoctorService(db).get_all_doctors())

    @mcp.tool()
    def find_doctor_by_name(name: str):
        """Find doctors by (partial) name, e.g. "Smith". Use this to turn a
        spoken doctor name into a doctor_id before booking."""
        with get_session() as db:
            return _doctors_response(db, DoctorService(db).find_doctors_by_name(name))