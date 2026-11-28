"""
core/geo/cities.py — a small, offline airport/city coordinate table.

WHY A STATIC TABLE
    The flight arc is drawn the moment the user is looking at their flight
    result. Geocoding the two cities over the network would make the arc late,
    or missing when the search rate-limits, or wrong when it returns nothing —
    and it would make a purely visual feature depend on an unrelated service
    being up. A closed set of the airports a flight search realistically returns
    is auditable, instant, and fails cleanly: a city that is not in the table
    simply does not draw an arc.

    This is the same reasoning as QUAKE_CITIES in the HUD — reference points for
    reading a globe must never depend on the network.

LOOKUP
    lookup(name) is case-insensitive and tolerant of the ways a city gets named:
    airport suffixes ("Heathrow Airport", "Intl", "International"), a trailing
    country ("Paris, France"), and IATA codes ("LAX", "JFK", "LHR"). It returns
    (lat, lon) or None — never a guess, never a fallback to a wrong city.
"""

from __future__ import annotations

import re

# ── The table ────────────────────────────────────────────────────────────────
# Coordinates are city/airport centroids, decimal degrees (WGS84). Keys are
# lowercase; aliases point at the same tuple so a lookup never has to try twice.
_COORDS: dict[str, tuple[float, float]] = {
    # Countries / regions (used for route distance and country-level queries)
    "usa": (38.0000, -97.0000), "united states": (38.0000, -97.0000), "united states of america": (38.0000, -97.0000),
    "canada": (56.1304, -106.3468), "uk": (55.3781, -3.4360), "united kingdom": (55.3781, -3.4360),
    "england": (52.3555, -1.1743), "france": (46.2276, 2.2137), "germany": (51.1657, 10.4515),
    "spain": (40.4637, -3.7492), "italy": (41.8719, 12.5674), "netherlands": (52.1326, 5.2913),
    "turkey": (38.9637, 35.2433), "greece": (39.0742, 21.8243), "egypt": (26.8206, 30.8025),
    "saudi arabia": (23.8859, 45.0792), "uae": (23.4241, 53.8478), "dubai": (25.2048, 55.2708),
    "india": (20.5937, 78.9629), "japan": (36.2048, 138.2529), "south korea": (35.9078, 127.7669),
    "china": (35.8617, 104.1954), "australia": (-25.2744, 133.7751), "brazil": (-14.2350, -51.9253),
    "argentina": (-38.4161, -63.6167), "mexico": (23.6345, -102.5528), "russia": (61.5240, 105.3188),
    "south africa": (-30.5595, 22.9375), "nigeria": (9.0820, 8.6753), "kenya": (-0.0236, 37.9062),
    "pakistan": (30.3753, 69.3451), "indonesia": (-0.7893, 113.9213), "thailand": (15.8700, 100.9925),

    # North America
    "lax": (33.9416, -118.4085), "los angeles": (34.0522, -118.2437),
    "jfk": (40.6413, -73.7781), "new york": (40.7128, -74.0060),
    "nyc": (40.7128, -74.0060),
    "kennedy": (40.6413, -73.7781), "newark": (40.6895, -74.1745),
    "ewr": (40.6895, -74.1745),
    "lga": (40.7769, -73.8740), "laguardia": (40.7769, -73.8740),
    "sfo": (37.6213, -122.3790), "san francisco": (37.7749, -122.4194),
    "ord": (41.9742, -87.9073), "chicago": (41.8781, -87.6298),
    "dfw": (32.8998, -97.0403), "dallas": (32.7767, -96.7970),
    "atl": (33.6407, -84.4277), "atlanta": (33.7490, -84.3880),
    "sea": (47.4502, -122.3088), "seattle": (47.6062, -122.3321),
    "mia": (25.7959, -80.2870), "miami": (25.7617, -80.1918),
    "bos": (42.3656, -71.0096), "boston": (42.3601, -71.0589),
    "den": (39.8561, -104.6737), "denver": (39.7392, -104.9903),
    "yyz": (43.6777, -79.6248), "toronto": (43.6532, -79.3832),
    "yvr": (49.1967, -123.1815), "vancouver": (49.2827, -123.1207),
    "mex": (19.4363, -99.0721), "mexico city": (19.4326, -99.1332),

    # Europe
    "lhr": (51.4700, -0.4543), "london": (51.5074, -0.1278),
    "heathrow": (51.4700, -0.4543),
    "lgw": (51.1537, -0.1821), "gatwick": (51.1537, -0.1821),
    "cdg": (49.0097, 2.5479), "paris": (48.8566, 2.3522),
    "charles de gaulle": (49.0097, 2.5479), "orly": (48.7233, 2.3794),
    "ams": (52.3105, 4.7683), "amsterdam": (52.3676, 4.9041),
    "fra": (50.0379, 8.5622), "frankfurt": (50.1109, 8.6821),
    "mad": (40.4936, -3.5668), "madrid": (40.4168, -3.7038),
    "bcn": (41.2974, 2.0833), "barcelona": (41.3874, 2.1686),
    "fco": (41.8003, 12.2389), "rome": (41.9028, 12.4964),
    "mxp": (45.6306, 8.7281), "milan": (45.4642, 9.1900),
    "zur": (47.4647, 8.5492), "zurich": (47.3769, 8.5417),
    "vie": (48.1103, 16.5697), "vienna": (48.2082, 16.3738),
    "cph": (55.6180, 12.6508), "copenhagen": (55.6761, 12.5683),
    "arn": (59.6519, 17.9186), "stockholm": (59.3293, 18.0686),
    "osl": (60.1939, 11.1004), "oslo": (59.9139, 10.7522),
    "dub": (53.4213, -6.2701), "dublin": (53.3498, -6.2603),
    "lis": (38.7742, -9.1342), "lisbon": (38.7223, -9.1393),
    "ath": (37.9364, 23.9445), "athens": (37.9838, 23.7275),
    "ist": (41.2753, 28.7519), "istanbul": (41.0082, 28.9784),
    "saw": (40.8986, 29.3092),
    "mow": (55.7558, 37.6173), "moscow": (55.7558, 37.6173),
    "svo": (55.9726, 37.4146),
    "bru": (50.9014, 4.4844), "brussels": (50.8503, 4.3517),
    "prg": (50.1008, 14.2600), "prague": (50.0755, 14.4378),
    "waw": (52.1657, 20.9671), "warsaw": (52.2297, 21.0122),

    # Middle East / Africa
    "dxb": (25.2532, 55.3657), "dubai": (25.2048, 55.2708),
    "hamad": (25.2731, 51.6080),
    "auh": (24.4330, 54.6511), "abu dhabi": (24.4539, 54.3773),
    "doh": (25.2731, 51.6080), "doha": (25.2854, 51.5310),
    "ruh": (24.9576, 46.6988), "riyadh": (24.7136, 46.6753),
    "jed": (21.6796, 39.1565), "jeddah": (21.4858, 39.1925),
    "tlv": (32.0055, 34.8854), "tel aviv": (32.0853, 34.7818),
    "cai": (30.1219, 31.4056), "cairo": (30.0444, 31.2357),
    "cpt": (-33.9715, 18.6021), "cape town": (-33.9249, 18.4241),
    "jnb": (-26.1392, 28.2460), "johannesburg": (-26.2041, 28.0473),
    "nbo": (-1.3192, 36.9278), "nairobi": (-1.2921, 36.8219),
    "los": (6.5774, 3.3212), "lagos": (6.5244, 3.3792),

    # Asia
    "hnd": (35.5494, 139.7798), "tokyo": (35.6762, 139.6503),
    "nrt": (35.7720, 140.3929), "narita": (35.7720, 140.3929), "haneda": (35.5494, 139.7798),
    "icn": (37.4602, 126.4407), "seoul": (37.5665, 126.9780),
    "pek": (40.0799, 116.6031), "beijing": (39.9042, 116.4074),
    "pvg": (31.1443, 121.8083), "shanghai": (31.2304, 121.4737),
    "hkg": (22.3080, 113.9185), "hong kong": (22.3193, 114.1694),
    "sin": (1.3644, 103.9915), "singapore": (1.3521, 103.8198),
    "bkk": (13.6900, 100.7501), "bangkok": (13.7563, 100.5018),
    "kul": (2.7456, 101.7099), "kuala lumpur": (3.1390, 101.6869),
    "cgk": (-6.1256, 106.6559), "jakarta": (-6.2088, 106.8456),
    "mnl": (14.5086, 121.0194), "manila": (14.5995, 120.9842),
    "del": (28.5562, 77.1000), "delhi": (28.6139, 77.2090),
    "new delhi": (28.6139, 77.2090),
    "bom": (19.0896, 72.8656), "mumbai": (19.0760, 72.8777),
    "blr": (13.1986, 77.7066), "bangalore": (12.9716, 77.5946),
    "thr": (35.6892, 51.3890), "tehran": (35.6892, 51.3890),
    "khi": (24.9065, 67.1608), "karachi": (24.8607, 67.0011),
    "tpe": (25.0777, 121.2328), "taipei": (25.0330, 121.5654),

    # Oceania / South America
    "syd": (-33.9399, 151.1753), "sydney": (-33.8688, 151.2093),
    "kingsford smith": (-33.9399, 151.1753),
    "mel": (-37.6690, 144.8410), "melbourne": (-37.8136, 144.9631),
    "bne": (-27.3842, 153.1175), "brisbane": (-27.4698, 153.0251),
    "akl": (-37.0082, 174.7850), "auckland": (-36.8485, 174.7633),
    "per": (-31.9403, 115.9672), "perth": (-31.9505, 115.8605),
    "gru": (-23.4356, -46.4731), "sao paulo": (-23.5505, -46.6333),
    "gig": (-22.8100, -43.2505), "rio de janeiro": (-22.9068, -43.1729),
    "rio": (-22.9068, -43.1729),
    "eze": (-34.8222, -58.5358), "buenos aires": (-34.6037, -58.3816),
    "bog": (4.7016, -74.1469), "bogota": (4.7110, -74.0721),
    "lim": (-12.0219, -77.1143), "lima": (-12.0464, -77.0428),
    "scl": (-33.3930, -70.7858), "santiago": (-33.4489, -70.6693),
}

