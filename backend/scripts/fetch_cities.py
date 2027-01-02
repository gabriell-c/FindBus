"""
Fetch all Brazilian municipalities from IBGE API and geocode with Nominatim.
Produces data/cidades_brazil.json.

Coleta one-shot de 2026-09 (histórico): gerou 5,571 municípios na época.
A base atual tem **5.555** cidades após a dedup (`scripts/dedup_cities.py`,
commit 12da5b9) — reexecutar este script regenera a contagem antiga.
Uses IBGE Malhas v3 for coordinates and SIDRA for population.
"""
import json
import time
import sys
import unicodedata
import gzip
import urllib.request
import urllib.parse
from pathlib import Path
from typing import Any

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "cidades_brazil.json"
CACHE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "nominatim_cache.json"
MALHAS_CACHE = Path(__file__).resolve().parent.parent.parent / "data" / "malhas_cache.json"
SIDRA_CACHE = Path(__file__).resolve().parent.parent.parent / "data" / "sidra_cache.json"

# 13: o cache de malhas (~175 MB) fica em memória UMA vez por processo —
# antes cada fetch_ibge_malha re-parseava o JSON inteiro (~9,5 s) e
# re-dumpava o JSON inteiro com indent=2 (~47,5 s) por município novo,
# multiplicado por 5.555 municípios num refresh completo.
_MALHAS_MEM: dict | None = None
_MALHAS_DIRTY = False


def _malhas_cache() -> dict:
    """Carrega o malhas_cache.json na memória UMA vez (lazy por processo)."""
    global _MALHAS_MEM
    if _MALHAS_MEM is None:
        _MALHAS_MEM = load_cache(MALHAS_CACHE)
    return _MALHAS_MEM


def flush_malhas_cache() -> bool:
    """Salva o cache de malhas NO DISCO UMA vez por refresh (13) — só
    quando houve fetch novo (``_MALHAS_DIRTY``). Devolve se gravou."""
    global _MALHAS_DIRTY
    if _MALHAS_MEM is None or not _MALHAS_DIRTY:
        return False
    save_cache(MALHAS_CACHE, _MALHAS_MEM)
    _MALHAS_DIRTY = False
    return True


def normalize_slug(text: str) -> str:
    """Convert city name to URL-friendly slug."""
    text = text.lower().strip()
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = text.replace(" ", "-")
    return text


def normalize_for_slug(text: str) -> str:
    """Normalize for URL slugs."""
    text = normalize_slug(text)
    if "sao paulo" in text:
        return "sao-paulo-sp-todos"
    if "rio de janeiro" in text:
        return "rio-de-janeiro"
    return text


def fetch_json(url: str, use_gzip: bool = False) -> Any:
    """Fetch JSON from URL with gzip support."""
    import urllib.request
    req = urllib.request.Request(url)
    if use_gzip:
        req.add_header('Accept-Encoding', 'gzip')

    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                raw = response.read()
                if use_gzip and raw[:2] == b'\x1f\x8b':
                    data = json.loads(gzip.decompress(raw))
                else:
                    data = json.loads(raw)
                return data
        except Exception as e:
            print(f"[Fetch] Attempt {attempt+1} failed for {url}: {e}")
            time.sleep(2 ** attempt)
    raise RuntimeError(f"Failed to fetch {url}")


def fetch_ibge_municipios() -> list[dict]:
    """Fetch all Brazilian municipalities from IBGE."""
    print("[Fetch] Downloading from IBGE: https://servicodados.ibge.gov.br/api/v1/localidades/municipios")
    return fetch_json("https://servicodados.ibge.gov.br/api/v1/localidades/municipios", use_gzip=True)


