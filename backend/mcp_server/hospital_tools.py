from backend.db.connection import get_session
from backend.Repositories.hospital_repository import HospitalRepository


def _hospital_dict(hospital):
    return {
        "id": hospital.id,
        "name": hospital.Hospital_name,
        "contact_no": hospital.contact_no,
        "is_active": hospital.is_active,
    }


def register_hospital_tools(mcp):
    @mcp.tool()
    def get_hospital_info(hospital_id: int = 1):
        """Get basic information about the hospital (name, contact)."""
        with get_session() as db:
            hospital = HospitalRepository(db).get_by_id(hospital_id)
            if not hospital:
                return {"success": False, "message": "Hospital not found."}
            return {"success": True, "hospital": _hospital_dict(hospital)}

    @mcp.tool()
    def list_hospitals():
        """List all hospitals."""
        with get_session() as db:
            hospitals = HospitalRepository(db).get_all()
            return {
                "success": True,
                "hospitals": [_hospital_dict(h) for h in hospitals],
            }