"""Translate explicit provider country identifiers using the World Bank country directory."""

import json
from pathlib import Path


COUNTRIES = json.loads(Path(__file__).with_name("country_codes.json").read_text(encoding="utf-8"))
BY_NAME = {entry["name"].casefold(): entry["code"] for entry in COUNTRIES.values()}
BY_CODE = {entry["code"] for entry in COUNTRIES.values()}


def source_countries(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    codes = []
    for entry in value.replace(",", " ").replace(";", " ").split():
        code = entry.upper()
        if code in COUNTRIES:
            code = COUNTRIES[code]["code"]
        if code in BY_CODE and code not in codes:
            codes.append(code)
    return tuple(codes)