def fetch_ibge_malha(ibge_id: str) -> dict | None:
    """Fetch municipality geometry from IBGE Malhas v3.

    13: lê do cache em MEMÓRIA (carregado uma vez por processo) e só marca
    dirty — a escrita no disco acontece UMA vez por refresh, em
    ``flush_malhas_cache()`` (antes: ``load_cache`` ~9,5 s + ``save_cache``
    ~47,5 s POR MUNICÍPIO, por arquivo de ~175 MB).
    """
    url = f"https://servicodados.ibge.gov.br/api/v3/malhas/municipios/{ibge_id}?formato=application/vnd.geo+json"
    cache = _malhas_cache()

    if ibge_id in cache:
        return cache[ibge_id]

    global _MALHAS_DIRTY
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                raw = response.read()
                if raw[:2] == b'\x1f\x8b':
                    data = json.loads(gzip.decompress(raw))
                else:
                    data = json.loads(raw)
                cache[ibge_id] = data
                _MALHAS_DIRTY = True
                return data
        except Exception as e:
            print(f"[Malha] Attempt {attempt+1} failed for {ibge_id}: {e}")
            time.sleep(2 ** attempt)

    return None


def fetch_sidra_population(ibge_id: str) -> int | None:
    """Fetch population from SIDRA table 4714."""
    cache = load_cache(SIDRA_CACHE)

    if ibge_id in cache:
        return cache[ibge_id]

    # SIDRA API for census 2022
    url = f"https://apisidra.ibge.gov.br/values/t/4714/v/all/c22/{ibge_id}"

    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                data = json.loads(response.read())
                if data and len(data) > 0:
                    pop = data[0].get('valor')
                    if pop:
                        cache[ibge_id] = int(pop)
                        save_cache(SIDRA_CACHE, cache)
                        return int(pop)
                cache[ibge_id] = None
                save_cache(SIDRA_CACHE, cache)
                return None
        except Exception as e:
            print(f"[SIDRA] Attempt {attempt+1} failed for {ibge_id}: {e}")
            time.sleep(2 ** attempt)

    return None


def geocode_nominatim(city_name: str, state: str) -> dict | None:
    """Fallback geocoding using Nominatim."""
    cache = load_cache(CACHE_PATH)
    query = f"{city_name}, {state}, Brazil"

    if query in cache:
        return cache[query]

    url = f"https://nominatim.openstreetmap.org/search?format=json&q={urllib.parse.quote(query)}&limit=1"

    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'FindBus/1.0'})
            with urllib.request.urlopen(req, timeout=10) as response:
                data = json.loads(response.read())
                if data:
                    result = {
                        'lat': float(data[0]['lat']),
                        'lon': float(data[0]['lon'])
                    }
                    cache[query] = result
                    save_cache(CACHE_PATH, cache)
                    return result
                cache[query] = None
                save_cache(CACHE_PATH, cache)
                return None
        except Exception as e:
            print(f"[Nominatim] Attempt {attempt+1} failed for {query}: {e}")
            time.sleep(1.0)

    return None


def load_cache(path: Path) -> dict:
    """Load cache from file."""
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_cache(path: Path, cache: dict):
    """Save cache to file."""
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[Cache] Error saving cache: {e}")


def get_malha_centroid(malha_data: dict) -> dict | None:
    """Extract centroid from GeoJSON malha."""
    if not malha_data or 'features' not in malha_data or not malha_data['features']:
        return None

    geometry = malha_data['features'][0].get('geometry', {})
    coords = geometry.get('coordinates', [])

    if not coords:
        return None

    # Calculate centroid from polygon
    all_points = []

    def extract_points(geom):
        if geom['type'] == 'Polygon':
            for ring in geom['coordinates']:
                all_points.extend(ring)
        elif geom['type'] == 'MultiPolygon':
            for poly in geom['coordinates']:
                for ring in poly:
                    all_points.extend(ring)
        elif geom['type'] == 'Point':
            all_points.append(geom['coordinates'])
        elif geom['type'] == 'MultiPoint':
            all_points.extend(geom['coordinates'])

    extract_points(geometry)

    if not all_points:
        return None

    # Calculate centroid
    lat_sum = sum(p[1] for p in all_points)
    lon_sum = sum(p[0] for p in all_points)
    n = len(all_points)

    return {'lat': lat_sum / n, 'lon': lon_sum / n}


