"""Tells whether solar can carry the whole house and still charge the battery, from measured power only.

PV2 is not reported and its estimate is a guess while the inverter's AC charging flag is on, and that flag stays on
under PCP02 (seen 2026-12-21, charging from sun only), so neither is used here.
"""


class SolarHouseDetector:
    """Switches only after the surplus stays past the threshold, so passing clouds and short loads change nothing."""

    def __init__(self, stop_surplus_w, stable_seconds):
        self.stop_surplus_w = stop_surplus_w
        self.stable_seconds = stable_seconds
        self.is_solar_covering_house = False
        self._change_seen_since = None

    def update(self, surplus_w, start_surplus_w, now):
        threshold_w = self.stop_surplus_w if self.is_solar_covering_house else start_surplus_w
        if (surplus_w > threshold_w) == self.is_solar_covering_house:
            self._change_seen_since = None
            return
        if self._change_seen_since is None:
            self._change_seen_since = now
        if now - self._change_seen_since >= self.stable_seconds:
            self.is_solar_covering_house = not self.is_solar_covering_house
            self._change_seen_since = None


class SolarChargingBoost:
    """Asks for the higher program 02 limit in strong sun. The hold keeps clouds from rewriting it all day."""

    def __init__(self, start_pv_w, stable_seconds, hold_seconds):
        self.start_pv_w = start_pv_w
        self.stable_seconds = stable_seconds
        self.hold_seconds = hold_seconds
        self.is_active = False
        self._strong_sun_since = None
        self._last_strong_sun = None
        self._stopped_at = None

    def update(self, pv_power_w, is_allowed, now):
        is_strong_sun = pv_power_w > self.start_pv_w
        if not is_strong_sun or not is_allowed:
            self._strong_sun_since = None
        elif self._strong_sun_since is None:
            self._strong_sun_since = now
        if is_strong_sun:
            self._last_strong_sun = now
        if self.is_active:
            self._stop_when_needed(is_allowed, now)
        elif self._can_start(now):
            self.is_active = True

    def _stop_when_needed(self, is_allowed, now):
        if not is_allowed or now - self._last_strong_sun >= self.hold_seconds:
            self.is_active = False
            self._stopped_at = now

    def _can_start(self, now):
        if self._stopped_at is not None and now - self._stopped_at < self.hold_seconds:
            return False
        return self._strong_sun_since is not None and now - self._strong_sun_since >= self.stable_seconds


def solar_surplus_after_house_w(battery_charging_w, grid_w, pv_efficiency):
    """Battery charging power left if solar replaced everything now drawn from grid, for the house or for charging."""
    return battery_charging_w - max(grid_w, 0) / pv_efficiency
