"""Names are saved and searched in English letters, and a name doesn't switch the reply language."""

import pytest

from backend.pipecat.language_tracker import reply_language
from backend.services.patient_service import PatientService
from backend.services.transliterate import name_in_english_letters


@pytest.mark.parametrize(
    "said, written",
    [
        ("కేసరి రాజశేఖర్", "Kesari Rajashekhar"),  # Telugu
        ("केसरी राजा शेखर", "Kesari Raja Shekhar"),  # Hindi
        ("బాలాజీ", "Balaji"),
        ("राम", "Ram"),  # Hindi drops the last "a"
        ("రామ", "Rama"),  # Telugu keeps it
        ("लक्ष्मी", "Lakshmi"),
        ("కృష్ణ", "Krishna"),
        ("अंकित", "Ankit"),
        ("ಸುರೇಶ್", "Suresh"),  # Kannada
        ("சுரேஷ்", "Suresh"),  # Tamil
        ("Raj Kumar", "Raj Kumar"),  # already English: unchanged
    ],
)
def test_names_are_written_in_english_letters(said, written):
    assert name_in_english_letters(said) == written


def test_a_new_patient_is_saved_in_english_letters(session):
    patient = PatientService(session).register_patient("కేసరి రాజశేఖర్", 30, "9392523393")
    assert patient.name == "Kesari Rajashekhar"


def test_the_saved_patient_is_found_from_any_script(session):
    svc = PatientService(session)
    svc.register_patient("కేసరి రాజశేఖర్", 30, "9392523393")
    assert [p.name for p in svc.find_patients_by_name("कृष्णा")] == []
    assert [p.name for p in svc.find_patients_by_name("కేసరి")] == ["Kesari Rajashekhar"]
    assert svc.identify_patient("9392523393", "केसरी राजशेखर")["found"] is True


def test_an_old_row_in_another_script_is_still_found(session):
    from backend.models.patients import Patient

    session.add(Patient(name="केसरी राजा शेखर", age=30, phone_number="9392523393"))
    session.commit()
    assert len(PatientService(session).find_patients_by_name("केसरी")) == 1


# ---------------------------------------------------------------------------
# Reply language
# ---------------------------------------------------------------------------
def test_a_name_after_the_name_question_keeps_the_language():
    # English call; the caller says a Telugu-sounding name, speech-to-text says te-IN.
    assert reply_language("te-IN", "en-IN", "Could you please tell me your full name?", "కేసరి రాజశేఖర్") == "en-IN"
    # Hindi call; the name sounds English.
    assert reply_language("en-IN", "hi-IN", "आपका पूरा नाम क्या है?", "Raj Kumar") == "hi-IN"


def test_a_full_sentence_still_switches_the_language():
    sentence = "నాకు రేపు డాక్టర్ దగ్గర అపాయింట్‌మెంట్ కావాలి"  # "I need an appointment with the doctor tomorrow"
    assert reply_language("te-IN", "en-IN", "Could you please tell me your full name?", sentence) == "te-IN"


def test_a_short_answer_to_another_question_switches():
    assert reply_language("te-IN", "en-IN", "How can I help you today?", "నమస్కారం") == "te-IN"


def test_a_doctor_name_alone_keeps_the_language():
    # The screenshot: English call, the caller picks a doctor, speech-to-text says hi-IN.
    assert reply_language("hi-IN", "en-IN", "We have Dr. Mehta and Dr. Nair in Cardiology. Which one would you prefer?", "मेहता।") == "en-IN"
    assert reply_language("te-IN", "en-IN", "Which department?", "కార్డియాలజీ") == "en-IN"
    # A Telugu call: an English-sounding name stays Telugu too.
    assert reply_language("en-IN", "te-IN", "ఏ డాక్టర్ కావాలి?", "Doctor Nair") == "te-IN"


def test_a_short_real_reply_still_switches():
    assert reply_language("hi-IN", "en-IN", "Shall I book it?", "हाँ जी") == "hi-IN"
    assert reply_language("te-IN", "en-IN", "Shall I book it?", "అవును.") == "te-IN"


def test_a_short_english_word_in_a_hindi_call_keeps_hindi():
    assert reply_language("en-IN", "hi-IN", "क्या मैं बुक कर दूँ?", "Okay") == "hi-IN"


def test_no_detected_language_keeps_the_current_one():
    assert reply_language(None, "en-IN", "", "hmm") == "en-IN"
