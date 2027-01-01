"""Validated, versioned business-type templates (JSON data under backend/templates/).

Adding a new business type requires only adding a JSON template file — no Python change.
"""

from __future__ import annotations

import json
from pathlib import Path

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "templates"
REQUIRED_TOP_KEYS = (
    "business_type",
    "version",
    "display_name",
    "has_bookings",
    "vocabulary",
    "enabled_tools",
    "identification_rule",
    "required_contact_fields",
    "booking_rules",
    "flow_prompt",
)
REQUIRED_VOCAB_KEYS = ("business", "category", "resource", "service", "booking", "contact")
VALID_LANGUAGES = ("en-IN", "hi-IN", "te-IN")
VALID_ID_RULES = ("phone_and_name", "phone_only", "none")

_template_cache: dict[str, dict] = {}


def validate_template(data: dict, source: str = "<memory>") -> dict:
    """Validate a template dict strictly; raise ValueError on any missing/invalid field."""
    if not isinstance(data, dict):
        raise ValueError(f"Template {source} must be a JSON object")
    missing = [k for k in REQUIRED_TOP_KEYS if k not in data]
    if missing:
        raise ValueError(f"Template {source} missing required keys: {', '.join(missing)}")
    if data["identification_rule"] not in VALID_ID_RULES:
        raise ValueError(
            f"Template {source} invalid identification_rule={data['identification_rule']!r}"
        )
    vocab = data["vocabulary"]
    for lang in VALID_LANGUAGES:
        if lang not in vocab or not isinstance(vocab[lang], dict):
            raise ValueError(f"Template {source} missing vocabulary for {lang}")
        vmissing = [k for k in REQUIRED_VOCAB_KEYS if not str(vocab[lang].get(k, "")).strip()]
        if vmissing:
            raise ValueError(f"Template {source} missing {lang} vocab keys: {', '.join(vmissing)}")
    if not isinstance(data["enabled_tools"], list):
        raise ValueError(f"Template {source} enabled_tools must be a list")
    return data


def _load_all() -> dict[str, dict]:
    if _template_cache:
        return _template_cache
    if not TEMPLATES_DIR.exists():
        return _template_cache
    for path in sorted(TEMPLATES_DIR.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        validated = validate_template(raw, source=path.name)
        _template_cache[validated["business_type"].lower()] = validated
    return _template_cache


def reload_templates() -> dict[str, dict]:
    _template_cache.clear()
    return _load_all()


def list_templates() -> list[dict]:
    return list(_load_all().values())


def get_template(business_type: str | None) -> dict:
    """Return the validated template for business_type (defaults to 'hospital' if unknown)."""
    all_tpl = _load_all()
    key = (business_type or "hospital").strip().lower()
    if key in all_tpl:
        return all_tpl[key]
    if "service_desk" in all_tpl:
        return all_tpl["service_desk"]
    if "hospital" in all_tpl:
        return all_tpl["hospital"]
    raise LookupError(f"No business templates found in {TEMPLATES_DIR}")


def get_vocabulary(business_type: str | None, language: str = "en-IN") -> dict[str, str]:
    tpl = get_template(business_type)
    vocab = tpl["vocabulary"]
    return vocab.get(language) or vocab["en-IN"]
