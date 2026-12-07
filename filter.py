"""Strict filtering and field-parsing rules for Centurion/Laezonia/Mnandi smallholdings."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

MAX_PRICE_ZAR = 2_000_000

# Canonical suburb names -> list of lowercase aliases used for matching.
TARGET_SUBURBS: dict[str, tuple[str, ...]] = {
    "Laezonia AH": ("laezonia ah", "laezonia agricultural holdings", "laezonia"),
    "Mnandi AH": ("mnandi ah", "mnandi agricultural holdings", "mnandi"),
    "Knoppieslaagte": ("knoppieslaagte ah", "knoppieslaagte"),
    "Gerhardsville": ("gerhardsville ah", "gerhardsville"),
    "Timsrand": ("timsrand ah", "timsrand"),
    "Vlakplaats": ("vlakplaats ah", "vlakplaats"),
    "Olievenhoutbosch": ("olievenhoutbosch outskirts", "olievenhoutbosch", "olievenhoutbos"),
    "Raslouw AH": ("raslouw ah", "raslouw agricultural holdings", "raslouw"),
    "Celtisdal": ("celtisdal outskirts", "celtisdal ah", "celtisdal"),
    "Erasmia": ("erasmia ah", "erasmia"),
    "Mooiplaats (Centurion)": ("mooiplaats",),
    "Hennops River": ("hennops river", "hennopsrivier", "hennops river valley", "hennops"),
}

# Disqualifying markers for the other Mooiplaats (Pretoria East).
PRETORIA_EAST_MARKERS = (
    "pretoria east",
    "zwavelpoort",
    "boschkop",
    "silver lakes",
    "lynnwood",
    "bronberg",
    "donkerhoek",
    "grootfontein",
    "tiegerpoort",
    "wavelpoort",
)

CENTURION_MOOIPLAATS_MARKERS = (
    "centurion",
    "laezonia",
    "erasmia",
    "mnandi",
    "hennops",
    "gerhardsville",
    "raslouw",
    "r55",
    "m26",
    "tshwane west",
)

# Negative keywords indicating vacant / unimproved stands.
STRICT_VACANT_PHRASES = (
    "vacant land",
    "empty stand",
    "no house",
    "plot only",
    "land only",
    "stand only",
    "vacant stand",
    "vacant plot",
    "empty plot",
    "unimproved land",
    "unimproved stand",
    "no dwelling",
    "without a house",
    "erf only",
)

CONDITIONAL_VACANT_PHRASES = (
    "build your dream",
    "ready to build",
    "blank canvas",
)

# Positive residential structure keywords.
RESIDENTIAL_POSITIVE_RE = re.compile(
    r"\b(house|houses|bedroom|bedrooms|dwelling|dwellings|cottage|cottages|home|homes|homestead|residence)\b",
    re.IGNORECASE,
)

LIVABLE_CONFIRMATION_RE = re.compile(
    r"\b(livable|liveable|existing\s+(?:house|cottage|dwelling|home)|main\s+house|\d+\s*(?:bed|bedroom|bedrooms)\s+(?:house|cottage|home|dwelling))\b",
    re.IGNORECASE,
)

# Property type indicators for AH / Smallholding / Farm.
AH_TYPE_RE = re.compile(
    r"\b(agricultural\s+holding|smallholding|small\s+holding|farm|lifestyle\s+farm|equestrian|hectare|hectares|ha|plot)\b",
    re.IGNORECASE,
)

NON_AH_TYPE_RE = re.compile(
    r"\b(apartment|flat|bachelor|townhouse|simplex|duplex|cluster|sectional\s+title|retirement\s+village|room\s+to\s+rent|industrial|commercial\s+property|office|warehouse)\b",
    re.IGNORECASE,
)

# Tracking query params stripped during URL normalization.
TRACKING_QUERY_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gclid",
    "fbclid",
    "srsltid",
    "ved",
    "usg",
    "ref",
    "source",
}


@dataclass
class PropertyListing:
    """Normalized property listing record passed between pipeline stages."""

    title: str
    price: int | None
    suburb: str
    bedrooms: int | None
    bathrooms: float | None
    land_size_display: str
    land_size_sqm: float | None
    thumbnail_url: str
    source: str
    url: str
    description: str = ""
    property_type: str = ""
    external_id: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def normalize_url(url: str) -> str:
    """Normalize a listing URL for stable deduplication."""
    if not url:
        return ""
    raw = url.strip()
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if netloc.startswith("www."):
        netloc_clean = netloc[4:]
    else:
        netloc_clean = netloc

    path = re.sub(r"/+", "/", parsed.path).rstrip("/")
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS
    ]
    query = urlencode(sorted(kept_params))
    return urlunparse((scheme, netloc_clean, path, "", query, ""))


def extract_external_id(source: str, url: str) -> str:
    """Extract a stable portal listing ID when present in the URL."""
    if not url:
        return ""
    patterns = (
        r"/(\d{6,12})(?:[/?#]|$)",
        r"[-/](\d{6,12})\b",
        r"/([A-Z]\d{5,10})\b",
        r"\b(P24-\d+)\b",
        r"\b(T\d{6,10})\b",
    )
    for pattern in patterns:
        match = re.search(pattern, url, re.IGNORECASE)
        if match:
            return f"{source.lower().replace(' ', '_')}:{match.group(1)}"
    return ""


def make_dedupe_key(source: str, url: str, external_id: str = "") -> str:
    """Compute a deterministic deduplication key from external ID or normalized URL."""
    ext = external_id or extract_external_id(source, url)
    if ext:
        return ext
    return normalize_url(url)


def parse_price(raw_value: Any) -> int | None:
    """Parse a ZAR price string or number into an integer, or None if unavailable."""
    if raw_value is None:
        return None
    if isinstance(raw_value, (int, float)):
        val = int(round(raw_value))
        return val if val > 0 else None

    text = str(raw_value).strip()
    if not text:
        return None
    lower = text.lower()
    if "poa" in lower or "price on application" in lower or "auction" in lower:
        # Allow auction only if an explicit Rand figure is present.
        if not re.search(r"r\s*[\d\s,.]{5,}", lower):
            return None

    # Handle shorthand like R1.85m or R 1.9 million
    shorthand = re.search(r"\b(?:r|zar)\s*(\d+(?:[.,]\d+)?)\s*(?:m|mil|million)\b", lower)
    if shorthand:
        num_str = shorthand.group(1).replace(",", ".")
        try:
            val = int(round(float(num_str) * 1_000_000))
            return val if val > 0 else None
        except ValueError:
            pass

    # Pure numeric string (e.g., from JSON-LD offers.price)
    if re.fullmatch(r"\d+(?:[.,]\d{1,2})?", text):
        val = int(round(float(text.replace(",", "."))))
        return val if 50_000 <= val <= 100_000_000 else None

    # Standard ZAR format requiring R or ZAR prefix: R 1 850 000 or R1,850,000 or ZAR 1850000
    matches = re.findall(r"(?:\bzar\b|r)\s*(\d[\d\s,.]{3,})", text, re.IGNORECASE)
    for candidate in matches:
        # Strip spaces and thousand separators, ignore trailing decimals like .00
        cleaned = re.sub(r"[.,]\d{2}$", "", candidate.strip())
        digits = re.sub(r"[^\d]", "", cleaned)
        if not digits:
            continue
        val = int(digits)
        if 50_000 <= val <= 100_000_000:
            return val
    return None


def parse_land_size(raw_text: str) -> tuple[str, float | None]:
    """Extract formatted land size and normalized square meters from text."""
    if not raw_text:
        return ("", None)
    text = raw_text.replace("\xa0", " ").strip()

    # Hectares: e.g. "2.1 ha", "1,5 hectares", "8.56ha"
    ha_match = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(?:ha|hectare|hectares)\b",
        text,
        re.IGNORECASE,
    )
    if ha_match:
        try:
            ha_val = float(ha_match.group(1).replace(",", "."))
            if 0.05 <= ha_val <= 50_000:
                display = f"{ha_val:g} ha"
                return (display, round(ha_val * 10_000.0, 2))
        except ValueError:
            pass

    # Square meters: e.g. "8 565 m²", "10,000 sqm", "8565 m2"
    sqm_match = re.search(
        r"(\d[\d\s,.]{2,})\s*(?:m²|m2|sqm|sq\.?\s*m|square\s*met(?:er|re)s?)\b",
        text,
        re.IGNORECASE,
    )
    if sqm_match:
        raw_num = re.sub(r"[^\d.]", "", sqm_match.group(1).replace(",", ""))
        try:
            sqm_val = float(raw_num)
            if 100 <= sqm_val <= 500_000_000:
                if sqm_val >= 10_000:
                    display = f"{sqm_val / 10_000.0:.2f}".rstrip("0").rstrip(".") + " ha"
                else:
                    display = f"{int(round(sqm_val)):,} m²".replace(",", " ")
                return (display, round(sqm_val, 2))
        except ValueError:
            pass

    return ("", None)


def extract_beds_baths(
    text: str,
    existing_beds: int | None = None,
    existing_baths: float | None = None,
) -> tuple[int | None, float | None]:
    """Extract bedroom and bathroom counts from text if not already provided."""
    beds = existing_beds
    baths = existing_baths

    if beds is None and text:
        bed_match = re.search(
            r"\b(\d{1,2})\s*(?:\+?\s*)?(?:bed(?:room)?s?|slpk|slaapkamer(?:s)?)\b",
            text,
            re.IGNORECASE,
        )
        if bed_match:
            parsed = int(bed_match.group(1))
            if 0 <= parsed <= 20:
                beds = parsed

    if baths is None and text:
        bath_match = re.search(
            r"\b(\d{1,2}(?:[.,]5)?)\s*(?:bath(?:room)?s?|badkamer(?:s)?)\b",
            text,
            re.IGNORECASE,
        )
        if bath_match:
            parsed_bath = float(bath_match.group(1).replace(",", "."))
            if 0 <= parsed_bath <= 20:
                baths = parsed_bath

    return (beds, baths)


def normalize_suburb(suburb_hint: str, full_text: str = "") -> str | None:
    """Match and return a canonical target suburb name, or None if outside target areas."""
    combined = f"{suburb_hint} {full_text}".lower()

    for canonical, aliases in TARGET_SUBURBS.items():
        for alias in aliases:
            pattern = r"\b" + re.escape(alias) + r"\b"
            if re.search(pattern, combined):
                if canonical == "Mooiplaats (Centurion)":
                    if any(marker in combined for marker in PRETORIA_EAST_MARKERS):
                        return None
                    # Require either Centurion/local context or explicit suburb hint.
                    hint_lower = suburb_hint.lower()
                    if "mooiplaats" in hint_lower or any(
                        marker in combined for marker in CENTURION_MOOIPLAATS_MARKERS
                    ):
                        return canonical
                    return None
                return canonical

    return None


def evaluate_listing(listing: PropertyListing) -> tuple[bool, str, PropertyListing]:
    """Validate a PropertyListing against all strict filtering rules.

    Returns (is_valid, rejection_reason, normalized_listing).
    """
    # 1. Price ceiling check
    if listing.price is None or listing.price <= 0:
        return (False, "missing_or_zero_price", listing)
    if listing.price > MAX_PRICE_ZAR:
        return (False, f"price_above_cap:{listing.price}", listing)

    combined_text = " ".join(
        part
        for part in (
            listing.title,
            listing.suburb,
            listing.property_type,
            listing.description,
        )
        if part
    )
    lower_text = combined_text.lower()

    # 2. Target area check (prefer explicit suburb/title/URL over "nearby" mentions in description,
    #    while always checking Mooiplaats Pretoria East disqualifiers against full text)
    primary_loc_text = " ".join(part for part in (listing.suburb, listing.title, listing.url) if part)
    canonical_suburb = normalize_suburb(listing.suburb, primary_loc_text)
    if not canonical_suburb and not listing.suburb:
        canonical_suburb = normalize_suburb("", combined_text)
    if canonical_suburb == "Mooiplaats (Centurion)" and any(
        marker in lower_text for marker in PRETORIA_EAST_MARKERS
    ):
        canonical_suburb = None
    if not canonical_suburb:
        return (False, f"outside_target_suburbs:{listing.suburb}", listing)

    # 3. Land size & bedrooms/bathrooms extraction from combined text if missing
    land_display = listing.land_size_display
    land_sqm = listing.land_size_sqm
    if not land_display or land_sqm is None:
        parsed_display, parsed_sqm = parse_land_size(combined_text)
        if parsed_display:
            land_display = land_display or parsed_display
        if land_sqm is None:
            land_sqm = parsed_sqm

    beds, baths = extract_beds_baths(
        combined_text,
        existing_beds=listing.bedrooms,
        existing_baths=listing.bathrooms,
    )

    # 4. Property type check (AH / Smallholding / Farm)
    type_haystack = f"{listing.property_type} {listing.title} {listing.description}"
    has_ah_type = bool(AH_TYPE_RE.search(type_haystack))
    has_non_ah_type = bool(NON_AH_TYPE_RE.search(f"{listing.property_type} {listing.title} {listing.url}"))
    large_plot = land_sqm is not None and land_sqm >= 4000.0
    if has_non_ah_type:
        return (False, "non_smallholding_property_type", listing)
    if not has_ah_type and not large_plot:
        return (False, "missing_smallholding_or_ah_indicator", listing)

    # 5. Strict negative keyword check (vacant stands)
    for phrase in STRICT_VACANT_PHRASES:
        if re.search(r"\b" + re.escape(phrase) + r"\b", lower_text):
            return (False, f"vacant_keyword:{phrase}", listing)

    # 6. Conditional negative keyword check ("build your dream" when bedrooms == 0)
    effective_beds = beds if beds is not None else 0
    if effective_beds == 0:
        for phrase in CONDITIONAL_VACANT_PHRASES:
            if re.search(r"\b" + re.escape(phrase) + r"\b", lower_text):
                return (False, f"conditional_vacant_zero_beds:{phrase}", listing)

    # 7. Positive residential structure verification
    if not RESIDENTIAL_POSITIVE_RE.search(combined_text):
        return (False, "missing_residential_structure_keyword", listing)

    # 8. Bedrooms / bathrooms rules
    if effective_beds < 1:
        return (False, f"insufficient_bedrooms:{beds}", listing)

    if baths is not None and baths == 0 and not LIVABLE_CONFIRMATION_RE.search(combined_text):
        return (False, "zero_bathrooms_without_livable_confirmation", listing)

    normalized = PropertyListing(
        title=listing.title.strip(),
        price=listing.price,
        suburb=canonical_suburb,
        bedrooms=effective_beds,
        bathrooms=baths,
        land_size_display=land_display,
        land_size_sqm=land_sqm,
        thumbnail_url=listing.thumbnail_url.strip(),
        source=listing.source.strip(),
        url=listing.url.strip(),
        description=listing.description.strip(),
        property_type=listing.property_type.strip() or "Agricultural Holding / Smallholding",
        external_id=listing.external_id or extract_external_id(listing.source, listing.url),
        extra=listing.extra,
    )
    return (True, "accepted", normalized)


def filter_listings(
    listings: list[PropertyListing],
) -> tuple[list[PropertyListing], list[tuple[PropertyListing, str]]]:
    """Filter raw listings and return (accepted, rejected_with_reasons)."""
    accepted: list[PropertyListing] = []
    rejected: list[tuple[PropertyListing, str]] = []
    seen_keys: set[str] = set()

    for item in listings:
        ok, reason, normalized = evaluate_listing(item)
        if not ok:
            rejected.append((item, reason))
            continue

        dedupe_key = make_dedupe_key(
            normalized.source,
            normalized.url,
            normalized.external_id,
        )
        if dedupe_key in seen_keys:
            rejected.append((normalized, "duplicate_in_batch"))
            continue
        seen_keys.add(dedupe_key)
        accepted.append(normalized)

    return (accepted, rejected)
