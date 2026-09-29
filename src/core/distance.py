"""Distance calculations and hub filtering for FindBus."""
import json
import math
import unicodedata
from pathlib import Path
from typing import List, Optional
from src.config import settings
from src.core.models import City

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
    proj_lon = math.degrees(proj_x)
    dlat_deg = math.degrees(dlat)
    dlon_deg = math.degrees(dlon)
    # Aproximação simples: 1 grau latitude ≈ 111 km
    # 1 grau longitude ≈ 111 * cos(lat) km
    mid_lat = math.radians((point.lat + proj_lat) / 2)
    dist_km = math.sqrt((dlat_deg * 111) ** 2 + (dlon_deg * 111 * math.cos(mid_lat)) ** 2)
    return dist_km


def filter_viable_hubs(
    origin: City,
    destination: City,
    all_cities: List[City],
    min_population: int = 60_000,
    max_radius_km: int = 200,
) -> List[City]:
    """
    Filtra cidades-hub viáveis com base em:
    1. População mínima (escalada por distância para rotas longas)
    2. Distância perpendicular à linha origem-destino
    3. Distância máxima do raio
    """
    direct_dist = haversine_distance(origin, destination)

    # Scale min_population for long-distance routes
    # For routes > 500km, require larger cities as hubs
    if direct_dist > 500:
        scaled_min_pop = max(min_population, int(direct_dist * 100))
    elif direct_dist > 200:
        scaled_min_pop = max(min_population, int(direct_dist * 50))
    else:
        scaled_min_pop = min_population

    deviation_factor = settings.rules.max_route_deviation_factor
    max_allowed_dist = direct_dist * deviation_factor

    viable_hubs = []
    for city in all_cities:
        # Skip origin and destination
        if city.ibge_id == origin.ibge_id or city.ibge_id == destination.ibge_id:
            continue

        # Population filter (use scaled value for long routes)
        if city.population and city.population < scaled_min_pop:
            continue

        # Calculate distances
        dist_from_origin = haversine_distance(origin, city)
        dist_to_destination = haversine_distance(city, destination)
        total_dist = dist_from_origin + dist_to_destination

        # Deviation check
        if total_dist > max_allowed_dist:
            continue

        # Perpendicular distance check
        perp_dist = perpendicular_distance(city, origin, destination)
        if perp_dist > max_radius_km:
            continue

        viable_hubs.append(city)

    # Sort by total distance (prefer closer hubs)
    viable_hubs.sort(key=lambda c: haversine_distance(origin, c) + haversine_distance(c, destination))
    return viable_hubs[:settings.rules.max_hub_results]


class CityRepository:
    def __init__(self):
        self.cities: List[City] = []
        self.hub_ids: set = set()
        self._load_cities()
        self._load_hub_ids()

    def _load_cities(self):
        try:
            with open(DATA_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.cities = [City(**city) for city in data]
            print(f"[CityRepo] Loaded {len(self.cities)} cities from {DATA_PATH}")
        except Exception as e:
            print(f"[CityRepo] Error loading cities: {e}")

    def _load_hub_ids(self):
        try:
            if HUBS_PATH.exists():
                with open(HUBS_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.hub_ids = set(data.get("hub_ids", []))
                print(f"[CityRepo] Loaded {len(self.hub_ids)} hub IDs")
        except Exception:
            pass

    def resolve(self, query: str) -> Optional[City]:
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

    def get_all_cities(self) -> List[City]:
        return self.cities

    def get_hub_cities(self) -> List[City]:
        """Returns major hub cities or cities with scrapable slugs for route combinations."""
        major_hubs = {
            'São Paulo', 'Campinas', 'Ribeirão Preto', 'Rio de Janeiro', 'Curitiba',
            'Belo Horizonte', 'São José dos Campos', 'Sorocaba', 'Londrina', 'Maringá',
            'Santos', 'Florianópolis', 'Porto Alegre', 'Uberlândia', 'Juiz de Fora',
            'Volta Redonda', 'Resende', 'Taubaté', 'Guarulhos', 'Barueri', 'Goiânia', 'Brasília'
        }
        filtered = [city for city in self.cities if city.name in major_hubs or (self.hub_ids and city.ibge_id in self.hub_ids)]
        return filtered if filtered else self.cities
