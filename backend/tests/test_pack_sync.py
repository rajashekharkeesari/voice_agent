"""Single-source-of-truth check: templates/*.json must stay in sync with packs/*/v1/pack.json."""

from __future__ import annotations

import json
import pathlib

from backend.services.domain_pack import PACKS_DIR

TEMPLATES_DIR = pathlib.Path(__file__).resolve().parent.parent / "templates"


def test_templates_match_v1_packs():
    checked = 0
    for tpath in sorted(TEMPLATES_DIR.glob("*.json")):
        tpl = json.loads(tpath.read_text(encoding="utf-8"))
        pid = tpl["business_type"].strip().lower()
        ppath = PACKS_DIR / pid / "v1" / "pack.json"
        assert ppath.is_file(), f"Missing pack file for template '{pid}': {ppath}"
        pack = json.loads(ppath.read_text(encoding="utf-8"))
        assert tpl.get("enabled_tools") == pack.get("enabled_tools"), f"{pid}: enabled_tools drifted"
        assert tpl.get("capability_map") == pack.get("capability_map"), f"{pid}: capability_map drifted"
        assert tpl.get("stages") == pack.get("stages"), f"{pid}: stages drifted"
        assert tpl.get("slots") == pack.get("slots"), f"{pid}: slots drifted"
        checked += 1
    assert checked == 8
