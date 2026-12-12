from __future__ import annotations


def test_health_open_without_token(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["schema_version"] == 2
    assert payload["bond_count"] == 24
    assert payload["calendar_end"] == "2027-12-31"


def test_csrf_rejects_bad_origin_and_missing_token(client, auth):
    body = {"page": 1, "page_size": 50}
    assert client.post("/api/observatory/basket/query", json=body).status_code == 403
    assert client.post("/api/observatory/basket/query", json=body, headers={"X-Local-Token": "wrong"}).status_code == 403
    assert client.post("/api/observatory/basket/query", json=body, headers={**auth, "Origin": "https://evil.example.com"}).status_code == 403
    response = client.post("/api/observatory/basket/query", json=body, headers={**auth, "Origin": "tauri://localhost"})
    assert response.status_code == 200


def test_options_preflight_is_limited_to_allowed_origins(client):
    response = client.options(
        "/api/observatory/basket/query",
        headers={"Origin": "http://127.0.0.1:5173", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "X-Local-Token,Content-Type"},
    )
    assert response.status_code == 200
    response = client.options(
        "/api/observatory/basket/query",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "POST"},
    )
    assert response.status_code == 403
