"""Sample collection and conservative local persistence."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_interval, async_track_state_change_event
from asyncio import Lock
import logging
from .recorder_history import async_import_history

_LOGGER = logging.getLogger(__name__)
from statistics import fmean
from homeassistant.helpers.storage import Store
from .algorithm import analyze
from .const import (
    CONF_ANALYSIS_HOURS, CONF_FLOOR_TEMPS, CONF_OUTDOOR_TEMP, CONF_RADIATOR_TEMPS,
    CONF_SAMPLE_INTERVAL, CONF_TARGET_TEMP, CONF_SUPPLY_TEMP, CONF_RETURN_TEMP, CONF_THERMOSTATS, DEFAULT_ANALYSIS_HOURS,
    DEFAULT_SAMPLE_INTERVAL, DOMAIN, STORAGE_SCHEMA_VERSION, STORAGE_VERSION,
)
from .validation import validate_sample
from .learning import build_house_profile, estimate_response_hours, evaluate_change, recommendation_snapshot, new_change
from .advanced import room_diagnostics, hydraulic_diagnostics, thermostat_diagnostics, curve_shape_advice

class HeatCurveOptimizerCoordinator:
    def __init__(self, hass: HomeAssistant, entry):
        self.hass, self.entry = hass, entry
        self.samples = []
        self.collection_enabled = False
        self.result = self._paused_result()
        self.issues = []
        self.recommendation_history = []
        self.applied_change = None
        self._listeners = []
        self._unsub = None
        self._target_unsub = None
        self._collect_lock = Lock()
        self.last_target = None
        self.target_changed_at = None
        self.previous_target = None
        self.history_status = 'not_requested'
        self.imported_samples = 0
        self._history_attempted = False
        self.history_mode_override = None
        self.history_hours_override = None
        self.last_history_import = None
        self.history_error = None
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")

    def _paused_result(self):
        return {
            "status": "paused",
            "coverage": 0.0,
            "confidence": 0.0,
            "data_quality": "paused",
            "issues": [],
            "reason": "Data collection is paused. Enable it when heating is running.",
        }

    async def async_initialize(self):
        stored = await self._store.async_load()
        # Schema v1 had no collection switch, so its samples may include periods
        # with heating disabled. Discard them once instead of contaminating the
        # first controlled analysis window.
        if isinstance(stored, dict) and stored.get("schema_version") == STORAGE_SCHEMA_VERSION:
            if isinstance(stored.get("samples"), list):
                self.samples = [s for s in stored["samples"] if isinstance(s, dict)]
            self.history_mode_override = stored.get("history_mode_override")
            self.history_hours_override = stored.get("history_hours_override")
            self.last_history_import = stored.get("last_history_import")
            self.last_target = stored.get("last_target")
            self.target_changed_at = stored.get("target_changed_at")
            self.previous_target = stored.get("previous_target")
            if self.last_target is None:
                self.last_target = next((s.get("target") for s in reversed(self.samples) if s.get("valid") and s.get("target") is not None), None)
            self.collection_enabled = bool(stored.get("collection_enabled", False))
            self.recommendation_history = [x for x in stored.get("recommendation_history", []) if isinstance(x, dict)][-500:]
            self.applied_change = stored.get("applied_change") if isinstance(stored.get("applied_change"), dict) else None
        else:
            self.samples = []
            self.collection_enabled = False

        if self.collection_enabled:
            await self.async_collect(record_sample=False)
        else:
            self.result = self._paused_result()
            await self._save()

        interval = self.entry.data.get(CONF_SAMPLE_INTERVAL, DEFAULT_SAMPLE_INTERVAL)
        self._unsub = async_track_time_interval(
            self.hass, self._scheduled_collect, timedelta(minutes=interval)
        )

        self._target_unsub = async_track_state_change_event(
            self.hass, [self.entry.data[CONF_TARGET_TEMP]], self._target_changed
        )

    async def _target_changed(self, event):
        old = event.data.get('old_state')
        new = event.data.get('new_state')
        if self.collection_enabled and (old is None or new is None or old.state != new.state):
            await self.async_collect(record_sample=False)

    async def async_shutdown(self):
        if self._target_unsub:
            self._target_unsub()
            self._target_unsub = None
        if self._unsub:
            self._unsub()
            self._unsub = None
        await self._save()

    async def _save(self):
        await self._store.async_save({
            "schema_version": STORAGE_SCHEMA_VERSION,
            "samples": self.samples,
            "history_mode_override": self.history_mode_override,
            "history_hours_override": self.history_hours_override,
            "last_history_import": self.last_history_import,
            "last_target": self.last_target,
            "target_changed_at": self.target_changed_at,
            "previous_target": self.previous_target,
            "collection_enabled": self.collection_enabled,
            "recommendation_history": self.recommendation_history[-500:],
            "applied_change": self.applied_change,
        })

    def async_add_listener(self, callback):
        self._listeners.append(callback)
        def remove():
            if callback in self._listeners:
                self._listeners.remove(callback)
        return remove

    def _notify_listeners(self):
        for listener in list(self._listeners):
            listener()

    async def async_set_collection_enabled(self, enabled: bool):
        enabled = bool(enabled)
        if self.collection_enabled == enabled:
            return
        self.collection_enabled = enabled
        if enabled:
            await self.async_collect()
            return
        # Keep already collected valid history. While paused no new sample is
        # written and coverage cannot increase.
        self.result = self._paused_result()
        await self._save()
        self._notify_listeners()

    async def _scheduled_collect(self, now):
        if self.collection_enabled:
            await self.async_collect()

    def _state(self, entity_id):
        state = self.hass.states.get(entity_id) if entity_id else None
        return None if state is None else state.state

    def _history_mode(self):
        return self.history_mode_override or getattr(self.entry, "options", {}).get(
            "history_mode", self.entry.data.get("history_mode", "live"))

    async def async_select_data_source(self, mode, hours=None):
        """Apply dashboard selection without reloading or clearing learned data."""
        async with self._collect_lock:
            self.history_mode_override = mode
            self.history_hours_override = hours if mode == "history" else None
            self._history_attempted = mode != "history"
            self.history_status = "not_requested"
            self.history_error = None
            self.collection_enabled = True
            await self._async_collect(record_sample=False)
            await self._save()

    async def async_collect(self, record_sample=True):
        async with self._collect_lock:
            await self._async_collect(record_sample)

    async def _async_collect(self, record_sample):
        if not self.collection_enabled:
            self.result = self._paused_result()
            await self._save()
            self._notify_listeners()
            return

        data = self.entry.data
        now = datetime.now(timezone.utc)
        raw = {
            "outdoor": self._state(data.get(CONF_OUTDOOR_TEMP)),
            "target": self._state(data.get(CONF_TARGET_TEMP)),
            "floor": [(e, self._state(e)) for e in data.get(CONF_FLOOR_TEMPS, [])],
            "radiator": [(e, self._state(e)) for e in data.get(CONF_RADIATOR_TEMPS, [])],
            "supply": self._state(data.get(CONF_SUPPLY_TEMP)),
            "return": self._state(data.get(CONF_RETURN_TEMP)),
            "thermostats": [self._state(e) for e in data.get(CONF_THERMOSTATS, [])],
        }
        sample = validate_sample(raw)
        self.issues = sample.pop("errors", [])
        sample["timestamp"] = now.isoformat()
        interval = data.get(CONF_SAMPLE_INTERVAL, DEFAULT_SAMPLE_INTERVAL)
        hours = self.history_hours_override or data.get(CONF_ANALYSIS_HOURS, DEFAULT_ANALYSIS_HOURS)
        expected = max(1, int(hours * 60 / interval))
        cutoff = now - timedelta(hours=hours)
        retained = []
        for previous in self.samples:
            try:
                timestamp = datetime.fromisoformat(previous["timestamp"])
                if timestamp.tzinfo is not None and cutoff <= timestamp <= now:
                    retained.append(previous)
            except (KeyError, TypeError, ValueError):
                continue
        target = sample.get("target")
        mode = self._history_mode()
        if mode == 'history' and sample.get('valid') and not self._history_attempted:
            self._history_attempted = True
            try:
                imported, recorded_target, previous, changed = await async_import_history(self.hass, data, now, hours, interval)
                self.last_history_import = now.isoformat()
                self.history_error = None
                self.imported_samples = len(imported)
                self.history_status = 'imported' if imported else 'no_history'
                # Preserve local samples, fill missing time buckets only.
                bucket = lambda item: int(datetime.fromisoformat(item['timestamp']).timestamp() // (interval * 60))
                merged = {bucket(item): item for item in imported}
                merged.update({bucket(item): item for item in retained if item.get('valid')})
                retained = sorted(merged.values(), key=lambda item: item['timestamp'])
                if recorded_target is not None and abs(recorded_target - target) <= 0.0001:
                    self.last_target = target
                    if changed and (not self.target_changed_at or changed != self.target_changed_at):
                        self.previous_target = previous
                        self.target_changed_at = changed
                        self.applied_change = None
            except Exception:
                self.history_error = 'Recorder import failed; see Home Assistant logs.'
                self.history_status = 'import_failed'
                _LOGGER.exception('Recorder history import failed; preserving existing samples')
        if not sample.get('valid'):
            record_sample = False
        if target is not None and sample.get("valid"):
            if self.last_target is not None and abs(target - self.last_target) > 0.0001:
                self.previous_target = self.last_target
                self.target_changed_at = now.isoformat()
                # A changed comfort target invalidates evaluation of a previous curve change.
                self.applied_change = None
            self.last_target = target
        self.samples = (retained + ([sample] if record_sample else []))[-max(expected * 2, 48):]
        # Never mix samples from different comfort targets for actionable advice.
        changed_at = datetime.fromisoformat(self.target_changed_at) if self.target_changed_at else None
        eligible = [s for s in self.samples if s.get("valid") and target is not None
                    and abs(s["target"] - target) <= 0.0001
                    and (changed_at is None or datetime.fromisoformat(s["timestamp"]) >= changed_at)]
        self.result = analyze(eligible, expected)
        if mode == "history" and not self._history_attempted:
            self.history_status = "waiting_for_sensors"
        self.result.update(history_import_status=self.history_status, imported_samples=self.imported_samples,
                           stored_samples=len(self.samples), eligible_samples=len(eligible),
                           history_mode=mode, analysis_hours=hours, last_history_import=self.last_history_import,
                           history_error=self.history_error)
        valid_samples = eligible
        stabilization_hours = data.get("target_stabilization_hours", 24)
        if changed_at is not None and target is not None:
            remaining = max(0.0, stabilization_hours - (now - changed_at).total_seconds() / 3600)
            self.result.update(target_current=target, previous_target=self.previous_target,
                               target_changed_at=self.target_changed_at,
                               stabilization_remaining_hours=round(remaining, 2))
            if remaining > 0:
                # Historical room averages are informational only during settling.
                historical = [s for s in self.samples if s.get("valid")]
                zones = {}
                for key in ("floor", "radiator"):
                    values = [fmean(s[key]) for s in historical if s.get(key)]
                    if values:
                        average = fmean(values)
                        zones[key] = {"average": round(average, 2), "error": round(target - average, 2)}
                self.result.update(status="stabilizing", confidence=0.0, target_average=target,
                                   zones=zones, reason="Target temperature changed. Waiting for thermal stabilization before recommending a curve adjustment.")
                self.result.pop("adjustment", None)
                self.result.pop("error", None)
                valid_samples = []
        if target is not None:
            self.result["target_current"] = target
        if valid_samples and self.result.get("target_average") is not None:
            room_info = room_diagnostics(
                valid_samples,
                float(self.result["target_average"]),
                max(1, int(expected * 0.70)),
            )
            hydraulic = hydraulic_diagnostics(valid_samples)
            controls = thermostat_diagnostics(valid_samples)
            self.result["room_diagnostics"] = room_info
            self.result["hydraulic_diagnostics"] = hydraulic
            self.result["thermostat_diagnostics"] = controls
            if self.result.get("status") == "ready" and room_info.get("local_issue"):
                issue = room_info["local_issue"]
                self.result["status"] = "local_room_issue"
                self.result["reason"] = (
                    f"Isolated room issue detected in {issue['entity_id']}. "
                    "Verify local flow, valve and thermostat before changing the shared curve."
                )
                self.result.pop("adjustment", None)
            elif self.result.get("status") == "ready" and controls.get("blocking"):
                self.result["status"] = "controls_blocking"
                self.result["reason"] = (
                    "Most configured thermostat/valve controls are inactive. "
                    "Do not tune the shared heating curve from throttled-room data."
                )
                self.result.pop("adjustment", None)
        snapshot = recommendation_snapshot(self.result, now.isoformat())
        if snapshot and record_sample and not self.issues:
            self.recommendation_history.append(snapshot)
            self.recommendation_history = self.recommendation_history[-500:]
        # Keep learned context visible even if current advice is blocked.
        self.result["house_profile"] = build_house_profile(self.recommendation_history)
        self.result["estimated_response_hours"] = estimate_response_hours(self.recommendation_history)
        self.result["change_evaluation"] = evaluate_change(self.applied_change, self.recommendation_history)
        self.result["curve_shape_advice"] = curve_shape_advice(self.result["house_profile"])
        if self.issues:
            self.result["data_quality"] = "error"
            self.result["issues"] = self.issues
            self.result["status"] = "invalid_data"
            self.result.pop("adjustment", None)
        else:
            self.result["data_quality"] = "ok"
            self.result["issues"] = []
        await self._save()
        self._notify_listeners()

    async def async_register_applied_change(self, adjustment: float):
        """Register a change explicitly confirmed by the user."""
        if self.result.get("status") != "ready":
            return False
        self.applied_change = new_change(adjustment, self.result)
        await self._save()
        self._notify_listeners()
        return True
