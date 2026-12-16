"""Home Assistant adapter for existing Rabot and SENEC entities."""

import json
from ipaddress import ip_address
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from urllib.parse import urlsplit

from .rabot import parse_state
from .scheduler import ALLOWED, OTHER, STOPPED

SUPERVISOR_URL = "http://supervisor"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class HomeAssistant:
    def __init__(self, url, token, price_entity, mode_entity, *, _supervisor=False):
        root = urlsplit(url)
        if (root.scheme not in {"http", "https"} or not root.hostname or root.username is not None
                or root.path not in {"", "/"} or root.query or root.fragment):
            raise ValueError("Die Home-Assistant-Adresse muss eine HTTP(S)-Basis-URL sein.")
        self.url = url.rstrip("/")
        if _supervisor and self.url != SUPERVISOR_URL:
            raise ValueError("Ungültige Supervisor-Adresse.")
        if root.scheme == "http" and not _supervisor:
            try:
                loopback = ip_address(root.hostname).is_loopback
            except ValueError:
                loopback = False
            if not loopback:
                raise ValueError("Home Assistant benötigt HTTPS. HTTP ist nur für lokale Loopback-IP-Adressen erlaubt.")
        if not token:
            raise ValueError("Der Home-Assistant-Token fehlt.")
        if not re.fullmatch(r"sensor\.[a-z0-9_]+", price_entity):
            raise ValueError("Eine Rabot-Sensorentität ist erforderlich.")
        if not re.fullmatch(r"select\.[a-z0-9_]+", mode_entity):
            raise ValueError("Eine SENEC-Modusentität vom Typ select ist erforderlich.")
        self.token = token
        self.price_entity = price_entity
        self.mode_entity = mode_entity
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.api_path = "/core/api/" if _supervisor else "/api/"

    @classmethod
    def from_supervisor(cls, token, price_entity, mode_entity):
        """Use the Supervisor's Core proxy from a Home Assistant OS app."""
        return cls(SUPERVISOR_URL, token, price_entity, mode_entity, _supervisor=True)

    def _request(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        request = Request(self.url + self.api_path + path, data=data, headers=headers)
        try:
            with self.opener.open(request, timeout=10) as response:
                return json.load(response)
        except HTTPError as error:
            raise RuntimeError(f"Home Assistant meldet HTTP {error.code}.") from None
        except (URLError, OSError, ValueError):
            raise RuntimeError("Home Assistant ist nicht erreichbar oder antwortet ungültig.") from None

    def tariffs(self):
        return parse_state(self._request(f"states/{self.price_entity}"))

    def observed(self):
        entity = self._request(f"states/{self.mode_entity}")
        attributes = entity.get("attributes") if isinstance(entity, dict) else None
        if not isinstance(attributes, dict):
            return None
        options = attributes.get("options")
        if not isinstance(options, list) or "fast" not in options or "locked" not in options:
            return None
        mode = entity.get("state")
        if not isinstance(mode, str) or mode not in options:
            return None
        return {"fast": ALLOWED, "locked": STOPPED}.get(mode, OTHER)

    def send(self, command):
        mode = {"start": "fast", "stop": "locked"}[command]
        self._request("services/select/select_option", {"entity_id": self.mode_entity, "option": mode})
