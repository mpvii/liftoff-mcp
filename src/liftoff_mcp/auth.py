"""Log in to Liftoff and store the tokens this server reads.

Run it from the cloned repo; no other tool is required:

    uv run liftoff-mcp-auth login          # email + password
    uv run liftoff-mcp-auth apple          # Sign in with Apple identity token
    uv run liftoff-mcp-auth refresh        # import an existing refresh token
    uv run liftoff-mcp-auth capture        # capture a token from the phone app
    uv run liftoff-mcp-auth status
    uv run liftoff-mcp-auth logout

Or via the server entry point: ``liftoff-mcp auth login``.

Tokens are written to ``~/.config/liftoff-mcp/auth.json`` (mode 600). The
Liftoff API is the same tRPC surface the mobile app uses; sign-in is
``user.signIn`` with one of the providers it accepts. ``capture`` needs
``mitmdump`` on PATH (``brew install mitmproxy``): it runs a local proxy, waits
for the app's ``user.signIn`` response, and keeps the token.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from liftoff_mcp.api import (
    AUTH_PATH,
    USER_AGENT,
    AuthError,
    LiftoffAPI,
    LiftoffError,
    Tokens,
    _clear_tokens,
    _encode_input,
    _load_tokens,
    _parse_batch,
    _raise_if_deprecated,
    _save_tokens,
    api_base,
)

SIGN_IN = "user.signIn"

APPLE_HELP = """\
Apple Sign-In accounts have no password: Liftoff accepts the Apple identity
token (the JWT the iOS app sends to user.signIn). There is no web login, so
capture the token once from the phone app with an HTTPS proxy (mitmproxy,
Proxyman), or capture the refreshToken from the same response and use
`liftoff-mcp-auth refresh` instead.

The easiest path is the built-in proxy:

    uv run liftoff-mcp-auth capture
