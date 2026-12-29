"""Distance calculations and hub filtering for FindBus."""
import json
import logging
import math
import unicodedata
from pathlib import Path
from src.config import settings
from src.core.models import City

log = logging.getLogger(__name__)

DATA_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "cidades_brazil.json"
HUBS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "hubs_coordenadas.json"


def _normalize_string(text: str) -> str:
    text = text.lower().strip()
    return "".join(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c) != "Mn"
    )


def haversine_distance(city1: City, city2: City) -> float:
    R = 6371.0  # Raio médio da Terra em km
    lat1, lon1 = math.radians(city1.lat), math.radians(city1.lon)
    lat2, lon2 = math.radians(city2.lat), math.radians(city2.lon)

    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    return R * c


def perpendicular_distance(point: City, line_start: City, line_end: City) -> float:
    """Calcula a distância perpendicular de um ponto a uma linha definida por dois pontos."""
    x1, y1 = math.radians(line_start.lat), math.radians(line_start.lon)
    x2, y2 = math.radians(line_end.lat), math.radians(line_end.lon)
    x3, y3 = math.radians(point.lat), math.radians(point.lon)

    # Projeção do ponto na linha
    dx = x2 - x1
    dy = y2 - y1

    if dx == 0 and dy == 0:
        return haversine_distance(point, line_start)

    t = max(0, min(1, ((x3 - x1) * dx + (y3 - y1) * dy) / (dx * dx + dy * dy)))

    proj_x = x1 + t * dx
    proj_y = y1 + t * dy

    # Distância do ponto à projeção (usando latitude/longitude diretamente)
    dlat = y3 - proj_y
    dlon = x3 - proj_x
    # Converter volta para graus e calcular distância aproximada
    proj_lat = math.degrees(proj_y)
    dlat_deg = math.degrees(dlat)
    dlon_deg = math.degrees(dlon)
    # Aproximação simples: 1 grau latitude ≈ 111 km
    # 1 grau longitude ≈ 111 * cos(lat) km
    mid_lat = math.radians((point.lat + proj_lat) / 2)
    dist_km = math.sqrt((dlat_deg * 111) ** 2 + (dlon_deg * 111 * math.cos(mid_lat)) ** 2)
    return dist_km


# ---------------------------------------------------------------------------
# Pré-filtro geográfico por BBOX (grade coarse cacheada) + filtro de hubs
# ---------------------------------------------------------------------------
_DEFAULT_KM_PER_DEG_LAT: float = 111.0  # 1° de latitude ≈ 111 km
_DEFAULT_BBOX_MARGIN_KM: float = 25.0  # folga p/ o BBOX ser superconjunto seguro (discrepância métrica haversine/equirectangular)
_DEFAULT_GRID_CELL_DEG: int = 1  # célula da grade coarse (1° x 1°)
_MAX_CACHED_GRIDS: int = 8  # limite do cache de grades

# id(all_cities) -> (all_cities, len, grid). A referência forte à lista impede
# que o id seja reutilizado por outra lista enquanto a entrada estiver viva.
_city_grid_cache: dict[int, tuple[list[City], int, dict[tuple[int, int], list[City]]]] = {}


def route_deviation_factor(
    origin: City, hub: City, destination: City, direct_dist: float | None = None
) -> float:
    """Fator de desvio de rota: (dist(o,h) + dist(h,d)) / dist(o,d).

    Corredor retilíneo → ~1.0; hub fora do eixo → cresce.
    Origem/destino idênticos (dist = 0) → float('inf') (guard contra divisão por zero).
    `direct_dist` permite reusar o valor já computado pelo chamador (ex.: o filtro de hubs).
    """
    if direct_dist is None:
        direct_dist = haversine_distance(origin, destination)
    if direct_dist <= 0:
        return float("inf")
    return (haversine_distance(origin, hub) + haversine_distance(hub, destination)) / direct_dist


def bbox_contains(bbox: tuple[float, float, float, float], city: City) -> bool:
    """Teste de ponto em retângulo (min_lat, min_lon, max_lat, max_lon)."""
    min_lat, min_lon, max_lat, max_lon = bbox
    return min_lat <= city.lat <= max_lat and min_lon <= city.lon <= max_lon


