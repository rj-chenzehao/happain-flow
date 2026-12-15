"""Authenticated adapter for the local WeKnora console and document APIs."""

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from secrets import compare_digest
from urllib.parse import quote

import httpx
from dotenv import dotenv_values
from fastapi import HTTPException

from deerflow.config.credentials_key import CredentialsKeyError, get_credentials_cipher
from deerflow.utils.atomic_write import publish_bytes_atomically
from deerflow.utils.file_io import run_file_io
from deerflow.utils.file_lock import exclusive_file_lock

UPSTREAM = "http://127.0.0.1:80"
FRAME_ORIGIN = "http://localhost:2027"
BROWSER_MARKER = "happain-weknora-session"
ADMISSION_FILE = Path(__file__).resolve().parents[3] / "temp" / "weknora-admission" / "local.conf"
CONFIG_FILE = ADMISSION_FILE.parents[1] / "weknora-local" / "config.json"
LOGIN_ENV_FILE = CONFIG_FILE.parents[2] / ".env"
LOGIN_ENV_KEYS = ("HAPPAIN_WEKNORA_USERNAME", "HAPPAIN_WEKNORA_EMAIL", "HAPPAIN_WEKNORA_PASSWORD")
_ADMISSION_LINE = re.compile(r'default "([a-f0-9]{64})";\s*')
logger = logging.getLogger(__name__)


def trusted_proxy(value: str) -> bool:
    if not re.fullmatch(r"[a-f0-9]{64}", value):
        return False
    try:
        expected = _ADMISSION_LINE.fullmatch(ADMISSION_FILE.read_text(encoding="ascii"))
    except (OSError, UnicodeError):
        return False
    return bool(expected and compare_digest(expected[1], value))


def _read_config() -> dict:
    try:
        config = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(config, dict):
        raise ValueError("Expected a WeKnora configuration object")
    return config


def _account(config: dict) -> tuple[str, str, str] | None:
    values = dotenv_values(LOGIN_ENV_FILE, encoding="utf-8-sig", interpolate=False)
    if any(key in values for key in LOGIN_ENV_KEYS):
        username, email, password = (values.get(key) for key in LOGIN_ENV_KEYS)
    else:
        username, email, password = (config.get(key) for key in ("username", "email", "password"))
    if not all(isinstance(value, str) and value.strip() for value in (username, email, password)):
        return None
    return username.strip(), email.strip().casefold(), password


def configured() -> bool:
    try:
        return _account(_read_config()) is not None
    except (OSError, ValueError):
        return False


def _read_login_state() -> tuple[dict, tuple[str, str, str] | None]:
    config = _read_config()
    return config, _account(config)


