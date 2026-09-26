import unittest
from src.core.distance import CityRepository, _normalize_string, haversine_distance, filter_viable_hubs, perpendicular_distance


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


if __name__ == "__main__":
    unittest.main()
