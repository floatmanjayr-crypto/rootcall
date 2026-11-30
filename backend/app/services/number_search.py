"""Find phone numbers near a customer's ZIP code.

Telnyx cannot search by ZIP, so the ZIP is turned into its city, state and area codes and the
search widens in steps: the ZIP's own area codes, then its city, then the rest of the state
with the closest cities first.
"""
import math
import re
from typing import Any, Callable, Dict, List, Optional

import zipcodes

ZIP_PATTERN = re.compile(r"\d{5}")
PER_AREA_CODE = 15
TARGET = 12
STATE_CANDIDATES = 60


class UnknownZip(ValueError):
    pass


def locate(zip_code: str) -> Dict[str, Any]:
    """City, state, coordinates and area codes for a US ZIP, or UnknownZip."""
    if not ZIP_PATTERN.fullmatch(zip_code or ""):
        raise UnknownZip(zip_code)
    matches = zipcodes.matching(zip_code)
    if not matches:
        raise UnknownZip(zip_code)
    record = matches[0]
    try:
        lat, lon = float(record["lat"]), float(record["long"])
    except (TypeError, ValueError, KeyError):
        lat = lon = None
    return {"zip": zip_code, "city": record["city"].title(), "state": record["state"],
            "lat": lat, "lon": lon, "area_codes": list(record.get("area_codes") or [])}


def miles_between(lat1, lon1, lat2, lon2) -> float:
    a = math.sin(math.radians(lat2 - lat1) / 2) ** 2 + math.cos(math.radians(lat1)) * \
        math.cos(math.radians(lat2)) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(a))


def distance_from(origin: Dict[str, Any], city: Optional[str], state: str) -> Optional[float]:
    """Straight-line miles from the ZIP to a number's city, when that city can be found."""
    if not city or origin.get("lat") is None:
        return None
    for record in zipcodes.filter_by(city=city.title(), state=state)[:3]:
        try:
            return round(miles_between(origin["lat"], origin["lon"], float(record["lat"]), float(record["long"])))
        except (TypeError, ValueError, KeyError):
            continue
    return None


def _shape(item: Dict[str, Any], origin: Dict[str, Any], match: str) -> Dict[str, Any]:
    region = (item.get("region_information") or [{}])[0].get("region_name")
    locality = item.get("locality")
    return {"phone_number": item.get("phone_number"), "locality": locality, "region": region,
            "rate_center": item.get("rate_center"), "match": match,
            "distance_miles": distance_from(origin, locality, origin["state"]) if match != "area_code" else None}


def search_near_zip(search: Callable[..., List[Dict[str, Any]]], zip_code: str) -> Dict[str, Any]:
    """`search` is TelnyxService.search_available_numbers."""
    origin = locate(zip_code)
    found: Dict[str, Dict[str, Any]] = {}

    def add(items, match):
        for item in items:
            number = item.get("phone_number")
            if number and number not in found:
                found[number] = _shape(item, origin, match)

    for code in origin["area_codes"][:3]:
        add(search(area_code=code, limit=PER_AREA_CODE), "area_code")
    if len(found) < TARGET:
        add(search(locality=origin["city"], administrative_area=origin["state"], limit=PER_AREA_CODE), "city")
    widest = "area_code" if found else "state"
    if len(found) < TARGET:
        nearby = search(administrative_area=origin["state"], best_effort=True, limit=STATE_CANDIDATES)
        add(sorted(nearby, key=lambda i: (distance_from(origin, i.get("locality"), origin["state"]) is None,
                                           distance_from(origin, i.get("locality"), origin["state"]) or 0)), "state")
    numbers = list(found.values())
    order = {"area_code": 0, "city": 1, "state": 2}
    numbers.sort(key=lambda n: (order[n["match"]],
                                n["distance_miles"] is None, n["distance_miles"] or 0))
    best = numbers[0]["match"] if numbers else None
    return {"numbers": numbers[:TARGET], "match": best, "location": {"zip": origin["zip"], "city": origin["city"], "state": origin["state"], "area_codes": origin["area_codes"]}}
