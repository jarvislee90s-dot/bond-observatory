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


def test_delete_preflight_is_allowed_for_credential_clear(client, auth):
    """The settings card clears credentials with DELETE.

    The browser sends this preflight before the real request; with DELETE missing from
    ``allow_methods`` Starlette answered 400 ("Disallowed CORS method") and the card could
    never clear anything.
    """
    for origin in ("tauri://localhost", "http://127.0.0.1:5173"):
        preflight = client.options(
            "/api/settings/dm/credentials",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "DELETE",
                "Access-Control-Request-Headers": "X-Local-Token",
            },
        )
        assert preflight.status_code == 200, (origin, preflight.text)
        assert "DELETE" in preflight.headers["access-control-allow-methods"]
    # An invalid origin and a real DELETE without the token are still rejected.
    assert client.options(
        "/api/settings/dm/credentials",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "DELETE"},
    ).status_code == 403
    assert client.delete("/api/settings/dm/credentials", headers={"Origin": "tauri://localhost"}).status_code == 403


def test_credential_clear_round_trip_never_echoes_secrets(client, auth, tmp_path, monkeypatch):
    """Save -> summary -> DELETE -> empty summary, through the real HTTP surface."""
    monkeypatch.setenv("BOND_OBS_DATA_DIR", str(tmp_path))
    from backend.app.providers import dm_credentials

    secret = "batch-a-secret-9f2c"
    saved = client.post(
        "/api/settings/dm/credentials",
        headers=auth,
        json={"username": "unit-user@example.invalid", "password": secret},
    )
    assert saved.status_code == 200, saved.text
    body = saved.text
    assert secret not in body
    assert "unit-user@example.invalid" not in body
    assert saved.json()["configured"] is True
    assert (tmp_path / "dm_credentials.enc").exists()
    assert not any(secret.encode() in path.read_bytes() for path in tmp_path.glob("*.enc"))

    cleared = client.delete("/api/settings/dm/credentials", headers=auth)
    assert cleared.status_code == 200
    assert cleared.json()["configured"] is False
    assert cleared.json()["session_valid"] is False
    assert dm_credentials.load_dm_credentials() is None
    assert not (tmp_path / "dm_credentials.enc").exists()
    # Both payload files gone means the per-install key is removed too.
    assert not (tmp_path / "dm.key").exists()


def test_corrupt_credential_file_reports_a_storage_error(client, auth, tmp_path, monkeypatch):
    monkeypatch.setenv("BOND_OBS_DATA_DIR", str(tmp_path))
    (tmp_path / "dm_credentials.enc").write_bytes(b"not-a-usable-ciphertext")
    status = client.get("/api/settings/dm", headers=auth)
    assert status.status_code == 200
    payload = status.json()
    assert payload["configured"] is False
    assert payload["storage_error"]
    # The failure must not be mistaken for "no account configured yet" silently.
    assert "READ_FAILED" in payload["storage_error"] or "UNRECOGNISED" in payload["storage_error"]


def test_business_verification_is_bound_to_current_session_and_cleared(client, auth, tmp_path, monkeypatch):
    """A saved session alone is not business authorization; clearing invalidates it."""
    monkeypatch.setenv("BOND_OBS_DATA_DIR", str(tmp_path))
    from backend.app.providers import dm_credentials
    from backend.app.routers import import_routes

    dm_credentials.save_dm_credentials("unit-user@example.invalid", "unit-secret-9a")
    session = {"cookies": {"device_id": "dev-1", "sid": "sid-1"}, "headers": {},
               "device_id": "dev-1", "v": "14780", "qIntl": "0", "brokerPermissionSet": []}
    dm_credentials.save_dm_session(session)
    # Before any real business probe the saved session is not "available".
    status = client.get("/api/settings/dm", headers=auth).json()
    assert status["session_valid"] is True
    assert status["business_verified"] is False
    assert status["health"]["available"] is False
    # Simulate a successful probe bound to this exact session fingerprint.
    from backend.app.routers.import_routes import _session_fingerprint
    client.app.state.dm_business_verified = {"fingerprint": _session_fingerprint()}
    status = client.get("/api/settings/dm", headers=auth).json()
    assert status["business_verified"] is True
    assert status["health"]["available"] is True
    # A different session makes the old verification stale.
    dm_credentials.save_dm_session({**session, "cookies": {"device_id": "dev-2", "sid": "sid-2"},
                                     "device_id": "dev-2"})
    status = client.get("/api/settings/dm", headers=auth).json()
    assert status["business_verified"] is False
    assert status["health"]["available"] is False
    # Clearing credentials must remove verification and session so a stale result cannot revive.
    client.app.state.dm_business_verified = {"fingerprint": _session_fingerprint()}
    cleared = client.delete("/api/settings/dm/credentials", headers=auth).json()
    assert cleared["configured"] is False
    status = client.get("/api/settings/dm", headers=auth).json()
    assert status["business_verified"] is False
    assert status["session_valid"] is False


def test_error_text_whitelist_never_echoes_external_secrets():
    from backend.app.services.error_text import safe_error
    secret = "password=super-secret-token-123"
    result = safe_error(RuntimeError(secret))
    assert secret not in result
    assert result == "RuntimeError"
    assert safe_error("EMPTY_BATCH_FOR_GAP") == "EMPTY_BATCH_FOR_GAP"


def test_packaged_build_forbids_offline_fake_source(client, auth, monkeypatch):
    """A frozen/packaged build must refuse BOND_OBS_OFFLINE_SOURCE outright."""
    from backend.app.services import runtime_guard
    monkeypatch.setenv("BOND_OBS_OFFLINE_SOURCE", "1")
    # In a normal test process (not frozen) the fake source is allowed.
    assert runtime_guard.offline_source_enabled() is True
    assert runtime_guard.offline_source_forbidden() is False
    monkeypatch.setattr(runtime_guard, "is_packaged", lambda: True)
    assert runtime_guard.offline_source_enabled() is False
    assert runtime_guard.offline_source_forbidden() is True
    response = client.post("/api/import/search/issuers", headers=auth, json={"keyword": "x"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "OFFLINE_SOURCE_FORBIDDEN_IN_RELEASE"


def test_create_app_refuses_offline_source_in_packaged_build(golden_db, monkeypatch):
    import pytest
    from backend.app.services import runtime_guard
    from backend.app.main import create_app
    monkeypatch.setenv("BOND_OBS_OFFLINE_SOURCE", "1")
    monkeypatch.setattr(runtime_guard, "is_packaged", lambda: True)
    with pytest.raises(RuntimeError) as info:
        create_app(db_path=golden_db, local_token="x"*32)
    assert "OFFLINE_SOURCE_FORBIDDEN_IN_RELEASE" in str(info.value)
