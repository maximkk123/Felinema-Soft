import concurrent.futures
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import pytest

from studio.network_profiles import NetworkProfileService
from studio.providers import ProviderError


class MemoryKeyring:
    def __init__(self):
        self.values = {}

    def set_password(self, service, name, value):
        self.values[service, name] = value

    def get_password(self, service, name):
        return self.values.get((service, name))


@pytest.fixture
def proxies():
    servers, threads, records = [], [], [[], []]
    for index in range(2):
        def handler_for(i):
            class Proxy(BaseHTTPRequestHandler):
                def do_GET(self):
                    records[i].append({"path": self.path, "auth": self.headers.get("Proxy-Authorization")})
                    data = json.dumps({"route": i}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

                def log_message(self, *args):
                    pass
            return Proxy
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(index))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append(server)
        threads.append(thread)
    yield servers, records
    for server, thread in zip(servers, threads):
        server.shutdown()
        server.server_close()
        thread.join(2)


def test_versioned_profiles_keep_credentials_and_endpoints(tmp_path, proxies):
    servers, records = proxies
    vault = MemoryKeyring()
    service = NetworkProfileService(tmp_path, secret_store=vault)
    saved = service.save({"label": "A", "mode": "proxy", "host": "127.0.0.1", "port": servers[0].server_port, "username": "account-a", "password": "unique-secret-one"})
    original = service.snapshot(saved["id"])
    service.save({"label": "A revised", "mode": "proxy", "host": "127.0.0.1", "port": servers[1].server_port, "username": "account-b", "password": "unique-secret-two"}, saved["id"])
    revised = service.snapshot(saved["id"])
    assert revised["version"] == original["version"] + 1
    assert "secret" not in json.dumps(service.list())
    assert b"unique-secret" not in service.path.read_bytes()
    assert b"account-a" not in service.path.read_bytes()
    # A job snapshot cannot change the route or smuggle another credential reference.
    original["host"] = "not-the-saved-host.invalid"
    with service.client_for(original, "channel-a", "oauth-a") as client:
        assert client.get("http://test.invalid/upload").json()["route"] == 0
    service.delete(saved["id"])
    assert service.list() == []
    with service.client_for(revised, "channel-b", "oauth-b") as client:
        assert client.get("http://test.invalid/thumbnail").json()["route"] == 1
    assert records[0][0]["auth"] != records[1][0]["auth"]


def test_hundred_mixed_requests_never_cross_channel_routes(tmp_path, proxies, monkeypatch):
    servers, records = proxies
    # Global proxy values must have no effect on a frozen explicit channel route.
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    service = NetworkProfileService(tmp_path)
    snapshots = [service.snapshot(service.save({"label": str(i), "mode": "proxy", "host": "127.0.0.1", "port": server.server_port})["id"]) for i, server in enumerate(servers)]

    def execute(i):
        route = i % 2
        with service.client_for(snapshots[route], f"channel-{route}", f"oauth-{route}") as client:
            return route, client.get(f"http://test.invalid/channel-{route}/job-{i}").json()["route"]

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        assert all(expected == observed for expected, observed in pool.map(execute, range(100)))
    assert [len(r) for r in records] == [50, 50]
    assert all("/channel-0/" in x["path"] for x in records[0])
    assert all("/channel-1/" in x["path"] for x in records[1])


def test_proxy_failure_does_not_retry_direct_and_credentials_fail_closed(tmp_path, proxies):
    servers, records = proxies
    vault = MemoryKeyring()
    service = NetworkProfileService(tmp_path, secret_store=vault)
    p = service.save({"label": "secure", "mode": "proxy", "host": "127.0.0.1", "port": servers[0].server_port, "username": "u", "password": "p"})
    snapshot = service.snapshot(p["id"])
    vault.values.clear()
    with pytest.raises(ProviderError, match="Пароль"):
        service.client_for(snapshot)
    assert records == [[], []]
    expired = service.save({"label": "expired", "mode": "proxy", "host": "127.0.0.1", "port": 1, "expires_at": "2000-01-01"})
    with pytest.raises(ProviderError, match="истёк"):
        service.client_for(service.snapshot(expired["id"]))


def test_no_insecure_password_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr("studio.network_profiles._secure_keyring", lambda: None)
    service = NetworkProfileService(tmp_path)
    with pytest.raises(ProviderError, match="хранилище"):
        service.save({"label": "secret", "mode": "proxy", "host": "localhost", "username": "u", "password": "confidential"})
    assert service.list() == []
    assert b"confidential" not in service.path.read_bytes()


def test_network_api_masks_and_exports_without_credentials(tmp_path):
    from fastapi.testclient import TestClient
    from studio.api import create_app
    with TestClient(create_app(tmp_path)) as client:
        headers = {"X-Felinema": "1"}
        p = client.post("/api/network-profiles", json={"label": "Direct"}, headers=headers)
        assert p.status_code == 200, p.text
        ident = p.json()["id"]
        assert client.get("/api/network-profiles").json()["profiles"][0]["credentials_configured"] is False
        exported = client.get(f"/api/network-profiles/{ident}/export").json()
        assert "password" not in exported and "username" not in exported
        assert client.post("/api/network-profiles", json={"label": "Unsupported", "scope": "all_supported"}, headers=headers).status_code == 422
