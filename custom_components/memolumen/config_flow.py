"""Einrichtung über die Oberfläche: Adresse des Rahmens, API-Token und Zertifikatsprüfung."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.components import persistent_notification, webhook
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector

from . import operation
from .api import MemolumenAuthError, MemolumenCertificateError, MemolumenError, MemolumenRedirectError
from .connection import (
    async_create_api,
    async_fetch_ca,
    async_follow_to_https,
    async_probe,
    entry_with_device,
    fingerprint,
    is_https,
    reported_device,
    security_level,
)
from .doorbell import webhook_in_use, webhook_url
from .const import (
    CONF_CA_CERT,
    CONF_DEVICE_ID,
    CONF_DOORBELL_CAMERA,
    CONF_DOORBELL_COOLDOWN,
    CONF_DOORBELL_DURATION,
    CONF_DOORBELL_SUBTITLE,
    CONF_DOORBELL_TITLE,
    CONF_DOORBELL_TRIGGERS,
    CONF_DOORBELL_WEBHOOK,
    CONF_DOORBELL_WEBHOOK_ID,
    CONF_MOTION_SENSORS,
    CONF_VERIFY_SSL,
    DEFAULT_DOORBELL_COOLDOWN,
    DEFAULT_DOORBELL_DURATION,
    DEFAULT_DOORBELL_TITLE,
    DOMAIN,
    DOORBELL_TRIGGER_DOMAINS,
)


def _normalize_url(url: str) -> str | None:
    """Eingegebene Adresse vereinheitlichen; None = ungültig."""
    url = url.strip().rstrip("/")
    if url.endswith("/admin"):
        url = url[: -len("/admin")]
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - löst bei ungültigem Port ValueError aus
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def _error_key(err: MemolumenError) -> str:
    """Fehler → Text im Formular."""
    if isinstance(err, MemolumenAuthError):
        return "invalid_auth"
    if isinstance(err, MemolumenCertificateError):
        return "certificate_invalid"
    if isinstance(err, MemolumenRedirectError):
        return "redirected"
    return "cannot_connect"


class MemolumenConfigFlow(ConfigFlow, domain=DOMAIN):
    """Einrichten, neu konfigurieren und erneut anmelden.

    Der API-Token wird erst gesendet, wenn feststeht, wie das Zertifikat geprüft wird.
    """

    VERSION = 1

    def __init__(self) -> None:
        # Zuletzt eingegebene Werte und die daraus ermittelten Daten des Eintrags
        self._input: dict[str, Any] = {}
        self._data: dict[str, Any] = {}
        # Schon bestätigte Zertifizierungsstelle, nach ihr wird nicht noch einmal gefragt
        self._confirmed: str | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MemolumenOptionsFlow()

    # ---------- Einrichten und neu konfigurieren ----------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self._connection_form()
        return await self._connect(user_input, user_input[CONF_TOKEN].strip())

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            data = self._get_reconfigure_entry().data
            self._confirmed = data.get(CONF_CA_CERT)
            self._input = {
                CONF_URL: data[CONF_URL],
                # Nur aus, wenn die Prüfung bewusst ausgeschaltet wurde
                CONF_VERIFY_SSL: bool(data.get(CONF_VERIFY_SSL) or data.get(CONF_CA_CERT, True)),
            }
            return self._connection_form()
        # Leer gelassen = bisheriger Token
        token = (user_input.get(CONF_TOKEN) or "").strip() or self._get_reconfigure_entry().data[CONF_TOKEN]
        return await self._connect(user_input, token)

    def _connection_form(self, error: str | None = None) -> ConfigFlowResult:
        """Formular mit den bisherigen Eingaben (auch nach einem Fehler, damit der Haken nicht verloren geht)."""
        values = self._input
        reconfigure = self.source == SOURCE_RECONFIGURE
        token = vol.Optional if reconfigure else vol.Required
        schema = vol.Schema({
            vol.Required(CONF_URL, default=values.get(CONF_URL, "https://")): str,
            token(CONF_TOKEN, description={"suggested_value": values.get(CONF_TOKEN)}): str,
            vol.Required(CONF_VERIFY_SSL, default=values.get(CONF_VERIFY_SSL, True)): bool,
        })
        return self.async_show_form(
            step_id="reconfigure" if reconfigure else "user",
            data_schema=schema,
            errors={"base": error} if error else {},
        )

    async def _connect(self, user_input: dict[str, Any], token: str) -> ConfigFlowResult:
        """Adresse prüfen und festlegen, wie das Zertifikat geprüft wird – noch ohne den API-Token."""
        self._input = user_input
        check = user_input[CONF_VERIFY_SSL]
        url = _normalize_url(user_input[CONF_URL])
        if url is None:
            return self._connection_form("invalid_url")
        try:
            url = await async_follow_to_https(self.hass, url)
            if check and not is_https(url):
                return self._connection_form("https_required")
            self._data = {
                CONF_URL: url, CONF_TOKEN: token, CONF_VERIFY_SSL: check, CONF_CA_CERT: None,
            }
            if check:
                try:
                    await async_probe(self.hass, self._data)
                except MemolumenCertificateError:
                    # Kein allgemein bekanntes Zertifikat: üblich, der Rahmen hat eine eigene Zertifizierungsstelle
                    ca_cert = await async_fetch_ca(self.hass, url)
                    if ca_cert is None:
                        return self._connection_form("certificate_invalid")
                    self._pin(ca_cert)
                    if ca_cert != self._confirmed:
                        return await self.async_step_certificate()
        except MemolumenError as err:
            return self._connection_form(_error_key(err))
        return await self._login()

    def _pin(self, ca_cert: str) -> None:
        # verify_ssl bleibt dabei aus: Es steht für die Prüfung mit den bekannten Zertifizierungsstellen
        self._data = {**self._data, CONF_VERIFY_SSL: False, CONF_CA_CERT: ca_cert}

    async def async_step_certificate(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Zertifikat des Rahmens zeigen und bestätigen lassen."""
        if user_input is not None:
            self._confirmed = self._data[CONF_CA_CERT]
            return await self._login()
        return self.async_show_form(
            step_id="certificate", data_schema=vol.Schema({}), description_placeholders=self._certificate_placeholders()
        )

    def _certificate_placeholders(self) -> dict[str, str]:
        return {"url": self._data[CONF_URL], "fingerprint": fingerprint(self._data[CONF_CA_CERT])}

    async def _login(self) -> ConfigFlowResult:
        """Mit dem API-Token anmelden und den Eintrag anlegen oder ändern."""
        try:
            state = await (await async_create_api(self.hass, self._data)).state()
        except MemolumenError as err:
            return self._connection_form(_error_key(err))
        device_id, name = reported_device(state)
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            if entry_with_device(self.hass, device_id, exclude=entry.entry_id):
                return self.async_abort(reason="wrong_device")
            return self.async_update_reload_and_abort(entry, data_updates=self._data)

        await self.async_set_unique_id(device_id or self._data[CONF_URL])
        if known := entry_with_device(self.hass, self.unique_id):
            return self._update_known(known)
        return self.async_create_entry(
            title=f"Memolumen {name}".strip(), data={**self._data, CONF_DEVICE_ID: device_id} if device_id else self._data
        )

    def _update_known(self, entry: ConfigEntry) -> ConfigFlowResult:
        """Rahmen noch einmal hinzugefügt: Adresse und Token übernehmen, den Schutz aber nie verringern."""
        level = security_level(self._data)
        if level == 2:
            updates = self._data
        elif level >= security_level(entry.data):
            updates = {key: self._data[key] for key in (CONF_URL, CONF_TOKEN)}
        else:
            return self.async_abort(reason="already_configured")
        if self.hass.config_entries.async_update_entry(entry, data={**entry.data, **updates}):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason="already_configured")

    # ---------- Erneut anmelden: Token geändert oder Zertifikat gewechselt ----------

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self._check_certificate()

    async def _check_certificate(self, token: str | None = None) -> ConfigFlowResult:
        """Passt das Zertifikat noch zum Eintrag? Wenn nicht, zuerst danach fragen, sonst nach dem Token.

        token: gleich damit anmelden, wenn das Zertifikat passt (die Frage nach dem Zertifikat hat sich erledigt).
        """
        data = self._get_reauth_entry().data
        self._data = {**data, CONF_TOKEN: token or data[CONF_TOKEN]}
        try:
            await async_probe(self.hass, self._data)
        except MemolumenCertificateError:
            try:
                ca_cert = await async_fetch_ca(self.hass, self._data[CONF_URL])
            except MemolumenError:
                ca_cert = None
            if ca_cert is None:
                return self._certificate_failed_form("certificate_invalid" if token else None)
            self._pin(ca_cert)
            return self._certificate_changed_form()
        except MemolumenError:
            return self._token_form()  # nicht erreichbar: zeigt das Formular nach dem Absenden
        if token is None:
            return self._token_form()
        return await self._reauthenticate(token, self._token_form)

    def _certificate_failed_form(self, error: str | None = None) -> ConfigFlowResult:
        return self._reauth_form("certificate_failed", error, {"url": self._data[CONF_URL]})

    async def async_step_certificate_failed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Zertifikat passt nicht und lässt sich nicht neu merken: nur erneut prüfen."""
        if user_input is None:
            return self._certificate_failed_form()
        return await self._check_certificate(self._data[CONF_TOKEN])

    def _certificate_changed_form(self, error: str | None = None) -> ConfigFlowResult:
        return self._reauth_form("certificate_changed", error, self._certificate_placeholders())

    async def async_step_certificate_changed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Der Rahmen hat eine andere Zertifizierungsstelle als bisher: bestätigen lassen."""
        if user_input is None:
            return self._certificate_changed_form()
        # Oft gilt der Token weiter; sonst fragt der nächste Schritt danach
        return await self._reauthenticate(self._data[CONF_TOKEN], self._certificate_changed_form)

    def _token_form(self, error: str | None = None) -> ConfigFlowResult:
        return self._reauth_form("reauth_confirm", error, fields={vol.Required(CONF_TOKEN): str})

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self._token_form()
        return await self._reauthenticate(user_input[CONF_TOKEN].strip(), self._token_form, asked=True)

    def _reauth_form(
        self, step_id: str, error: str | None, placeholders: dict[str, str] | None = None, fields: dict | None = None
    ) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id, data_schema=vol.Schema(fields or {}), errors={"base": error} if error else {},
            description_placeholders=placeholders,
        )

    async def _reauthenticate(
        self, token: str, form: Callable[[str | None], ConfigFlowResult], asked: bool = False
    ) -> ConfigFlowResult:
        """Anmelden und den Eintrag ändern; form zeigt Fehler, asked = der Token wurde gerade eingegeben."""
        entry = self._get_reauth_entry()
        data = {**self._data, CONF_TOKEN: token}
        try:
            state = await (await async_create_api(self.hass, data)).state()
        except MemolumenAuthError:
            return self._token_form("invalid_auth" if asked else None)
        except MemolumenCertificateError:
            return await self._check_certificate(token)  # inzwischen (wieder) ein anderes
        except MemolumenError as err:
            return form(_error_key(err))
        if entry_with_device(self.hass, reported_device(state)[0], exclude=entry.entry_id):
            return self.async_abort(reason="wrong_device")
        return self.async_update_reload_and_abort(
            entry, data_updates={key: data[key] for key in (CONF_TOKEN, CONF_VERIFY_SSL, CONF_CA_CERT) if key in data}
        )


