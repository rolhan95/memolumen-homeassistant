"""Verbindung zum Rahmen absichern: Zertifikat prüfen, Zertifizierungsstelle merken, Gerät wiedererkennen."""

from __future__ import annotations

import hashlib
import logging
import re
import ssl
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    MemolumenApi,
    MemolumenCertificateError,
    MemolumenConnectionError,
    MemolumenError,
    MemolumenRedirectError,
    one_line,
)
from .const import CONF_CA_CERT, CONF_VERIFY_SSL, DOMAIN

_LOGGER = logging.getLogger(__name__)

_PEM = re.compile(r"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----")
# OpenSSL: X509_V_FLAG_NO_CHECK_TIME (im Modul ssl nicht benannt)
_NO_CHECK_TIME = 0x200000


def pinned_context(ca_cert: str) -> ssl.SSLContext:
    """Nur Zertifikate dieser einen Zertifizierungsstelle annehmen.

    Sie gehört zu genau einem Rahmen und stellt nur dessen Zertifikat aus. Der Rechnername wird deshalb nicht verglichen
    (die Adresse kann ein Name sein, den der Rahmen nicht kennt), ebenso die Laufzeit: Der Rahmen erneuert sein
    Zertifikat nur beim Start und soll nach langer Laufzeit oder bei falsch gehender Uhr nicht ausfallen.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # verlangt ein gültiges Zertifikat, lädt keine bekannten Stellen
    context.check_hostname = False
    context.verify_flags |= _NO_CHECK_TIME
    context.load_verify_locations(cadata=ca_cert)
    return context


def fingerprint(ca_cert: str) -> str:
    """SHA-256-Fingerabdruck, Bytes durch Doppelpunkt getrennt."""
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(ca_cert)).digest().hex(":").upper()


def is_https(url: str) -> bool:
    return url.lower().startswith("https://")


def security_level(data: Mapping[str, Any]) -> int:
    """0 = unverschlüsselt, 1 = verschlüsselt ohne Prüfung, 2 = Zertifikat wird geprüft."""
    if not is_https(data[CONF_URL]):
        return 0
    return 2 if data.get(CONF_CA_CERT) or data.get(CONF_VERIFY_SSL) else 1


async def async_create_api(hass: HomeAssistant, data: Mapping[str, Any]) -> MemolumenApi:
    """Client mit der Zertifikatsprüfung, die für diesen Rahmen gilt."""
    ca_cert = data.get(CONF_CA_CERT)
    tls: bool | ssl.SSLContext = (
        await hass.async_add_executor_job(pinned_context, ca_cert) if ca_cert else bool(data.get(CONF_VERIFY_SSL))
    )
    # Die Sitzung ohne Prüfung würde auch bei tls=True nicht prüfen, daher passend wählen
    session = async_get_clientsession(hass, verify_ssl=tls is not False)
    return MemolumenApi(session, data[CONF_URL], data[CONF_TOKEN], tls)


async def async_probe(hass: HomeAssistant, data: Mapping[str, Any]) -> None:
    """Verbindung und Zertifikat prüfen, ohne den API-Token zu senden."""
    await (await async_create_api(hass, {**data, CONF_TOKEN: ""})).probe()


def https_address(url: str, location: str) -> str | None:
    """HTTPS-Adresse, auf die ein Rahmen von http:// umleitet – nur, wenn es derselbe Rechner ist."""
    try:
        old, new = urlsplit(url), urlsplit(location)
        new.port  # noqa: B018 - löst bei ungültigem Port ValueError aus
    except ValueError:
        return None
    if old.scheme.lower() != "http" or new.scheme != "https" or not new.hostname or new.hostname != old.hostname or "@" in new.netloc:
        return None
    return f"https://{new.netloc}{old.path}"


async def async_follow_to_https(hass: HomeAssistant, url: str) -> str:
    """Leitet der Rahmen eine http-Adresse auf HTTPS um, dessen HTTPS-Adresse liefern, sonst die bisherige."""
    if is_https(url):
        return url
    try:
        await async_probe(hass, {CONF_URL: url})
    except MemolumenRedirectError as err:
        return https_address(url, err.location) or url
    return url


async def async_fetch_ca(hass: HomeAssistant, url: str) -> str | None:
    """Zertifizierungsstelle des Rahmens holen; None, wenn er keine hat oder sein Zertifikat nicht von ihr stammt."""
    api = await async_create_api(hass, {CONF_URL: url, CONF_TOKEN: ""})
    found = _PEM.findall(await api.ca_certificate() or "")
    if len(found) != 1:
        return None
    try:
        await async_probe(hass, {CONF_URL: url, CONF_CA_CERT: found[0]})
    except (MemolumenCertificateError, ssl.SSLError, ValueError):
        return None
    return found[0]


async def async_secure_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Vor 2.1.0 eingerichteten Rahmen absichern: HTTPS-Adresse übernehmen und seine Zertifizierungsstelle merken.

    Läuft, bevor der API-Token gesendet wird. Ist der Rahmen gerade nicht erreichbar, wartet die Einrichtung, statt
    ungeprüft weiterzumachen. Hat er keine eigene Zertifizierungsstelle, läuft er wie bisher, mit einer Warnung.
    """
    if CONF_CA_CERT in entry.data and is_https(entry.data[CONF_URL]):
        return
    updates: dict[str, Any] = {}
    try:
        url = await async_follow_to_https(hass, entry.data[CONF_URL])
        if url != entry.data[CONF_URL]:
            updates[CONF_URL] = url
        if is_https(url) and not entry.data.get(CONF_VERIFY_SSL) and CONF_CA_CERT not in entry.data:
            if ca_cert := await async_fetch_ca(hass, url):
                updates[CONF_CA_CERT] = ca_cert
    except MemolumenConnectionError as err:
        raise ConfigEntryNotReady(str(err)) from err
    except MemolumenError as err:
        _LOGGER.debug("Memolumen: Absichern von %s nicht möglich: %s", entry.title, err)
    data = {**entry.data, **updates}
    if updates:
        hass.config_entries.async_update_entry(entry, data=data)
    if security_level(data) < 2 and CONF_CA_CERT not in data:  # eingetragenes None = bewusst so gewählt
        _LOGGER.warning(
            "Memolumen: Die Verbindung zu %s ist nicht abgesichert (%s). Ändern oder bewusst so belassen: "
            "Einstellungen → Geräte & Dienste → Memolumen → Neu konfigurieren",
            entry.title, "das Zertifikat wird nicht geprüft" if is_https(data[CONF_URL]) else "kein HTTPS",
        )
    if CONF_CA_CERT in updates:
        _LOGGER.info(
            "Memolumen: Zertifizierungsstelle von %s gemerkt, das Zertifikat wird ab jetzt geprüft (SHA-256 %s)",
            entry.title, fingerprint(updates[CONF_CA_CERT]),
        )


def reported_device(state: Mapping[str, Any]) -> tuple[str | None, str]:
    """Kennung und Name, die der Rahmen meldet – nur brauchbare Texte."""
    device = state.get("device")
    if not isinstance(device, dict):
        return None, ""
    device_id, name = device.get("id"), device.get("name")
    return (
        device_id if isinstance(device_id, str) and device_id else None,
        one_line(name, 100) if isinstance(name, str) else "",
    )


def entry_with_device(hass: HomeAssistant, device_id: str | None, exclude: str | None = None) -> ConfigEntry | None:
    """Eingerichteter Rahmen mit dieser Kennung (exclude = entry_id, die nicht zählt)."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if device_id and entry.entry_id != exclude and device_id == entry.unique_id:
            return entry
    return None
