"""User accounts: sign in with GitHub, sessions and sign out.

How it works:
  1. /auth/login sends the browser to GitHub with a random "state" value.
  2. GitHub sends it back to /auth/callback with a short-lived code.
  3. The server swaps the code for an access token, asks GitHub who the user is, and
     forgets the token. Only the GitHub id and username are stored.
  4. The browser gets a random session token in a cookie. Only its SHA-256 hash is stored,
     like the device keys in auth.py.

Settings (environment variables):
    BEACON_ACCOUNTS              1 / true / yes / on: viewing needs a sign-in (default: off)
    BEACON_GITHUB_CLIENT_ID      from your GitHub OAuth app
    BEACON_GITHUB_CLIENT_SECRET  from your GitHub OAuth app. Treat it like a password
    BEACON_BASE_URL              the address people open  (default: http://localhost:8000)
"""

import base64
import hashlib
import json
import os
import secrets
import urllib.parse
import urllib.request

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from starlette.requests import HTTPConnection

import db
from auth import hash_key
from demo import demo_enabled
from settings import env_flag, log
from ws_manager import manager

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
USER_URL = "https://api.github.com/user"

SESSION_COOKIE = "beacon_session"
LOGIN_COOKIE = "beacon_login"       # holds the state while the user is away at GitHub
SESSION_DAYS = 30
LOGIN_MINUTES = 10
TIMEOUT_S = 10

ENABLED = env_flag("BEACON_ACCOUNTS")
CLIENT_ID = os.environ.get("BEACON_GITHUB_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("BEACON_GITHUB_CLIENT_SECRET", "").strip()
BASE_URL = (os.environ.get("BEACON_BASE_URL", "").strip() or "http://localhost:8000").rstrip("/")
CALLBACK_URL = BASE_URL + "/auth/callback"
SECURE = BASE_URL.startswith("https://")   # over https, never send the cookies in the clear

router = APIRouter(prefix="/auth", include_in_schema=False)


def check_settings() -> None:
    """Stop the server if accounts are on but cannot work, instead of running without a login."""
    if not ENABLED:
        return
    missing = [name for name, value in (("BEACON_GITHUB_CLIENT_ID", CLIENT_ID),
                                        ("BEACON_GITHUB_CLIENT_SECRET", CLIENT_SECRET)) if not value]
    if missing:
        raise RuntimeError(f"BEACON_ACCOUNTS is on, but {' and '.join(missing)} not set. "
                           "See 'User accounts' in the README.")


# ---- who is asking? ----
def session_hash(conn: HTTPConnection) -> str | None:
    """The hash of the session cookie on a request or WebSocket, or None without a cookie."""
    token = conn.cookies.get(SESSION_COOKIE)
    return hash_key(token) if token else None


def current_user(conn: HTTPConnection) -> dict | None:
    """The signed-in user, or None. Blocking: it reads the database."""
    token_hash = session_hash(conn)
    return db.find_session_user(token_hash) if token_hash else None


def origin_allowed(conn: HTTPConnection) -> bool:
    """False if another website's page is opening this connection.

    Browsers let any page open a WebSocket to any server, so the server has to check.
    Programs that are not browsers send no Origin, and they still need a session.
    """
    origin = conn.headers.get("origin")
    if origin is None:
        return True
    return origin == BASE_URL or urllib.parse.urlsplit(origin).netloc == conn.headers.get("host")


# ---- talking to GitHub ----
def _get_json(request: urllib.request.Request) -> dict:
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return json.load(response)


def fetch_github_user(code: str, verifier: str) -> tuple[int, str]:
    """Swap the code from GitHub for the user's (id, username). Raises if GitHub says no."""
    form = urllib.parse.urlencode({
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "code": code,
        "redirect_uri": CALLBACK_URL,
        "code_verifier": verifier,
    }).encode()
    answer = _get_json(urllib.request.Request(
        TOKEN_URL, data=form, headers={"Accept": "application/json"}))
    if "access_token" not in answer:      # GitHub reports a bad code or secret with status 200
        raise ValueError(f"GitHub refused the sign-in: {answer.get('error', 'no reason given')}")
    user = _get_json(urllib.request.Request(USER_URL, headers={
        "Authorization": f"Bearer {answer['access_token']}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "beacon-telemetry",
    }))
    return int(user["id"]), str(user["login"])


# ---- routes ----
def _set_cookie(response: Response, name: str, value: str, max_age: int, path: str = "/") -> None:
    response.set_cookie(name, value, max_age=max_age, path=path,
                        httponly=True, secure=SECURE, samesite="lax")


@router.get("/me")
def me(request: Request, response: Response):
    """What the dashboard needs to know before it draws anything."""
    response.headers["Cache-Control"] = "no-store"
    if not ENABLED:
        return {"accounts": False}
    user = current_user(request)
    return {
        "accounts": True,
        "user": {"name": user["name"]} if user else None,
        "demo": demo_enabled(),
        # A full address, so the cookie below is set on the host GitHub returns to
        # even if the page was opened as 127.0.0.1 instead of localhost.
        "login_url": BASE_URL + "/auth/login",
    }


@router.get("/login")
def login():
    if not ENABLED:
        return RedirectResponse("/", status_code=303)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    # PKCE: GitHub sees only the hash now and the original later, so a stolen code is useless.
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    response = RedirectResponse(AUTHORIZE_URL + "?" + urllib.parse.urlencode({
        "client_id": CLIENT_ID,
        "redirect_uri": CALLBACK_URL,
        "state": state,
        "code_challenge": challenge.decode(),
        "code_challenge_method": "S256",
    }), status_code=303)
    _set_cookie(response, LOGIN_COOKIE, f"{state}.{verifier}", LOGIN_MINUTES * 60, path="/auth")
    return response


@router.get("/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """GitHub sends the user back here."""
    def finish(where: str) -> RedirectResponse:
        response = RedirectResponse(where, status_code=303)
        response.delete_cookie(LOGIN_COOKIE, path="/auth")
        return response

    if not ENABLED:
        return finish("/")
    expected, _, verifier = request.cookies.get(LOGIN_COOKIE, "").partition(".")
    # The state must match the one this browser was given, or someone else started this sign-in.
    if not expected or not secrets.compare_digest(expected.encode(), state.encode()):
        return finish("/?login=failed")
    if error or not code:                  # for example, the user pressed Cancel
        return finish("/?login=cancelled")
    try:
        github_id, name = fetch_github_user(code, verifier)
    except (OSError, ValueError, KeyError) as err:
        log.warning("GitHub sign-in failed: %s", err)
        return finish("/?login=failed")

    token = secrets.token_urlsafe(32)
    db.create_session(hash_key(token), db.save_github_user(github_id, name), SESSION_DAYS)
    old = session_hash(request)
    if old:
        db.delete_session(old)
    response = finish("/")
    _set_cookie(response, SESSION_COOKIE, token, SESSION_DAYS * 86400)
    return response


@router.post("/logout", status_code=204)
async def logout(request: Request):
    token_hash = session_hash(request)
    if token_hash:
        await run_in_threadpool(db.delete_session, token_hash)
        await manager.close_session(token_hash)   # stop live updates in every open tab
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response