class MemolumenOptionsFlow(OptionsFlowWithReload):
    """Optionen: Türklingel – Auslöser (Entitäten und/oder Webhook) und Kamera für die Einblendung am Rahmen.
    Geänderte Optionen übernimmt Home Assistant sofort durch Neuladen."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        current = dict(self.config_entry.options)
        # Betrieb & Zeitplan nur anbieten, wenn der Rahmen erreichbar ist und es unterstützt (Memolumen 3.0.0+)
        runtime = getattr(self.config_entry, "runtime_data", None)
        state = runtime.coordinator.data if runtime else None
        has_op = operation.supported(state)
        own_hook = current.get(CONF_DOORBELL_WEBHOOK_ID) if current.get(CONF_DOORBELL_WEBHOOK) else None
        if user_input is not None:
            triggers = user_input.get(CONF_DOORBELL_TRIGGERS) or []
            camera = user_input.get(CONF_DOORBELL_CAMERA)
            use_hook = bool(user_input.get(CONF_DOORBELL_WEBHOOK))
            hook_id = (user_input.get(CONF_DOORBELL_WEBHOOK_ID) or "").strip()
            if use_hook and not hook_id:
                hook_id = webhook.async_generate_id()
            user_input[CONF_DOORBELL_WEBHOOK_ID] = hook_id
            if (triggers or use_hook) and not camera:
                errors[CONF_DOORBELL_CAMERA] = "camera_required"
            elif camera and not (triggers or use_hook):
                errors["base"] = "trigger_required"
            elif use_hook and not all(ch.isalnum() or ch in "-_" for ch in hook_id):
                errors[CONF_DOORBELL_WEBHOOK_ID] = "webhook_invalid"
            elif use_hook and webhook_in_use(self.hass, hook_id, own_hook):
                errors[CONF_DOORBELL_WEBHOOK_ID] = "webhook_in_use"
            elif has_op and operation.SECTION in user_input:
                schedule, motion, err = operation.to_memolumen(user_input[operation.SECTION])
                if err:
                    errors["base"] = err
                else:
                    try:
                        await runtime.api.set_schedule_full(schedule)
                        await runtime.api.set_motion_settings(motion)
                    except MemolumenError:
                        errors["base"] = "cannot_connect"
            if not errors:
                # Betrieb & Zeitplan liegt im Rahmen, nicht in den Optionen – beim nächsten Öffnen wird neu gelesen
                data = {k: v for k, v in user_input.items() if k != operation.SECTION}
                if use_hook:
                    _notify_webhook(self.hass, hook_id)
                if runtime:
                    await runtime.coordinator.async_request_refresh()
                return self.async_create_entry(data=data)

        suggested = user_input or current
        if not suggested.get(CONF_DOORBELL_WEBHOOK_ID):
            suggested = {**suggested, CONF_DOORBELL_WEBHOOK_ID: webhook.async_generate_id()}
        # Eigene Entitäten (z. B. die Kamera-Bewegung des Rahmens) nicht anbieten – das ergäbe eine Rückkopplung
        own = [e.entity_id for e in er.async_entries_for_config_entry(er.async_get(self.hass), self.config_entry.entry_id)]
        schema = vol.Schema({
            vol.Optional(CONF_MOTION_SENSORS): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="binary_sensor", multiple=True, exclude_entities=own)
            ),
            **({vol.Required(operation.SECTION): section(operation.schema(), {"collapsed": True})} if has_op else {}),
            vol.Optional(CONF_DOORBELL_TRIGGERS): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=DOORBELL_TRIGGER_DOMAINS, multiple=True)
            ),
            vol.Optional(CONF_DOORBELL_WEBHOOK, default=False): selector.BooleanSelector(),
            vol.Optional(CONF_DOORBELL_WEBHOOK_ID): selector.TextSelector(),
            vol.Optional(CONF_DOORBELL_CAMERA): selector.EntitySelector(selector.EntitySelectorConfig(domain="camera")),
            vol.Optional(CONF_DOORBELL_DURATION, default=DEFAULT_DOORBELL_DURATION): selector.NumberSelector(
                selector.NumberSelectorConfig(min=5, max=600, step=5, unit_of_measurement="s", mode=selector.NumberSelectorMode.BOX)
            ),
            vol.Optional(CONF_DOORBELL_TITLE, default=DEFAULT_DOORBELL_TITLE): selector.TextSelector(),
            vol.Optional(CONF_DOORBELL_SUBTITLE): selector.TextSelector(),
            vol.Optional(CONF_DOORBELL_COOLDOWN, default=DEFAULT_DOORBELL_COOLDOWN): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=300, step=1, unit_of_measurement="s", mode=selector.NumberSelectorMode.BOX)
            ),
        })
        if has_op and not (user_input and operation.SECTION in user_input):
            suggested = {**suggested, operation.SECTION: operation.defaults(state)}
        hook_now = suggested.get(CONF_DOORBELL_WEBHOOK_ID) if suggested.get(CONF_DOORBELL_WEBHOOK) else None
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders={"webhook_url": webhook_url(self.hass, hook_now) if hook_now else "–"},
        )


def _notify_webhook(hass, hook_id: str) -> None:
    """Shelly-Adresse als Benachrichtigung in Home Assistant anzeigen (bleibt, bis sie geschlossen wird)."""
    url = webhook_url(hass, hook_id)
    persistent_notification.async_create(
        hass,
        f"Adresse für den Shelly (Türklingel):\n\n`{url}`\n\n"
        "**Shelly Plus/Pro/Gen3/Gen4:** Weboberfläche → Actions → neue Aktion → Auslöser „Input toggled on“ "
        "bzw. „Button push“ → Webhook/URL aufrufen → Adresse einfügen.\n\n"
        "**Shelly Gen1:** Settings → I/O URL actions → „Button switched ON url“ bzw. „Button short press url“.\n\n"
        "Die Adresse funktioniert nur im Heimnetz.",
        title="Memolumen: Türklingel per Webhook",
        notification_id=f"memolumen_webhook_{hook_id}",
    )