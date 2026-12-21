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


def solar_surplus_after_house_w(battery_charging_w, grid_w, pv_efficiency):
    """Battery charging power left if solar replaced everything now drawn from grid, for the house or for charging."""
    return battery_charging_w - max(grid_w, 0) / pv_efficiency