def _stored_tokens(config: dict, account: tuple[str, str, str]) -> tuple[str, str] | None:
    encrypted = config.get("session")
    if not isinstance(encrypted, str):
        return None
    try:
        session = json.loads(get_credentials_cipher().decrypt_text(encrypted))
        if not compare_digest(session["account"].encode(), json.dumps(account).encode()):
            return None
        return _read_tokens(session, "access_token")
    except (CredentialsKeyError, OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _persist_tokens(account: tuple[str, str, str], tokens: tuple[str, str], previous: object) -> None:
    with exclusive_file_lock(CONFIG_FILE.with_suffix(".lock")):
        config = _read_config()
        if _account(config) != account or config.get("session") != previous:
            raise HTTPException(503, "weknora_login_config_changed")
        payload = {"account": json.dumps(account), "access_token": tokens[0], "refresh_token": tokens[1]}
        config["session"] = get_credentials_cipher().encrypt_text(json.dumps(payload))
        publish_bytes_atomically(CONFIG_FILE, (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode())


def _read_tokens(payload: dict, access_key: str) -> tuple[str, str]:
    session = (payload[access_key], payload["refresh_token"])
    if not all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._-]+", value) for value in session):
        raise ValueError("Invalid upstream token response")
    return session


def client(*, base_url: str = UPSTREAM, **options):
    return httpx.AsyncClient(base_url=base_url, trust_env=False, follow_redirects=False, **options)


class WeKnoraBridge:
    def __init__(self):
        self._lock = asyncio.Lock()
        self._session: tuple[str, str] | None = None
        self._configuration: tuple[str, str, str, str] | None = None
        self._last_issued = 0.0

    async def _login(self, remote: httpx.AsyncClient, account: tuple[str, str, str]):
        username, email, password = account
        response = await remote.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )
        if response.status_code in {400, 401, 403}:
            raise HTTPException(503, "weknora_login_rejected")
        response.raise_for_status()
        payload = response.json()
        user = payload.get("user", {})
        if payload.get("success") is not True or user.get("email", "").casefold() != email or user.get("username") != username:
            raise HTTPException(503, "weknora_login_rejected")
        return _read_tokens(payload, "token")

    async def token(self, user_id: str, *, rejected: str | None = None, force_refresh: bool = False) -> str:
        async with self._lock:
            try:
                config, account = await run_file_io(_read_login_state)
                if account is None:
                    raise HTTPException(503, "weknora_login_not_configured")
                identity = (user_id, *account)
                current = self._session if identity == self._configuration else None
                # Concurrent 401s can reuse a replacement already issued by another request.
                if current and current[0] != rejected and time.monotonic() - self._last_issued < (3 if force_refresh else 240):
                    return current[0]
                if current is None:
                    current = await run_file_io(_stored_tokens, config, account)
                async with client(timeout=8) as remote:
                    if current:
                        response = await remote.post("/api/v1/auth/refresh", json={"refreshToken": current[1]})
                        if response.is_success:
                            payload = response.json()
                            if payload.get("success") is not True:
                                raise ValueError("Upstream refused to refresh the session")
                            tokens = _read_tokens(payload, "access_token")
                        elif response.status_code in {400, 401, 403}:
                            tokens = await self._login(remote, account)
                        else:
                            raise HTTPException(502, "weknora_session_unavailable")
                    else:
                        tokens = await self._login(remote, account)
                await run_file_io(_persist_tokens, account, tokens, config.get("session"))
                self._configuration = identity
                self._session = tokens
                self._last_issued = time.monotonic()
                return tokens[0]
            except (CredentialsKeyError, httpx.HTTPError, OSError, ValueError, TypeError, AttributeError, KeyError):
                raise HTTPException(502, "weknora_session_unavailable") from None

    async def _read(self, user_id: str, endpoint: str):
        token = await self.token(user_id)
        async with client(timeout=12) as remote:
            response = await remote.get(endpoint, headers={"Authorization": f"Bearer {token}"})
            if response.status_code == 401:
                token = await self.token(user_id, rejected=token)
                response = await remote.get(endpoint, headers={"Authorization": f"Bearer {token}"})
            if response.status_code == 404:
                raise HTTPException(404, "weknora_document_missing")
            response.raise_for_status()
            return response.json()["data"]

    async def get_bases(self, user_id: str):
        try:
            data = await self._read(user_id, "/api/v1/knowledge-bases")
            if not isinstance(data, list):
                raise ValueError("Invalid knowledge base list")
            return [{"id": row["id"], "name": row["name"], "type": row.get("type", "document")} for row in data]
        except (httpx.HTTPError, ValueError, AttributeError, TypeError, KeyError) as exc:
            raise HTTPException(502, "weknora_catalog_unavailable") from exc

    async def get_document(self, user_id: str, document_id: str):
        try:
            data = await self._read(user_id, "/api/v1/knowledge/" + quote(document_id, safe=""))
            return {"document_id": data["id"], "state": data["parse_status"]}
        except (httpx.HTTPError, ValueError, AttributeError, TypeError, KeyError) as exc:
            raise HTTPException(502, "weknora_document_unavailable") from exc


bridge = WeKnoraBridge()


async def prepare_after_login(user_id: str) -> None:
    try:
        async with asyncio.timeout(3):
            await bridge.token(user_id)
    except (HTTPException, TimeoutError):
        logger.info("WeKnora session unavailable after Flow login")
