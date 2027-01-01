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
        """O pré-filtro BBOX reduz as ~5.500 cidades para centenas de candidatas."""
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
# Q11/BUG-3: dataset sem duplicados exatos (nome, UF)
# ---------------------------------------------------------------------------

def test_cities_dataset_has_no_duplicate_name_state_pairs():
    """Após dedup (scripts/dedup_cities.py): 0 pares exatos (nome, UF) no JSON."""
    import json

    from src.core.distance import DATA_PATH

    records = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    seen: set[tuple[str, str]] = set()
    duplicates: list[tuple[str, str]] = []
    for record in records:
        key = (str(record["name"]).strip().lower(), str(record["state"]).strip().upper())
        if key in seen:
            duplicates.append(key)
        seen.add(key)
    assert not duplicates, f"Duplicados exatos (nome, UF) no dataset: {duplicates}"


def test_dedup_cities_keeps_population_filled_and_is_idempotent():
    """scripts/dedup_cities: mantém a linha com population, nunca dedup por nome só."""
    from scripts.dedup_cities import dedup_cities

    records = [
        {"name": "Santos", "state": "SP", "population": 433968, "ibge_id": "3547809"},
        {"name": "Santos", "state": "SP", "population": None, "ibge_id": "3548500"},
        {"name": "santos", "state": "SP", "population": None, "ibge_id": "3555555"},
        {"name": "São José", "state": "SC", "population": 100000, "ibge_id": "4218507"},
        {"name": "São José", "state": "SP", "population": 200000, "ibge_id": "3548907"},
    ]
    kept, removed = dedup_cities(records)
    # Grupos SP: ganha a de population 433968; "São José" (SC e SP) é legítimo — ninguém sai
    assert [r["ibge_id"] for r in kept] == ["3547809", "4218507", "3548907"]
    assert [r["ibge_id"] for r in removed] == ["3548500", "3555555"]
    # Idempotência: reexecutar sobre o resultado não remove mais nada
    re_kept, re_removed = dedup_cities(kept)
    assert re_removed == []
    assert re_kept == kept


# ---------------------------------------------------------------------------
# Q12/PF-4: resolve() via índice O(1) — prova estrutural (não por tempo)
# ---------------------------------------------------------------------------

def test_resolve_does_not_scan_cities_list():
    """resolve() é lookup de dict: esvaziar self.cities não afeta o resultado."""
    repo = CityRepository()
    assert len(repo.cities) > 0
    sp = repo.resolve("São Paulo")
    assert sp is not None
    repo.cities.clear()
    # Se resolve ainda funciona após esvaziar a lista, ele não a escaneia
    assert repo.resolve("São Paulo") is sp
    assert repo.resolve("Ribeirão Preto") is not None
    assert repo.resolve("Cidade Inexistente Fake 123") is None


def test_resolve_indexes_cover_name_state_and_alias_levels():
    """O índice cobre os 3 níveis do scan antigo: nome, nome+UF e alias."""
    repo = CityRepository()
    # Nível 1: todo nome carregado (forma lower) resolve
    for name in {c.name.lower() for c in repo.cities}:
        assert repo.resolve(name) is not None, name
    # Nível 2: "nome uf" (sem acento)
    assert repo.resolve("sao paulo sp") is not None
    assert repo.resolve("Ribeirão Preto SP") is not None
    # Nível 3: alias de pelo menos uma cidade
    aliased = [c for c in repo.cities if c.aliases]
    assert aliased, "dataset deveria ter cidades com aliases"
    assert repo.resolve(aliased[0].aliases[0]) is not None


def test_resolve_missing_city_is_fast_loose_benchmark():
    """Benchmark solto (print sem assert): inexistente via índice, sem varredura."""
    repo = CityRepository()
    iterations = 200
    t0 = time.perf_counter()
    for _ in range(iterations):
        repo.resolve("Cidade Inexistente XYZ 123")
    ms = (time.perf_counter() - t0) / iterations * 1000
    print(f"[bench] resolve(cidade inexistente): {ms:.4f} ms/call (índice O(1))")


# ---------------------------------------------------------------------------
# Q12/PF-5: search() — substring/alias/fuzzy curto, memoizado por (query, limit)
# ---------------------------------------------------------------------------

