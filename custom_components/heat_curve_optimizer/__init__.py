"""Heat Curve Optimizer integration."""
from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.exceptions import HomeAssistantError
import voluptuous as vol

from .const import DOMAIN
from .coordinator import HeatCurveOptimizerCoordinator

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.SWITCH, Platform.BUTTON]
FRONTEND_URL = "/heat_curve_optimizer/heat-curve-dashboard-card.js"
FRONTEND_FILE = Path(__file__).parent / "frontend" / "heat-curve-dashboard-card.js"


async def _async_register_frontend(hass: HomeAssistant) -> None:
    """Expose the bundled dashboard card and register it as a Lovelace module."""
    if hass.data.get(DOMAIN, {}).get("_frontend_registered"):
        return

    await hass.http.async_register_static_paths(
        [StaticPathConfig(FRONTEND_URL, str(FRONTEND_FILE), cache_headers=False)]
    )

    # LovelaceData is an object (not a mapping) in modern Home Assistant.
    # In storage mode, register once and preserve all existing resources.
    # In YAML resource mode, the collection is read-only; use the frontend
    # extra module registration rather than modifying the user's YAML.
    try:
        lovelace = hass.data.get("lovelace")
        resources = (
            lovelace.get("resources")
            if isinstance(lovelace, dict)
            else getattr(lovelace, "resources", None)
        )
        if resources is not None and hasattr(resources, "async_create_item"):
            # Important: load persisted resources BEFORE async_items/create.
            # Otherwise creating a resource can overwrite existing entries.
            if not getattr(resources, "loaded", False):
                await resources.async_get_info()
            existing = resources.async_items()
            if not any(
                item.get("url", "").split("?")[0] == FRONTEND_URL
                for item in existing
            ):
                await resources.async_create_item(
                    {"res_type": "module", "url": FRONTEND_URL}
                )
        else:
            add_extra_js_url(hass, FRONTEND_URL)
            _LOGGER.info(
                "dashboard card loaded as frontend module (YAML Lovelace resources)"
            )
    except Exception:
        # Frontend failures must never stop the heating advisor itself.
        _LOGGER.exception("Could not automatically register dashboard card")

    hass.data.setdefault(DOMAIN, {})["_frontend_registered"] = True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})
    await _async_register_frontend(hass)

    coordinator = HeatCurveOptimizerCoordinator(hass, entry)
    await coordinator.async_initialize()
    hass.data[DOMAIN][entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    if not hass.services.has_service(DOMAIN, 'select_data_source'):
        async def select_data_source(call):
            entity = er.async_get(hass).async_get(call.data['entity_id'])
            coordinator = hass.data[DOMAIN].get(entity.config_entry_id) if entity and entity.platform == DOMAIN else None
            if not isinstance(coordinator, HeatCurveOptimizerCoordinator):
                raise HomeAssistantError('Select a Heat Curve Optimizer entity from a loaded integration.')
            if call.data['mode'] == 'history' and not call.data.get('confirm_heating'):
                raise HomeAssistantError('Confirm heating was active during the selected period.')
            await coordinator.async_select_data_source(call.data['mode'], call.data.get('hours'))
        async_register_admin_service(hass, DOMAIN, 'select_data_source', select_data_source,
            schema=vol.Schema({vol.Required('entity_id'): str,
                               vol.Required('mode'): vol.In(['history', 'live']),
                               vol.Optional('hours', default=24): vol.In([24, 48, 72, 168]),
                               vol.Optional('confirm_heating', default=False): bool}))
    return True


async def _async_options_updated(hass, entry):
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator:
        coordinator.history_mode_override = None
        coordinator.history_hours_override = None
        await coordinator._save()
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.async_shutdown()
    return unloaded
