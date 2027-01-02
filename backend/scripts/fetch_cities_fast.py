"""
Fast city expansion using IBGE Malhas API for coordinates.
Uses aggressive caching and batch processing.
"""
import json
import time
import sys
import unicodedata
import gzip
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "cidades_brazil.json"
MALHAS_CACHE = Path(__file__).resolve().parent.parent.parent / "data" / "malhas_cache.json"

# 13: o cache de malhas (~175 MB) fica em memória UMA vez por processo —
# antes cada fetch_malha re-parseava o JSON inteiro (~9,5 s) e re-dumpava
# o JSON inteiro com indent=2 (~47,5 s) por município novo.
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
    text = text.lower().strip()
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return text.replace(" ", "-")


def normalize_for_slug(text: str) -> str:
    text = normalize_slug(text)
    if "sao paulo" in text:
        return "sao-paulo-sp-todos"
    if "rio de janeiro" in text:
        return "rio-de-janeiro"
    return text


def estimate_population(ibge_id: str, nome: str, estado: str) -> int:
    capitals = {
        "AC": "Rio Branco", "AL": "Maceió", "AM": "Manaus", "AP": "Macapá",
        "BA": "Salvador", "CE": "Fortaleza", "DF": "Brasília", "ES": "Vitória",
        "GO": "Goiânia", "MA": "São Luís", "MG": "Belo Horizonte", "MS": "Campo Grande",
        "MT": "Cuiabá", "PA": "Belém", "PB": "João Pessoa", "PE": "Recife",
        "PI": "Teresina", "PR": "Curitiba", "RJ": "Rio de Janeiro", "RN": "Natal",
        "RO": "Porto Velho", "RR": "Boa Vista", "RS": "Porto Alegre", "SC": "Florianópolis",
        "SE": "Aracaju", "SP": "São Paulo", "TO": "Palmas"
    }
    if nome.strip() == capitals.get(estado):
        return 500000
    if len(nome) > 15 or 'são paulo' in nome.lower() or 'rio de janeiro' in nome.lower():
        return 150000
    return 80000


def get_malha_centroid(malha_data: dict) -> dict | None:
    if not malha_data or 'features' not in malha_data or not malha_data['features']:
        return None

    geometry = malha_data['features'][0].get('geometry', {})
    coords = geometry.get('coordinates', [])
    if not coords:
        return None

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

    lat_sum = sum(p[1] for p in all_points)
    lon_sum = sum(p[0] for p in all_points)
    return {'lat': lat_sum / len(all_points), 'lon': lon_sum / len(all_points)}


def load_cache(path: Path) -> dict:
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_cache(path: Path, cache: dict):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Cache save error: {e}")


def fetch_malha(ibge_id: str) -> dict | None:
    """Fetch malha data with caching (13: cache em memória, gravação 1x)."""
    url = f"https://servicodados.ibge.gov.br/api/v3/malhas/municipios/{ibge_id}?formato=application/vnd.geo+json"

    cache = _malhas_cache()
    if ibge_id in cache:
        return cache[ibge_id]

    global _MALHAS_DIRTY
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'Accept-Encoding': 'gzip'})
            with urllib.request.urlopen(req, timeout=15) as r:
                raw = r.read()
                if raw[:2] == b'\x1f\x8b':
                    data = json.loads(gzip.decompress(raw))
                else:
                    data = json.loads(raw)
                cache[ibge_id] = data
                _MALHAS_DIRTY = True
                return data
        except Exception:
            if attempt < 2:
                time.sleep(1)

    return None


def main():
    print("=" * 60)
    print("FindBus - City Database Expansion")
    print("=" * 60)

    # Load existing data
    existing_data = load_cache(DATA_PATH)
    existing_by_ibge = {c['ibge_id']: c for c in existing_data}
    print(f"[Load] Existing cities: {len(existing_data)}")

    # Load IBGE municipalities
    print("[Fetch] Downloading IBGE municipalities...")
    url = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios"
    req = urllib.request.Request(url, headers={'Accept-Encoding': 'gzip'})

    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                raw = response.read()
                if raw[:2] == b'\x1f\x8b':
                    ibge_data = json.loads(gzip.decompress(raw))
                else:
                    ibge_data = json.loads(raw)
            break
        except Exception as e:
            print(f"[Fetch] Attempt {attempt+1} failed: {e}")
            if attempt < 2:
                time.sleep(2 ** attempt)
    else:
        print("[ERROR] Failed to fetch IBGE data")
        return

    print(f"[Fetch] Got {len(ibge_data)} municipalities")

    # Identify cities that need processing
    cities_to_process = []
    cities_already_done = []

    for muni in ibge_data:
        ibge_id = str(muni['id'])
        if ibge_id in existing_by_ibge:
            cities_already_done.append(existing_by_ibge[ibge_id])
        else:
            cities_to_process.append(muni)

    print(f"[Filter] Already done: {len(cities_already_done)}, Need processing: {len(cities_to_process)}")

    # Process new cities
    cities = list(cities_already_done)
    processed = 0
    success_coords = 0
    failed_coords = 0

    for muni in cities_to_process:
        ibge_id = str(muni['id'])
        nome = muni['nome']

        try:
            estado = muni['microrregiao']['mesorregiao']['UF']['sigla']
        except (KeyError, TypeError):
            estado = "???"

        processed += 1

        # Get coordinates from malha
        lat, lon = None, None

        malha = fetch_malha(ibge_id)
        if malha:
            centroid = get_malha_centroid(malha)
            if centroid:
                lat = centroid['lat']
                lon = centroid['lon']
                success_coords += 1
            else:
                failed_coords += 1

        # Estimate population
        populacao = estimate_population(ibge_id, nome, estado)

        # Generate slugs
        slug_clickbus = normalize_for_slug(nome) + "-" + estado.lower()
        slug_buser = slug_clickbus
        slug_flixbus = normalize_slug(nome)

        aliases = [
            nome.lower(),
            normalize_slug(nome),
            f"{nome.lower()} {estado.lower()}",
            f"{normalize_slug(nome)}-{estado.lower()}",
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

        # Progress report
        if processed % 100 == 0:
            print(f"[Progress] {processed}/{len(cities_to_process)} processed ({success_coords} coords, {failed_coords} failed)")
            # Save intermediate
            with open(DATA_PATH, "w", encoding="utf-8") as f:
                json.dump(cities, f, ensure_ascii=False, indent=2)

        # Rate limiting
        time.sleep(0.1)

    # 13: o cache de malhas vai a disco UMA vez aqui no fim do refresh
    # (antes era um dump de ~47,5 s por município novo).
    if flush_malhas_cache():
        print(f"[Cache] {MALHAS_CACHE.name} atualizado ({len(_malhas_cache())} malhas)")

    # Final save
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(cities, f, ensure_ascii=False, indent=2)

    print(f"\n[Done] Total cities: {len(cities)}")
    print(f"  - Existing: {len(cities_already_done)}")
    print(f"  - New processed: {processed}")
    print(f"  - With coordinates: {sum(1 for c in cities if c.get('lat'))}")
    print(f"  - With population: {sum(1 for c in cities if c.get('population'))}")


if __name__ == "__main__":
    main()
