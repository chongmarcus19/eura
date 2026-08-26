# City index attribution

`cities.json.gz` is derived from the GeoNames `cities15000` dataset
(https://www.geonames.org/), together with the `admin1CodesASCII` and
`countryInfo` tables from the same source.

GeoNames is licensed under **Creative Commons Attribution 4.0**
(https://creativecommons.org/licenses/by/4.0/), which **requires attribution**.
This is a licence obligation, not a courtesy.

Where it is satisfied:

- this file, alongside the data;
- the `_source` and `_license` keys inside `cities.json.gz` itself;
- **the app** — the location picker must carry a visible "City data ©
  GeoNames, CC BY 4.0" credit. Not yet placed; it needs a home in the settings
  sheet or an about screen, and that is a design decision rather than a
  mechanical one.

Regenerate with `python scripts/build_city_index.py <geonames-dir>` after
downloading `cities15000.zip`, `admin1CodesASCII.txt` and `countryInfo.txt` from
https://download.geonames.org/export/dump/.
