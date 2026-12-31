"""Tests for deterministic lookup tool voice replies (skipping the 2nd LLM call)."""

from unittest.mock import patch

from backend.nodes.lookup_reply import render_lookup_reply


def test_slots_found_en_hi_te():
    data = {
        "success": True,
        "day": "Friday 1 January",
        "slots": [{"time": "09:00:00"}, {"time": "09:30:00"}, {"time": "10:00:00"}],
    }
    with patch("backend.nodes.lookup_reply.doctor_name", return_value="Dr. Priya Nair"):
        en = render_lookup_reply("list_available_slots", data, "en-IN", {"doctor_id": 3})
        hi = render_lookup_reply("list_available_slots", data, "hi-IN", {"doctor_id": 3})
        te = render_lookup_reply("list_available_slots", data, "te-IN", {"doctor_id": 3})
    assert "Dr. Priya Nair" in en and "09:00" in en and "10:00" in en and en.endswith("?")
    assert "Dr. Priya Nair" in hi and "09:00" in hi and hi.endswith("?")
    assert "Dr. Priya Nair" in te and "09:00" in te and te.endswith("?")


def test_no_slots_with_next_free_day():
    data = {
        "success": True,
        "day": "Monday 11 January",
        "slots": [],
        "next_free_day": "Tuesday 12 January",
        "next_free_slots": [{"time": "11:00:00"}, {"time": "11:30:00"}],
    }
    reply = render_lookup_reply("list_available_slots", data, "en-IN", {})
    assert "No free times on Monday 11 January" in reply
    assert "Tuesday 12 January" in reply
    assert "11:00" in reply and "11:30" in reply


def test_no_slots_and_no_next_free_day():
    data = {"success": True, "day": "Monday 11 January", "slots": []}
    reply = render_lookup_reply("list_available_slots", data, "en-IN", {})
    assert "another doctor" in reply.lower()


def test_doctors_found_and_empty():
    found = {
        "success": True,
        "day": "Friday 1 January",
        "doctors": [{"name": "Dr. Arjun Mehta"}, {"name": "Dr. Priya Nair"}],
    }
    reply = render_lookup_reply("list_available_doctors", found, "en-IN")
    assert "Dr. Arjun Mehta" in reply and "Dr. Priya Nair" in reply and reply.endswith("?")

    empty = {"success": True, "day": "Sunday 3 January", "doctors": [], "next_free_day": "Monday 4 January"}
    empty_reply = render_lookup_reply("list_available_doctors", empty, "en-IN")
    assert "No doctors are free" in empty_reply and "Monday 4 January" in empty_reply


def test_identify_patient_cases():
    ok = render_lookup_reply("identify_patient", {"found": True, "patient": {"name": "Keesari Rajasekhar"}}, "en-IN")
    assert "Keesari Rajasekhar" in ok and ok.endswith("?")

    missing = render_lookup_reply("identify_patient", {"found": False, "reason": "no_phone_match"}, "en-IN")
    assert "register" in missing.lower()

    mismatch = render_lookup_reply("identify_patient", {"found": False, "reason": "name_mismatch"}, "en-IN")
    assert "does not match" in mismatch.lower()


def test_skips_when_guarded_or_failed():
    assert render_lookup_reply("list_available_slots", {"success": False}, "en-IN") is None
    assert render_lookup_reply("identify_patient", {"needs_confirmation": True}, "en-IN") is None
    assert render_lookup_reply("identify_patient", {"wait_for_caller": True}, "en-IN") is None
    assert render_lookup_reply("unknown_tool", {"success": True}, "en-IN") is None
