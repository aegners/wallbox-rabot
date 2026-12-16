"""Home Assistant adapter for existing Rabot and SENEC entities."""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.parse import urlsplit

from .rabot import parse_state
from .scheduler import ALLOWED, OTHER, STOPPED


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class HomeAssistant:
    def __init__(self, url, token, price_entity, mode_entity):
        root = urlsplit(url)
        if (root.scheme not in {"http", "https"} or not root.hostname or root.username is not None
                or root.path not in {"", "/"} or root.query or root.fragment):
            raise ValueError("Die Home-Assistant-Adresse muss eine HTTP(S)-Basis-URL sein.")
        if not token:
            raise ValueError("Der Home-Assistant-Token fehlt.")
        if not re.fullmatch(r"sensor\.[a-z0-9_]+", price_entity):
            raise ValueError("Eine Rabot-Sensorentität ist erforderlich.")
        if not re.fullmatch(r"select\.[a-z0-9_]+", mode_entity):
            raise ValueError("Eine SENEC-Modusentität vom Typ select ist erforderlich.")
        self.url = url.rstrip("/")
        self.token = token
        self.price_entity = price_entity
        self.mode_entity = mode_entity
        self.opener = build_opener(NoRedirect())
        self.api_path = "/api/"

    @classmethod
    def from_supervisor(cls, token, price_entity, mode_entity):
        """Use the Supervisor's Core proxy from a Home Assistant OS app."""
        connection = cls("http://supervisor", token, price_entity, mode_entity)
        connection.api_path = "/core/api/"
        return connection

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
        options = entity.get("attributes", {}).get("options", [])
        if not isinstance(options, list) or "fast" not in options or "locked" not in options:
            return None
        mode = entity.get("state")
        if mode not in options:
            return None
        return {"fast": ALLOWED, "locked": STOPPED}.get(mode, OTHER)

    def send(self, command):
        mode = {"start": "fast", "stop": "locked"}[command]
        self._request("services/select/select_option", {"entity_id": self.mode_entity, "option": mode})
