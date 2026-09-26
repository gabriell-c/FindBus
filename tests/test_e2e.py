from fastapi.testclient import TestClient
from backend.main import app

def test_search_api():
    client = TestClient(app)
    payload = {
        "origin": "São Paulo",
        "destination": "Rio de Janeiro",
        "date": "2026-09-20"
    }
    response = client.post("/api/search?page=1&pageSize=5&sort=price", json=payload)
    assert response.status_code == 200, f"API request failed with status {response.status_code}"
    data = response.json()
    assert "routes" in data, "Missing 'routes' key in response"
    assert isinstance(data["routes"], list), "routes should be a list"
    print(f"[OK] E2E test passed! Found {len(data['routes'])} routes")
