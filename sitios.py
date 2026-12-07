import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

import httpx2


@dataclass(frozen=True)
class Site:
    id: str
    name: str
    url: str
    activity: str
    expected_language: str
    identity_elements: tuple[str, ...]


def can_observe(url: str) -> bool:
    target = urlsplit(url)
    return target.scheme == "http" and (
        target.hostname == "127.0.0.1" or (
            target.hostname == "laboratorio" and url == os.getenv("MONITOR_LAB_URL")
        )
    )


def load_sites(path: Path) -> dict[str, Site]:
    try:
        entries = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError) as error:
        raise ValueError("No se pudo leer el archivo JSON de sitios.") from error

    if not isinstance(entries, list) or not 1 <= len(entries) <= 3:
        raise ValueError("Configura entre uno y tres sitios en una lista JSON.")

    sites = {}
    for position, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"El sitio {position} debe ser un objeto JSON.")
        try:
            site = Site(**entry)
        except TypeError as error:
            raise ValueError(f"Revisa los campos del sitio {position}.") from error

        fields = (site.id, site.name, site.url, site.activity, site.expected_language)
        if any(not isinstance(field, str) or not field.strip() for field in fields):
            raise ValueError(f"Completa los campos de texto del sitio {position}.")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", site.id) or site.id in sites:
            raise ValueError(f"El identificador del sitio {position} debe ser válido y único.")
        if not isinstance(site.identity_elements, list) or not site.identity_elements or any(
            not isinstance(element, str) or not element.strip()
            for element in site.identity_elements
        ):
            raise ValueError(f"Indica elementos de identidad para el sitio {position}.")

        try:
            url = httpx2.URL(site.url)
        except httpx2.InvalidURL as error:
            raise ValueError(f"La URL del sitio {position} es inválida.") from error
        if url.scheme not in ("http", "https") or not url.host or url.userinfo:
            raise ValueError(f"Usa una URL HTTP o HTTPS sin credenciales para el sitio {position}.")

        sites[site.id] = replace(site, url=str(url), identity_elements=tuple(site.identity_elements))

    return sites
