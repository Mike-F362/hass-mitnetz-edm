"""Config flow for the Mitnetz Strom EDM integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import aiohttp
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_create_clientsession
import voluptuous as vol

from .api import MitnetzApiError, MitnetzAuthError, MitnetzEdmApiClient
from .const import (
    CONF_RELOAD_WINDOW,
    CONF_STALE_INTERVALS,
    CONF_TIMEOUT,
    CONF_UPDATE_INTERVAL,
    DEFAULT_RELOAD_WINDOW_HOURS,
    DEFAULT_STALE_INTERVALS,
    DEFAULT_TIMEOUT_SEC,
    DEFAULT_UPDATE_INTERVAL_MIN,
    DOMAIN,
    MAX_RELOAD_WINDOW_MIN,
    MAX_STALE_INTERVALS,
    MAX_UPDATE_INTERVAL_MIN,
    MIN_RELOAD_WINDOW_MIN,
    MIN_STALE_INTERVALS,
    MIN_UPDATE_INTERVAL_MIN,
)

_LOGGER = logging.getLogger(__name__)


class MitnetzEdmConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the initial setup flow."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect credentials and polling options, verifying the login."""
        errors: dict[str, str] = {}

        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_USERNAME].lower())
            self._abort_if_unique_id_configured()

            error = await self._async_try_login(
                user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if error:
                errors["base"] = error
            else:
                return self.async_create_entry(
                    title=user_input[CONF_USERNAME],
                    data={
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                    options={
                        CONF_UPDATE_INTERVAL: user_input[CONF_UPDATE_INTERVAL],
                        CONF_RELOAD_WINDOW: user_input[CONF_RELOAD_WINDOW],
                        CONF_STALE_INTERVALS: user_input[CONF_STALE_INTERVALS],
                        CONF_TIMEOUT: user_input[CONF_TIMEOUT],
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_USERNAME): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Required(
                    CONF_UPDATE_INTERVAL, default=DEFAULT_UPDATE_INTERVAL_MIN
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_UPDATE_INTERVAL_MIN, max=MAX_UPDATE_INTERVAL_MIN),
                ),
                vol.Required(
                    CONF_RELOAD_WINDOW, default=DEFAULT_RELOAD_WINDOW_HOURS * 60
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_RELOAD_WINDOW_MIN, max=MAX_RELOAD_WINDOW_MIN),
                ),
                vol.Required(
                    CONF_STALE_INTERVALS, default=DEFAULT_STALE_INTERVALS
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_STALE_INTERVALS, max=MAX_STALE_INTERVALS),
                ),
                vol.Required(CONF_TIMEOUT, default=DEFAULT_TIMEOUT_SEC): vol.All(
                    vol.Coerce(int), vol.Range(min=5, max=120)
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(
        self, _entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication after the portal rejected the password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password of the account the entry belongs to."""
        errors: dict[str, str] = {}
        reauth_entry = self._get_reauth_entry()
        username = reauth_entry.data[CONF_USERNAME]

        if user_input is not None:
            error = await self._async_try_login(username, user_input[CONF_PASSWORD])
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={CONF_USERNAME: username},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user update the stored username/password.

        The user name may change only in spelling (the portal ignores case);
        another account needs an entry of its own, or the entry's unique ID
        would no longer match the account it polls.
        """
        errors: dict[str, str] = {}
        reconfigure_entry = self._get_reconfigure_entry()

        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_USERNAME].lower())
            self._abort_if_unique_id_mismatch(reason="wrong_account")

            error = await self._async_try_login(
                user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    reconfigure_entry,
                    data={
                        CONF_USERNAME: user_input[CONF_USERNAME],
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_USERNAME, default=reconfigure_entry.data[CONF_USERNAME]
                ): str,
                vol.Required(CONF_PASSWORD): str,
            }
        )
        return self.async_show_form(
            step_id="reconfigure", data_schema=schema, errors=errors
        )

    async def _async_try_login(self, username: str, password: str) -> str | None:
        """Sign in with the given credentials; return a form error key or None."""
        client = MitnetzEdmApiClient(
            session=async_create_clientsession(self.hass),
            username=username,
            password=password,
            timeout=DEFAULT_TIMEOUT_SEC,
        )
        try:
            await client.login()
        except MitnetzAuthError:
            return "invalid_auth"
        # The client translates timeouts and network errors; catching them here
        # as well keeps a slip in the client from ending the flow in a traceback.
        except (MitnetzApiError, aiohttp.ClientError, TimeoutError):
            return "cannot_connect"
        except Exception:  # Flow boundary: show "unknown", keep the traceback.
            _LOGGER.exception("Unexpected error while signing in")
            return "unknown"
        return None

    @staticmethod
    def async_get_options_flow(_config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow handler.

        Imported lazily to keep the config flow importable on its own.
        """
        from .options_flow import MitnetzEdmOptionsFlow

        return MitnetzEdmOptionsFlow()
