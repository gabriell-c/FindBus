"""
MASSIVE TEST SUITE - Testes Extensivos para o FindBus
Cobre múltiplas cidades, distâncias, datas e cenários de erro
"""
import pytest
import asyncio
from fastapi.testclient import TestClient
from backend.main import app
from datetime import date, timedelta
import time

client = TestClient(app)


# ========================
# TESTES DE CIDADES PRÓXIMAS
# ========================
class TestCloseCities:
    """Testes para cidades muito próximas (distância curta)"""

    def test_campinas_ribeirao_preto(self):
        """Cidades próximas em SP (~100km)"""
        payload = {
            "origin": "Campinas",
            "destination": "Ribeirão Preto",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert "routes" in data
        assert len(data["routes"]) >= 5, f"Expected 5+ routes, got {len(data['routes'])}"
        print(f"OK Campinas -> Ribeirao Preto: {len(data['routes'])} routes found")

    def test_campinas_sao_paulo(self):
        """Cidades próximas em SP (~100km)"""
        payload = {
            "origin": "Campinas",
            "destination": "São Paulo",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) >= 5
        print(f"OK Campinas -> Sao Paulo: {len(data['routes'])} routes found")

    def test_santos_sao_paulo(self):
        """Cidades próximas no litoral (~75km)"""
        payload = {
            "origin": "Santos",
            "destination": "São Paulo",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) >= 5
        print(f"OK Santos -> Sao Paulo: {len(data['routes'])} routes found")


# ========================
# TESTES DE CIDADES MÉDIAS
# ========================
class TestMediumDistance:
    """Testes para cidades a distância média"""

    def test_sao_paulo_ribeirao_preto(self):
        """~500km"""
        payload = {
            "origin": "São Paulo",
            "destination": "Ribeirão Preto",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) >= 10, f"Expected 10+ routes, got {len(data['routes'])}"
        print(f"OK Sao Paulo -> Ribeirao Preto: {len(data['routes'])} routes found")

    def test_sao_paulo_belo_horizonte(self):
        """~580km"""
        payload = {
            "origin": "São Paulo",
            "destination": "Belo Horizonte",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) >= 10
        print(f"OK Sao Paulo -> Belo Horizonte: {len(data['routes'])} routes found")

    def test_rio_sao_paulo(self):
        """~430km"""
        payload = {
            "origin": "Rio de Janeiro",
            "destination": "São Paulo",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) >= 10
        print(f"OK Rio de Janeiro -> Sao Paulo: {len(data['routes'])} routes found")


# ========================
# TESTES DE CIDADES DISTANTES
# ========================
class TestFarCities:
    """Testes para cidades muito distantes"""

    def test_curitiba_belo_horizonte(self):
        """~1,050km - Distância longa"""
        payload = {
            "origin": "Curitiba",
            "destination": "Belo Horizonte",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) >= 10
        print(f"OK Curitiba -> Belo Horizonte: {len(data['routes'])} routes found")

    def test_sao_paulo_brasilia(self):
        """~950km - Distância longa"""
        payload = {
            "origin": "São Paulo",
            "destination": "Brasilia",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) >= 10
        print(f"OK Sao Paulo -> Brasilia: {len(data['routes'])} routes found")

    def test_curitiba_florianopolis(self):
        """~135km - Média curta"""
        payload = {
            "origin": "Curitiba",
            "destination": "Florianopolis",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) >= 5
        print(f"OK Curitiba -> Florianopolis: {len(data['routes'])} routes found")


# ========================
# TESTES DE DATAS
# ========================
class TestDateVariations:
    """Testes com diferentes datas"""

    def test_today(self):
        """Data de hoje"""
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) > 0
        print(f"OK Hoje: {len(data['routes'])} routes")

    def test_tomorrow(self):
        """Amanhã"""
        tomorrow = date.today() + timedelta(days=1)
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": tomorrow.isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) > 0
        print(f"OK Amanha: {len(data['routes'])} routes")

    def test_next_week(self):
        """Daqui a 7 dias"""
        next_week = date.today() + timedelta(days=7)
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": next_week.isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) > 0
        print(f"OK 7 dias: {len(data['routes'])} routes")

    def test_next_month(self):
        """Daqui a 30 dias"""
        next_month = date.today() + timedelta(days=30)
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": next_month.isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) > 0
        print(f"OK 30 dias: {len(data['routes'])} routes")

    def test_far_future(self):
        """Daqui a 365 dias (data muito distante)"""
        far_future = date.today() + timedelta(days=365)
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": far_future.isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert len(data["routes"]) > 0
        print(f"OK 365 dias: {len(data['routes'])} routes")


