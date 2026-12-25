from backend.db.connection import get_session
from backend.services.patient_service import PatientService
from backend.services.phone_number import PHONE_DIGITS, is_valid_phone, normalize_phone

# What the model must do when no patient has the number. It once asked "May I have your age?"
# and registered the caller without telling them that no record was found.
NO_RECORD_MESSAGE = (
    "No patient record has this phone number. Tell the caller that no record was found with "
    "this number and ask if they would like to register as a new patient. Ask for their age "
    "only after they say yes."
)


def _patient_dict(patient):
    return {
        "id": patient.id,
        "name": patient.name,
        "age": patient.age,
        "phone_number": patient.phone_number,
    }


def _phone_problem(phone_number: str):
    """None for a 10-digit number (spoken words are turned into digits first);
    otherwise the answer for the model, so it asks the caller again."""
    digits = normalize_phone(phone_number)
    if is_valid_phone(digits):
        return None
    return {
        "success": False,
        "found": False,
        "reason": "invalid_phone",
        "digits_heard": digits,
        "message": f"Heard {len(digits)} digits ({digits or 'none'}); a phone number has {PHONE_DIGITS}.",
    }


def register_patient_tools(mcp):
    @mcp.tool()
    def register_patient(name: str, age: int, phone_number: str):
        """Register a new patient and return the created record.
        phone_number: the 10 digits (spoken words like "nine three" are accepted)."""
        problem = _phone_problem(phone_number)
        if problem:
            return problem
        with get_session() as db:
            patient = PatientService(db).register_patient(
                name=name, age=age, phone_number=phone_number
            )
            return {"success": True, "patient": _patient_dict(patient)}

    @mcp.tool()
    def find_patient_by_phone(phone_number: str):
        """Look up an existing patient by phone number."""
        problem = _phone_problem(phone_number)
        if problem:
            return problem
        with get_session() as db:
            patient = PatientService(db).get_patient_by_phone(phone_number)
            if not patient:
                return {"success": False, "found": False, "reason": "no_phone_match", "message": NO_RECORD_MESSAGE}
            return {"success": True, "patient": _patient_dict(patient)}

    @mcp.tool()
    def identify_patient(phone_number: str, name: str):
        """Identify a returning patient by phone number + name. Use this first
        to look the caller up. Returns found=True with the patient (greet them
        by name), or found=False with a reason (offer to register, or re-ask
        if the name doesn't match the phone on file)."""
        problem = _phone_problem(phone_number)
        if problem:
            return problem
        with get_session() as db:
            result = PatientService(db).identify_patient(phone_number, name)
            if result["found"]:
                return {"found": True, "patient": _patient_dict(result["patient"])}
            if result.get("reason") == "no_phone_match":
                return {**result, "message": NO_RECORD_MESSAGE}
            return result

    @mcp.tool()
    def find_patient_by_name(name: str):
        """Find patients by (partial) name. Use this to resolve a spoken
        patient name into a patient_id before booking/rescheduling."""
        with get_session() as db:
            patients = PatientService(db).find_patients_by_name(name)
            return {
                "success": True,
                "patients": [_patient_dict(p) for p in patients],
            }