def route_bbox(
    origin: City, destination: City, expansion_km: float | None = None
) -> tuple[float, float, float, float]:
    """Bounding box do corredor origem→destino: (min_lat, min_lon, max_lat, max_lon).

    Aproximação equirectangular: expande o retângulo dos dois pontos pelos lados
    em `expansion_km` (padrão: settings.rules.max_hub_radius_km) + margem numérica.
    Longitude usa 1° ≈ 111 * cos(lat), com lat de referência = máx |lat| do
    corredor (pior caso → caixa garantida como superconjunto).
    """
    if expansion_km is None:
        expansion_km = settings.rules.max_hub_radius_km
    pad_km = expansion_km + _DEFAULT_BBOX_MARGIN_KM
    pad_lat = pad_km / _DEFAULT_KM_PER_DEG_LAT
    min_lat = min(origin.lat, destination.lat) - pad_lat
    max_lat = max(origin.lat, destination.lat) + pad_lat
    ref_lat = min(max(abs(origin.lat), abs(destination.lat)), 90.0)
    km_per_deg_lon = max(_DEFAULT_KM_PER_DEG_LAT * math.cos(math.radians(ref_lat)), 1.0)
    pad_lon = pad_km / km_per_deg_lon
    min_lon = min(origin.lon, destination.lon) - pad_lon
    max_lon = max(origin.lon, destination.lon) + pad_lon
    return (min_lat, min_lon, max_lat, max_lon)


def _get_city_grid(all_cities: list[City]) -> dict[tuple[int, int], list[City]]:
    """Grade coarse (células de _DEFAULT_GRID_CELL_DEG) pré-computada e cacheada.

    Chaveada por id(lista) com a lista referenciada no cache: enquanto a entrada
    existe, o id não pode colidir com outra lista. Lista mutada (mudou o len)
    ou desconhecida → reindexa.
    """
    key = id(all_cities)
    entry = _city_grid_cache.get(key)
    if entry is not None and entry[0] is all_cities and entry[1] == len(all_cities):
        return entry[2]
    grid: dict[tuple[int, int], list[City]] = {}
    cell_deg = _DEFAULT_GRID_CELL_DEG
    for city in all_cities:
        cell = (int(math.floor(city.lat / cell_deg)), int(math.floor(city.lon / cell_deg)))
        grid.setdefault(cell, []).append(city)
    _city_grid_cache[key] = (all_cities, len(all_cities), grid)
    while len(_city_grid_cache) > _MAX_CACHED_GRIDS:
        _city_grid_cache.pop(next(iter(_city_grid_cache)))
    return grid


def _grid_cells_intersecting(bbox: tuple[float, float, float, float]) -> list[tuple[int, int]]:
    """Células da grade coarse cujo quadrado cruza o bbox."""
    min_lat, min_lon, max_lat, max_lon = bbox
    cell_deg = _DEFAULT_GRID_CELL_DEG
    rows = range(int(math.floor(min_lat / cell_deg)), int(math.floor(max_lat / cell_deg)) + 1)
    cols = range(int(math.floor(min_lon / cell_deg)), int(math.floor(max_lon / cell_deg)) + 1)
    return [(row, col) for row in rows for col in cols]


def _filter_hubs(
    origin: City,
    destination: City,
    candidates: list[City],
    min_population: int,
    max_radius_km: int,
) -> list[City]:
    """Lógica exata do filtro de hubs sobre uma lista de candidatas.

    Regras: população mínima (escalada p/ rotas longas), desvio de rota
    (route_deviation_factor <= settings.rules.max_route_deviation_factor) e
    distância perpendicular ao corredor <= max_radius_km.
    Ordena por distância total e trunca em settings.rules.max_hub_results.
    """
    direct_dist = haversine_distance(origin, destination)

    # Escala a população mínima para rotas longas
    if direct_dist > 500:
        scaled_min_pop = max(min_population, int(direct_dist * 100))
    elif direct_dist > 200:
        scaled_min_pop = max(min_population, int(direct_dist * 50))
    else:
        scaled_min_pop = min_population

    deviation_factor = settings.rules.max_route_deviation_factor
    viable_hubs: list[City] = []
    for city in candidates:
        # Pula origem e destino
        if city.ibge_id == origin.ibge_id or city.ibge_id == destination.ibge_id:
            continue

        # Filtro de população (valor escalado para rotas longas)
        if city.population and city.population < scaled_min_pop:
            continue

        # Desvio de rota (passa a distância direta pré-computada p/ não
        # recalcá-la a cada cidade; origem == destino → inf → descartada)
        if route_deviation_factor(origin, city, destination, direct_dist) > deviation_factor:
            continue

        # Distância perpendicular
        if perpendicular_distance(city, origin, destination) > max_radius_km:
            continue

        viable_hubs.append(city)

    # Ordena por distância total (hubs mais próximos primeiro)
    viable_hubs.sort(key=lambda c: haversine_distance(origin, c) + haversine_distance(c, destination))
    return viable_hubs[: settings.rules.max_hub_results]


