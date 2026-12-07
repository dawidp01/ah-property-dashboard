"""Playwright-based multi-portal property scraper for South African smallholdings."""

from __future__ import annotations

import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, quote_plus, urljoin, urlparse

from bs4 import BeautifulSoup
from playwright.sync_api import BrowserContext, Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

from filter import (
    MAX_PRICE_ZAR,
    PropertyListing,
    extract_beds_baths,
    extract_external_id,
    normalize_suburb,
    parse_land_size,
    parse_price,
)

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENTS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
)

CHALLENGE_MARKERS = (
    "just a moment...",
    "checking your browser before accessing",
    "cf-browser-verification",
    "verify you are human",
    "are you a robot",
    "unusual traffic from your computer network",
    "our systems have detected unusual traffic",
    "px-captcha",
    "datadome",
    "enable javascript and cookies to continue",
)

STEALTH_INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['en-ZA', 'en-US', 'en'] });
Object.defineProperty(navigator, 'platform', { get: () => 'Win32' });
window.chrome = window.chrome || { runtime: {} };
"""


@dataclass
class SourceResult:
    """Telemetry and results for a single portal/channel."""

    source: str
    status: str = "ok"  # ok | blocked_by_challenge | error | empty
    listings: list[PropertyListing] = field(default_factory=list)
    urls_checked: int = 0
    error_message: str = ""


@dataclass
class ScrapeReport:
    """Combined results from all portals in a run."""

    listings: list[PropertyListing] = field(default_factory=list)
    source_results: dict[str, SourceResult] = field(default_factory=dict)

    @property
    def succeeded_sources(self) -> set[str]:
        return {
            name
            for name, res in self.source_results.items()
            if res.status == "ok" and len(res.listings) > 0
        }

    def summary_dict(self) -> dict[str, dict[str, Any]]:
        return {
            name: {
                "status": res.status,
                "count": len(res.listings),
                "urls_checked": res.urls_checked,
                "error": res.error_message,
            }
            for name, res in self.source_results.items()
        }


def _is_challenge_page(html: str, title: str = "", url: str = "") -> bool:
    """Detect CAPTCHA / anti-bot gates so we never attempt to bypass them."""
    haystack = f"{title} {url} {html[:8000]}".lower()
    if any(marker in haystack for marker in CHALLENGE_MARKERS):
        return True
    if "/sorry/index" in url.lower() or ("recaptcha" in haystack and "google.com" in url.lower()):
        return True
    return False


def _polite_pause(min_s: float = 0.8, max_s: float = 1.8) -> None:
    time.sleep(random.uniform(min_s, max_s))


def _fetch_html(page: Page, url: str, wait_ms: int = 1600, timeout_ms: int = 15000) -> tuple[str, str, str]:
    """Navigate to `url` and return (status, final_url, html)."""
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        page.wait_for_timeout(wait_ms)
        title = page.title()
        html = page.content()
        final_url = page.url

        if _is_challenge_page(html, title, final_url):
            return ("blocked_by_challenge", final_url, html)
        if response and response.status >= 400 and len(html) < 2500:
            return (f"http_{response.status}", final_url, html)
        return ("ok", final_url, html)
    except PlaywrightTimeoutError:
        return ("timeout", url, "")
    except Exception as exc:
        logger.warning("Failed fetching %s: %s", url, exc)
        return ("error", url, "")


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip()


def _extract_json_ld_dict(node: dict[str, Any]) -> tuple[int | None, float | None, str, str]:
    """Extract (beds, baths, suburb, thumb) from a single Schema.org JSON-LD dict."""
    beds: int | None = None
    baths: float | None = None
    suburb = ""
    thumb = ""

    raw_beds = node.get("numberOfBedrooms") or node.get("numberOfRooms")
    if isinstance(raw_beds, (int, float)):
        beds = int(raw_beds)
    raw_baths = node.get("numberOfBathroomsTotal") or node.get("numberOfFullBathrooms")
    if isinstance(raw_baths, (int, float)):
        baths = float(raw_baths)

    for prop in node.get("additionalProperty") or []:
        if not isinstance(prop, dict):
            continue
        pname = str(prop.get("name") or "").lower()
        pval = prop.get("value")
        if pval is None:
            continue
        if "bedroom" in pname and beds is None:
            try:
                beds = int(float(str(pval)))
            except ValueError:
                pass
        elif "bathroom" in pname and baths is None:
            try:
                baths = float(str(pval))
            except ValueError:
                pass

    address = node.get("address")
    if isinstance(address, dict):
        suburb = _clean_text(
            str(
                address.get("addressLocality")
                or address.get("streetAddress")
                or address.get("addressRegion")
                or ""
            )
        )

    image = node.get("image") or node.get("photo")
    if isinstance(image, list) and image:
        first_img = image[0]
        if isinstance(first_img, dict):
            thumb = str(first_img.get("contentUrl") or first_img.get("url") or "")
        elif isinstance(first_img, str):
            thumb = first_img
    elif isinstance(image, dict):
        thumb = str(image.get("contentUrl") or image.get("url") or "")
    elif isinstance(image, str):
        thumb = image

    return (beds, baths, suburb, thumb)


def _extract_json_ld_listings(html: str, source: str, base_url: str) -> list[PropertyListing]:
    """Parse JSON-LD structured property listings embedded by portals."""
    soup = BeautifulSoup(html, "html.parser")
    results: list[PropertyListing] = []

    def walk_nodes(node: Any) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        if isinstance(node, list):
            for item in node:
                found.extend(walk_nodes(item))
        elif isinstance(node, dict):
            if "@graph" in node:
                found.extend(walk_nodes(node["@graph"]))
            if "itemListElement" in node:
                found.extend(walk_nodes(node["itemListElement"]))
            if "item" in node and isinstance(node["item"], dict):
                found.extend(walk_nodes(node["item"]))
            node_type = str(node.get("@type", "")).lower()
            if any(
                t in node_type
                for t in (
                    "residence",
                    "singlefamilyresidence",
                    "house",
                    "product",
                    "realestatelisting",
                    "offer",
                    "place",
                )
            ):
                found.append(node)
        return found

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        for item in walk_nodes(data):
            url = item.get("url") or item.get("@id") or ""
            if not url:
                continue
            full_url = urljoin(base_url, str(url))
            title = _clean_text(str(item.get("name") or item.get("headline") or ""))
            desc = _clean_text(str(item.get("description") or ""))

            offers = item.get("offers")
            price = None
            if isinstance(offers, dict):
                price = parse_price(offers.get("price") or offers.get("lowPrice"))
            elif isinstance(offers, list) and offers:
                price = parse_price(offers[0].get("price"))
            if price is None:
                price = parse_price(item.get("price") or f"{title} {desc}")

            beds, baths, suburb, thumb = _extract_json_ld_dict(item)
            parsed_beds, parsed_baths = extract_beds_baths(
                f"{title} {desc}",
                existing_beds=beds,
                existing_baths=baths,
            )

            land_display, land_sqm = parse_land_size(f"{title} {desc}")
            floor_size = item.get("lotSize") or item.get("floorSize")
            if not land_display and isinstance(floor_size, dict):
                land_display, land_sqm = parse_land_size(
                    f"{floor_size.get('value', '')} {floor_size.get('unitText', '')}"
                )

            if title and full_url:
                results.append(
                    PropertyListing(
                        title=title,
                        price=price,
                        suburb=suburb,
                        bedrooms=parsed_beds,
                        bathrooms=parsed_baths,
                        land_size_display=land_display,
                        land_size_sqm=land_sqm,
                        thumbnail_url=urljoin(base_url, thumb) if thumb else "",
                        source=source,
                        url=full_url,
                        description=desc,
                        property_type=_clean_text(str(item.get("@type", ""))),
                        external_id=extract_external_id(source, full_url),
                    )
                )

    return results


def _extract_image_url(card: Any, base_url: str) -> str:
    img = card.select_one("img")
    if not img:
        return ""
    for attr in ("data-original", "data-src", "data-lazy", "src"):
        val = img.get(attr)
        if not val:
            continue
        val_str = str(val).strip()
        lower = val_str.lower()
        if (
            lower.startswith("data:")
            or "blank.gif" in lower
            or "placeholder" in lower
            or "broken-listing-image" in lower
        ):
            continue
        return urljoin(base_url, val_str)
    return ""


def _parse_property24_html(html: str, base_url: str) -> list[PropertyListing]:
    listings = _extract_json_ld_listings(html, "Property24", base_url)
    soup = BeautifulSoup(html, "html.parser")

    selectors = (
        ".p24_regularTile",
        ".p24_tileContainer",
        "[data-listing-number]",
        ".js_resultTile",
    )
    cards: list[Any] = []
    for selector in selectors:
        found = soup.select(selector)
        if found:
            cards = found
            break

    for card in cards:
        link = card.select_one("a[href*='/for-sale/']") or card.select_one("a[href]")
        if not link:
            continue
        href = urljoin(base_url, str(link.get("href", "")))
        if not href or "property24.com" not in href:
            continue

        title_el = card.select_one(".p24_title, .p24_description, h2, h3")
        title = _clean_text(title_el.get_text(" ", strip=True) if title_el else link.get_text(" ", strip=True))
        price_el = card.select_one(".p24_price, [itemprop='price']")
        price_text = price_el.get_text(" ", strip=True) if price_el else card.get_text(" ", strip=True)
        price = parse_price(price_text)

        suburb_el = card.select_one(".p24_location, .p24_address")
        suburb = _clean_text(suburb_el.get_text(" ", strip=True) if suburb_el else "")
        desc_el = card.select_one(".p24_excerpt, .p24_description")
        desc = _clean_text(desc_el.get_text(" ", strip=True) if desc_el else card.get_text(" ", strip=True))

        beds_el = card.select_one(".p24_featureDetails[title*='Bed'], .p24_featureDetails[title*='Bedroom']")
        baths_el = card.select_one(".p24_featureDetails[title*='Bath'], .p24_featureDetails[title*='Bathroom']")
        raw_beds = None
        if beds_el:
            m = re.search(r"\b(\d{1,2})\b", beds_el.get_text(" ", strip=True))
            if m and 0 <= int(m.group(1)) <= 20:
                raw_beds = int(m.group(1))
        raw_baths = None
        if baths_el:
            m = re.search(r"\b(\d{1,2}(?:\.\d+)?)\b", baths_el.get_text(" ", strip=True))
            if m and 0 <= float(m.group(1)) <= 20:
                raw_baths = float(m.group(1))

        beds, baths = extract_beds_baths(f"{title} {desc}", raw_beds, raw_baths)
        size_el = card.select_one(".p24_size, [title*='Erf'], [title*='Floor']")
        size_text = size_el.get_text(" ", strip=True) if size_el else f"{title} {desc}"
        land_display, land_sqm = parse_land_size(size_text)
        listing_id = str(card.get("data-listing-number") or "")
        inferred_type = "Farm / Smallholding" if "/farms-for-sale/" in base_url else ""

        listings.append(
            PropertyListing(
                title=title or "Property24 Listing",
                price=price,
                suburb=suburb,
                bedrooms=beds,
                bathrooms=baths,
                land_size_display=land_display,
                land_size_sqm=land_sqm,
                thumbnail_url=_extract_image_url(card, base_url),
                source="Property24",
                url=href,
                description=desc[:400],
                property_type=inferred_type,
                external_id=f"property24:{listing_id}" if listing_id else extract_external_id("Property24", href),
            )
        )
    return listings


def _parse_private_property_html(html: str, base_url: str) -> list[PropertyListing]:
    listings: list[PropertyListing] = []
    soup = BeautifulSoup(html, "html.parser")

    cards = soup.select("a.listing-result")
    for card in cards:
        href = urljoin(base_url, str(card.get("href", "")))
        if not href:
            continue

        ld_beds: int | None = None
        ld_baths: float | None = None
        ld_suburb = ""
        ld_thumb = ""
        ld_script = card.select_one("script[type='application/ld+json']")
        if ld_script and ld_script.string:
            try:
                ld_data = json.loads(ld_script.string)
                if isinstance(ld_data, dict):
                    ld_beds, ld_baths, ld_suburb, ld_thumb = _extract_json_ld_dict(ld_data)
            except json.JSONDecodeError:
                pass

        title_attr = _clean_text(str(card.get("title") or ""))
        title_el = card.select_one(".listing-result__title, .title, h2, h3")
        title = _clean_text(title_el.get_text(" ", strip=True) if title_el else title_attr)
        if not title:
            title = title_attr or "Private Property Smallholding"

        price_el = card.select_one(".listing-result__price, .price")
        price_text = price_el.get_text(" ", strip=True) if price_el else card.get_text(" ", strip=True)
        price = parse_price(price_text)

        suburb_el = card.select_one(".listing-result__suburb, .suburb, .address")
        suburb = ld_suburb or _clean_text(suburb_el.get_text(" ", strip=True) if suburb_el else "")

        desc_el = card.select_one(".listing-result__description, .description")
        desc = _clean_text(desc_el.get_text(" ", strip=True) if desc_el else card.get_text(" ", strip=True))

        beds, baths = extract_beds_baths(
            f"{title} {desc}",
            existing_beds=ld_beds,
            existing_baths=ld_baths,
        )
        size_el = card.select_one(".listing-result__size, .listing-result__desktop-size")
        size_text = size_el.get_text(" ", strip=True) if size_el else f"{title} {title_attr} {desc}"
        land_display, land_sqm = parse_land_size(size_text)
        thumb = ld_thumb or _extract_image_url(card, base_url)

        listings.append(
            PropertyListing(
                title=f"{title} - {suburb}" if suburb and suburb.lower() not in title.lower() else title,
                price=price,
                suburb=suburb,
                bedrooms=beds,
                bathrooms=baths,
                land_size_display=land_display,
                land_size_sqm=land_sqm,
                thumbnail_url=urljoin(base_url, thumb) if thumb else "",
                source="Private Property",
                url=href,
                description=desc[:400],
                property_type="Smallholding / Farm",
                external_id=extract_external_id("Private Property", href),
            )
        )
    return listings


def _parse_myproperty_html(html: str, base_url: str) -> list[PropertyListing]:
    listings = _extract_json_ld_listings(html, "MyProperty", base_url)
    soup = BeautifulSoup(html, "html.parser")

    cards = soup.select("a[href*='/en-za/for-sale/']")
    for link in cards:
        href = urljoin(base_url, str(link.get("href", "")))
        # Property detail links end with numeric or alphanumeric listing id
        if not re.search(r"/(?:\d{5,}|[a-z]{2}\d{3,})$", urlparse(href).path, re.IGNORECASE):
            continue
        card = link.parent if link.parent and len(link.parent.get_text(" ", strip=True)) < 800 else link
        full_text = _clean_text(card.get_text(" ", strip=True))
        title_el = card.select_one("h2, h3, .title")
        title = _clean_text(title_el.get_text(" ", strip=True) if title_el else link.get_text(" ", strip=True))
        price = parse_price(full_text)
        beds, baths = extract_beds_baths(f"{title} {full_text}")
        land_display, land_sqm = parse_land_size(full_text)

        listings.append(
            PropertyListing(
                title=title or "MyProperty Listing",
                price=price,
                suburb="",
                bedrooms=beds,
                bathrooms=baths,
                land_size_display=land_display,
                land_size_sqm=land_sqm,
                thumbnail_url=_extract_image_url(card, base_url),
                source="MyProperty",
                url=href,
                description=full_text[:400],
                property_type="Farm / Smallholding" if any(k in href.lower() for k in ("farm", "smallholding", "agricultural")) else "",
                external_id=extract_external_id("MyProperty", href),
            )
        )
    return listings


def _parse_gumtree_html(html: str, base_url: str) -> list[PropertyListing]:
    listings = _extract_json_ld_listings(html, "Gumtree", base_url)
    soup = BeautifulSoup(html, "html.parser")

    seen_hrefs: set[str] = set()
    for link in soup.select("a[href*='-ls'], a.related-ad-title, a[href*='/a-']"):
        href = urljoin(base_url, str(link.get("href", "")))
        if not href or href in seen_hrefs:
            continue
        seen_hrefs.add(href)

        card = link
        for _ in range(4):
            if card.parent and card.parent.name in ("div", "li", "article") and len(card.parent.get_text(" ", strip=True)) < 900:
                card = card.parent
            else:
                break

        title = _clean_text(link.get_text(" ", strip=True))
        full_text = _clean_text(card.get_text(" ", strip=True))
        price = parse_price(full_text)
        beds, baths = extract_beds_baths(f"{title} {full_text}")
        land_display, land_sqm = parse_land_size(f"{title} {full_text}")

        listings.append(
            PropertyListing(
                title=title or "Gumtree Listing",
                price=price,
                suburb="",
                bedrooms=beds,
                bathrooms=baths,
                land_size_display=land_display,
                land_size_sqm=land_sqm,
                thumbnail_url=_extract_image_url(card, base_url),
                source="Gumtree",
                url=href,
                description=full_text[:400],
                property_type="Farm / Smallholding" if "/property/farm/" in base_url else "",
                external_id=extract_external_id("Gumtree", href),
            )
        )
    return listings


def _infer_source_from_url(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if "property24" in host:
        return "Property24"
    if "privateproperty" in host:
        return "Private Property"
    if "myproperty" in host:
        return "MyProperty"
    if "gumtree" in host:
        return "Gumtree"
    if "pamgolding" in host:
        return "Pam Golding"
    if "seeff" in host:
        return "Seeff"
    if "remax" in host:
        return "RE/MAX"
    return "Google Search"


def _parse_google_results_html(html: str) -> list[PropertyListing]:
    soup = BeautifulSoup(html, "html.parser")
    listings: list[PropertyListing] = []
    seen_urls: set[str] = set()

    for link in soup.select("a[href]"):
        raw_href = str(link.get("href", "")).strip()
        if raw_href.startswith("/url?"):
            qs = parse_qs(urlparse(raw_href).query)
            raw_href = (qs.get("q") or [""])[0]
        if not raw_href.startswith("http"):
            continue
        host = urlparse(raw_href).netloc.lower()
        if "google." in host or "gstatic." in host or "youtube." in host:
            continue
        if not any(
            domain in host
            for domain in ("property24.com", "privateproperty.co.za", "myproperty.co.za", "gumtree.co.za")
        ):
            continue
        if raw_href in seen_urls:
            continue
        seen_urls.add(raw_href)

        container = link
        for _ in range(4):
            if container.parent and len(container.parent.get_text(" ", strip=True)) < 1000:
                container = container.parent
            else:
                break

        h3 = link.select_one("h3") or container.select_one("h3")
        title = _clean_text(h3.get_text(" ", strip=True) if h3 else link.get_text(" ", strip=True))
        snippet = _clean_text(container.get_text(" ", strip=True))
        combined = f"{title} {snippet}"
        source = _infer_source_from_url(raw_href)
        price = parse_price(combined)
        beds, baths = extract_beds_baths(combined)
        land_display, land_sqm = parse_land_size(combined)

        listings.append(
            PropertyListing(
                title=title,
                price=price,
                suburb="",
                bedrooms=beds,
                bathrooms=baths,
                land_size_display=land_display,
                land_size_sqm=land_sqm,
                thumbnail_url="",
                source=source,
                url=raw_href,
                description=snippet[:400],
                property_type="Agricultural Holding / Smallholding",
                external_id=extract_external_id(source, raw_href),
            )
        )

    return listings


PORTAL_TARGETS: tuple[tuple[str, tuple[str, ...], Any], ...] = (
    (
        "Property24",
        (
            "https://www.property24.com/farms-for-sale/centurion/gauteng/3?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/laezonia/centurion/gauteng/102?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/mnandi/centurion/gauteng/381?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/gerhardsville/centurion/gauteng/10853?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/hennops-river/centurion/gauteng/486?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/raslouw-ah/centurion/gauteng/32906?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/timsrand-ah/centurion/gauteng/599?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/vlakplaats/centurion/gauteng/2988?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/mooiplaats/centurion/gauteng/17104?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/erasmia/centurion/gauteng/2914?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/olievenhoutbosch/centurion/gauteng/592?sp=pt%3d2000000",
            "https://www.property24.com/for-sale/celtisdal/centurion/gauteng/393?sp=pt%3d2000000",
        ),
        _parse_property24_html,
    ),
    (
        "Private Property",
        (
            "https://www.privateproperty.co.za/farms-for-sale/gauteng/centurion/32?page=1",
            "https://www.privateproperty.co.za/farms-for-sale/gauteng/centurion/32?page=2",
            "https://www.privateproperty.co.za/farms-for-sale/gauteng/centurion/32?page=3",
            "https://www.privateproperty.co.za/farms-for-sale/gauteng/centurion/32?page=4",
            "https://www.privateproperty.co.za/farms-for-sale/gauteng/centurion/32?page=5",
            "https://www.privateproperty.co.za/farms-for-sale/gauteng/centurion/32?page=6",
        ),
        _parse_private_property_html,
    ),
    (
        "MyProperty",
        (
            "https://www.myproperty.co.za/en-za/for-sale/gauteng/centurion",
            "https://www.myproperty.co.za/en-za/for-sale/gauteng",
        ),
        _parse_myproperty_html,
    ),
    (
        "Gumtree",
        (
            "https://www.gumtree.co.za/property/farm/centurion?propertyListingType=SALE",
            "https://www.gumtree.co.za/property/farm/pretoria?propertyListingType=SALE",
            "https://www.gumtree.co.za/property/farm/gauteng?propertyListingType=SALE",
            "https://www.gumtree.co.za/property/house/centurion?q=smallholding&propertyListingType=SALE",
        ),
        _parse_gumtree_html,
    ),
)

GOOGLE_QUERIES = (
    'site:property24.com OR site:privateproperty.co.za OR site:myproperty.co.za ("Laezonia" OR "Mnandi" OR "Knoppieslaagte" OR "Gerhardsville" OR "Raslouw" OR "Hennops River") ("smallholding" OR "agricultural holding" OR "AH") "for sale"',
    'site:property24.com OR site:privateproperty.co.za OR site:gumtree.co.za ("Timsrand" OR "Vlakplaats" OR "Erasmia" OR "Mooiplaats" OR "Celtisdal" OR "Olievenhoutbosch") ("smallholding" OR "agricultural holding" OR "plot" OR "farm") "for sale"',
)


def _create_stealth_context(browser: Any) -> BrowserContext:
    user_agent = random.choice(DEFAULT_USER_AGENTS)
    context = browser.new_context(
        user_agent=user_agent,
        viewport={"width": 1366, "height": 900},
        locale="en-ZA",
        timezone_id="Africa/Johannesburg",
        extra_http_headers={
            "Accept-Language": "en-ZA,en;q=0.9",
            "Upgrade-Insecure-Requests": "1",
        },
    )
    context.add_init_script(STEALTH_INIT_SCRIPT)
    return context


def run_scraper(headless: bool = True) -> ScrapeReport:
    """Execute Playwright scrapers across SA property portals and Google search."""
    report = ScrapeReport()
    logger.info("Launching headless Chromium...")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        context = _create_stealth_context(browser)
        page = context.new_page()

        try:
            for source_name, urls, parser_fn in PORTAL_TARGETS:
                res = SourceResult(source=source_name)
                blocked = False
                consecutive_failures = 0

                for url in urls:
                    res.urls_checked += 1
                    status, final_url, html = _fetch_html(page, url)
                    logger.info("[%s] %s -> %s", source_name, url, status)

                    if status == "blocked_by_challenge":
                        res.status = "blocked_by_challenge"
                        res.error_message = f"Anti-bot/CAPTCHA challenge encountered at {final_url}"
                        logger.warning("[%s] %s", source_name, res.error_message)
                        blocked = True
                        break
                    if status != "ok":
                        consecutive_failures += 1
                        if not res.error_message:
                            res.error_message = f"{status} at {url}"
                        if consecutive_failures >= 2:
                            logger.warning("[%s] Stopping early after %d consecutive failures", source_name, consecutive_failures)
                            break
                        continue

                    consecutive_failures = 0
                    parsed = parser_fn(html, final_url)
                    res.listings.extend(parsed)
                    _polite_pause()

                if not blocked and not res.listings and res.error_message:
                    res.status = "error"
                elif not blocked and not res.listings:
                    res.status = "empty"

                report.source_results[source_name] = res
                report.listings.extend(res.listings)

            # Targeted Google Search queries
            google_res = SourceResult(source="Google Search")
            for query in GOOGLE_QUERIES:
                google_url = f"https://www.google.com/search?q={quote_plus(query)}&gl=za&hl=en&num=20"
                google_res.urls_checked += 1
                status, final_url, html = _fetch_html(page, google_url, wait_ms=2000)
                logger.info("[Google Search] query -> %s", status)

                if status == "blocked_by_challenge":
                    google_res.status = "blocked_by_challenge"
                    google_res.error_message = f"Google challenge encountered at {final_url}"
                    logger.warning("[Google Search] %s", google_res.error_message)
                    break
                if status != "ok":
                    google_res.error_message = f"{status} at Google search"
                    continue

                parsed = _parse_google_results_html(html)
                google_res.listings.extend(parsed)
                _polite_pause(1.2, 2.2)

            if google_res.status == "ok" and not google_res.listings:
                google_res.status = "empty"

            report.source_results["Google Search"] = google_res
            report.listings.extend(google_res.listings)

            # Enrich candidate target-area smallholdings under R2M that lack bedroom/description details
            _enrich_candidate_details(page, report.listings)
        finally:
            context.close()
            browser.close()

    return report


def _enrich_candidate_details(page: Page, listings: list[PropertyListing], max_visits: int = 18) -> None:
    """Fetch detail pages for promising target-area candidates missing bed counts."""
    visited_urls: set[str] = set()
    visits = 0

    for item in listings:
        if visits >= max_visits:
            break
        if item.price is None or item.price <= 0 or item.price > MAX_PRICE_ZAR:
            continue
        if item.bedrooms is not None:
            continue
        title_lower = item.title.lower()
        if any(v in title_lower for v in ("vacant land", "apartment", "townhouse", "commercial", "industrial")):
            continue
        combined = f"{item.title} {item.suburb} {item.description}"
        if not normalize_suburb(item.suburb, combined):
            continue
        if item.land_size_sqm is not None and item.land_size_sqm < 4000.0 and "farm" not in title_lower and "smallholding" not in title_lower:
            continue
        if item.url in visited_urls:
            continue

        visited_urls.add(item.url)
        visits += 1
        status, _, html = _fetch_html(page, item.url, wait_ms=1200, timeout_ms=12000)
        if status != "ok" or not html:
            continue

        soup = BeautifulSoup(html, "html.parser")
        for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
            try:
                data = json.loads(script.string or "")
            except json.JSONDecodeError:
                continue
            nodes = data if isinstance(data, list) else [data]
            for node in nodes:
                if not isinstance(node, dict):
                    continue
                b, ba, _, thumb = _extract_json_ld_dict(node)
                if item.bedrooms is None and b is not None:
                    item.bedrooms = b
                if item.bathrooms is None and ba is not None:
                    item.bathrooms = ba
                if not item.thumbnail_url and thumb:
                    item.thumbnail_url = thumb

        desc_el = soup.select_one(
            ".p24_readMoreText, .js_readMoreText, #listing-description, "
            ".listing-details__description, [itemprop='description'], .description"
        )
        detail_desc = _clean_text(desc_el.get_text(" ", strip=True) if desc_el else "")
        if not detail_desc:
            meta_desc = soup.select_one("meta[name='description']")
            detail_desc = _clean_text(str(meta_desc.get("content", "")) if meta_desc else "")

        if detail_desc and len(detail_desc) > len(item.description):
            item.description = detail_desc[:500]

        beds, baths = extract_beds_baths(
            f"{item.title} {item.description}",
            existing_beds=item.bedrooms,
            existing_baths=item.bathrooms,
        )
        item.bedrooms = beds
        item.bathrooms = baths
        _polite_pause(0.5, 1.0)
