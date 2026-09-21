"""
Fetch all Brazilian municipalities from IBGE API and geocode with Nominatim.
Produces data/cidades_brazil.json with 5,571 cities.
"""
import json
import time
import sys
import unicodedata
import gzip
from pathlib import Path
from typing import Optional

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "cidades_brazil.json"
CACHE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "nominatim_cache.json"


def normalize_slug(text: str) -> str:
    """Convert city name to URL-friendly slug."""
    text = text.lower().strip()
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = text.replace(" ", "-")
    return text


def fetch_ibge_cities() -> list[dict]:
    """Download all municipalities from IBGE API (handles gzip)."""
    import urllib.request
    url = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios"
    print(f"[Fetch] Downloading from IBGE: {url}")

    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept-Encoding": "gzip, deflate",
            })
            with urllib.request.urlopen(req, timeout=30) as r:
                raw_data = r.read()
                # IBGE returns gzip-compressed JSON
                if raw_data[:2] == b'\x1f\x8b':  # gzip magic bytes
                    data = json.loads(gzip.decompress(raw_data).decode("utf-8"))
                else:
                    data = json.loads(raw_data.decode("utf-8"))
            print(f"[Fetch] Got {len(data)} municipalities from IBGE")
            return data
        except Exception as e:
            print(f"[Fetch] Attempt {attempt+1} failed: {e}")
            if attempt < 2:
                time.sleep(2 ** attempt)

    raise RuntimeError("Failed to fetch IBGE data after 3 attempts")


def geocode_city(name: str, state: str, cache: dict) -> Optional[tuple[float, float]]:
    """Get lat/lon from Nominatim with caching."""
    key = f"{name},{state},BR"
    if key in cache:
        return cache[key]

    import urllib.request
    import urllib.parse

    query = urllib.parse.quote(f"{name}, {state}, Brazil")
    url = f"https://nominatim.openstreetmap.org/search?format=json&q={query}&countrycodes=br&limit=1"

    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "FindBus Bot (educational project)"
            })
            with urllib.request.urlopen(req, timeout=10) as r:
                results = json.loads(r.read().decode("utf-8"))

            if results:
                lat = float(results[0]["lat"])
                lon = float(results[0]["lon"])
                cache[key] = (lat, lon)
                return (lat, lon)
            else:
                print(f"  [Warn] No results for {name}, {state}")
                cache[key] = None
                return None
        except Exception as e:
            print(f"  [Warn] Geocode attempt {attempt+1} failed for {name}: {e}")
            if attempt < 2:
                time.sleep(1)

    cache[key] = None
    return None


def generate_slugs(city_name: str, state: str) -> dict:
    """Generate slug variants for each booking site."""
    base_slug = normalize_slug(city_name)
    state_slug = state.lower()

    return {
        "slug_clickbus": f"{base_slug}-{state_slug}",
        "slug_buser": f"{base_slug}-{state_slug}",
        "slug_flixbus": base_slug,
        "slug_queropassagem": f"{base_slug}-{state_slug}",
    }


def main():
    print("=" * 60)
    print("FindBus - City Database Expansion")
    print("=" * 60)

    # Load existing cache
    cache: dict = {}
    if CACHE_PATH.exists():
        with open(CACHE_PATH, "r", encoding="utf-8") as f:
            cache = json.load(f)
        print(f"[Cache] Loaded {len(cache)} cached coordinates")

    # Fetch from IBGE
    ibge_data = fetch_ibge_cities()

    # Build city entries
    cities = []
    for i, muni in enumerate(ibge_data):
        name = muni["nome"]
        state = muni["UF"]["sigla"]
        ibge_id = str(muni["id"])

        # Geocode
        coords = geocode_city(name, state, cache)
        if coords is None:
            print(f"  [Skip] {name}, {state} - no coordinates")
            continue

        lat, lon = coords

        # Generate slugs
        slugs = generate_slugs(name, state)

        city = {
            "ibge_id": ibge_id,
            "name": name,
            "state": state,
            "lat": lat,
            "lon": lon,
            "slug_clickbus": slugs["slug_clickbus"],
            "slug_buser": slugs["slug_buser"],
            "slug_flixbus": slugs["slug_flixbus"],
            "slug_queropassagem": slugs["slug_queropassagem"],
            "aliases": [
                name.lower(),
                f"{name.lower()} {state.lower()}",
                f"{name.lower()}/{state.lower()}",
            ]
        }
        cities.append(city)

        # Progress and throttle
        if (i + 1) % 100 == 0:
            print(f"[Progress] {i+1}/{len(ibge_data)} cities processed")

        # Nominatim rate limit: 1 req/sec
        time.sleep(1.0)

    # Save cache
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    print(f"[Cache] Saved {len(cache)} geocode results")

    # Save cities
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(cities, f, ensure_ascii=False, indent=2)

    print(f"\n[Done] Saved {len(cities)} cities to {DATA_PATH}")
    print(f"  - IBGE municipalities: {len(ibge_data)}")
    print(f"  - Successfully geocoded: {len(cities)}")
    print(f"  - Failed: {len(ibge_data) - len(cities)}")


if __name__ == "__main__":
    main()
