import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
async def static_client(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app shell</html>")
    (tmp_path / "assets" / "app.js").write_text("console.log('app')")
    (tmp_path.parent / "secret.txt").write_text("top secret")
    app = create_app(Settings(static_dir=tmp_path, run_ingestion_worker=False))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_index_and_client_routes_serve_the_app_shell(static_client) -> None:
    for path in ["/", "/documents/123"]:
        response = await static_client.get(path)
        assert response.status_code == 200
        assert "app shell" in response.text


async def test_assets_are_served(static_client) -> None:
    response = await static_client.get("/assets/app.js")
    assert response.status_code == 200
    assert "console.log" in response.text


async def test_unknown_api_routes_return_json_404(static_client) -> None:
    response = await static_client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_path_traversal_does_not_escape_static_dir(static_client) -> None:
    for path in ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"]:
        response = await static_client.get(path)
        assert "top secret" not in response.text


async def test_security_headers_are_set(static_client) -> None:
    response = await static_client.get("/api/health")
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


async def test_head_requests_are_supported(static_client) -> None:
    for path in ["/", "/documents/123", "/api/health"]:
        assert (await static_client.head(path)).status_code == 200


async def test_hsts_is_sent_only_in_production(tmp_path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app shell</html>")
    for environment, expected in [("production", True), ("development", False)]:
        app = create_app(
            Settings(static_dir=tmp_path, run_ingestion_worker=False, environment=environment)
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            headers = (await c.get("/")).headers
        assert ("strict-transport-security" in headers) is expected
