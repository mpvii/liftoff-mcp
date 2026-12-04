from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from liftoff_mcp import api, auth


@pytest.fixture()
def store(tmp_path, monkeypatch):
    """Point token reads/writes at a temp dir instead of the home directory."""
    current = tmp_path / "liftoff-mcp" / "auth.json"
    legacy = tmp_path / "liftoff-export" / "auth.json"
    monkeypatch.setattr(api, "AUTH_PATH", current)
    monkeypatch.setattr(api, "LEGACY_AUTH_PATH", legacy)
    return current


def _expiry() -> str:
    return (datetime.now(UTC) + timedelta(hours=1)).isoformat().replace("+00:00", "Z")


def _success(access: str = "at", refresh: str = "rt") -> list[dict]:
    return [
        {
            "result": {
                "data": {
                    "json": {
                        "accessToken": access,
                        "refreshToken": refresh,
                        "accessTokenExpiresAt": _expiry(),
                    }
                }
            }
        }
    ]


def _mock(monkeypatch, handler) -> None:
    monkeypatch.setattr(
        auth, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler))
    )


def test_login_with_apple_posts_identity_token_and_saves(store, monkeypatch):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_success())

    _mock(monkeypatch, handler)
    auth.login_with_apple("apple-jwt")

    assert seen["path"] == "/api/trpc/user.signIn"
    assert seen["body"]["0"]["json"] == {
        "provider": "apple",
        "appleIdentityToken": "apple-jwt",
    }
    saved = json.loads(store.read_text(encoding="utf-8"))
    assert saved["access_token"] == "at"
    assert saved["refresh_token"] == "rt"


def test_login_with_password_uses_gymbros_provider(store, monkeypatch):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_success())

    _mock(monkeypatch, handler)
    auth.login_with_password("me@example.com", "secret")

    assert seen["body"]["0"]["json"] == {
        "usernameOrEmail": "me@example.com",
        "password": "secret",
        "provider": "gymbros",
    }
    assert store.exists()


def test_apple_rejection_surfaces_server_message(store, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"error": {"json": {"message": "Invalid Apple token"}}}])

    _mock(monkeypatch, handler)
    with pytest.raises(api.LiftoffError) as exc:
        auth.login_with_apple("bad-token")
    assert "Invalid Apple token" in str(exc.value)
    assert not store.exists()


def test_login_with_refresh_token_verifies_and_saves(store, monkeypatch):
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        return httpx.Response(
            200,
            json=[
                {
                    "result": {
                        "data": {
                            "json": {
                                "accessToken": "at2",
                                "accessTokenExpiresAt": _expiry(),
                            }
                        }
                    }
                }
            ],
        )

    _mock(monkeypatch, handler)
    auth.login_with_refresh_token("rt-captured")

    assert seen["method"] == "GET"
    assert seen["path"] == "/api/trpc/user.refreshToken"
    saved = json.loads(store.read_text(encoding="utf-8"))
    assert saved["access_token"] == "at2"
    assert saved["refresh_token"] == "rt-captured"


def test_load_falls_back_to_legacy_cli_token_file(store, monkeypatch):
    legacy = api.LEGACY_AUTH_PATH
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text(
        json.dumps(
            {
                "access_token": "old-at",
                "refresh_token": "old-rt",
                "expires_at": _expiry(),
            }
        ),
        encoding="utf-8",
    )

    tokens = api._load_tokens()
    assert tokens is not None
    assert tokens.access_token == "old-at"


def test_logout_removes_both_token_files(store, monkeypatch):
    _mock(monkeypatch, lambda request: httpx.Response(200, json=_success()))
    auth.login_with_apple("apple-jwt")
    legacy = api.LEGACY_AUTH_PATH
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("{}", encoding="utf-8")

    auth.logout()

    assert not store.exists()
    assert not legacy.exists()


def test_status_reports_not_logged_in(store):
    assert auth.status() == 1


def test_extract_sign_in_tokens_from_capture():
    body = json.dumps(_success("at", "rt"))
    tokens = auth._extract_sign_in_tokens(body)
    assert tokens is not None
    assert tokens["access_token"] == "at"
    assert tokens["refresh_token"] == "rt"


def test_extract_sign_in_tokens_rejects_non_login_bodies():
    assert auth._extract_sign_in_tokens("not json") is None
    assert auth._extract_sign_in_tokens(json.dumps([{"error": {"json": {}}}])) is None


def test_capture_requires_mitmdump(store, monkeypatch):
    monkeypatch.setattr(auth, "_find_mitmdump", lambda: None)
    with pytest.raises(api.AuthError) as exc:
        auth.capture_apple(timeout=1)
    assert "mitmproxy" in str(exc.value)


def test_capture_reads_sign_in_response_and_saves(store, tmp_path, monkeypatch):
    fake = tmp_path / "mitmdump"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, time\n"
        f"body = {json.dumps(_success('captured-at', 'captured-rt'))}\n"
        "open(os.environ['LIFTOFF_CAPTURE_PATH'], 'w').write(json.dumps(body))\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    monkeypatch.setattr(auth, "_find_mitmdump", lambda: str(fake))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "result": {
                        "data": {
                            "json": {"accessToken": "at2", "accessTokenExpiresAt": _expiry()}
                        }
                    }
                }
            ],
        )

    _mock(monkeypatch, handler)
    tokens = auth.capture_apple(port=18080, timeout=5)

    assert tokens.access_token == "at2"
    saved = json.loads(store.read_text(encoding="utf-8"))
    assert saved["refresh_token"] == "captured-rt"
