"""Reconstruct synchronized samples from local Home Assistant Recorder."""
from datetime import timedelta
from .validation import validate_sample
from .const import (
    CONF_OUTDOOR_TEMP, CONF_TARGET_TEMP, CONF_FLOOR_TEMPS, CONF_RADIATOR_TEMPS,
    CONF_SUPPLY_TEMP, CONF_RETURN_TEMP, CONF_THERMOSTATS, CONF_OPERATION_STATE,
    CONF_HEATING_STATES,
)

def reconstruct(history, data, start, end, interval):
    """Use only recorded states at or before each grid point; never interpolate."""
    ids = list(history)
    rows = {e: sorted(history[e], key=lambda s: s.last_updated) for e in ids}
    positions = dict.fromkeys(ids, 0)
    current = {}
    samples = []
    last_target = previous_target = changed_at = None
    target_id = data[CONF_TARGET_TEMP]
    operation = data.get(CONF_OPERATION_STATE)
    heating = {v.strip().lower() for v in data.get(CONF_HEATING_STATES, "heating,heat,on").split(",")}
    # Derive actual target transitions from recorded events, not restart time.
    for state in rows.get(target_id, []):
        try:
            value = float(state.state)
            if not 5 <= value <= 35:
                continue
        except (ValueError, TypeError):
            continue
        if last_target is not None and abs(value - last_target) > 0.0001:
            previous_target, changed_at = last_target, state.last_updated.isoformat()
        last_target = value
    at = start + interval
    while at <= end:
        for e in ids:
            while positions[e] < len(rows[e]) and rows[e][positions[e]].last_updated <= at:
                current[e] = rows[e][positions[e]].state
                positions[e] += 1
        if not operation or str(current.get(operation, "")).lower() in heating:
            raw = {
                "outdoor": current.get(data.get(CONF_OUTDOOR_TEMP)),
                "target": current.get(target_id),
                "floor": [(e, current.get(e)) for e in data.get(CONF_FLOOR_TEMPS, [])],
                "radiator": [(e, current.get(e)) for e in data.get(CONF_RADIATOR_TEMPS, [])],
                "supply": current.get(data.get(CONF_SUPPLY_TEMP)),
                "return": current.get(data.get(CONF_RETURN_TEMP)),
                "thermostats": [current.get(e) for e in data.get(CONF_THERMOSTATS, [])],
            }
            sample = validate_sample(raw)
            if sample["valid"]:
                sample.pop("errors", None)
                sample.update(timestamp=at.isoformat(), source="recorder")
                samples.append(sample)
        at += interval
    return samples, last_target, previous_target, changed_at

async def async_import_history(hass, data, now, hours, minutes):
    from homeassistant.components.recorder import get_instance, history
    ids = set(data.get(CONF_FLOOR_TEMPS, []) + data.get(CONF_RADIATOR_TEMPS, []) + data.get(CONF_THERMOSTATS, []))
    ids.update(data.get(k) for k in (CONF_OUTDOOR_TEMP, CONF_TARGET_TEMP, CONF_SUPPLY_TEMP, CONF_RETURN_TEMP, CONF_OPERATION_STATE))
    ids.discard(None)
    start = now - timedelta(hours=hours)
    # Read the analysis window and a longer target-only window for actual transitions.
    instance = get_instance(hass)
    def read():
        states = history.get_significant_states(
            hass, start, now, entity_ids=list(ids), include_start_time_state=True,
            significant_changes_only=False,
        )
        target_history = history.get_significant_states(
            hass, now - timedelta(hours=max(hours, data.get('target_stabilization_hours', 24)) + 24), now,
            entity_ids=[data[CONF_TARGET_TEMP]], include_start_time_state=True,
            significant_changes_only=False,
        )
        samples, _, _, _ = reconstruct(states, data, start, now, timedelta(minutes=minutes))
        _, target, previous, changed = reconstruct(target_history, data, now, now, timedelta(minutes=minutes))
        return samples, target, previous, changed
    return await instance.async_add_executor_job(read)