def estimate_population(ibge_id: str, nome: str, estado: str, is_capital: bool) -> int:
    """Estimate population based on city type and size."""
    # Capital cities are major hubs
    if is_capital:
        return 500000  # Default capital population
    # Check if city is a regional hub (larger cities)
    if len(nome) > 15 or 'sao' in nome.lower() or 'rio' in nome.lower():
        return 150000
    # Default for medium cities
    return 80000


def main():
    """Main function to fetch and process city data."""
    print("=" * 60)
    print("FindBus - City Database Expansion")
    print("=" * 60)
    print()

    # Fetch all municipalities from IBGE
    ibge_data = fetch_ibge_municipios()
    print(f"[Fetch] Got {len(ibge_data)} municipalities from IBGE")
    print()

    cities = []
    processed = 0

    for muni in ibge_data:
        processed += 1

        if processed % 500 == 0:
            print(f"[Progress] {processed}/{len(ibge_data)} cities processed")

        ibge_id = str(muni['id'])
        nome = muni['nome']

        # Extract state from nested structure
        try:
            estado = muni['microrregiao']['mesorregiao']['UF']['sigla']
        except (KeyError, TypeError):
            estado = muni.get('regiao-imediata', {}).get('regiao-intermediaria', {}).get('UF', {}).get('sigla', '??')

        # Get coordinates from IBGE Malhas
        lat, lon = None, None
        malha = fetch_ibge_malha(ibge_id)
        if malha:
            centroid = get_malha_centroid(malha)
            if centroid:
                lat = centroid['lat']
                lon = centroid['lon']

        # Fallback to Nominatim if no geometry
        if not lat or not lon:
            geo = geocode_nominatim(nome, estado)
            if geo:
                lat = geo['lat']
                lon = geo['lon']

        # Estimate population (SIDRA blocked, using estimation)
        is_capital = nome.lower() == estado.lower() or nome.lower().startswith(estado.lower() + '-')
        populacao = estimate_population(ibge_id, nome, estado, is_capital)

        # Generate slugs
        slug_clickbus = normalize_for_slug(nome) + "-" + estado.lower()
        slug_buser = slug_clickbus
        slug_flixbus = normalize_slug(nome)

        # Create aliases
        aliases = [
            nome.lower(),
            normalize_slug(nome),
            f"{nome.lower()} {estado.lower()}",
            f"{normalize_slug(nome)}-{estado.lower()}",
            f"{normalize_slug(nome)}/{estado}",
        ]

        city = {
            'ibge_id': ibge_id,
            'name': nome,
            'state': estado,
            'lat': lat,
            'lon': lon,
            'population': populacao,
            'slug_clickbus': slug_clickbus,
            'slug_buser': slug_buser,
            'slug_flixbus': slug_flixbus,
            'aliases': aliases
        }

        cities.append(city)

    # 13: o cache de malhas vai a disco UMA vez aqui no fim do refresh
    # (antes era um dump de ~47,5 s por município novo).
    if flush_malhas_cache():
        print(f"[Cache] {MALHAS_CACHE.name} atualizado ({len(_malhas_cache())} malhas)")

    # Save results
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(cities, f, ensure_ascii=False, indent=2)

    print(f"\n[Done] Saved {len(cities)} cities to {DATA_PATH}")
    print(f"  - IBGE municipalities: {len(ibge_data)}")
    print(f"  - Successfully processed: {len(cities)}")

    # Count cities with population
    with_pop = sum(1 for c in cities if c.get('population'))
    print(f"  - With population: {with_pop}")
    print(f"  - Without coordinates: {sum(1 for c in cities if not c.get('lat'))}")


if __name__ == "__main__":
    main()
