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
- **the app** — `frontend/src/components/profile/WeatherLocationRow.tsx` renders
  "City data © GeoNames, CC BY 4.0" in the picker sheet, linking to the licence.
  That line is a condition of using the data, not decoration. Removing it while
  keeping the city index is a licence breach.

Regenerate with `python scripts/build_city_index.py <geonames-dir>` after
downloading `cities15000.zip`, `admin1CodesASCII.txt` and `countryInfo.txt` from
https://download.geonames.org/export/dump/.
