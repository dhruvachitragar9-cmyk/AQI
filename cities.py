"""
cities.py — Dynamic city loader (zero hardcoding)

Fetches world cities automatically from the Open-Meteo geocoding API.
No list to maintain. Just set HOW_MANY cities you want.
"""

import requests

HOW_MANY = 200   # ← change this number to get more or fewer cities


def get_world_cities(limit: int = HOW_MANY) -> list[dict]:
    """
    Returns a list of dicts: [{city, lat, lon}, ...]
    by fetching popular world cities from countriesNow + geocoding via Open-Meteo.
    Falls back to a small seed list if the API is unreachable.
    """

    # Step 1: Get city names from countriesNow (free, no key)
    try:
        res = requests.get(
            "https://countriesnow.space/api/v0.1/countries/cities/q",
            params={"limit": limit},
            timeout=15,
        )
        res.raise_for_status()
        names = res.json().get("data", [])
    except Exception as e:
        print(f"[WARNING] countriesNow failed: {e}. Using fallback seed list.")
        names = [
            "Tokyo", "Delhi", "Shanghai", "Mumbai", "Beijing",
            "Karachi", "Istanbul", "Lagos", "Kinshasa", "Dhaka",
            "London", "New York", "Paris", "Berlin", "Sydney",
            "São Paulo", "Mexico City", "Cairo", "Jakarta", "Seoul",
        ]

    # Step 2: Geocode each name → lat/lon (Open-Meteo, free, no key)
    cities = []
    for name in names:
        try:
            r = requests.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": name, "count": 1, "language": "en", "format": "json"},
                timeout=10,
            )
            r.raise_for_status()
            result = r.json().get("results", [])
            if not result:
                continue
            top = result[0]
            cities.append({
                "city": top["name"],
                "lat":  top["latitude"],
                "lon":  top["longitude"],
            })
        except Exception as e:
            print(f"[WARNING] Geocoding failed for '{name}': {e}")
            continue

    print(f"[cities.py] Resolved {len(cities)} cities.")
    return cities


# Keep backward-compat: data_fetch.py does `from cities import cities`
# We populate it once at import time so existing code needs zero changes.
cities = get_world_cities()