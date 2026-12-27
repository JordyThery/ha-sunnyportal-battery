"""Config flow: SMA ID login, plant selection, night window options."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from .api import SunnyPortalAuthError, SunnyPortalClient, SunnyPortalError
from .const import (
    CONF_DAY_END,
    CONF_DAY_START,
    CONF_NIGHT_END,
    CONF_NIGHT_START,
    CONF_PLANT_ID,
    CONF_PLANT_NAME,
    DEFAULT_DAY_END,
    DEFAULT_DAY_START,
    DEFAULT_NIGHT_END,
    DEFAULT_NIGHT_START,
    DOMAIN,
)
from .model import WindowError, normalize_time

LOGIN_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): selector.TextSelector(
            selector.TextSelectorConfig(type="email", autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): selector.TextSelector(
            selector.TextSelectorConfig(type="password", autocomplete="current-password")
        ),
    }
)


async def _login(username: str, password: str) -> tuple[SunnyPortalClient, list[dict[str, str]]]:
    client = SunnyPortalClient(username, password)
    try:
        await client.login()
        plants = await client.get_plants()
    except Exception:
        await client.close()
        raise
    return client, plants


class SunnyPortalConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._creds: dict[str, str] = {}
        self._plants: list[dict[str, str]] = []

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                client, plants = await _login(user_input[CONF_USERNAME], user_input[CONF_PASSWORD])
                await client.close()
            except SunnyPortalAuthError:
                errors["base"] = "invalid_auth"
            except (SunnyPortalError, OSError):
                errors["base"] = "cannot_connect"
            else:
                if not plants:
                    errors["base"] = "no_plants"
                else:
                    self._creds = user_input
                    self._plants = plants
                    if len(plants) == 1:
                        return await self._create(plants[0])
                    return await self.async_step_plant()
        return self.async_show_form(step_id="user", data_schema=LOGIN_SCHEMA, errors=errors)

    async def async_step_plant(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            plant = next(p for p in self._plants if p["id"] == user_input[CONF_PLANT_ID])
            return await self._create(plant)
        options = [selector.SelectOptionDict(value=p["id"], label=f"{p['name']} ({p['id']})") for p in self._plants]
        return self.async_show_form(
            step_id="plant",
            data_schema=vol.Schema(
                {vol.Required(CONF_PLANT_ID): selector.SelectSelector(selector.SelectSelectorConfig(options=options))}
            ),
        )

    async def _create(self, plant: dict[str, str]) -> ConfigFlowResult:
        await self.async_set_unique_id(plant["id"])
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=plant["name"],
            data={**self._creds, CONF_PLANT_ID: plant["id"], CONF_PLANT_NAME: plant["name"]},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            try:
                client, plants = await _login(user_input[CONF_USERNAME], user_input[CONF_PASSWORD])
                await client.close()
            except SunnyPortalAuthError:
                errors["base"] = "invalid_auth"
            except (SunnyPortalError, OSError):
                errors["base"] = "cannot_connect"
            else:
                if entry.data[CONF_PLANT_ID] not in {p["id"] for p in plants}:
                    errors["base"] = "wrong_account"  # this SMA ID doesn't have the system the entry is for
                else:
                    return self.async_update_reload_and_abort(entry, data_updates=user_input)
        schema = self.add_suggested_values_to_schema(LOGIN_SCHEMA, {CONF_USERNAME: entry.data.get(CONF_USERNAME)})
        return self.async_show_form(step_id="reauth_confirm", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SunnyPortalOptionsFlow()


def _window(values: dict[str, Any], start_key: str, end_key: str) -> dict[str, str]:
    """The start and end from the form, checked."""
    start, end = normalize_time(values[start_key]), normalize_time(values[end_key])
    if start == "24:00" or (end != "24:00" and end <= start):
        raise WindowError("no time between start and end")
    return {start_key: start, end_key: end}


class SunnyPortalOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                times = {
                    **_window(user_input, CONF_NIGHT_START, CONF_NIGHT_END),
                    **_window(user_input, CONF_DAY_START, CONF_DAY_END),
                }
            except WindowError:
                errors["base"] = "invalid_window"
            else:
                # the charging power is set with the Overnight charging power number; an older value stays as its default
                return self.async_create_entry(
                    data={**self.config_entry.options, **times}
                )
        opts = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(CONF_NIGHT_START, default=opts.get(CONF_NIGHT_START, DEFAULT_NIGHT_START)): str,
                vol.Required(CONF_NIGHT_END, default=opts.get(CONF_NIGHT_END, DEFAULT_NIGHT_END)): str,
                vol.Required(CONF_DAY_START, default=opts.get(CONF_DAY_START, DEFAULT_DAY_START)): str,
                vol.Required(CONF_DAY_END, default=opts.get(CONF_DAY_END, DEFAULT_DAY_END)): str,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
