"""Local CLI utilities for authenticated account pairing."""
import argparse
from getpass import getpass
import os
from urllib.parse import urlsplit

import httpx


def _validate_api_url(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("API URL must be an absolute HTTP(S) URL without credentials.")
    host = parsed.hostname.lower()
    localhost = host in {"localhost", "127.0.0.1", "::1"}
    if not localhost and parsed.scheme != "https":
        raise ValueError("HTTPS is required for non-local API URLs.")
    return value.rstrip("/")


def request_pairing_code(api_url: str, bearer_token: str) -> str:
    with httpx.Client(timeout=10.0, follow_redirects=False) as client:
        response = client.post(
            f"{api_url}/api/auth/pairing-code",
            headers={"Authorization": f"Bearer {bearer_token}"},
        )
    if response.status_code != 200:
        raise RuntimeError("Pairing code request failed. Check the API URL and MCP token.")
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError("Pairing code request returned an invalid response.") from exc
    code = payload.get("code")
    if not isinstance(code, str) or len(code) != 16:
        raise RuntimeError("Pairing code request returned an invalid response.")
    return code


def main() -> int:
    parser = argparse.ArgumentParser(prog="twiggy-genie")
    subparsers = parser.add_subparsers(dest="command", required=True)
    pair_parser = subparsers.add_parser("pair", help="Create a website account-linking code")
    pair_parser.add_argument(
        "--api-url",
        default=os.environ.get("TWIGGY_API_URL", "http://localhost:8000"),
        help="Backend base URL (or set TWIGGY_API_URL)",
    )
    args = parser.parse_args()

    try:
        api_url = _validate_api_url(args.api_url)
    except ValueError as exc:
        parser.error(str(exc))
    bearer_token = getpass("MCP Bearer token (input hidden): ")
    if not bearer_token:
        parser.error("An MCP Bearer token is required.")
    try:
        code = request_pairing_code(api_url, bearer_token)
    except (httpx.HTTPError, RuntimeError):
        parser.error("Could not obtain a pairing code. Check connectivity and authentication.")
    print("Enter this one-time code in the signed-in Twiggy Genie website:")
    print(code)
    print("It expires in 5 minutes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
