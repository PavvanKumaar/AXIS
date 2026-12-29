"""Regenerate config/event_countries.csv from a BACI release's country_codes file.

    uv run --project pipeline python scripts/event_countries.py <BACI zip or country_codes csv> [--out PATH]

The country list comes from BACI. What this script adds by hand, so a rerun keeps it:
- Taiwan as TWN: BACI files it as "Other Asia, nes" (S19), as countries.csv does.
- Dropped rows: BACI aggregates and "nes" groups, and former states marked "(...year)".
- Repaired names: BACI V202601 double-encodes accents (UTF-8 bytes read as Latin-1).
- NAMES and ALIASES below: common short names, US states, territories and postal codes,
  and the "Name, Republic of" spellings GDACS and others use.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "config" / "event_countries.csv"
COUNTRY_FILE = re.compile(r"(^|/)country_codes_V\d+\.csv$")
ISO3 = re.compile(r"^[A-Z]{3}$")
FORMER = re.compile(r"\(\.\.\.\d{4}\)")

# BACI code -> (iso3, name) for rows BACI files under a non-ISO code.
RENAMED = {"490": ("TWN", "Taiwan")}

# Display names cleaner than BACI's abbreviations. BACI's own name is kept as an alias.
NAMES = {
    "BOL": "Bolivia",
    "MYT": "Mayotte",
    "FLK": "Falkland Islands",
    "USA": "United States",
    "KOR": "South Korea",
    "PRK": "North Korea",
    "CIV": "Côte d'Ivoire",
    "TUR": "Türkiye",
    "HKG": "Hong Kong",
    "MAC": "Macao",
    "VNM": "Vietnam",
    "LAO": "Laos",
    "IRN": "Iran",
    "SYR": "Syria",
    "RUS": "Russia",
    "TZA": "Tanzania",
    "MDA": "Moldova",
    "COD": "Democratic Republic of the Congo",
    "COG": "Republic of the Congo",
    "CAF": "Central African Republic",
    "DOM": "Dominican Republic",
    "BIH": "Bosnia and Herzegovina",
    "PSE": "Palestine",
    "FSM": "Micronesia",
    "BRN": "Brunei",
}

US_STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
    "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "Florida": "FL", "Hawaii": "HI",
    "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY",
    "Louisiana": "LA", "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI",
    "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE",
    "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY",
    "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR",
    "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD",
    "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA",
    "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
}
# Georgia the state is left out: "Georgia" resolves to the country (GEO). Its postal code GA is kept.
US_EXTRA = ["GA", "District of Columbia", "DC", "Puerto Rico", "PR", "U.S. Virgin Islands",
            "US Virgin Islands"]

ALIASES: dict[str, list[str]] = {
    "USA": ["United States of America", "US", "U.S.", "U.S.A.",
            *US_STATES, *US_STATES.values(), *US_EXTRA],
    "GBR": ["UK", "U.K.", "Britain", "Great Britain", "England", "Scotland", "Wales",
            "Northern Ireland", "United Kingdom of Great Britain and Northern Ireland"],
    "KOR": ["Republic of Korea", "Korea, Republic of", "Korea, South"],
    "PRK": ["DPRK", "Democratic People's Republic of Korea", "Korea, Democratic People's Republic of"],
    "CIV": ["Ivory Coast", "Cote d'Ivoire"],
    "TUR": ["Turkey", "Turkiye"],
    "HKG": ["Hong Kong SAR"],
    "MAC": ["Macau"],
    "VNM": ["Viet Nam"],
    "LAO": ["Lao PDR", "Lao People's Democratic Republic"],
    "IRN": ["Iran, Islamic Republic of", "Islamic Republic of Iran"],
    "SYR": ["Syrian Arab Republic"],
    "RUS": ["Russian Federation"],
    "TZA": ["United Republic of Tanzania", "Tanzania, United Republic of"],
    "MDA": ["Republic of Moldova", "Moldova, Republic of"],
    "COD": ["DR Congo", "DRC", "Congo, The Democratic Republic of the", "Congo-Kinshasa"],
    "COG": ["Congo-Brazzaville"],
    "CZE": ["Czech Republic"],
    "MKD": ["Macedonia"],
    "SWZ": ["Swaziland"],
    "CPV": ["Cape Verde"],
    "MMR": ["Burma"],
    "TLS": ["East Timor"],
    "ARE": ["UAE", "U.A.E."],
    "BOL": ["Bolivia, Plurinational State of"],
    "VEN": ["Venezuela, Bolivarian Republic of"],
    "PSE": ["Palestinian Territory", "Gaza", "West Bank"],
    "BIH": ["Bosnia"],
    "TWN": ["Taiwan, Province of China", "Chinese Taipei"],
    "CHN": ["People's Republic of China", "Xizang", "Tibet"],
    "PHL": ["Philippine Islands"],
    "FJI": ["Fiji Islands"],
    "NLD": ["The Netherlands"],
    "BHS": ["The Bahamas"],
    "GMB": ["The Gambia"],
}


def _repair(text: str) -> str:
    """Undo BACI's double encoding (UTF-8 bytes read as Latin-1); leave clean text alone."""
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def read_rows(source: Path) -> list[dict[str, str]]:
    if source.suffix == ".zip":
        with zipfile.ZipFile(source) as archive:
            names = [n for n in archive.namelist() if COUNTRY_FILE.search(n)]
            if len(names) != 1:
                raise SystemExit(f"{source}: expected one country_codes_V*.csv, found {names}")
            text = archive.read(names[0]).decode("utf-8")
    else:
        text = source.read_text(encoding="utf-8")
    return list(csv.DictReader(io.StringIO(text)))


def _skipped(name: str, iso3: str) -> bool:
    return bool(FORMER.search(name)) or name.endswith(", nes") or not ISO3.match(iso3)


def build(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """BACI country_codes rows -> event country rows (iso3, name, aliases), sorted by iso3."""
    found: dict[str, tuple[str, list[str]]] = {}
    for row in rows:
        code, iso3 = row["country_code"].strip(), row["country_iso3"].strip()
        name = _repair(row["country_name"].strip())
        if code in RENAMED:
            iso3, name = RENAMED[code]
        if _skipped(name, iso3) or iso3 in found:
            continue
        spelled = name.replace(" Isds", " Islands")
        found[iso3] = (NAMES.get(iso3, spelled), [name, spelled, *ALIASES.get(iso3, [])])
    result = []
    for iso3 in sorted(found):
        name, candidates = found[iso3]
        seen, aliases = {name.casefold()}, []
        for alias in candidates:
            if alias.casefold() not in seen:
                seen.add(alias.casefold())
                aliases.append(alias)
        result.append({"iso3": iso3, "name": name, "aliases": ";".join(aliases)})
    return result


def write(rows: list[dict[str, str]], out: Path) -> None:
    with open(out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["iso3", "name", "aliases"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("source", type=Path, help="BACI zip or its country_codes_V*.csv")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    rows = build(read_rows(args.source))
    write(rows, args.out)
    print(f"wrote {len(rows)} countries to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
