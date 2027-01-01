"""Texte: Deutsch und Englisch vollständig, jeder Schritt und Fehler der Einrichtung hat einen Text."""

from __future__ import annotations

import json
import re
from pathlib import Path

FOLDER = Path(__file__).parent.parent / "custom_components" / "memolumen"
DE, EN = (json.loads((FOLDER / "translations" / f"{lang}.json").read_text(encoding="utf-8")) for lang in ("de", "en"))


def flat(data: dict, prefix: str = "") -> dict[str, str]:
    result = {}
    for key, value in data.items():
        result |= flat(value, f"{prefix}{key}.") if isinstance(value, dict) else {f"{prefix}{key}": value}
    return result


def test_gleiche_schluessel_und_platzhalter():
    de, en = flat(DE), flat(EN)
    assert de.keys() == en.keys()
    for key in de:
        assert set(re.findall(r"{\w+}", de[key])) == set(re.findall(r"{\w+}", en[key])), key


def test_einrichtung_hat_zu_allem_einen_text():
    source = (FOLDER / "config_flow.py").read_text(encoding="utf-8").split("class MemolumenOptionsFlow")[0]
    steps = set(re.findall(r"async def async_step_(\w+)", source)) - {"reauth"}
    assert steps == DE["config"]["step"].keys()
    assert set(re.findall(r'reason="(\w+)"', source)) <= DE["config"]["abort"].keys()
    errors = set(re.findall(r'return "(\w+)"', source)) | set(re.findall(r'_connection_form\("(\w+)"\)', source))
    assert errors == DE["config"]["error"].keys()