def test_search_substring_top_result_is_exact_city():
    repo = CityRepository()
    results = repo.search("curitiba")
    assert results, "busca por 'curitiba' deve retornar resultados"
    top_city, top_score, top_method = results[0]
    assert top_city.name == "Curitiba"
    assert top_city.state == "PR"
    assert top_method == "substring"
    assert len(results) <= 8


def test_search_typo_still_finds_close_city_via_fuzzy():
    repo = CityRepository()
    results = repo.search("sao paualo")
    names = [c.name for c, _, _ in results]
    assert "São Paulo" in names, f"typo 'sao paualo' deveria achar São Paulo: {names}"


def test_search_unaccented_query_finds_sao_paulo():
    """'sao paulo' (sem acento, BE-6): casa por alias 'sao paulo' (ou fuzzy)."""
    repo = CityRepository()
    results = repo.search("sao paulo")
    assert results, "busca por 'sao paulo' deve retornar resultados"
    assert results[0][0].name == "São Paulo"


def test_search_short_query_is_bounded():
    repo = CityRepository()
    results = repo.search("a")
    assert len(results) <= 8


def test_search_is_memoized_per_query_and_limit():
    repo = CityRepository()
    first = repo.search("hortolandia")
    assert ("hortolandia", 8) in repo._search_cache
    assert repo.search("hortolandia") == first
    # Limite diferente gera chave de cache diferente
    assert len(repo.search("hortolandia", limit=3)) <= 3
    assert ("hortolandia", 3) in repo._search_cache


def test_search_blank_query_returns_empty():
    repo = CityRepository()
    assert repo.search("   ") == []


def test_search_cache_is_bounded():
    """Cache de busca não cresce sem teto: excede _SEARCH_CACHE_MAX e evicta a mais antiga."""
    import src.core.distance as distance_module

    repo = CityRepository()
    repo._search_cache.clear()
    for i in range(distance_module._SEARCH_CACHE_MAX + 5):
        repo.search(f"cidade teste {i}")
    assert len(repo._search_cache) <= distance_module._SEARCH_CACHE_MAX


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
    # O baseline carrega hubs com população real — abaixo de 1e9.
    assert any(c.population for c in filter_viable_hubs(rp, curitiba, all_cities))
    # Nenhuma cidade do dataset tem population nula (CORE-P2: as 7 hubs que
    # tinham a chave ausente foram preenchidas com Censo 2022) — o filtro
    # alcança TODAS as cidades.
    assert all(c.population for c in all_cities)

    # População mínima absurda: nenhuma cidade passa (antes, as de population
    # nula escapavam do filtro; hoje não há nenhuma).
    monkeypatch.setattr(settings.rules, "min_population_for_hub", 10**9)
    assert filter_viable_hubs(rp, curitiba, all_cities) == []


# ---------------------------------------------------------------------------
# HUBS-1: filtro de hubs deriva raio e BBOX de settings.rules.max_hub_radius_km
# ---------------------------------------------------------------------------


def test_filter_viable_hubs_bounded_derives_radius_from_config(monkeypatch):
    """HUBS-1: sem ``max_radius_km`` explícito, o raio (filtro perpendicular)
    E a expansão do BBOX derivam de ``settings.rules.max_hub_radius_km`` —
    mudar a config muda os dois juntos (moldado no monkeypatch do
    min_population_for_hub acima). O default do yaml (200) mantém o
    comportamento de sempre."""
    import src.core.distance as distance_module

    repo = CityRepository()
    rp = repo.resolve("Ribeirão Preto")
    curitiba = repo.resolve("Curitiba")
    all_cities = repo.get_all_cities()

    # Espiona o route_bbox p/ provar que o BBOX recebe o MESMO valor do raio.
    bbox_expansions: list = []
    real_route_bbox = distance_module.route_bbox

    def spy_route_bbox(origin, destination, expansion_km=None):
        bbox_expansions.append(expansion_km)
        return real_route_bbox(origin, destination, expansion_km)

    monkeypatch.setattr(distance_module, "route_bbox", spy_route_bbox)

    # config 200: sem raio explícito → 200 chega no BBOX e sai igual à
    # chamada com raio explícito 200 (o default antigo era o literal 200).
    monkeypatch.setattr(settings.rules, "max_hub_radius_km", 200)
    bbox_expansions.clear()
    hubs_default = filter_viable_hubs_bounded(rp, curitiba, all_cities)
    assert bbox_expansions == [200]
    bbox_expansions.clear()
    hubs_explicit_200 = filter_viable_hubs_bounded(rp, curitiba, all_cities, max_radius_km=200)
    assert [c.ibge_id for c in hubs_default] == [c.ibge_id for c in hubs_explicit_200]

    # config 500: o yaml muda BBOX E raio juntos — a expansão do BBOX segue a
    # config (antes era o literal 200 no filtro + literal 200 no BBOX, e
    # max_hub_radius_km era no-op).
    monkeypatch.setattr(settings.rules, "max_hub_radius_km", 500)
    hubs_wide = filter_viable_hubs_bounded(rp, curitiba, all_cities)
    assert bbox_expansions[-1] == 500
    # raio efetivo 500 ⊇ raio 200: tudo que passa no 200 passa no 500.
    tight_ids = {c.ibge_id for c in hubs_explicit_200}
    wide_ids = {c.ibge_id for c in hubs_wide}
    assert tight_ids <= wide_ids
    # e a chamada explícita continua sem ser afetada pela config:
    monkeypatch.setattr(settings.rules, "max_hub_radius_km", 500)
    assert filter_viable_hubs_bounded(rp, curitiba, all_cities, max_radius_km=200) == hubs_explicit_200


