"""
The local server refuses requests a hostile web page can send.

Pearl's unauthenticated HTTP server trusts whoever reaches the port. A
page in the user's browser can reach it two ways, and each had a working
exploit before `LocalOnlyGuard` existed:

  * a cross-site POST to an endpoint that takes no body
    (`/api/approve` approved a patch the user had not reviewed), and
  * DNS rebinding, where the attacker's hostname resolves to 127.0.0.1
    and every request, with a readable response, is "same-origin".

These tests drive the real app. The pure decision function is also
tested directly, because the hostile header values are easier to
enumerate there.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.api.local_guard import refusal_reason


class TestRefusalReason:
    @pytest.mark.parametrize(
        "host",
        [
            "localhost",
            "localhost:7474",
            "LOCALHOST:7474",
            "127.0.0.1",
            "127.0.0.1:7474",
            "[::1]:7474",
        ],
    )
    def test_local_names_are_accepted(self, host):
        assert refusal_reason("POST", host, None) is None

    @pytest.mark.parametrize(
        "host",
        [
            "evil.example",
            "evil.example:7474",
            # Names that merely start or end like a local one.
            "localhost.evil.example",
            "127.0.0.1.evil.example",
            "notlocalhost",
            # A header that smuggles a local name past a lax parser.
            "evil.example@localhost",
            "localhost@evil.example",
            "localhost/evil",
            "localhost:7474/x",
            "localhost:notaport",
            "",
            None,
        ],
    )
    def test_everything_else_is_refused_including_a_missing_host(self, host):
        assert refusal_reason("GET", host, None) is not None

    def test_an_operator_can_allow_another_name(self):
        extra = frozenset({"pearl.internal"})
        assert refusal_reason("GET", "pearl.internal:7474", None, extra) is None
        assert refusal_reason("GET", "evil.example", None, extra) is not None

    @pytest.mark.parametrize(
        "origin",
        [
            "https://evil.example",
            "http://evil.example:7474",
            "null",
            # Another local app is still another origin.
            "http://localhost:3000",
            "http://127.0.0.1:7474",
        ],
    )
    def test_a_state_changing_request_from_another_origin_is_refused(self, origin):
        reason = refusal_reason("POST", "localhost:7474", origin)
        assert reason is not None

    @pytest.mark.parametrize(
        "origin", ["http://localhost:7474", "https://localhost:7474"]
    )
    def test_the_uis_own_origin_is_accepted(self, origin):
        """Either scheme: a TLS-terminating proxy in front changes it, not the host."""
        assert refusal_reason("POST", "localhost:7474", origin) is None

    def test_a_request_with_no_origin_is_accepted(self):
        """curl, scripts and test clients send none, and a web page cannot omit it."""
        assert refusal_reason("POST", "localhost:7474", None) is None

    @pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
    def test_safe_methods_ignore_origin(self, method):
        assert refusal_reason(method, "localhost:7474", "https://evil.example") is None

    def test_an_error_does_not_echo_unbounded_input(self):
        reason = refusal_reason("GET", "x" * 5000, None)
        assert reason is not None and len(reason) < 400


@pytest.fixture
def server(monkeypatch, tmp_path):
    """The real app on a scratch workspace, with the suite-wide allowance removed."""
    from src.api import server as srv

    monkeypatch.delenv("PEARL_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("PEARL_AUTH_TOKENS", raising=False)
    monkeypatch.delenv("PEARL_PUBLIC_MODE", raising=False)
    monkeypatch.setattr(srv, "_session", None)
    monkeypatch.setattr(srv, "_workspace", None)
    srv._registry.clear()
    srv.init_session(tmp_path)
    return srv


@pytest.fixture
def client(server):
    with TestClient(server.app, base_url="http://localhost:7474") as c:
        yield c


class TestLocalUseIsUnchanged:
    def test_the_ui_and_api_work_under_localhost(self, client):
        assert client.get("/").status_code == 200
        assert client.get("/api/status").status_code == 200

    def test_the_uis_own_post_is_accepted(self, client):
        response = client.post(
            "/api/approve", headers={"Origin": "http://localhost:7474"}
        )
        assert response.status_code == 200

    def test_a_script_with_no_origin_is_accepted(self, client):
        assert client.post("/api/approve").status_code == 200

    def test_127_0_0_1_works_too(self, server):
        with TestClient(server.app, base_url="http://127.0.0.1:7474") as c:
            assert c.get("/api/status").status_code == 200


class TestDnsRebinding:
    def test_a_foreign_host_is_refused_even_for_a_read(self, client):
        response = client.get("/api/status", headers={"Host": "evil.example:7474"})
        assert response.status_code == 403
        assert "workspace" not in response.text

    def test_a_rebound_host_cannot_change_the_workspace(self, client, server, tmp_path):
        before = server._workspace
        elsewhere = tmp_path.parent
        response = client.post(
            "/api/workspace",
            json={"path": str(elsewhere)},
            headers={
                "Host": "evil.example:7474",
                "Origin": "http://evil.example:7474",
            },
        )
        assert response.status_code == 403
        assert server._workspace == before


class TestCrossSiteRequests:
    def test_approve_from_another_site_is_refused_and_never_runs(
        self, client, server, monkeypatch
    ):
        calls = []
        monkeypatch.setattr(
            server._session, "approve", lambda: calls.append("approve") or {}
        )

        response = client.post(
            "/api/approve", headers={"Origin": "https://evil.example"}
        )

        assert response.status_code == 403
        assert calls == [], "the handler ran: a foreign page approved a patch"

    @pytest.mark.parametrize("path", ["/api/reject", "/api/cancel"])
    def test_other_bodyless_posts_are_refused_too(self, client, path):
        response = client.post(path, headers={"Origin": "https://evil.example"})
        assert response.status_code == 403

    def test_a_sandboxed_frame_with_a_null_origin_is_refused(self, client):
        response = client.post("/api/approve", headers={"Origin": "null"})
        assert response.status_code == 403

    def test_another_local_app_on_a_different_port_is_refused(self, client):
        response = client.post(
            "/api/approve", headers={"Origin": "http://localhost:3000"}
        )
        assert response.status_code == 403

    def test_a_read_from_another_site_is_not_blocked(self, client):
        """The page cannot read the response, and a read changes nothing."""
        response = client.get("/api/status", headers={"Origin": "https://evil.example"})
        assert response.status_code == 200


class TestWhenTheGuardStandsDown:
    def test_an_operator_allowed_name_is_accepted_and_others_are_not(
        self, server, monkeypatch
    ):
        monkeypatch.setenv("PEARL_ALLOWED_HOSTS", "pearl.internal")
        with TestClient(server.app, base_url="http://pearl.internal:7474") as c:
            assert c.get("/api/status").status_code == 200
        with TestClient(server.app, base_url="http://evil.example:7474") as c:
            assert c.get("/api/status").status_code == 403

    def test_with_tokens_configured_the_token_decides_not_the_host(
        self, server, monkeypatch
    ):
        """A bearer token is not sent by the browser on its own, so these attacks do not apply."""
        monkeypatch.setenv("PEARL_AUTH_TOKENS", "tok-alice:alice")
        with TestClient(server.app, base_url="http://pearl.example.com") as c:
            assert c.get("/api/status").status_code == 401
            ok = c.get("/api/status", headers={"Authorization": "Bearer tok-alice"})
            assert ok.status_code == 200

    def test_public_mode_is_not_host_restricted(self, server, monkeypatch):
        monkeypatch.setenv("PEARL_PUBLIC_MODE", "1")
        with TestClient(server.app, base_url="http://pearl.example.com") as c:
            assert c.get("/api/status").status_code == 200
