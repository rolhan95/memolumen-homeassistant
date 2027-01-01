"""Zertifikatsprüfung: einrichten, ältere Einträge absichern, neu konfigurieren, gewechseltes Zertifikat."""

from __future__ import annotations

import logging
import ssl

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from custom_components.memolumen.config_flow import _normalize_url
from custom_components.memolumen.connection import fingerprint, https_address
from custom_components.memolumen.const import CONF_CA_CERT, CONF_DEVICE_ID, CONF_VERIFY_SSL, DOMAIN

from .certs import TestCa
from .common import POLL, MockConfigEntry, advance, make_entry, messages, settle, setup
from .frame import CA, STATE, TOKEN, FakeFrame

CA_1, CA_2, PUBLIC = TestCa(), TestCa(), TestCa("Allgemein bekannt")


@pytest.fixture
async def https(start) -> FakeFrame:
    """Rahmen im Auslieferungszustand: HTTPS mit eigener Zertifizierungsstelle."""
    return await start(FakeFrame(CA_1.server(), CA_1.pem))


@pytest.fixture
def public_ca(monkeypatch) -> None:
    """PUBLIC gilt für Home Assistant als allgemein bekannte Zertifizierungsstelle."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=PUBLIC.pem)
    monkeypatch.setattr("homeassistant.helpers.aiohttp_client.ssl_util.client_context", lambda *_, **__: context)


async def submit(hass, flow, **values):
    return await hass.config_entries.flow.async_configure(flow["flow_id"], values)


async def add(hass, url: str, check: bool = True, token: str = TOKEN):
    """Formular „Integration hinzufügen“ absenden."""
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    return await submit(hass, flow, url=url, token=token, verify_ssl=check)


def unsecured(caplog) -> list[str]:
    return [m for m in messages(caplog, logging.WARNING, "custom_components.memolumen.connection") if "nicht abgesichert" in m]


def form_default(result, key: str):
    return next(k.default() for k in result["data_schema"].schema if k == key)


# ---------- Einrichten ----------

async def test_einrichten_mit_pruefung(hass, https):
    """Vorgabe: Zertifikat wird geprüft. Der Token geht erst nach dem Bestätigen hinaus."""
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert form_default(flow, CONF_VERIFY_SSL) is True

    result = await submit(hass, flow, url=https.url, token=TOKEN)
    assert result["step_id"] == "certificate"
    assert result["description_placeholders"]["fingerprint"] == CA_1.fingerprint == fingerprint(CA_1.pem)
    assert https.tokens == []

    result = await submit(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert (data[CONF_CA_CERT].strip(), data[CONF_VERIFY_SSL], data[CONF_DEVICE_ID]) == (CA_1.pem.strip(), False, "rahmen1")
    await settle(hass)
    assert result["result"].state is ConfigEntryState.LOADED


async def test_token_mit_zeilenumbruch(hass, https):
    result = await submit(hass, await add(hass, https.url, token="a\nb"))
    assert result["errors"] == {"base": "cannot_connect"}


async def test_einrichten_ohne_pruefung(hass, https):
    """Haken bewusst entfernt: gilt dauerhaft, auch der nächste Start merkt sich kein Zertifikat."""
    result = await add(hass, https.url, check=False)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    entry = result["result"]
    await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_CA_CERT] is None
    assert entry.data[CONF_VERIFY_SSL] is False


async def test_einrichten_mit_bekanntem_zertifikat(hass, start, public_ca):
    frame = await start(FakeFrame(PUBLIC.server()))
    result = await add(hass, frame.url)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (result["data"][CONF_VERIFY_SSL], result["data"][CONF_CA_CERT]) == (True, None)
    await settle(hass)
    assert result["result"].state is ConfigEntryState.LOADED


async def test_bekanntes_zertifikat_fuer_andere_adresse(hass, start, public_ca):
    """Gültiges Zertifikat, aber für einen anderen Rechner: abgelehnt, kein Token gesendet."""
    frame = await start(FakeFrame(PUBLIC.server("192.0.2.1")))
    result = await add(hass, frame.url)
    assert result["errors"] == {"base": "certificate_invalid"}
    assert frame.tokens == []


async def test_zertifikat_stammt_nicht_von_der_angebotenen_stelle(hass, start):
    frame = await start(FakeFrame(CA_2.server(), CA_1.pem))
    result = await add(hass, frame.url)
    assert result["errors"] == {"base": "certificate_invalid"}
    assert frame.tokens == []


async def test_http_mit_pruefung_wird_abgelehnt(hass, frame):
    """Ohne Verschlüsselung gibt es nichts zu prüfen; der Haken darf das nicht vortäuschen."""
    result = await add(hass, frame.url)
    assert result["errors"] == {"base": "https_required"}
    assert frame.tokens == []

    result = await submit(hass, result, url=frame.url, token=TOKEN, verify_ssl=False)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_http_adresse_wird_zur_https_adresse(hass, frame, https):
    frame.redirect = https.url
    result = await submit(hass, await add(hass, frame.url))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_URL] == https.url
    assert frame.tokens == []


async def test_eingaben_bleiben_nach_fehler(hass, https):
    """Falscher Token: Haken und Adresse bleiben stehen, nach dem Zertifikat wird nicht noch einmal gefragt."""
    result = await submit(hass, await add(hass, https.url, token="falsch"))
    assert (result["step_id"], result["errors"]) == ("user", {"base": "invalid_auth"})
    assert form_default(result, CONF_VERIFY_SSL) is True
    assert form_default(result, CONF_URL) == https.url
    result = await submit(hass, result, url=https.url, token=TOKEN, verify_ssl=True)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_haken_bleibt_entfernt_nach_fehler(hass, https):
    result = await add(hass, https.url, check=False, token="falsch")
    assert form_default(result, CONF_VERIFY_SSL) is False


@pytest.mark.parametrize(("text", "url"), [
    ("192.168.1.50:8443", "https://192.168.1.50:8443"),
    (" HTTPS://rahmen:8443/admin/ ", "https://rahmen:8443"),
    ("http://rahmen:8080", "http://rahmen:8080"),
    ("ftp://rahmen", None), ("https://rahmen:99999", None), ("https://a:b@rahmen", None), ("https://[::1", None),
])
def test_adresse_vereinheitlichen(text, url):
    assert _normalize_url(text) == url


async def test_ungueltige_adresse(hass):
    assert (await add(hass, "ftp://rahmen"))["errors"] == {"base": "invalid_url"}


@pytest.mark.parametrize(("location", "url"), [
    ("https://rahmen:8443/api/ext/state", "https://rahmen:8443"),
    ("https://anderer:8443/api/ext/state", None), ("http://rahmen:81/", None), ("/admin/", None), ("", None),
    ("https://x@rahmen:8443/", None), ("https://rahmen:99999/", None),
])
def test_umleitung_nur_auf_denselben_rechner(location, url):
    assert https_address("http://rahmen:8080", location) == url


# ---------- Vor 2.1.0 eingerichtete Rahmen ----------

async def test_bestehender_rahmen_wird_abgesichert(hass, https):
    """Zertifizierungsstelle merken, bevor der Token gesendet wird; Entitäten bleiben, auch nach dem nächsten Start."""
    entry = make_entry(hass, https)
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_CA_CERT].strip() == CA_1.pem.strip()
    assert entry.data[CONF_VERIFY_SSL] is False  # damit läuft auch 2.0.x wieder
    assert er.async_get(hass).async_get_entity_id("switch", DOMAIN, "rahmen1_display")
    before = dict(entry.data)
    await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert dict(entry.data) == before


@pytest.mark.parametrize("offered", [None, CA_2.pem], ids=["keine", "fremde"])
async def test_bestehender_rahmen_ohne_eigene_stelle(hass, start, caplog, offered):
    """Eigenes Zertifikat in Memolumen: läuft weiter wie bisher, aber nicht stillschweigend."""
    frame = await start(FakeFrame(CA_1.server(), offered))
    entry = make_entry(hass, frame)
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert CONF_CA_CERT not in entry.data
    assert len(unsecured(caplog)) == 1


async def test_bestehender_rahmen_ohne_https(hass, frame, caplog):
    entry = make_entry(hass, frame)
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_VERIFY_SSL: True})
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert ["kein HTTPS" in m for m in unsecured(caplog)] == [True]


async def test_stoerung_beim_absichern(hass, https):
    """Zertifizierungsstelle gerade nicht abrufbar: später erneut versuchen, nicht ungeprüft weitermachen."""
    https.drop[CA] = -1
    entry = make_entry(hass, https)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert https.tokens == []
    https.drop.clear()
    await advance(hass, 60)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_CA_CERT]


async def test_https_im_laufenden_betrieb_eingeschaltet(hass, frame, https):
    entry = make_entry(hass, frame)
    await setup(hass, entry)
    frame.redirect = https.url
    await advance(hass, POLL)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_URL] == https.url
    assert entry.runtime_data.coordinator.last_update_success


async def test_bestehender_rahmen_mit_http_adresse(hass, frame, https):
    """Leitet der Rahmen um, gilt ab jetzt seine HTTPS-Adresse; über http geht kein Token mehr."""
    frame.redirect = https.url
    entry = make_entry(hass, frame)
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_URL] == https.url
    assert entry.data[CONF_CA_CERT]
    assert frame.tokens == []


async def test_umleitung_auf_fremden_rechner(hass, frame, https):
    """Der Umleitung wird nicht gefolgt, der Token bleibt hier."""
    frame.redirect = https.url.replace("127.0.0.1", "localhost")
    entry = make_entry(hass, frame)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.data[CONF_URL] == frame.url
    assert https.requests == []


# ---------- Zertifikat gewechselt ----------

async def replace(frame: FakeFrame, other: FakeFrame) -> None:
    """Unter der Adresse von frame antwortet ab jetzt other."""
    port = int(frame.url.rsplit(":", 1)[1])
    await frame.stop()
    await other.start(port)


async def test_abgelaufenes_zertifikat_derselben_stelle(hass, start):
    """Der Rahmen erneuert sein Zertifikat nur beim Start; nach langer Laufzeit darf er nicht ausfallen."""
    frame = await start(FakeFrame(CA_1.server("192.0.2.1", expired=True), CA_1.pem))
    entry = make_entry(hass, frame)
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_CA_CERT]


async def test_anderes_zertifikat_bekommt_keinen_token(hass, start, https):
    entry = make_entry(hass, https)
    await setup(hass, entry)
    other = FakeFrame(CA_2.server(), CA_2.pem)
    await replace(https, other)
    try:
        await advance(hass, POLL)
        assert not entry.runtime_data.coordinator.last_update_success
        assert other.tokens == []

        flow = hass.config_entries.flow.async_progress()[0]
        assert (flow["context"]["source"], flow["step_id"]) == ("reauth", "certificate_changed")
        result = await hass.config_entries.flow.async_configure(flow["flow_id"])
        assert result["description_placeholders"]["fingerprint"] == CA_2.fingerprint

        # Weitere Abfragen stellen keine zweite Frage
        await advance(hass, 2 * POLL)
        assert len(hass.config_entries.flow.async_progress()) == 1
        assert other.tokens == []

        # Neu eingerichteter Rahmen: auch der Token ist neu
        other.token = "neu"
        result = await submit(hass, flow)
        assert (result["step_id"], result["errors"]) == ("reauth_confirm", {})
        assert entry.data[CONF_CA_CERT].strip() == CA_1.pem.strip()
        result = await submit(hass, flow, token="neu")
        assert result["reason"] == "reauth_successful"
        await settle(hass)
        assert entry.state is ConfigEntryState.LOADED
        assert entry.data[CONF_CA_CERT].strip() == CA_2.pem.strip()
        assert entry.data[CONF_TOKEN] == "neu"
    finally:
        await other.stop()


async def test_gewechseltes_zertifikat_mit_altem_token(hass, https):
    entry = make_entry(hass, https)
    await setup(hass, entry)
    other = FakeFrame(CA_2.server(), CA_2.pem)
    await replace(https, other)
    try:
        await advance(hass, POLL)
        result = await submit(hass, hass.config_entries.flow.async_progress()[0])
        assert result["reason"] == "reauth_successful"
        await settle(hass)
        assert entry.state is ConfigEntryState.LOADED
    finally:
        await other.stop()


async def test_zertifikat_ohne_neue_stelle(hass, https):
    """Nichts zum Merken da: nur erneut prüfen, keine Umgehung. Passt es wieder, läuft der Rahmen von selbst weiter."""
    entry = make_entry(hass, https)
    await setup(hass, entry)
    other = FakeFrame(CA_2.server())
    await replace(https, other)
    try:
        await advance(hass, POLL)
        flow = hass.config_entries.flow.async_progress()[0]
        assert flow["step_id"] == "certificate_failed"
        assert (await submit(hass, flow))["step_id"] == "certificate_failed"
        assert other.tokens == []
        await replace(other, https)
        await advance(hass, 2 * POLL)
        assert entry.runtime_data.coordinator.last_update_success
        # Die offene Frage erledigt sich dann ohne neuen Token
        assert (await submit(hass, flow))["reason"] == "reauth_successful"
        await settle(hass)
        assert entry.state is ConfigEntryState.LOADED
    finally:
        await https.stop()


async def test_offene_zertifikatsfrage_und_neuer_token(hass, https):
    """Kurz antwortet ein anderer Rahmen, dann wieder der richtige, und später ändert sich dessen Token."""
    entry = make_entry(hass, https)
    await setup(hass, entry)
    other = FakeFrame(CA_2.server(), CA_2.pem)
    await replace(https, other)
    await advance(hass, POLL)
    flow = hass.config_entries.flow.async_progress()[0]
    assert flow["step_id"] == "certificate_changed"
    await replace(other, https)
    try:
        https.token = "neu"
        await advance(hass, 2 * POLL)
        result = await submit(hass, flow)
        assert (result["step_id"], result["errors"]) == ("reauth_confirm", {})
        assert (await submit(hass, flow, token="neu"))["reason"] == "reauth_successful"
        await settle(hass)
        assert entry.state is ConfigEntryState.LOADED
        assert entry.data[CONF_CA_CERT].strip() == CA_1.pem.strip()
        assert other.tokens == []
    finally:
        await https.stop()


async def test_bestaetigt_waehrend_rahmen_aus_ist(hass, https):
    """Nicht erreichbar: dieselbe Frage mit Fehler, nicht die Frage nach einem Token, der noch gilt."""
    entry = make_entry(hass, https)
    await setup(hass, entry)
    other = FakeFrame(CA_2.server(), CA_2.pem)
    await replace(https, other)
    try:
        await advance(hass, POLL)
        flow = hass.config_entries.flow.async_progress()[0]
        other.down = True
        result = await submit(hass, flow)
        assert (result["step_id"], result["errors"]) == ("certificate_changed", {"base": "cannot_connect"})
        other.down = False
        assert (await submit(hass, flow))["reason"] == "reauth_successful"
        await settle(hass)
    finally:
        await other.stop()


# ---------- Noch einmal hinzufügen, neu konfigurieren ----------

async def test_erneut_hinzufuegen_verringert_schutz_nicht(hass, https, frame):
    entry = make_entry(hass, https)
    await setup(hass, entry)
    before = dict(entry.data)
    for url in (https.url, frame.url):
        result = await add(hass, url, check=False)
        assert result["reason"] == "already_configured"
        assert dict(entry.data) == before


async def test_erneut_hinzufuegen_uebernimmt_neue_adresse(hass, https, start):
    """Mit geprüftem Zertifikat gelten Adresse und Token der neuen Eingabe."""
    entry = make_entry(hass, https)
    await setup(hass, entry)
    moved = await start(FakeFrame(CA_2.server(), CA_2.pem))
    result = await submit(hass, await add(hass, moved.url))
    assert result["reason"] == "already_configured"
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert (entry.data[CONF_URL], entry.data[CONF_CA_CERT].strip()) == (moved.url, CA_2.pem.strip())


async def test_neu_konfigurieren(hass, https, start):
    """Adresse ändern; leerer Token = bisheriger. Gleiche Zertifizierungsstelle: keine neue Frage."""
    entry = make_entry(hass, https)
    await setup(hass, entry)
    moved = await start(FakeFrame(CA_1.server(), CA_1.pem))
    flow = await entry.start_reconfigure_flow(hass)
    assert form_default(flow, CONF_VERIFY_SSL) is True
    assert TOKEN not in str([k.default for k in flow["data_schema"].schema])
    result = await submit(hass, flow, url=moved.url, verify_ssl=True)
    assert result["reason"] == "reconfigure_successful"
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert (entry.data[CONF_URL], entry.data[CONF_TOKEN], entry.data[CONF_DEVICE_ID]) == (moved.url, TOKEN, "rahmen1")


async def test_neu_konfigurieren_nach_falschem_token(hass, https):
    """Feld nach einem falschen Token geleert: Es gilt wieder der bisherige."""
    entry = make_entry(hass, https)
    await setup(hass, entry)
    flow = await entry.start_reconfigure_flow(hass)
    result = await submit(hass, flow, url=https.url, token="falsch", verify_ssl=True)
    assert result["errors"] == {"base": "invalid_auth"}
    result = await submit(hass, flow, url=https.url, verify_ssl=True)
    assert result["reason"] == "reconfigure_successful"
    await settle(hass)
    assert entry.data[CONF_TOKEN] == TOKEN


async def test_neu_konfigurieren_ohne_pruefung(hass, https):
    """Nur hier lässt sich die Prüfung bewusst ausschalten."""
    entry = make_entry(hass, https)
    await setup(hass, entry)
    result = await submit(hass, await entry.start_reconfigure_flow(hass), url=https.url, verify_ssl=False)
    assert result["reason"] == "reconfigure_successful"
    await settle(hass)
    assert entry.data[CONF_CA_CERT] is None
    assert form_default(await entry.start_reconfigure_flow(hass), CONF_VERIFY_SSL) is False


async def test_neu_konfigurieren_auf_anderen_eingerichteten_rahmen(hass, https, start):
    entry = make_entry(hass, https)
    await setup(hass, entry)
    second = await start(FakeFrame(CA_2.server(), CA_2.pem))
    second.device = {"id": "rahmen2", "name": "Zwei"}
    assert (await submit(hass, await add(hass, second.url)))["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    result = await submit(hass, await entry.start_reconfigure_flow(hass), url=second.url, verify_ssl=True)
    result = await submit(hass, result)
    assert result["reason"] == "wrong_device"
    assert entry.data[CONF_URL] == https.url
    assert second.count(STATE)


# ---------- Wiedererkennen ----------

async def test_umbenanntes_tablet_behaelt_entitaeten(hass, frame):
    entry = make_entry(hass, frame)
    await setup(hass, entry)
    registry = er.async_get(hass)
    before = {e.entity_id: e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    frame.device = {"id": "neuer-name", "name": "Neu"}
    await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert {e.entity_id: e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)} == before


async def test_frueher_umbenannte_tablets(hass, frame, start):
    """Schon vor dem Update umbenannt, und der alte Name des einen ist der neue des anderen: beide laufen weiter."""
    first = make_entry(hass, frame)
    frame.device = {"id": "kueche", "name": "Küche"}
    other = await start(FakeFrame())
    other.device = {"id": "rahmen1", "name": "Flur"}
    second = MockConfigEntry(
        domain=DOMAIN, title="Flur", unique_id="rahmen2",
        data={CONF_URL: other.url, CONF_TOKEN: TOKEN, CONF_VERIFY_SSL: False},
    )
    second.add_to_hass(hass)
    await setup(hass, first)
    await advance(hass, 60)
    assert [(e.state, e.unique_id) for e in (first, second)] == [
        (ConfigEntryState.LOADED, "kueche"), (ConfigEntryState.LOADED, "rahmen1")
    ]
    registry = er.async_get(hass)
    for entry, name in ((first, "kueche"), (second, "rahmen1")):
        assert registry.async_get(registry.async_get_entity_id("switch", DOMAIN, f"{name}_display")).config_entry_id == entry.entry_id


async def test_rahmen_gibt_sich_als_anderer_aus(hass, frame, start):
    """Ein zweiter Rahmen kann Gerät und Entitäten des ersten nicht übernehmen."""
    await setup(hass, make_entry(hass, frame))
    second = await start(FakeFrame())
    second.device = {"id": "rahmen2", "name": "Zwei"}
    result = await add(hass, second.url, check=False)
    await settle(hass)
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED

    second.device = {"id": "rahmen1", "name": "Test"}
    assert not await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert "anderer eingerichteter Rahmen" in entry.reason
    assert er.async_get(hass).async_get_entity_id("switch", DOMAIN, "rahmen2_display")


@pytest.mark.parametrize("device", [None, [], "x", {"id": 5, "name": ["x"]}, {"id": "", "name": "a\nb"}])
async def test_unbrauchbare_geraeteangaben(hass, frame, device):
    frame.device = device
    entry = make_entry(hass, frame)
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_DEVICE_ID] == entry.entry_id