def test_filter_viable_hubs_default_radius_follows_config(monkeypatch):
    """HUBS-1: o backend chama `filter_viable_hubs` SEM raio — o caminho
    inteiro (wrapper → bounded → BBOX) deriva o valor da config; o literal
    200 saiu do caminho de produção."""
    import src.core.distance as distance_module

    repo = CityRepository()
    rp = repo.resolve("Ribeirão Preto")
    curitiba = repo.resolve("Curitiba")
    all_cities = repo.get_all_cities()

    bbox_expansions: list = []
    real_route_bbox = distance_module.route_bbox

    def spy_route_bbox(origin, destination, expansion_km=None):
        bbox_expansions.append(expansion_km)
        return real_route_bbox(origin, destination, expansion_km)

    monkeypatch.setattr(distance_module, "route_bbox", spy_route_bbox)
    monkeypatch.setattr(settings.rules, "max_hub_radius_km", 321)
    filter_viable_hubs(rp, curitiba, all_cities)
    assert bbox_expansions == [321]  # BBOX e raio seguem a config, juntos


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


# ---------------------------------------------------------------------------
# DS-1: sanidade dos códigos IBGE no dataset
#
# "São Sebastião" SP estava registrada com o código 3551603, que é
# oficialmente Serra Negra SP. Código oficial de São Sebastião SP = 3550704
# (verificado na API IBGE v1: /localidades/municipios/3550704 e /3551603).
# População ajustada para 81.595 — Censo 2022, fonte: pt.wikipedia,
# "Lista de municípios de São Paulo por população (2022)" (linha 92º,
# 81.595) e infobox da página São Sebastião (Censo 2022/IBGE).
# ---------------------------------------------------------------------------

def test_ds1_sao_sebastiao_sp_uses_official_ibge_code_3550704():
    repo = CityRepository()
    sao_sebastiao = [c for c in repo.cities if c.name == "São Sebastião" and c.state == "SP"]
    assert len(sao_sebastiao) == 1
    assert sao_sebastiao[0].ibge_id == "3550704"
    assert sao_sebastiao[0].population == 81595  # Censo 2022 (pt-wiki/IBGE)
    # 3551603 é Serra Negra SP; como não há entrada "Serra Negra" no dataset,
    # o código não pode permanecer vinculado a outra cidade.
    assert "3551603" not in {c.ibge_id for c in repo.cities}


def test_ds1_dataset_has_no_duplicate_name_state_pairs():
    seen: set[tuple[str, str]] = set()
    duplicates: set[tuple[str, str]] = set()
    for city in CityRepository().cities:
        key = (_normalize_string(city.name), city.state.upper())
        if key in seen:
            duplicates.add(key)
        seen.add(key)
    assert not duplicates, f"Cidades duplicadas (nome, UF): {sorted(duplicates)}"


def test_ds1_dataset_has_no_null_populations():
    """Guarda da onda anterior: toda cidade do dataset tem population preenchida."""
    nulls = [c.ibge_id for c in CityRepository().cities if c.population is None]
    assert not nulls, f"Cidades com population nula: {nulls}"


if __name__ == "__main__":
    unittest.main()
