import time
import unittest
import pytest
from src.config import settings
from src.core.distance import (
    CityRepository,
    _get_city_grid,
    _grid_cells_intersecting,
    _normalize_string,
    bbox_contains,
    filter_viable_hubs,
    filter_viable_hubs_bounded,
    haversine_distance,
    perpendicular_distance,
    route_bbox,
    route_deviation_factor,
)
from src.core.models import City


def _legacy_full_scan(origin, destination, all_cities, min_population=60_000, max_radius_km=200):
    """Full-scan original (pré-BBOX), mantido como referência de benchmark e correção."""
    direct_dist = haversine_distance(origin, destination)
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
        if city.ibge_id == origin.ibge_id or city.ibge_id == destination.ibge_id:
            continue
        if city.population and city.population < scaled_min_pop:
            continue
        total_dist = haversine_distance(origin, city) + haversine_distance(city, destination)
        if total_dist > max_allowed_dist:
            continue
        if perpendicular_distance(city, origin, destination) > max_radius_km:
            continue
        viable_hubs.append(city)

    viable_hubs.sort(key=lambda c: haversine_distance(origin, c) + haversine_distance(c, destination))
    return viable_hubs[: settings.rules.max_hub_results]


class TestDistance(unittest.TestCase):
    def test_normalize_string(self):
        self.assertEqual(_normalize_string("Ribeirão Preto"), "ribeirao preto")
        self.assertEqual(_normalize_string("  SÃO PAULO  "), "sao paulo")
        self.assertEqual(_normalize_string("Goiânia"), "goiania")

    def test_city_repository_find_exact(self):
        repo = CityRepository()
        city = repo.resolve("Ribeirão Preto")
        self.assertIsNotNone(city)
        self.assertEqual(city.ibge_id, "3543402")
        self.assertEqual(city.state, "SP")

    def test_city_repository_find_case_and_accent_insensitive(self):
        repo = CityRepository()
        c1 = repo.resolve("ribeirao preto")
        c2 = repo.resolve("RIBEIRAO PRETO")
        c3 = repo.resolve("Sao Paulo")
        self.assertIsNotNone(c1)
        self.assertEqual(c1.name, "Ribeirão Preto")
        self.assertIsNotNone(c2)
        self.assertEqual(c2.name, "Ribeirão Preto")
        self.assertIsNotNone(c3)
        self.assertEqual(c3.name, "São Paulo")

    def test_city_repository_find_by_aliases(self):
        repo = CityRepository()
        rp = repo.resolve("Ribeirão Preto")
        sp = repo.resolve("São Paulo")
        ctba = repo.resolve("Curitiba")
        bh = repo.resolve("Belo Horizonte")
        self.assertIsNotNone(rp)
        self.assertEqual(rp.name, "Ribeirão Preto")
        self.assertIsNotNone(sp)
        self.assertEqual(sp.name, "São Paulo")
        self.assertIsNotNone(ctba)
        self.assertEqual(ctba.name, "Curitiba")
        self.assertIsNotNone(bh)
        self.assertEqual(bh.name, "Belo Horizonte")

    def test_city_repository_not_found(self):
        repo = CityRepository()
        city = repo.resolve("Cidade Inexistente Fake 123")
        self.assertIsNone(city)

    def test_haversine_distance(self):
        repo = CityRepository()
        rp = repo.resolve("Ribeirão Preto")
        sp = repo.resolve("São Paulo")
        curitiba = repo.resolve("Curitiba")
        dist_rp_sp = haversine_distance(rp, sp)
        dist_sp_curitiba = haversine_distance(sp, curitiba)
        dist_rp_curitiba = haversine_distance(rp, curitiba)
        # Ribeirão Preto -> SP é ~290 km em linha reta
        self.assertTrue(280 <= dist_rp_sp <= 320)
        # SP -> Curitiba é ~330 km em linha reta
        self.assertTrue(320 <= dist_sp_curitiba <= 360)
        # Ribeirão Preto -> Curitiba é ~510 km em linha reta
        self.assertTrue(490 <= dist_rp_curitiba <= 530)

    def test_perpendicular_distance_on_axis(self):
        """Cidades próximas ao eixo O-D devem ter distância perpendicular baixa."""
        repo = CityRepository()
        rp = repo.resolve("Ribeirão Preto")
        curitiba = repo.resolve("Curitiba")
        sp = repo.resolve("São Paulo")
        bh = repo.resolve("Belo Horizonte")
        campinas = repo.resolve("Campinas")
        # Campinas está próximo ao eixo RP->Curitiba (~130 km)
        perp_campinas = perpendicular_distance(campinas, rp, curitiba)
        self.assertTrue(perp_campinas < 200, f"Campinas perpendicular {perp_campinas:.1f} km deveria ser < 200 km")
        # SP está moderadamente fora do eixo (~205 km)
        perp_sp = perpendicular_distance(sp, rp, curitiba)
        self.assertTrue(perp_sp < 220, f"SP perpendicular {perp_sp:.1f} km deveria ser < 220 km")
        # BH está bem fora do eixo RP->Curitiba (~347 km)
        perp_bh = perpendicular_distance(bh, rp, curitiba)
        self.assertTrue(perp_bh > 200, f"BH perpendicular {perp_bh:.1f} km deveria ser > 200 km")

    def test_filter_viable_hubs_rp_to_curitiba(self):
        repo = CityRepository()
        rp = repo.resolve("Ribeirão Preto")
        curitiba = repo.resolve("Curitiba")
        all_cities = repo.get_all_cities()
        viable_hubs = filter_viable_hubs(rp, curitiba, all_cities)
        viable_names = [h.name for h in viable_hubs]
        # Deve retornar hubs viáveis (cidades próximas da rota direta)
        self.assertGreater(len(viable_hubs), 0, "Deve encontrar pelo menos 1 hub viável")
        self.assertLessEqual(len(viable_hubs), 4, "Deve retornar no máximo 4 hubs")
        # Belo Horizonte, Rio de Janeiro e Uberlândia devem ser descartadas por desvio excessivo
        self.assertNotIn("Belo Horizonte", viable_names)
        self.assertNotIn("Rio de Janeiro", viable_names)
        self.assertNotIn("Uberlândia", viable_names)

    def test_filter_viable_hubs_same_city_returns_empty(self):
        """Se origem e destino são a mesma cidade, retorna lista vazia."""
        repo = CityRepository()
        sp = repo.resolve("São Paulo")
        result = filter_viable_hubs(sp, sp, repo.get_all_cities())
        self.assertEqual(result, [])

    def test_filter_viable_hubs_max_4(self):
        """O filtro retorna no máximo 4 hubs."""
        repo = CityRepository()
        rp = repo.resolve("Ribeirão Preto")
        curitiba = repo.resolve("Curitiba")
        viable_hubs = filter_viable_hubs(rp, curitiba, repo.get_all_cities())
        self.assertTrue(len(viable_hubs) <= 4)

    def test_route_bbox_contains_endpoints(self):
        """O BBOX do corredor deve conter origem e destino (rota > 500 km)."""
        repo = CityRepository()
        rp = repo.resolve("Ribeirão Preto")
        curitiba = repo.resolve("Curitiba")
        bbox = route_bbox(rp, curitiba)
        self.assertTrue(bbox_contains(bbox, rp))
        self.assertTrue(bbox_contains(bbox, curitiba))
        # Ribo→Curitiba é ~510 km (> 500 km): a caixa precisa ser larga
        min_lat, min_lon, max_lat, max_lon = bbox
        self.assertGreater(max_lat - min_lat, 1.0)
        self.assertGreater(max_lon - min_lon, 1.0)

    def test_route_bbox_long_route_gt_500km(self):
        """Rota muito longa (> 1000 km): BBOX cobre os extremos e o meio do corredor."""
        repo = CityRepository()
        sp = repo.resolve("São Paulo")
        poa = repo.resolve("Porto Alegre")
        bbox = route_bbox(sp, poa)
        self.assertTrue(bbox_contains(bbox, sp))
        self.assertTrue(bbox_contains(bbox, poa))
        # Ponto no meio do corredor (interpolação) deve estar dentro
        mid = City(
            name="Mid",
            state="RS",
            lat=(sp.lat + poa.lat) / 2,
            lon=(sp.lon + poa.lon) / 2,
        )
        self.assertTrue(bbox_contains(bbox, mid))

    def test_bbox_contains_edge_points(self):
        """Ponto exatamente no limite do bbox está dentro; fora, não está."""
        repo = CityRepository()
        rp = repo.resolve("Ribeirão Preto")
        curitiba = repo.resolve("Curitiba")
        min_lat, min_lon, max_lat, max_lon = route_bbox(rp, curitiba)
        corner = City(name="Canto", state="SP", lat=min_lat, lon=min_lon)
        self.assertTrue(bbox_contains((min_lat, min_lon, max_lat, max_lon), corner))
        just_outside = City(name="Fora", state="SP", lat=min_lat - 0.5, lon=min_lon)
        self.assertFalse(bbox_contains((min_lat, min_lon, max_lat, max_lon), just_outside))

    def test_route_bbox_default_expansion_uses_settings(self):
        """Sem expansão explícita, usa settings.rules.max_hub_radius_km + margem do módulo."""
        from src.core.distance import _DEFAULT_BBOX_MARGIN_KM, _DEFAULT_KM_PER_DEG_LAT

        repo = CityRepository()
        sp = repo.resolve("São Paulo")
        curitiba = repo.resolve("Curitiba")
        min_lat, min_lon, max_lat, max_lon = route_bbox(sp, curitiba)
        pad_km = settings.rules.max_hub_radius_km + _DEFAULT_BBOX_MARGIN_KM
        expected_lat_pad = pad_km / _DEFAULT_KM_PER_DEG_LAT
        self.assertAlmostEqual(min_lat, min(sp.lat, curitiba.lat) - expected_lat_pad, places=3)
        self.assertAlmostEqual(max_lat, max(sp.lat, curitiba.lat) + expected_lat_pad, places=3)

    def test_bbox_prefilter_reduces_candidates(self):
        """O pré-filtro BBOX reduz as ~5.570 cidades para centenas de candidatas."""
        repo = CityRepository()
        rp = repo.resolve("Ribeirão Preto")
        curitiba = repo.resolve("Curitiba")
        all_cities = repo.get_all_cities()
        grid = _get_city_grid(all_cities)
        bbox = route_bbox(rp, curitiba)
        candidates = []
        for cell in _grid_cells_intersecting(bbox):
            candidates.extend(grid.get(cell, []))
        self.assertLess(len(candidates), len(all_cities) // 2)
        self.assertGreater(len(candidates), 0)

    def test_filter_viable_hubs_bounded_matches_legacy(self):
        """A versão bounded retorna exatamente a mesma lista do full-scan original."""
        repo = CityRepository()
        rp = repo.resolve("Ribeirão Preto")
        curitiba = repo.resolve("Curitiba")
        all_cities = repo.get_all_cities()
        bounded = filter_viable_hubs_bounded(rp, curitiba, all_cities)
        legacy = _legacy_full_scan(rp, curitiba, all_cities)
        self.assertEqual([c.ibge_id for c in bounded], [c.ibge_id for c in legacy])

    def test_filter_viable_hubs_sp_to_curitiba_plausible(self):
        """SP→Curitiba continua retornando hubs plausíveis (compat)."""
        repo = CityRepository()
        sp = repo.resolve("São Paulo")
        curitiba = repo.resolve("Curitiba")
        all_cities = repo.get_all_cities()
        hubs = filter_viable_hubs(sp, curitiba, all_cities)
        self.assertGreater(len(hubs), 0)
        self.assertLessEqual(len(hubs), settings.rules.max_hub_results)
        for hub in hubs:
            self.assertLessEqual(route_deviation_factor(sp, hub, curitiba), settings.rules.max_route_deviation_factor + 1e-9)
            self.assertLessEqual(perpendicular_distance(hub, sp, curitiba), 200)

    def test_filter_viable_hubs_bounded_same_city_empty(self):
        """Origem == destino: divisão por zero no desvio → nenhum hub."""
        repo = CityRepository()
        sp = repo.resolve("São Paulo")
        result = filter_viable_hubs_bounded(sp, sp, repo.get_all_cities())
        self.assertEqual(result, [])

    def test_city_grid_is_cached(self):
        """A grade coarse é cacheada por lista: mesma lista → mesmo objeto."""
        repo = CityRepository()
        all_cities = repo.get_all_cities()
        grid1 = _get_city_grid(all_cities)
        grid2 = _get_city_grid(all_cities)
        self.assertIs(grid1, grid2)
        distinct_cells = {(c.lat // 1, c.lon // 1) for c in all_cities}
        self.assertEqual(len(grid1), len(distinct_cells))

    def test_route_deviation_factor_values(self):
        """Retilíneo ≈ 1.0; desvio extremo >> factor; mesma cidade → inf."""
        import math

        o = City(name="O", state="SP", lat=-20.0, lon=-40.0)
        d = City(name="D", state="SP", lat=-20.0, lon=-30.0)
        on_axis = City(name="H", state="SP", lat=-20.0, lon=-35.0)
        off_axis = City(name="X", state="SP", lat=-40.0, lon=-35.0)
        self.assertAlmostEqual(route_deviation_factor(o, on_axis, d), 1.0, places=2)
        self.assertGreater(route_deviation_factor(o, off_axis, d), settings.rules.max_route_deviation_factor)
        self.assertTrue(math.isinf(route_deviation_factor(o, on_axis, o)))

    def test_benchmark_bounded_vs_legacy(self):
        """50 filtros SP→Curitiba: legacy (full-scan) vs bounded. Log de aceleração."""
        repo = CityRepository()
        sp = repo.resolve("São Paulo")
        curitiba = repo.resolve("Curitiba")
        all_cities = repo.get_all_cities()

        iterations = 50
        t0 = time.perf_counter()
        legacy_result = None
        for _ in range(iterations):
            legacy_result = _legacy_full_scan(sp, curitiba, all_cities)
        legacy_ms = (time.perf_counter() - t0) / iterations * 1000

        t0 = time.perf_counter()
        bounded_result = None
        for _ in range(iterations):
            bounded_result = filter_viable_hubs_bounded(sp, curitiba, all_cities)
        bounded_ms = (time.perf_counter() - t0) / iterations * 1000

        print(
            f"[bench] {len(all_cities)} cidades, {iterations} iterações SP->Curitiba: "
            f"legacy {legacy_ms:.2f} ms/filter -> bounded {bounded_ms:.2f} ms/filter "
            f"({legacy_ms / bounded_ms:.1f}x mais rápido)"
        )
        self.assertEqual(
            [c.ibge_id for c in bounded_result],
            [c.ibge_id for c in legacy_result],
        )


# ---------------------------------------------------------------------------
# P23: filtro de hubs lê min_population_for_hub da config (não do hardcode)
# ---------------------------------------------------------------------------

def test_filter_viable_hubs_uses_config_min_population_for_hub(monkeypatch):
    """Mudar settings.rules.min_population_for_hub muda o comportamento do filtro."""
    repo = CityRepository()
    rp = repo.resolve("Ribeirão Preto")
    curitiba = repo.resolve("Curitiba")
    all_cities = repo.get_all_cities()

    baseline = [c.ibge_id for c in filter_viable_hubs(rp, curitiba, all_cities)]
    assert len(baseline) > 0
    # O baseline carrega hubs com população real (80-150 mil) — abaixo de 1e9.
    assert any(c.population for c in filter_viable_hubs(rp, curitiba, all_cities))

    # População mínima absurda: nenhuma cidade com população real passa no filtro
    # (só restariam cidades com population nula, que o filtro não alcança).
    monkeypatch.setattr(settings.rules, "min_population_for_hub", 10**9)
    for hub in filter_viable_hubs(rp, curitiba, all_cities):
        assert hub.population is None or hub.population >= 10**9


# ---------------------------------------------------------------------------
# P27: CityRepository com arquivo inexistente/corrompido
# ---------------------------------------------------------------------------

def test_city_repository_missing_files_yield_empty_repository(monkeypatch, tmp_path):
    import src.core.distance as distance_module
    monkeypatch.setattr(distance_module, "DATA_PATH", tmp_path / "cidades_inexistentes.json")
    monkeypatch.setattr(distance_module, "HUBS_PATH", tmp_path / "hubs_inexistentes.json")
    repo = CityRepository()
    assert repo.cities == []
    assert repo.hub_ids == set()


def test_city_repository_corrupted_cities_file_raises(monkeypatch, tmp_path):
    import src.core.distance as distance_module
    cities_file = tmp_path / "cidades.json"
    cities_file.write_text("{json corrompido", encoding="utf-8")
    monkeypatch.setattr(distance_module, "DATA_PATH", cities_file)
    monkeypatch.setattr(distance_module, "HUBS_PATH", tmp_path / "hubs_inexistentes.json")
    with pytest.raises(RuntimeError, match="cidades corrompido"):
        CityRepository()


def test_city_repository_corrupted_hubs_file_raises(monkeypatch, tmp_path):
    import src.core.distance as distance_module
    cities_file = tmp_path / "cidades.json"
    cities_file.write_text("[]", encoding="utf-8")
    hubs_file = tmp_path / "hubs.json"
    hubs_file.write_text("{hubs corrompidos", encoding="utf-8")
    monkeypatch.setattr(distance_module, "DATA_PATH", cities_file)
    monkeypatch.setattr(distance_module, "HUBS_PATH", hubs_file)
    with pytest.raises(RuntimeError, match="hubs corrompido"):
        CityRepository()


if __name__ == "__main__":
    unittest.main()
