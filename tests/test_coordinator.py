"""Integration tests for the coordinator's session handling.

The important behaviour here is defensive: the portal must not be hammered with
login attempts, because a locked Mitnetz account is a far worse outcome than a
temporarily unavailable sensor.
"""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.components import persistent_notification as pn
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.mitnetz_edm.api import (
    MitnetzApiError,
    MitnetzAuthError,
    MitnetzSessionExpiredError,
)
from custom_components.mitnetz_edm.const import DOMAIN

from .conftest import LINE_BEZUG, LINE_MAX_EINSPEISUNG

#: Created by versions up to 1.1.0 after three failed logins.
LEGACY_NOTIFICATION_ID = f"{DOMAIN}_login_failed"


@pytest.fixture(autouse=True)
def _env(integration_env):
    yield


def notifications(hass):
    # Persistent notifications are no longer entities; they live in hass.data.
    return pn._async_get_or_create_notifications(hass)


# ------------------------------------------------------- session recovery ---


async def test_expired_session_triggers_relogin(hass, init_integration, mock_api):
    """A mid-update expiry must re-login once and then succeed."""
    coordinator = init_integration.runtime_data.coordinator
    mock_api.login.reset_mock()

    calls = {"count": 0}

    async def _fail_once(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise MitnetzSessionExpiredError("session gone")
        return await _original()

    original_points = mock_api.get_measurement_points.return_value

    async def _original():
        return original_points

    mock_api.get_measurement_points.side_effect = _fail_once

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    mock_api.login.assert_awaited_once()
    assert coordinator.last_update_success is True


async def test_relogin_not_attempted_while_session_valid(
    hass, init_integration, mock_api
):
    """No redundant logins on a healthy poll."""
    coordinator = init_integration.runtime_data.coordinator
    mock_api.login.reset_mock()

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    mock_api.login.assert_not_awaited()


async def test_session_expiring_again_after_relogin_fails_the_update(
    hass, init_integration, mock_api
):
    """One fresh login per poll; a second expiry is a portal error."""
    coordinator = init_integration.runtime_data.coordinator
    mock_api.login.reset_mock()
    mock_api.get_measurement_points.side_effect = MitnetzSessionExpiredError("gone")

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    mock_api.login.assert_awaited_once()
    assert isinstance(coordinator.last_exception, UpdateFailed)


async def test_session_expiring_right_after_login_does_not_login_again(
    hass, init_integration, mock_api
):
    coordinator = init_integration.runtime_data.coordinator
    mock_api.login.reset_mock()
    mock_api.is_logged_in = False
    mock_api.get_measurement_points.side_effect = MitnetzSessionExpiredError("gone")

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    mock_api.login.assert_awaited_once()
    assert isinstance(coordinator.last_exception, UpdateFailed)


# ------------------------------------------------------ rejected login ---


def reauth_flows(hass):
    return [
        flow
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if flow["context"]["source"] == SOURCE_REAUTH
    ]


async def test_rejected_login_starts_reauth_after_one_attempt(
    hass, init_integration, mock_api
):
    """A refused password is not repeated: that is how accounts get locked."""
    coordinator = init_integration.runtime_data.coordinator
    mock_api.login.reset_mock()
    mock_api.is_logged_in = False
    mock_api.login.side_effect = MitnetzAuthError("bad credentials")

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    mock_api.login.assert_awaited_once()
    assert isinstance(coordinator.last_exception, ConfigEntryAuthFailed)
    assert len(reauth_flows(hass)) == 1


async def test_no_further_logins_after_rejection(
    hass, init_integration, mock_api, freezer
):
    """Polling stops until the user has entered a new password."""
    coordinator = init_integration.runtime_data.coordinator
    mock_api.login.reset_mock()
    mock_api.is_logged_in = False
    mock_api.login.side_effect = MitnetzAuthError("bad credentials")

    await coordinator.async_refresh()
    await hass.async_block_till_done()
    for _ in range(3):
        freezer.tick(coordinator.update_interval + timedelta(seconds=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    mock_api.login.assert_awaited_once()


async def test_rejected_login_at_setup_starts_reauth(
    hass, mock_api, mock_statistics, config_entry_data, config_entry_options
):
    mock_api.is_logged_in = False
    mock_api.login.side_effect = MitnetzAuthError("bad credentials")
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=config_entry_data,
        options=config_entry_options,
        unique_id="test-user",
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    mock_api.login.assert_awaited_once()
    assert len(reauth_flows(hass)) == 1


async def test_rejected_login_creates_no_notification(hass, init_integration, mock_api):
    """The reauthentication flow replaces the old "login failed" notice."""
    coordinator = init_integration.runtime_data.coordinator
    mock_api.is_logged_in = False
    mock_api.login.side_effect = MitnetzAuthError("bad credentials")

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert LEGACY_NOTIFICATION_ID not in notifications(hass)


async def test_successful_login_dismisses_legacy_notification(
    hass, init_integration, mock_api
):
    """A notice left by an older version goes away once signing in works."""
    coordinator = init_integration.runtime_data.coordinator
    pn.async_create(hass, "login failed", notification_id=LEGACY_NOTIFICATION_ID)
    mock_api.is_logged_in = False

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert LEGACY_NOTIFICATION_ID not in notifications(hass)


# ------------------------------------------------- portal and network errors ---


@pytest.mark.parametrize(
    "failing_call",
    ["login", "get_measurement_points", "get_timeseries"],
)
async def test_portal_error_fails_the_update_without_reauth(
    hass, init_integration, mock_api, failing_call
):
    """Maintenance pages and timeouts say nothing about the credentials."""
    coordinator = init_integration.runtime_data.coordinator
    mock_api.login.reset_mock()
    mock_api.is_logged_in = False
    getattr(mock_api, failing_call).side_effect = MitnetzApiError("Timeout")

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    mock_api.login.assert_awaited_once()
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert not reauth_flows(hass)


async def test_outage_and_recovery_are_logged_once(
    hass, init_integration, mock_api, caplog
):
    """No error and no traceback on every poll while the portal is down."""
    caplog.set_level(logging.INFO, logger="custom_components.mitnetz_edm")
    coordinator = init_integration.runtime_data.coordinator
    mock_api.get_measurement_points.side_effect = MitnetzApiError("HTTP 503")

    for _ in range(3):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    mock_api.get_measurement_points.side_effect = None
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    records = [r for r in caplog.records if r.name.startswith("custom_components")]
    errors = [r for r in records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info is None
    assert sum("recovered" in r.getMessage() for r in records) == 1


async def test_recovers_on_later_poll(hass, init_integration, mock_api):
    """After a failure the integration must heal itself without a restart."""
    coordinator = init_integration.runtime_data.coordinator
    mock_api.is_logged_in = False
    mock_api.login.side_effect = MitnetzApiError("Timeout")

    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success is False

    mock_api.login.side_effect = None

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.last_update_success is True


# ----------------------------------------------------------- reload window ---


async def test_reload_window_used_on_first_fetch(
    hass, init_integration, mock_api, config_entry_options
):
    """The first poll reaches back at least by the configured window.

    It goes further when needed: to a full hour, and to local midnight two days
    ago, so provisional portal values get re-fetched once they are final.
    """
    from custom_components.mitnetz_edm.const import (
        CONF_RELOAD_WINDOW,
        FINALISATION_LOOKBACK_DAYS,
    )

    window = timedelta(minutes=config_entry_options[CONF_RELOAD_WINDOW])
    _, kwargs = mock_api.get_timeseries.await_args_list[0]
    start = dt_util.as_local(kwargs["start"])
    span = kwargs["end"] - start

    assert span >= window
    assert (start.minute, start.second, start.microsecond) == (0, 0, 0)
    local_end = dt_util.as_local(kwargs["end"])
    assert start <= dt_util.start_of_local_day(
        local_end.date() - timedelta(days=FINALISATION_LOOKBACK_DAYS)
    )


async def test_overlap_applied_on_subsequent_fetch(hass, init_integration, mock_api):
    """Later polls re-fetch from the last known timestamp minus the overlap.

    This is what lets late-arriving meter values get corrected.
    """
    coordinator = init_integration.runtime_data.coordinator
    mock_api.get_timeseries.reset_mock()

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    last_known = coordinator.data.lines[LINE_BEZUG].last_timestamp
    bezug_call = next(
        kwargs
        for _, kwargs in mock_api.get_timeseries.await_args_list
        if kwargs["line"] == LINE_BEZUG
    )

    assert bezug_call["start"] < last_known


# --------------------------------------------------------------- statistics ---


async def test_statistics_imported_for_every_line(
    hass, init_integration, mock_statistics
):
    imported_lines = {
        call_.kwargs["line_id"] for call_ in mock_statistics.await_args_list
    }
    assert LINE_BEZUG in imported_lines
    assert LINE_MAX_EINSPEISUNG in imported_lines


async def test_statistics_receive_all_interval_points(
    hass, init_integration, mock_statistics
):
    """Every fetched interval must be handed to statistics, not just the last."""
    max_call = next(
        call_
        for call_ in mock_statistics.await_args_list
        if call_.kwargs["line_id"] == LINE_MAX_EINSPEISUNG
    )
    assert len(max_call.kwargs["points"]) == 4


async def test_statistics_failure_does_not_break_update(
    hass, init_integration, mock_statistics
):
    """Statistics are best effort; a failure must not take the sensors down."""
    coordinator = init_integration.runtime_data.coordinator
    mock_statistics.side_effect = RuntimeError("recorder unavailable")

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.last_update_success is True


# ------------------------------------------------------------------ unload ---


async def test_entry_unloads_cleanly(hass, init_integration):
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.const import STATE_UNAVAILABLE

    assert await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()

    assert init_integration.state is ConfigEntryState.NOT_LOADED
    # Home Assistant keeps a restored placeholder state after unloading.
    assert hass.states.get("sensor.mitnetz_strom_edm_import").state == STATE_UNAVAILABLE