# Names that say nothing about which city is meant. Stripped before lookup so
# "Heathrow International Airport" reduces to "heathrow" and then to "london".
_NOISE = (
    "international airport", "intl airport", "int airport", "airport",
    "international", "intl", "terminal", "airfield", "air base",
)

_SUFFIX_SEPS = (" - ", ", ", " (", " (")


def _normalize(name: str) -> str:
    """Reduce a spoken place to a bare lowercase key.

    'Paris, France (CDG)' -> 'paris' ; 'Heathrow Airport' -> 'heathrow'.
    """
    s = (name or "").strip().lower()
    # Drop a trailing country/region after a separator, keep the city part.
    for sep in _SUFFIX_SEPS:
        if sep in s:
            s = s.split(sep)[0]
    for noise in _NOISE:
        s = s.replace(noise, " ")
    s = re.sub(r"\s+", " ", s).strip(" ,.-")
    return s


def lookup(name: str) -> tuple[float, float] | None:
    """Return (lat, lon) for a city or airport code, or None if unknown.

    Never guesses. An unknown place returns None so the caller can simply not
    draw an arc, which is the honest outcome — a wrong arc is worse than none.
    """
    if not name or not isinstance(name, str):
        return None

    # Exact key first: the IATA code and the plain city name both live there.
    raw = name.strip().lower()
    if raw in _COORDS:
        return _COORDS[raw]

    cleaned = _normalize(name)
    if cleaned in _COORDS:
        return _COORDS[cleaned]
    # Country names and common aliases are also valid place inputs.
    country_alias = cleaned.replace(" ", " ")
    if country_alias in _COORDS:
        return _COORDS[country_alias]

    # Last resort: a 3-letter code embedded in the string (e.g. "JFK - New York").
    m = re.search(r"\b([a-z]{3})\b", raw)
    if m and m.group(1) in _COORDS:
        return _COORDS[m.group(1)]

    return None


def known() -> int:
    """Number of distinct keys in the table — for a status readout or a test."""
    return len(_COORDS)
