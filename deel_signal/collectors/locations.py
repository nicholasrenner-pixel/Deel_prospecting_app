"""Turn free-text job and office locations into ISO-3166 alpha-2 country codes.

Order of evidence: "<place>, <US state>" (so "Paris, Texas" is the US, not France), US state /
Canadian province / Australian state names, then country names and aliases, then a table of
tech-hub cities, and only if none of those match, 2-3 letter codes ("Boise, ID").
shortcut: Georgia and Jersey always mean the US state / New Jersey; add context rules if a
customer hires in Tbilisi or St Helier.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

import pycountry

REGION_WORDS = {
    "remote", "hybrid", "onsite", "on-site", "anywhere", "worldwide", "global", "emea", "apac",
    "latam", "americas", "europe", "eu", "north america", "south america", "asia", "africa",
    "middle east", "nordics", "dach", "benelux", "office", "flexible", "multiple locations",
}

ALIASES = {
    "uk": "GB", "u.k.": "GB", "england": "GB", "scotland": "GB", "wales": "GB",
    "northern ireland": "GB", "great britain": "GB", "britain": "GB",
    "usa": "US", "u.s.": "US", "u.s.a.": "US", "united states of america": "US",
    "republic of ireland": "IE", "south korea": "KR", "korea": "KR", "vietnam": "VN",
    "russia": "RU", "turkey": "TR", "türkiye": "TR", "czech republic": "CZ", "czechia": "CZ",
    "uae": "AE", "the netherlands": "NL", "holland": "NL", "taiwan": "TW", "iran": "IR",
    "bolivia": "BO", "venezuela": "VE", "tanzania": "TZ", "moldova": "MD", "laos": "LA",
    "syria": "SY", "ivory coast": "CI", "hong kong": "HK", "macau": "MO", "kosovo": "XK",
}

US_STATES = {
    "AL": "alabama", "AK": "alaska", "AZ": "arizona", "AR": "arkansas", "CA": "california",
    "CO": "colorado", "CT": "connecticut", "DE": "delaware", "FL": "florida", "GA": "georgia",
    "HI": "hawaii", "ID": "idaho", "IL": "illinois", "IN": "indiana", "IA": "iowa",
    "KS": "kansas", "KY": "kentucky", "LA": "louisiana", "ME": "maine", "MD": "maryland",
    "MA": "massachusetts", "MI": "michigan", "MN": "minnesota", "MS": "mississippi",
    "MO": "missouri", "MT": "montana", "NE": "nebraska", "NV": "nevada", "NH": "new hampshire",
    "NJ": "new jersey", "NM": "new mexico", "NY": "new york", "NC": "north carolina",
    "ND": "north dakota", "OH": "ohio", "OK": "oklahoma", "OR": "oregon", "PA": "pennsylvania",
    "RI": "rhode island", "SC": "south carolina", "SD": "south dakota", "TN": "tennessee",
    "TX": "texas", "UT": "utah", "VT": "vermont", "VA": "virginia", "WA": "washington",
    "WV": "west virginia", "WI": "wisconsin", "WY": "wyoming", "DC": "district of columbia",
}
# Codes chosen to avoid clashing with ISO country codes (NL, PE are left out on purpose).
CA_PROVINCES = {
    "ON": "ontario", "BC": "british columbia", "QC": "quebec", "AB": "alberta",
    "MB": "manitoba", "SK": "saskatchewan", "NS": "nova scotia", "NB": "new brunswick",
}

# Victoria is left out: it is also a city in Canada and the capital of the Seychelles.
AU_STATES = ("new south wales", "queensland", "western australia", "south australia", "tasmania",
             "australian capital territory", "northern territory")

CITIES = {
    "london": "GB", "manchester": "GB", "edinburgh": "GB", "berlin": "DE", "munich": "DE",
    "hamburg": "DE", "paris": "FR", "amsterdam": "NL", "dublin": "IE", "madrid": "ES",
    "barcelona": "ES", "lisbon": "PT", "porto": "PT", "warsaw": "PL", "krakow": "PL",
    "kraków": "PL", "wroclaw": "PL", "stockholm": "SE", "copenhagen": "DK", "oslo": "NO",
    "helsinki": "FI", "zurich": "CH", "zürich": "CH", "vienna": "AT", "brussels": "BE",
    "milan": "IT", "prague": "CZ", "bucharest": "RO", "tallinn": "EE", "kyiv": "UA",
    "istanbul": "TR", "tel aviv": "IL", "dubai": "AE", "cairo": "EG", "lagos": "NG",
    "nairobi": "KE", "cape town": "ZA", "bangalore": "IN", "bengaluru": "IN", "mumbai": "IN",
    "delhi": "IN", "new delhi": "IN", "hyderabad": "IN", "pune": "IN", "chennai": "IN",
    "singapore": "SG", "tokyo": "JP", "seoul": "KR", "manila": "PH", "jakarta": "ID",
    "kuala lumpur": "MY", "ho chi minh city": "VN", "sydney": "AU", "melbourne": "AU",
    "auckland": "NZ", "toronto": "CA", "vancouver": "CA", "montreal": "CA", "montréal": "CA",
    "são paulo": "BR", "sao paulo": "BR", "rio de janeiro": "BR", "mexico city": "MX",
    "buenos aires": "AR", "bogota": "CO", "bogotá": "CO", "medellin": "CO", "medellín": "CO",
    "santiago": "CL", "lima": "PE", "new york": "US", "nyc": "US", "san francisco": "US",
    "seattle": "US", "austin": "US", "boston": "US", "chicago": "US", "los angeles": "US",
    "denver": "US", "atlanta": "US", "miami": "US",
}


def _country_names() -> dict[str, str]:
    names: dict[str, str] = {}
    for c in pycountry.countries:
        for attr in ("name", "official_name", "common_name"):
            if value := getattr(c, attr, None):
                names[value.lower()] = c.alpha_2
    names.update(ALIASES)
    for ambiguous in ("georgia", "jersey"):  # see module docstring
        names.pop(ambiguous, None)
    return names


NAMES = _country_names()


def _words(words: Iterable[str]) -> re.Pattern[str]:
    alternation = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    return re.compile(rf"(?<![\w-])(?:{alternation})(?![\w-])", re.IGNORECASE)


_STATE_RE = _words(US_STATES.values())
_STATE_CODES = {name.lower(): code for code, name in US_STATES.items()}
_PROVINCE_RE = _words(CA_PROVINCES.values())
_AU_STATE_RE = _words(AU_STATES)


def _after_place(states: Iterable[str]) -> re.Pattern[str]:
    """'<place>, <state>': the place is in that state, whatever else its name matches."""
    alternation = "|".join(re.escape(w) for w in sorted(states, key=len, reverse=True))
    return re.compile(rf"[^,;/|()\n]+,\s*(?:{alternation})(?![\w-])", re.IGNORECASE)


# State codes that are also country codes (CA, IN, DE, GA...) are left to the rules below.
_US_PLACE_RE = _after_place([*US_STATES.values(),
                             *(k for k in US_STATES if not pycountry.countries.get(alpha_2=k))])
_CA_PLACE_RE = _after_place(CA_PROVINCES.values())
_AU_PLACE_RE = _after_place(AU_STATES)
_NAME_RE = _words(NAMES)
_CITY_RE = _words(CITIES)
_CODE_RE = re.compile(r"[A-Z]{2,3}")


def us_state(text: str | None) -> str | None:
    """'Paoli, Pennsylvania' or 'San Francisco, CA' -> the US state code, else None."""
    if not text:
        return None
    if m := _STATE_RE.search(text):
        return _STATE_CODES[m.group(0).lower()]
    m = re.search(r"(?:^|,\s*)([A-Z]{2})(?:\s+\d{5})?\s*$", text.strip())
    return m.group(1) if m and m.group(1) in US_STATES else None


def parse_location(text: str | None) -> set[str]:
    """'Remote - Poland' -> {'PL'}; 'Austin, TX' -> {'US'}; 'EMEA' -> set()."""
    if not text or not text.strip():
        return set()
    found: set[str] = set()
    rest = text
    for place_re, name_re, country in ((_US_PLACE_RE, _STATE_RE, "US"),
                                       (_CA_PLACE_RE, _PROVINCE_RE, "CA"),
                                       (_AU_PLACE_RE, _AU_STATE_RE, "AU")):
        rest, n = place_re.subn(" ", rest)
        rest, m = name_re.subn(" ", rest)
        if n or m:
            found.add(country)
    found |= {NAMES[m.group(0).lower()] for m in _NAME_RE.finditer(rest)}
    found |= {CITIES[m.group(0).lower()] for m in _CITY_RE.finditer(rest)}
    if found:
        return found

    tokens = [t.strip() for t in re.split(r"[,;/|()\-–—·]+", rest) if t.strip()]
    for i, tok in enumerate(tokens):
        if not _CODE_RE.fullmatch(tok):
            continue
        # "Boise, ID" is a state; "Remote - DE" or a bare "DE" is a country.
        after_place = i > 0 and tokens[i - 1].lower() not in REGION_WORDS
        if after_place and tok in US_STATES:
            found.add("US")
        elif after_place and tok in CA_PROVINCES:
            found.add("CA")
        elif country := (pycountry.countries.get(alpha_2=tok) if len(tok) == 2
                         else pycountry.countries.get(alpha_3=tok)):
            found.add(country.alpha_2)
        elif tok in US_STATES:
            found.add("US")
    return found