def filter_viable_hubs_bounded(
    origin: City,
    destination: City,
    all_cities: list[City],
    min_population: int | None = None,
    max_radius_km: int = 200,
) -> list[City]:
    """Filtro de hubs com pré-filtro BBOX: 5.570 cidades → centenas de candidatas.

    Recupera da grade coarse cacheada só as cidades dentro do corredor
    origem→destino expandido (route_bbox) e aplica a mesma lógica exata de hoje.
    `min_population=None` usa settings.rules.min_population_for_hub.
    """
    if min_population is None:
        min_population = settings.rules.min_population_for_hub
    grid = _get_city_grid(all_cities)
    bbox = route_bbox(origin, destination, expansion_km=max_radius_km)
    candidates: list[City] = []
    for cell in _grid_cells_intersecting(bbox):
        bucket = grid.get(cell)
        if bucket:
            candidates.extend(bucket)
    return _filter_hubs(origin, destination, candidates, min_population, max_radius_km)


def filter_viable_hubs(
    origin: City,
    destination: City,
    all_cities: list[City],
    min_population: int | None = None,
    max_radius_km: int = 200,
) -> list[City]:
    """
    Filtra cidades-hub viáveis com base em:
    1. População mínima (escalada por distância para rotas longas;
       `min_population=None` usa settings.rules.min_population_for_hub)
    2. Distância perpendicular à linha origem-destino
    3. Distância máxima do raio

    Compat: delega para a versão com pré-filtro BBOX (mesma saída, mais rápido).
    """
    return filter_viable_hubs_bounded(origin, destination, all_cities, min_population, max_radius_km)


class CityRepository:
    def __init__(self):
        self.cities: list[City] = []
        self.hub_ids: set = set()
        self._load_cities()
        self._load_hub_ids()

    def _load_cities(self):
        """Carrega data/cidades_brazil.json.

        Arquivo inexistente → aviso + lista vazia (repositório não quebra).
        JSON corrompido → raise explícito: o repositório não pode operar cego.
        """
        if not DATA_PATH.exists():
            log.warning("Arquivo de cidades não encontrado em %s — repositório segue vazio.", DATA_PATH)
            return
        try:
            with open(DATA_PATH, encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"Arquivo de cidades corrompido (JSON inválido) em {DATA_PATH}: {e}") from e
        self.cities = [City(**city) for city in data]
        log.info("CityRepository: %d cidades carregadas de %s", len(self.cities), DATA_PATH)

    def _load_hub_ids(self):
        """Carrega config/hubs_coordenadas.json (opcional; inexistente → aviso).

        O arquivo pode ser um objeto {"hub_ids": [...]} ou a lista atual de
        hubs (cada registro com "ibge_id"). JSON corrompido → raise explícito.
        """
        if not HUBS_PATH.exists():
            log.warning("Arquivo de hubs não encontrado em %s — seguindo sem hubs extraídos.", HUBS_PATH)
            return
        try:
            with open(HUBS_PATH, encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"Arquivo de hubs corrompido (JSON inválido) em {HUBS_PATH}: {e}") from e
        if isinstance(data, dict):
            ids = data.get("hub_ids", [])
        elif isinstance(data, list):
            ids = [entry.get("ibge_id") for entry in data if isinstance(entry, dict)]
        else:
            raise RuntimeError(
                f"Formato inesperado em {HUBS_PATH}: esperado objeto com 'hub_ids' ou lista de hubs."
            )
        self.hub_ids = {i for i in ids if i is not None}
        log.info("CityRepository: %d hub IDs carregados de %s", len(self.hub_ids), HUBS_PATH)

    def resolve(self, query: str) -> City | None:
        search_term = _normalize_string(query)

        # Nível 1: Busca direta pelo nome
        for city in self.cities:
            if _normalize_string(city.name) == search_term:
                return city

        # Nível 2: Nome + Estado (ex: "ribeirao preto sp")
        for city in self.cities:
            name_state = _normalize_string(f"{city.name} {city.state}")
            if name_state == search_term:
                return city

        # Nível 3: Aliases e apelidos
        for city in self.cities:
            if any(_normalize_string(alias) == search_term for alias in city.aliases):
                return city

        return None

    def get_all_cities(self) -> list[City]:
        return self.cities

    def get_hub_cities(self) -> list[City]:
        """Returns major hub cities or cities with scrapable slugs for route combinations."""
        major_hubs = {
            'São Paulo', 'Campinas', 'Ribeirão Preto', 'Rio de Janeiro', 'Curitiba',
            'Belo Horizonte', 'São José dos Campos', 'Sorocaba', 'Londrina', 'Maringá',
            'Santos', 'Florianópolis', 'Porto Alegre', 'Uberlândia', 'Juiz de Fora',
            'Volta Redonda', 'Resende', 'Taubaté', 'Guarulhos', 'Barueri', 'Goiânia', 'Brasília'
        }
        filtered = [city for city in self.cities if city.name in major_hubs or (self.hub_ids and city.ibge_id in self.hub_ids)]
        return filtered if filtered else self.cities
