"""Teste do endpoint /api/search — dispara a busca REAL (scrapers + orquestrador
+ rede), por isso é marcado como integration e sai da suíte rápida."""
import pytest
from datetime import date
from fastapi.testclient import TestClient
from backend.main import app

pytestmark = pytest.mark.integration

client = TestClient(app)

def test_search_endpoint():
    payload = {
        "origin": "Ribeirão Preto",
        "destination": "Curitiba",
        "date": str(date.today())
    }
    response = client.post("/api/search", json=payload)
    assert response.status_code == 200
    data = response.json()
    # BE-6: o contrato é 200 + {"error": ...} TAMBÉM para falhas (cidade não
    # encontrada, erro interno) — este teste só vale se distinguisse sucesso
    # real de "todas as fontes caíram". Aqui a rota é real: sem a chave error.
    assert "error" not in data
    # Expect at least a 'routes' key in response
    assert "routes" in data
    # Routes can be empty if no scrapers returned data, but the structure should be a list
    assert isinstance(data["routes"], list)
