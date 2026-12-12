"""Regression tests for restart persistence and disconnected sensors.

A minimal fake Home Assistant runtime tests the real coordinator class, not
only its pure analyzer. No external services or user credentials are required.
"""
import asyncio
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import sys
import types

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "custom_components.heat_curve_optimizer"

def _coordinator_class(monkeypatch, stored, states):
    class FakeStore:
        saved = None
        def __init__(self, *args):
            pass
        async def async_load(self):
            return stored
        async def async_save(self, data):
            self.saved = data

    def track(hass, callback, interval):
        hass.callback = callback
        return lambda: setattr(hass, "cancelled", True)

    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = type("HomeAssistant", (), {})
    event = types.ModuleType("homeassistant.helpers.event")
    event.async_track_time_interval = track
    event.async_track_state_change_event = lambda hass, entities, callback: (setattr(hass, 'target_callback', callback) or (lambda: None))
    storage = types.ModuleType("homeassistant.helpers.storage")
    storage.Store = FakeStore
    for name, module in [
        ("homeassistant", types.ModuleType("homeassistant")),
        ("homeassistant.core", core),
        ("homeassistant.helpers", types.ModuleType("homeassistant.helpers")),
        ("homeassistant.helpers.event", event),
        ("homeassistant.helpers.storage", storage),
    ]:
        monkeypatch.setitem(sys.modules, name, module)
    name = f"{PACKAGE}.coordinator"
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "custom_components" / "heat_curve_optimizer" / "coordinator.py"
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    class States:
        def get(self, entity):
            value = states.get(entity)
            return None if value is None else types.SimpleNamespace(state=value)
    hass = types.SimpleNamespace(states=States(), cancelled=False)
    entry = types.SimpleNamespace(entry_id="test", data={
        "outdoor_temperature": "sensor.outdoor",
        "target_temperature": "sensor.target",
        "floor_heating_temperatures": ["sensor.aqara"],
        "radiator_temperatures": ["sensor.supla"],
        "sample_interval_minutes": 5, "analysis_hours": 24,
    })
    return module.HeatCurveOptimizerCoordinator, hass, entry

def _states():
    return {"sensor.outdoor": "3", "sensor.target": "22",
            "sensor.aqara": "21.4", "sensor.supla": "21.5"}

def test_restart_discards_old_samples(monkeypatch):
    old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    klass, hass, entry = _coordinator_class(monkeypatch, {
        "samples": [{"timestamp": old, "valid": True, "outdoor": 3.0,
                     "target": 22.0, "floor": [21.0], "radiator": [21.0]}]
    }, _states())
    coordinator = klass(hass, entry)
    asyncio.run(coordinator.async_initialize())
    assert len(coordinator.samples) == 0
    assert coordinator.result["status"] == "paused"
    assert not coordinator.collection_enabled
    asyncio.run(coordinator.async_shutdown())
    assert hass.cancelled

def test_disconnect_blocks_recommendation_and_recovery(monkeypatch):
    values = _states()
    klass, hass, entry = _coordinator_class(monkeypatch, None, values)
    coordinator = klass(hass, entry)
    asyncio.run(coordinator.async_initialize())
    asyncio.run(coordinator.async_set_collection_enabled(True))
    values["sensor.supla"] = "unavailable"
    asyncio.run(coordinator.async_collect())
    assert coordinator.result["status"] == "invalid_data"
    assert "adjustment" not in coordinator.result
    assert coordinator.result["issues"]
    values["sensor.supla"] = "21.5"
    asyncio.run(coordinator.async_collect())
    assert coordinator.result["status"] == "insufficient_data"
    asyncio.run(coordinator.async_shutdown())


def test_target_change_rebases_all_valid_samples_without_erasing_history(monkeypatch):
    values = _states()
    klass, hass, entry = _coordinator_class(monkeypatch, None, values)
    coordinator = klass(hass, entry)
    asyncio.run(coordinator.async_initialize())
    asyncio.run(coordinator.async_set_collection_enabled(True))
    now = datetime.now(timezone.utc)
    sample = coordinator.samples[0]
    coordinator.samples = [
        {**sample, "timestamp": (now - timedelta(minutes=5 * i)).isoformat()}
        for i in range(1, 289)
    ]
    history = [{"outdoor": 3.0, "error": 0.6, "adjustment": 1.0, "confidence": 0.8}]
    coordinator.recommendation_history = history.copy()
    values["sensor.target"] = "21.5"
    event = types.SimpleNamespace(data={
        "old_state": types.SimpleNamespace(state="22"),
        "new_state": types.SimpleNamespace(state="21.5"),
    })
    asyncio.run(hass.target_callback(event))
    assert coordinator.result["status"] == "ready"
    assert coordinator.result["target_average"] == 21.5
    assert coordinator.result["previous_target"] == 22.0
    assert coordinator.result["zones"]["floor"]["error"] == 0.1
    assert coordinator.result["adjustment"] == 0
    assert coordinator.result["coverage"] >= 0.99
    assert coordinator.result["eligible_samples"] == len(coordinator.samples)
    assert all(s["target"] == 22.0 for s in coordinator.samples)
    assert coordinator.recommendation_history == history
    assert coordinator.result["stabilization_remaining_hours"] == 0
    assert coordinator._store.saved["target_changed_at"]
    asyncio.run(coordinator.async_shutdown())


def test_dashboard_history_import_can_repeat_without_reset(monkeypatch):
    klass, hass, entry = _coordinator_class(monkeypatch, None, _states())
    coordinator = klass(hass, entry)
    calls = []
    stamp = datetime.now(timezone.utc) - timedelta(minutes=10)
    async def import_history(hass, data, now, hours, minutes):
        calls.append(hours)
        return ([{"timestamp": stamp.isoformat(), "valid": True,
                  "outdoor": 3.0, "target": 22.0, "floor": [21.4],
                  "radiator": [21.5], "source": "recorder"}], 22.0, None, None)
    monkeypatch.setattr(sys.modules[f"{PACKAGE}.coordinator"],
                        "async_import_history", import_history)
    asyncio.run(coordinator.async_initialize())
    history = [{"outdoor": 3.0, "error": 0.6, "adjustment": 1.0, "confidence": 0.8}]
    coordinator.recommendation_history = history.copy()
    asyncio.run(coordinator.async_select_data_source("history", 48))
    assert coordinator.result["history_import_status"] == "imported"
    assert coordinator.result["analysis_hours"] == 48
    assert coordinator.result["stored_samples"] == 1
    asyncio.run(coordinator.async_select_data_source("history", 48))
    assert calls == [48, 48]
    assert len(coordinator.samples) == 1
    assert coordinator.recommendation_history == history
    assert coordinator._store.saved["history_mode_override"] == "history"
    assert coordinator._store.saved["history_hours_override"] == 48
    asyncio.run(coordinator.async_select_data_source("live"))
    assert coordinator.result["history_mode"] == "live"
    assert coordinator.recommendation_history == history
    assert coordinator.collection_enabled
    assert calls == [48, 48]
    asyncio.run(coordinator.async_shutdown())
