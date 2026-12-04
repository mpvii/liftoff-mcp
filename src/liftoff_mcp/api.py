"""Liftoff (gymbros.com) tRPC client and token handling.

The upstream app talks tRPC over HTTP at ``/api/trpc/<procedure>`` using the
batch envelope ``{"0": {"json": <input>}}``. Queries are GETs with the input in
the query string; mutations are POSTs with the same envelope as the JSON body.

Tokens live in ``~/.config/liftoff-mcp/auth.json`` and are minted by the
``liftoff-mcp-auth`` command in :mod:`liftoff_mcp.auth` — no separate CLI is
needed. The old ``~/.config/liftoff-export/auth.json`` is still read if the new
file is absent, so existing users keep working. A refresh writes the rotated
tokens back. ``LIFTOFF_REFRESH_TOKEN`` takes precedence and is never persisted;
``LIFTOFF_API_BASE`` overrides the host.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

DEFAULT_API_BASE = "https://v2-18-5.api.getgymbros.com"
USER_AGENT = "Liftoff/528 CFNetwork/3860.400.51 Darwin/25.3.0"
AUTH_PATH = Path.home() / ".config" / "liftoff-mcp" / "auth.json"
LEGACY_AUTH_PATH = Path.home() / ".config" / "liftoff-export" / "auth.json"
REFRESH_PROCEDURE = "user.refreshToken"

# Procedures this server uses. Read ones are queries; write ones are mutations.
POSTS = "post.getMyPosts"
PRESETS = "fitnessService.fetchUserPresetsWithFolders"
USER_EXERCISES = "fitnessService.fetchUserExercises"
CREATE_PRESET = "fitnessService.createPreset"
EDIT_PRESET = "fitnessService.editPreset"
DELETE_PRESET = "fitnessService.deletePreset"
CREATE_EXERCISE = "fitnessService.createExercise"
DELETE_EXERCISE = "fitnessService.deleteExercise"
CREATE_POST = "post.create"
REMOVE_POST = "post.remove"


class LiftoffError(RuntimeError):
    """A Liftoff API or auth problem, already worded for a human."""


class AuthError(LiftoffError):
    pass


def api_base() -> str:
    return (os.environ.get("LIFTOFF_API_BASE") or DEFAULT_API_BASE).rstrip("/")


@dataclass
class Tokens:
    access_token: str
    refresh_token: str
    expires_at: datetime

    @classmethod
    def from_file(cls, data: dict[str, Any]) -> Tokens:
        raw = data.get("expires_at") or ""
        try:
            expires = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            expires = datetime.now(UTC)
        return cls(
            access_token=data.get("access_token", ""),
            refresh_token=data.get("refresh_token", ""),
            expires_at=expires,
        )

    def to_file(self) -> dict[str, str]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        }


def _load_tokens() -> Tokens | None:
    for path in (AUTH_PATH, LEGACY_AUTH_PATH):
        if not path.exists():
            continue
        try:
            return Tokens.from_file(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return None


def _save_tokens(tokens: Tokens) -> None:
    AUTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = AUTH_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(tokens.to_file(), indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(AUTH_PATH)


def _clear_tokens() -> None:
    for path in (AUTH_PATH, LEGACY_AUTH_PATH):
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _parse_batch(body: str, procedure: str) -> Any:
    lowered = body.lower()
    if "vercel security checkpoint" in lowered or "failed to verify your browser" in lowered:
        raise LiftoffError(
            "Liftoff is rate-limiting requests from this machine (Vercel security "
            "checkpoint). Wait a few minutes and try again."
        )
    try:
        batch = json.loads(body)
    except ValueError as exc:
        raise LiftoffError(f"Liftoff returned non-JSON for {procedure}: {body[:300]}") from exc
    if not isinstance(batch, list) or not batch:
        raise LiftoffError(f"Unexpected response shape for {procedure}: {body[:300]}")
    item = batch[0]
    if item.get("error"):
        detail = item["error"].get("json") or {}
        message = detail.get("message") or "unknown error"
        raise LiftoffError(_humanise(message, procedure))
    result = item.get("result") or {}
    data = result.get("data") or {}
    if "json" not in data:
        raise LiftoffError(f"Missing result payload for {procedure}")
    return data["json"]


def _humanise(message: str, procedure: str) -> str:
    """Turn a Zod error JSON string into one readable line per bad field."""
    try:
        issues = json.loads(message)
    except (TypeError, ValueError):
        return f"{procedure}: {message}"
    if not isinstance(issues, list):
        return f"{procedure}: {message}"
    lines = []
    for issue in issues[:12]:
        path = ".".join(str(p) for p in issue.get("path") or [])
        expected = issue.get("expected")
        received = issue.get("received")
        text = issue.get("message") or "invalid"
        if expected:
            text = f"expected {expected}" + (f", received {received}" if received else "")
        lines.append(f"{path or '(input)'}: {text}")
    return f"{procedure} rejected the request: " + "; ".join(lines)


class LiftoffAPI:
    """Thin synchronous client. One instance per tool call is fine."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = (base_url or api_base()).rstrip("/")
        self.http = client or httpx.Client(
            timeout=timeout,
            headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
        )
        self._tokens: Tokens | None = None

    # -- auth ---------------------------------------------------------------
    def tokens(self) -> Tokens:
        if self._tokens and self._tokens.expires_at - timedelta(seconds=60) > datetime.now(UTC):
            return self._tokens

        env_token = (os.environ.get("LIFTOFF_REFRESH_TOKEN") or "").strip()
        if env_token:
            self._tokens = self._refresh(env_token, persist=False)
            return self._tokens

        stored = _load_tokens()
        if stored is None:
            raise AuthError(
                "Not logged in to Liftoff. Run `liftoff-mcp-auth login` once "
                "(or `liftoff-mcp-auth apple`, or set LIFTOFF_REFRESH_TOKEN) "
                "and try again."
            )
        if stored.expires_at - timedelta(seconds=60) <= datetime.now(UTC):
            stored = self._refresh(stored.refresh_token, persist=True)
        self._tokens = stored
        return stored

    def _refresh(self, refresh_token: str, persist: bool) -> Tokens:
        try:
            resp = self.http.get(
                f"{self.base_url}/api/trpc/{REFRESH_PROCEDURE}",
                params={"batch": "1", "input": _encode_input(refresh_token)},
                headers={"Accept": "*/*"},
            )
        except httpx.HTTPError as exc:
            raise AuthError(f"Could not reach Liftoff to refresh the token: {exc}") from exc
        _raise_if_deprecated(resp.text)
        payload = _parse_batch(resp.text, REFRESH_PROCEDURE)
        access = payload.get("accessToken")
        expires_raw = payload.get("accessTokenExpiresAt")
        if not access:
            raise AuthError("Liftoff did not return an access token.")
        try:
            expires = datetime.fromisoformat(str(expires_raw).replace("Z", "+00:00"))
        except ValueError:
            expires = datetime.now(UTC) + timedelta(hours=1)
        tokens = Tokens(
            access_token=access,
            refresh_token=refresh_token,
            expires_at=expires - timedelta(minutes=5),
        )
        if persist:
            _save_tokens(tokens)
        return tokens

    # -- transport ----------------------------------------------------------
    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens().access_token}"}

    def query(self, procedure: str, value: Any = None) -> Any:
        return self._request("GET", procedure, value)

    def mutate(
        self,
        procedure: str,
        value: Any,
        *,
        meta_values: dict[str, list[str]] | None = None,
    ) -> Any:
        return self._request("POST", procedure, value, meta_values=meta_values)

    def _request(
        self,
        method: str,
        procedure: str,
        value: Any,
        *,
        meta_values: dict[str, list[str]] | None = None,
    ) -> Any:
        url = f"{self.base_url}/api/trpc/{procedure}"
        body = _encode_input(value, meta_values)
        try:
            resp = self._send(method, url, body)
            if resp.status_code == 401:
                # Access token rejected: force one refresh and retry once.
                self._tokens = None
                resp = self._send(method, url, body)
        except httpx.HTTPError as exc:
            raise LiftoffError(f"Could not reach Liftoff ({procedure}): {exc}") from exc

        _raise_if_deprecated(resp.text)
        return _parse_batch(resp.text, procedure)

    def _send(self, method: str, url: str, body: str) -> httpx.Response:
        if method == "GET":
            return self.http.get(
                url, params={"batch": "1", "input": body}, headers=self._auth_headers()
            )
        return self.http.post(
            url,
            params={"batch": "1"},
            content=body,
            headers={**self._auth_headers(), "Content-Type": "application/json"},
        )

    # -- reads --------------------------------------------------------------
    def posts(self) -> list[dict[str, Any]]:
        return list(self.query(POSTS) or [])

    def presets(self) -> list[dict[str, Any]]:
        payload = self.query(PRESETS) or {}
        if isinstance(payload, list):  # older API shape
            return payload
        folders = payload.get("folders") or []
        loose = payload.get("presetsWithoutFolder") or []
        out = list(loose)
        for folder in folders:
            out.extend(folder.get("presets") or [])
        return out

    def user_exercises(self) -> list[dict[str, Any]]:
        return list(self.query(USER_EXERCISES) or [])

    # -- writes -------------------------------------------------------------
    def create_preset(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = self.mutate(CREATE_PRESET, payload) or {}
        return result.get("preset", result)

    def edit_preset(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = self.mutate(EDIT_PRESET, payload) or {}
        return result.get("preset", result)

    def delete_preset(self, preset_id: str) -> dict[str, Any]:
        result = self.mutate(DELETE_PRESET, preset_id) or {}
        return result.get("preset", result)

    def create_exercise(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = self.mutate(CREATE_EXERCISE, payload) or {}
        return result.get("exercise", result)

    def delete_exercise(self, exercise_id: str) -> Any:
        # Unlike deletePreset, this returns the deleted id as a bare string.
        return self.mutate(DELETE_EXERCISE, exercise_id)


def _encode_input(
    value: Any, meta_values: dict[str, list[str]] | None = None
) -> str:
    if value is None:
        envelope: dict[str, Any] = {
            "0": {"json": None, "meta": {"values": ["undefined"]}}
        }
    else:
        envelope = {"0": {"json": value}}
        if meta_values:
            envelope["0"]["meta"] = {"values": meta_values}
    return json.dumps(envelope, separators=(",", ":"))


def _raise_if_deprecated(body: str) -> None:
    if "server is deprecated" in body.lower():
        raise LiftoffError(
            "Liftoff retired the API host this server targets "
            f"({api_base()}). Set LIFTOFF_API_BASE to the host the current app "
            "uses (Settings -> About in the Liftoff app)."
        )


def log(message: str) -> None:
    print(f"liftoff-mcp: {message}", file=sys.stderr, flush=True)
