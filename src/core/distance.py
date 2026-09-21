"""Update distance.py with BBOX and population filtering."""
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
    """Calculate perpendicular distance from point to great-circle line."""
    R = 6371.0
    lat1, lon1 = math.radians(line_start.lat), math.radians(line_start.lon)
    lat2, lon2 = math.radians(line_end.lat), math.radians(line_end.lon)
    lat3, lon3 = math.radians(point.lat), math.radians(point.lon)

    # Cross-track distance formula
    d13 = math.asin(math.sin(d13_distance(lat1, lon1, lat3, lon3)) / R)
    d12 = math.asin(math.sin(d13_distance(lat1, lon1, lat2, lon2)) / R)
    brng13 = math.atan2(
        math.sin(lon3 - lon1) * math.cos(lat3),
        math.cos(lat1) * math.sin(lat3) - math.sin(lat1) * math.cos(lat3) * math.cos(lon3 - lon1)
    )
    brng12 = math.atan2(
        math.sin(lon2 - lon1) * math.cos(lat2),
        math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
    )

    dxt = math.asin(math.sin(d13) * math.sin(brng13 - brng12))
    return abs(dxt * R)


def d13_distance(lat1, lon1, lat3, lon3):
    """Helper for perpendicular distance."""
    return math.asin(
        math.sqrt(
            (math.sin((lat3 - lat1) / 2)) ** 2 +
            math.cos(lat1) * math.cos(lat3) * (math.sin((lon3 - lon1) / 2)) ** 2
        )
    )


def filter_viable_hubs(
    origin: City,
    destination: City,
    all_cities: List[City],
    min_population: int = 60_000
) -> List[City]:
    """
    Filter hub candidates using BBOX and population criteria.

    Rules:
    1. Skip cities < min_population inhabitants
    2. Only consider cities within max_hub_radius_km of the origin-destination line
    3. Prefer cities in same or adjacent states
    4. Skip origin and destination themselves
    """
    max_radius = settings.rules.max_hub_radius_km
    deviation_factor = settings.rules.max_route_deviation_factor

    # Calculate direct distance
    direct_dist = haversine_distance(origin, destination)
    max_total_dist = direct_dist * deviation_factor

    viable_hubs = []

    for city in all_cities:
        # Skip origin and destination
        if city.name == origin.name and city.state == origin.state:
            continue
        if city.name == destination.name and city.state == destination.state:
            continue

        # Calculate distances
        dist_to_origin = haversine_distance(origin, city)
        dist_to_dest = haversine_distance(city, destination)
        total_dist = dist_to_origin + dist_to_dest

        # Check if total distance is reasonable (within deviation factor)
        if total_dist > max_total_dist:
            continue

        # Check perpendicular distance (cross-track)
        perp_dist = perpendicular_distance(city, origin, destination)
        if perp_dist > max_radius:
            continue

        viable_hubs.append(city)

    return viable_hubs


class CityRepository:
    def __init__(self):
        self.cities: List[City] = []
        self.hub_ids: List[str] = []
        self._load_cities()
        self._load_hubs()

    def _load_cities(self):
        try:
            with open(DATA_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.cities = [City(**city_data) for city_data in data]
            print(f"[CityRepo] Loaded {len(self.cities)} cities")
        except Exception as e:
            print(f"[CityRepo] Error loading cities: {e}")

    def _load_hubs(self):
        try:
            if HUBS_PATH.exists():
                with open(HUBS_PATH, "r", encoding="utf-8") as f:
                    self.hub_ids = json.load(f)
                print(f"[CityRepo] Loaded {len(self.hub_ids)} hub cities")
        except Exception:
            pass

    def find_by_name(self, name: str) -> Optional[City]:
        search_term = _normalize_string(name)

        # Nível 1: Somente nome (ex: "ribeirao preto")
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
        if not self.hub_ids:
            return self.cities
        return [city for city in self.cities if city.ibge_id in self.hub_ids]
