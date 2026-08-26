"""Build the city index the weather-location picker searches.

Source: GeoNames `cities15000` (every city with population >= 15,000), plus the
admin1 and country name tables. Licensed CC BY 4.0 — ATTRIBUTION IS REQUIRED and
is carried in the generated file's header and surfaced in the app.

Why a generated file rather than a live geocoding API: the picker only has to
resolve "which place did you mean", and a fixed list does that without an API
key, without per-keystroke billing, and without adding a vendor to the privacy
policy. It also makes the answer deterministic — whatever is in this file is
guaranteed to resolve, because we store the coordinates rather than the name.

Regenerate:
    cd backend && python scripts/build_city_index.py /path/to/geonames/dir

Expects cities15000.txt, admin1CodesASCII.txt and countryInfo.txt in that dir,
as downloaded from https://download.geonames.org/export/dump/.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "services" / "weather" / "cities.json.gz"

# GeoNames cities table columns we use.
NAME, ASCII, ALT, LAT, LON = 1, 2, 3, 4, 5
COUNTRY, ADMIN1, POPULATION = 8, 10, 14


def build(src: Path) -> None:
    admin1: dict[str, str] = {}
    for line in (src / "admin1CodesASCII.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        admin1[parts[0]] = parts[1]

    countries: dict[str, str] = {}
    for line in (src / "countryInfo.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split("\t")
        countries[parts[0]] = parts[4]

    rows = []
    for line in (src / "cities15000.txt").read_text(encoding="utf-8").splitlines():
        f = line.split("\t")
        if len(f) < 15:
            continue
        try:
            population = int(f[POPULATION] or 0)
        except ValueError:
            population = 0

        region = admin1.get(f"{f[COUNTRY]}.{f[ADMIN1]}", "")
        country = countries.get(f[COUNTRY], f[COUNTRY])

        # Only the ascii alias matters for matching — the full alternatenames
        # column carries dozens of transliterations per city and would triple the
        # file for almost no search benefit.
        alias = f[ASCII] if f[ASCII] and f[ASCII] != f[NAME] else ""

        rows.append(
            {
                "n": f[NAME],
                "a": alias,
                "r": region,
                "c": country,
                "cc": f[COUNTRY],
                "lat": round(float(f[LAT]), 4),
                "lon": round(float(f[LON]), 4),
                "p": population,
            }
        )

    # Population-descending, so a prefix match can take the first N and get the
    # place the user almost certainly meant. "Springfield" resolves to the big one.
    rows.sort(key=lambda r: -r["p"])

    payload = {
        "_source": "GeoNames cities15000 (https://www.geonames.org/)",
        "_license": "CC BY 4.0 — attribution required, see LICENSE note in the app",
        "_count": len(rows),
        "cities": rows,
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT, "wt", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))

    print(f"wrote {OUT} — {len(rows)} cities, {OUT.stat().st_size / 1024:.0f} KB gzipped")


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