"""

# mitmproxy addon: save the body of the app's user.signIn response. Kept as a
# standalone script because mitmdump runs it in its own interpreter.
CAPTURE_ADDON = '''\
"""mitmproxy addon: write the Liftoff user.signIn response body to a file."""
import os

TARGET = os.environ["LIFTOFF_CAPTURE_PATH"]


def response(flow):
    url = flow.request.pretty_url
    if "getgymbros.com" not in url or "user.signIn" not in url:
        return
    try:
        text = flow.response.get_text()
    except Exception:
        return
    if not text:
        return
    try:
        tmp = TARGET + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, TARGET)
    except OSError:
        pass
'''


def _extract_sign_in_tokens(body: str) -> dict[str, str] | None:
    """Pull the token pair out of a captured user.signIn batch response."""
    try:
        batch = json.loads(body)
        data = batch[0]["result"]["data"]["json"]
    except (ValueError, LookupError, TypeError):
        return None
    access = data.get("accessToken")
    refresh = data.get("refreshToken")
    if not access or not refresh:
        return None
    return {
        "access_token": access,
        "refresh_token": refresh,
        "expires_at": str(data.get("accessTokenExpiresAt") or ""),
    }


def _find_mitmdump() -> str | None:
    found = shutil.which("mitmdump")
    if found:
        return found
    sibling = Path(sys.executable).with_name("mitmdump")
    return str(sibling) if sibling.exists() else None


def _lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return str(sock.getsockname()[0])
    except OSError:
        return "<this Mac's LAN IP>"
    finally:
        sock.close()


def capture_apple(port: int = 8080, timeout: float | None = 600.0) -> Tokens:
    """Run a local proxy and capture the tokens from the app's next login.

    Nothing here mints an Apple token — it can only lift the one the app
    already receives — but it removes the manual JSON hunting.
    """
    mitmdump = _find_mitmdump()
    if not mitmdump:
        raise AuthError(
            "mitmdump not found. Install mitmproxy first:\n"
            "  brew install mitmproxy        (or: pipx install mitmproxy)\n"
            "then run `liftoff-mcp-auth capture` again."
        )

    ip = _lan_ip()
    with tempfile.TemporaryDirectory(prefix="liftoff-capture-") as tmp:
        addon = Path(tmp) / "capture_addon.py"
        addon.write_text(CAPTURE_ADDON, encoding="utf-8")
        captured = Path(tmp) / "signin.json"
        env = {**os.environ, "LIFTOFF_CAPTURE_PATH": str(captured)}
        proc = subprocess.Popen(
            [mitmdump, "-q", "-p", str(port), "-s", str(addon)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        print(
            "\nApple token capture\n"
            "\n"
            "1. Put the phone on the same Wi-Fi as this Mac.\n"
            "2. Settings -> Wi-Fi -> this network -> Configure Proxy -> Manual\n"
            f"     Server: {ip}\n"
            f"     Port:   {port}\n"
            "3. In Safari on the phone, open http://mitm.it and install the\n"
            "   mitmproxy certificate for iOS. Then trust it under\n"
            "   Settings -> General -> About -> Certificate Trust Settings.\n"
            "4. Open Liftoff and sign in (with Apple, or any provider).\n"
            "\n"
            "Waiting for the Liftoff login...",
            flush=True,
        )

        try:
            deadline = None if timeout is None else time.monotonic() + timeout
            while not captured.exists():
                if proc.poll() is not None:
                    raise AuthError(
                        "mitmdump exited before a token was captured. Is another process "
                        f"using port {port}?"
                    )
                if deadline is not None and time.monotonic() >= deadline:
                    raise AuthError(
                        "Timed out waiting for the Liftoff login. "
                        "Re-run `liftoff-mcp-auth capture`."
                    )
                time.sleep(0.5)
            body = captured.read_text(encoding="utf-8")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    tokens = _extract_sign_in_tokens(body)
    if tokens is None:
        raise AuthError("Captured a Liftoff response without a token pair.")
    print(
        "Captured. Now remove the Wi-Fi proxy and the mitmproxy certificate "
        "from the phone.",
        flush=True,
    )
    # Refreshing validates the captured token and writes the same token file
    # the rest of the server reads.
    return login_with_refresh_token(tokens["refresh_token"])


def _client() -> httpx.Client:
    return httpx.Client(
        timeout=30.0,
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
    )


def _tokens_from_sign_in(payload: dict[str, Any]) -> Tokens:
    access = payload.get("accessToken")
    refresh = payload.get("refreshToken")
    if not access or not refresh:
        raise AuthError("Liftoff did not return an access/refresh token pair.")
    try:
        raw_expiry = str(payload.get("accessTokenExpiresAt", "")).replace("Z", "+00:00")
        expires = datetime.fromisoformat(raw_expiry)
    except ValueError:
        expires = datetime.now(UTC) + timedelta(hours=1)
    return Tokens(
        access_token=access,
        refresh_token=refresh,
        expires_at=expires - timedelta(minutes=5),
    )


def _post_sign_in(payload: dict[str, Any]) -> Tokens:
    with _client() as client:
        try:
            resp = client.post(
                f"{api_base()}/api/trpc/{SIGN_IN}",
                params={"batch": "1"},
                content=_encode_input(payload),
                headers={"Content-Type": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise AuthError(f"Could not reach Liftoff: {exc}") from exc

    _raise_if_deprecated(resp.text)
    return _tokens_from_sign_in(_parse_batch(resp.text, SIGN_IN))


def login_with_password(email: str, password: str) -> Tokens:
    """Sign in with email + password (Liftoff's ``gymbros`` provider)."""
    try:
        tokens = _post_sign_in(
            {"usernameOrEmail": email, "password": password, "provider": "gymbros"}
        )
    except LiftoffError as exc:
        raise AuthError(
            f"{exc}\nIf this account uses Sign in with Apple, run "
            "`liftoff-mcp-auth apple` instead."
        ) from exc
    _save_tokens(tokens)
    return tokens


def login_with_apple(identity_token: str) -> Tokens:
    """Sign in with a Sign in with Apple identity token."""
    tokens = _post_sign_in({"provider": "apple", "appleIdentityToken": identity_token})
    _save_tokens(tokens)
    return tokens


def login_with_refresh_token(refresh_token: str) -> Tokens:
    """Verify and store an existing refresh token captured from the app."""
    api = LiftoffAPI(client=_client())
    tokens = api._refresh(refresh_token, persist=False)
    _save_tokens(tokens)
    return tokens


def logout() -> None:
    _clear_tokens()


def status() -> int:
    tokens = _load_tokens()
    if tokens is None:
        print("not logged in — run: liftoff-mcp-auth login", file=sys.stderr)
        return 1
    expiry = tokens.expires_at.astimezone().isoformat(timespec="seconds")
    if tokens.expires_at <= datetime.now(UTC):
        print(f"token expired {expiry} — the server refreshes it on next use")
    else:
        print(f"logged in (token expires {expiry})")
    return 0


def _ask(label: str, *, secret: bool = False) -> str:
    if secret and sys.stdin.isatty():
        return getpass.getpass(f"{label}: ").strip()
    return input(f"{label}: ").strip()


def _saved() -> None:
    print(f"Logged in. Tokens saved to {AUTH_PATH}.", flush=True)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="liftoff-mcp-auth",
        description="Log in to Liftoff and store tokens for liftoff-mcp.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    login = sub.add_parser("login", help="sign in with email + password")
    login.add_argument("--email")
    login.add_argument("--password")

    apple = sub.add_parser("apple", help="sign in with an Apple identity token")
    apple.add_argument("--identity-token")

    refresh = sub.add_parser("refresh", help="import an existing refresh token")
    refresh.add_argument("--refresh-token")

    capture = sub.add_parser(
        "capture", help="capture a token from the phone app through a local proxy"
    )
    capture.add_argument("--port", type=int, default=8080)
    capture.add_argument(
        "--timeout",
        type=float,
        default=600.0,
        help="seconds to wait for the login (0 = forever)",
    )

    sub.add_parser("status", help="show whether a token is stored")
    sub.add_parser("logout", help="delete the stored token")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)

    try:
        if args.command == "login":
            email = (args.email or _ask("Email")).strip()
            password = (args.password or _ask("Password", secret=True)).strip()
            if not email or not password:
                raise AuthError("email and password are required")
            print("Logging in...", flush=True)
            login_with_password(email, password)
            _saved()

        elif args.command == "apple":
            token = (args.identity_token or "").strip()
            if not token:
                print(APPLE_HELP, file=sys.stderr)
                token = _ask("Apple identity token", secret=True)
            if not token:
                raise AuthError("an Apple identity token is required")
            print("Logging in with Apple...", flush=True)
            login_with_apple(token)
            _saved()

        elif args.command == "refresh":
            token = (args.refresh_token or "").strip()
            if not token:
                token = _ask("Refresh token", secret=True)
            if not token:
                raise AuthError("a refresh token is required")
            login_with_refresh_token(token)
            _saved()

        elif args.command == "capture":
            timeout = None if args.timeout == 0 else args.timeout
            capture_apple(port=args.port, timeout=timeout)
            _saved()

        elif args.command == "status":
            raise SystemExit(status())

        elif args.command == "logout":
            logout()
            print("Logged out.", flush=True)

    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        raise SystemExit(130) from None
    except (AuthError, LiftoffError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