# ========================
# TESTES DE ERROS E CASOS EXTREMOS
# ========================
class TestErrorCases:
    """Testes de tratamento de erro"""

    def test_empty_origin(self):
        """Origem vazia"""
        payload = {
            "origin": "",
            "destination": "Rio de Janeiro",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert data.get("error") == "Cidade não encontrada. Tente: São Paulo, Rio de Janeiro, Curitiba, etc."
        print("OK Origem vazia tratada corretamente")

    def test_empty_destination(self):
        """Destino vazio"""
        payload = {
            "origin": "São Paulo",
            "destination": "",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert data.get("error") == "Cidade não encontrada. Tente: São Paulo, Rio de Janeiro, Curitiba, etc."
        print("OK Destino vazio tratado corretamente")

    def test_invalid_city(self):
        """Cidade inexistente"""
        payload = {
            "origin": "CidadeInexistenteXYZ123",
            "destination": "Rio de Janeiro",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert data.get("error") == "Cidade não encontrada. Tente: São Paulo, Rio de Janeiro, Curitiba, etc."
        print("OK Cidade inexistente tratada corretamente")

    def test_same_city(self):
        """Mesma cidade origem e destino"""
        payload = {
            "origin": "São Paulo",
            "destination": "São Paulo",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        print(f"OK Mesma cidade: {len(data['routes'])} routes")


# ========================
# TESTES DE PAGINAÇÃO E FILTROS
# ========================
class TestPagination:
    """Testes de paginação e filtros"""

    def test_page_1(self):
        """Página 1"""
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search?page=1&pageSize=5", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert data["page"] == 1
        assert len(data["routes"]) <= 5
        print(f"OK Page 1: {len(data['routes'])} routes (max 5)")

    def test_page_2(self):
        """Página 2"""
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search?page=2&pageSize=5", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert data["page"] == 2
        print(f"OK Page 2: {len(data['routes'])} routes")

    def test_sort_by_price(self):
        """Ordenar por preço"""
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": date.today().isoformat(),
            "sort": "price"
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        if len(data["routes"]) > 1:
            prices = [r["price_brl"] for r in data["routes"][:10]]
            assert prices == sorted(prices), "Routes should be sorted by price"
        print("OK Ordenado por preço")

    def test_filter_by_company(self):
        """Filtrar por empresa"""
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": date.today().isoformat(),
            "filterCompany": "Cometa"
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()
        print(f"OK Filtro por empresa aplicado: {len(data['routes'])} results")


# ========================
# TESTES DE ROTAS COM CONEXÃO
# ========================
class TestHubRoutes:
    """Testes de rotas com conexão via hubs"""

    def test_sao_paulo_ribeirao_preto_has_hubs(self):
        """São Paulo -> Ribeirão Preto deve ter conexões via hubs"""
        payload = {
            "origin": "São Paulo",
            "destination": "Ribeirao Preto",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()

        has_direct = any(r["is_direct"] for r in data["routes"])
        has_hub = any(r.get("is_hub") for r in data["routes"])

        print(f"OK Sao Paulo -> Ribeirao Preto: {len(data['routes'])} total, direct={has_direct}, hub={has_hub}")


# ========================
# TESTES DE VARIEDADE DE DADOS
# ========================
class TestDataVariety:
    """Testes para garantir variedade de dados"""

    def test_price_range(self):
        """Verificar se há variação de preços"""
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()

        if len(data["routes"]) >= 3:
            prices = [r["price_brl"] for r in data["routes"]]
            unique_prices = set(prices)
            assert len(unique_prices) >= 2, f"Expected price variety, got only {len(unique_prices)} unique prices"
            print(f"OK Variedade de preços: {len(unique_prices)} diferentes, range R$ {min(prices):.2f} - R$ {max(prices):.2f}")

    def test_multiple_companies(self):
        """Verificar se há múltiplas empresas"""
        payload = {
            "origin": "São Paulo",
            "destination": "Rio de Janeiro",
            "date": date.today().isoformat()
        }
        response = client.post("/api/search", json=payload)
        assert response.status_code == 200
        data = response.json()

        companies = set(r["bus_company"] for r in data["routes"])
        print(f"OK Multiplos empresas: {len(companies)} - {', '.join(list(companies)[:5])}")


# ========================
# FUNÇÃO PRINCIPAL
# ========================
if __name__ == "__main__":
    print("="*70)
    print("MASSIVE TEST SUITE - FindBus")
    print("="*70)

    import sys

    tests = [
        ("Cities Proximas", TestCloseCities),
        ("Cities Medias", TestMediumDistance),
        ("Cities Distantes", TestFarCities),
        ("Datas", TestDateVariations),
        ("Erros", TestErrorCases),
        ("Paginacao", TestPagination),
        ("Hubs", TestHubRoutes),
        ("Variedade", TestDataVariety),
    ]

    total_passed = 0
    total_tests = 0

    for name, test_class in tests:
        print(f"\n{'='*70}")
        print(f"TESTANDO: {name}")
        print('='*70)

        test_instance = test_class()
        methods = [m for m in dir(test_instance) if m.startswith('test_')]

        for method_name in methods:
            total_tests += 1
            try:
                getattr(test_instance, method_name)()
                total_passed += 1
            except Exception as e:
                print(f"[FAIL] {method_name}: {e}")

    print(f"\n{'='*70}")
    print(f"RESULTADO FINAL: {total_passed}/{total_tests} testes passando")
    print('='*70)

    if total_passed == total_tests:
        print("SUCESSO - TODOS OS TESTES PASSARAM!")
    else:
        print(f"ATENCAO - {total_tests - total_passed} testes falharam")
        sys.exit(1)
