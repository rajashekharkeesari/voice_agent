from backend.Repositories.patient_repository import PatientRepository
from backend.services.name_match import names_match
from backend.services.phone_number import normalize_phone
from backend.services.transliterate import name_in_english_letters


class PatientService:
    def __init__(self, session):
        self.patient_repository = PatientRepository(session)

    def register_patient(self, name, age, phone_number):
        """Saves the name in English letters ("కేసరి" -> "Kesari") and the
        number as digits ("nine three ..." -> "93...")."""
        return self.patient_repository.create_patient(
            name=name_in_english_letters(name),
            age=age,
            phone_number=normalize_phone(phone_number) or phone_number,
        )

    def get_patient_by_phone(self, phone_number):
        # The digits first; the text as given still finds older rows like "555-0101".
        return self.patient_repository.get_patient_by_phone(normalize_phone(phone_number), phone_number)

    def find_patients_by_name(self, name):
        # English letters first; the name as given still finds older rows saved in another script.
        return self.patient_repository.find_by_name(name_in_english_letters(name), name)

    def identify_patient(self, phone_number, name):
        """Find a patient by phone number and check the name matches.

        Returns one of:
            {"found": True,  "patient": <Patient>}
            {"found": False, "reason": "no_phone_match"}
            {"found": False, "reason": "name_mismatch", "patient_on_file": <name>}
        """
        patient = self.get_patient_by_phone(phone_number)
        if patient is None:
            return {"found": False, "reason": "no_phone_match"}

        given = (name or "").strip().lower()
        on_file = (patient.name or "").strip().lower()
        # Accept a full or partial match ("raj" matches "Raj Kumar"), also when the
        # name is said in another script ("రాజ్ కుమార్" matches "Raj Kumar").
        if given and (given in on_file or on_file in given or names_match(given, on_file)):
            return {"found": True, "patient": patient}

        return {
            "found": False,
            "reason": "name_mismatch",
            "patient_on_file": patient.name,
        }