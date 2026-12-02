"""Safe probe for Liftoff's tRPC router.

tRPC has no public schema endpoint, but its error responses are informative:

- A GET to an existing mutation returns 405 METHOD_NOT_SUPPORTED, so you can
  test whether a procedure exists without ever executing it.
- A POST with an invalid body returns Zod field errors that name the required
  fields and their types, without side effects (the request is rejected before
  the handler runs).

Usage:
    uv run python scripts/discover.py check fitnessService.createPreset post.create
    uv run python scripts/discover.py probe fitnessService.createPreset '{}'
    uv run python scripts/discover.py probe fitnessService.createPreset '{}' --allow-write

`probe` refuses to POST unless --allow-write is given, because a body that
happens to be valid WILL create data in your account.
"""

from __future__ import annotations

import argparse
import json
import sys

from liftoff_mcp.api import LiftoffAPI, LiftoffError, _encode_input


def exists(api: LiftoffAPI, procedure: str) -> str:
    url = f"{api.base_url}/api/trpc/{procedure}"
    resp = api.http.get(
        url,
        params={"batch": "1", "input": _encode_input(None)},
        headers={"Authorization": f"Bearer {api.tokens().access_token}"},
    )
    if resp.status_code == 405:
        return "mutation"
    if resp.status_code == 404:
        return "missing"
    if resp.status_code in (200, 400):
        return "query"
    return f"http {resp.status_code}"


def probe(api: LiftoffAPI, procedure: str, body: str) -> None:
    resp = api.http.post(
        f"{api.base_url}/api/trpc/{procedure}",
        params={"batch": "1"},
        content=_encode_input(json.loads(body)),
        headers={
            "Authorization": f"Bearer {api.tokens().access_token}",
            "Content-Type": "application/json",
        },
    )
    payload = json.loads(resp.text)[0]
    if payload.get("error"):
        message = payload["error"]["json"]["message"]
        try:
            for issue in json.loads(message):
                path = ".".join(str(p) for p in issue.get("path") or []) or "(input)"
                print(f"{path}: expected {issue.get('expected')} ({issue.get('message')})")
        except (TypeError, ValueError):
            print(message)
    else:
        print("VALID — this call wrote data:", json.dumps(payload)[:800])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="classify procedures (query/mutation/missing)")
    check.add_argument("procedures", nargs="+")

    probe_cmd = sub.add_parser("probe", help="send an invalid body to read its Zod schema")
    probe_cmd.add_argument("procedure")
    probe_cmd.add_argument("body", help="JSON body, e.g. '{}'")
    probe_cmd.add_argument("--allow-write", action="store_true")

    args = parser.parse_args()
    api = LiftoffAPI()
    try:
        if args.command == "check":
            for procedure in args.procedures:
                print(f"{exists(api, procedure):9} {procedure}")
        else:
            if not args.allow_write:
                print(
                    "Refusing to POST without --allow-write: a valid body would write data.",
                    file=sys.stderr,
                )
                raise SystemExit(2)
            probe(api, args.procedure, args.body)
    except LiftoffError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
