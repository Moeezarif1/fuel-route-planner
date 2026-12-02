"""Place-name normalisation shared by the station geocoder and the start/finish resolver.

The fuel CSV spells towns the way a point-of-sale system does ("ST LOUIS", "MC CALLA",
"DE FOREST") while the Census gazetteer uses official names ("St. Louis city", "McCalla CDP",
"DeForest village"). Both sides are reduced to the same lookup key.
"""

import re
import unicodedata

# Lower 48 + DC: the area the fuel price list covers.
CONTIGUOUS_STATES: dict[str, str] = {
    "AL": "Alabama",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}
OTHER_US_STATES = {"AK": "Alaska", "HI": "Hawaii", "PR": "Puerto Rico"}
CANADIAN_PROVINCES = {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
_STATE_BY_NAME = {name.lower(): code for code, name in (CONTIGUOUS_STATES | OTHER_US_STATES).items()}

# Abbreviations expanded wherever they appear, and compass prefixes expanded as the first word only
# ("N Little Rock" -> "north little rock", but "Lake N" stays as is).
_ABBREVIATIONS = {"st": "saint", "ste": "sainte", "ft": "fort", "mt": "mount", "pt": "point"}
_COMPASS = {"n": "north", "s": "south", "e": "east", "w": "west"}

_CENSUS_PREFIX = re.compile(r"^(town|city|village) of\s+", re.IGNORECASE)
_CENSUS_SUFFIX = re.compile(
    r"(\s+(city and borough|charter township|unified government|consolidated government|"
    r"metropolitan government|metro government|urban county|city|town|village|cdp|borough|"
    r"township|municipality|plantation|comunidad|zona urbana))?(\s*\(balance\))?$",
    re.IGNORECASE,
)
# Census LSAD codes for consolidated city-counties ("Macon-Bibb County", "Nashville-Davidson ...").
CONSOLIDATED_LSAD = {"00", "UG", "UC", "CG", "MG"}


def normalize(name: str) -> str:
    """Reduce a place name to a comparison key: ascii, lower case, punctuation-free, abbreviations expanded."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower().strip()
    s = re.sub(r"\bmc\s+", "mc", s)  # "Mc Calla" -> "mccalla"
    s = re.sub(r"[.'`\-/,()]", " ", s)  # "St. Johns" -> "st johns", "Winston-Salem" -> "winston salem"
    tokens = s.split()
    out = []
    for i, token in enumerate(tokens):
        if token in _ABBREVIATIONS:
            token = _ABBREVIATIONS[token]
        elif i == 0 and len(tokens) > 1 and token in _COMPASS:
            token = _COMPASS[token]
        out.append(token)
    return " ".join(out)


def census_display_name(name: str) -> str:
    """'Town of Pecos city' -> 'Pecos', 'Indianapolis city (balance)' -> 'Indianapolis'."""
    return _CENSUS_PREFIX.sub("", _CENSUS_SUFFIX.sub("", name.strip())).strip()


def census_keys(name: str, lsad: str = "") -> list[tuple[str, int]]:
    """Lookup keys for one gazetteer entry, with a priority (lower wins when two entries share a key)."""
    base = census_display_name(name)
    keys = [(normalize(base), 0)]
    full = normalize(name)
    if full != keys[0][0]:
        keys.append((full, 1))
    if base.lower().endswith(" city"):  # "Boise City city" is usually written "Boise"
        keys.append((normalize(base[:-5]), 2))
    if lsad in CONSOLIDATED_LSAD and re.search(r"[-/]", base):  # "Macon-Bibb County" -> "Macon"
        keys.append((normalize(re.split(r"[-/]", base)[0]), 2))
    # "DeForest" vs "De Forest", "Mc Kinney" vs "McKinney"
    keys += [(key.replace(" ", ""), prio + 3) for key, prio in keys if " " in key]
    return keys


def state_code(text: str) -> str | None:
    """'TX', 'tx', 'Texas' -> 'TX'. Returns None for anything that is not a US state."""
    t = " ".join(text.replace(".", " ").split())
    compact = t.replace(" ", "").upper()  # "D.C." -> "DC"
    if len(compact) == 2 and compact in CONTIGUOUS_STATES | OTHER_US_STATES:
        return compact
    return _STATE_BY_NAME.get(t.lower())


def fix_mojibake(text: str) -> str:
    """Repair UTF-8 text that was decoded as Windows-1252 ('Stuckeyâ€™s' -> "Stuckey's")."""
    if not any(marker in text for marker in ("â€", "Ã", "Â")):
        return text
    try:
        text = text.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text
    return text.replace("\u2019", "'").replace("\u2018", "'")


def clean(text: str) -> str:
    """Collapse runs of whitespace and repair mis-decoded characters."""
    return " ".join(fix_mojibake(text).split())
