"""Program 02 goes above its normal limit only in strong sun and never together with grid charging."""

import os
from types import MethodType
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("MQTT_HOST", "127.0.0.1")
os.environ.setdefault("MQTT_PORT", "1883")
os.environ.setdefault("MQTT_USER", "test")
os.environ.setdefault("MQTT_PASSWORD", "test")

import settings
from inverter.battery_mode import BatteryMode
from inverter.solar_charging import SolarChargingBoost
from solar_monitor import SolarMonitor

NORMAL = settings.MAX_TOTAL_CHARGING_CURRENT_A
BOOSTED = settings.SOLAR_TOTAL_CHARGING_CURRENT_A
REAL_METHODS = ("_is_charging_from_solar_only", "_update_solar_charging_boost", "_desired_total_charging_current_a",
                "_is_total_charging_current_too_high", "_apply_max_total_charging_current", "_apply_charger_source",
                "_apply_battery_mode")


def make_monitor(mode="economy", accepts_limit=True):
    monitor = MagicMock(spec=SolarMonitor)
    for name in REAL_METHODS:
        setattr(monitor, name, MethodType(getattr(SolarMonitor, name), monitor))
    monitor.battery_mode = BatteryMode(10, 55, 80, economy_resume_soc_pct=25)
    monitor.battery_mode.select(mode)
    monitor.solar_charging_boost = SolarChargingBoost(4000, 60, 1800)
    monitor.solar_house = MagicMock(is_solar_covering_house=False)
    monitor.grid_limiter = MagicMock(is_locked_out=False)
    monitor.zmai_meter = MagicMock(power_w=3)
    monitor.inverter = MagicMock(last_data=None)
    monitor.inverter.set_max_total_charge_current.return_value = accepts_limit
    monitor.last_applied_priority = "SBU"
    monitor.last_applied_charger_source = "no_grid_charging"
    monitor.actual_total_charging_current_a = NORMAL
    monitor._failed_total_charging_current_a = None
    monitor._bms_offline_fallback_active = False
    return monitor


def run(monitor, seconds, pv_w=5000, soc=60, bms_limit_a=140, start=0):
    for now in range(start, start + seconds + 1, 5):
        monitor._update_solar_charging_boost(pv_w, True, {"bms_charge_current_limit_a": bms_limit_a}, now)
        monitor._apply_battery_mode(soc, True, True)


class TestBoost:

    def test_strong_sun_raises_the_limit_once(self):
        monitor = make_monitor()
        run(monitor, 55)
        assert monitor.actual_total_charging_current_a == NORMAL
        run(monitor, 300, start=60)
        assert monitor.actual_total_charging_current_a == BOOSTED
        monitor.inverter.set_max_total_charge_current.assert_called_once_with(BOOSTED)

    def test_weak_sun_changes_nothing(self):
        monitor = make_monitor()
        run(monitor, 600, pv_w=3900)
        monitor.inverter.set_max_total_charge_current.assert_not_called()

    def test_clouds_keep_it_for_the_hold_time(self):
        monitor = make_monitor()
        run(monitor, 60)
        run(monitor, 1700, pv_w=1000, start=65)
        assert monitor.actual_total_charging_current_a == BOOSTED
        run(monitor, 200, pv_w=1000, start=1770)
        assert monitor.actual_total_charging_current_a == NORMAL

    def test_grid_power_is_not_sun(self):
        monitor = make_monitor()
        monitor.zmai_meter.power_w = 3000
        run(monitor, 600)
        assert monitor.actual_total_charging_current_a == NORMAL

    def test_low_bms_limit_lowers_it_at_once(self):
        monitor = make_monitor()
        run(monitor, 60)
        run(monitor, 0, bms_limit_a=60, start=65)
        assert monitor.actual_total_charging_current_a == NORMAL

    @pytest.mark.parametrize("mode", ["normal", "quick_grid"])
    def test_modes_that_charge_from_grid_never_boost(self, mode):
        monitor = make_monitor(mode)
        monitor.last_applied_charger_source = "grid_charging"
        run(monitor, 600)
        assert monitor.actual_total_charging_current_a == NORMAL


class TestGridCharging:

    def switch_to_quick_grid(self, accepts_lower_limit):
        monitor = make_monitor()
        run(monitor, 60)
        assert monitor.actual_total_charging_current_a == BOOSTED
        monitor.inverter.reset_mock()
        monitor.inverter.set_max_total_charge_current.return_value = accepts_lower_limit
        monitor.battery_mode.select("quick_grid")
        run(monitor, 0, start=65)
        return monitor, [call[0] for call in monitor.inverter.method_calls]

    def test_limit_is_lowered_before_grid_charging_starts(self):
        monitor, calls = self.switch_to_quick_grid(True)
        assert calls == ["set_max_total_charge_current", "set_charger_source"]
        assert monitor.last_applied_charger_source == "grid_charging"

    def test_grid_charging_waits_when_the_limit_cannot_be_lowered(self):
        monitor, calls = self.switch_to_quick_grid(False)
        assert "set_charger_source" not in calls
        assert monitor.last_applied_charger_source == "no_grid_charging"


@pytest.mark.parametrize("inverter_data, updates", [(None, 0), ({"battery_voltage_v": 53}, 1)])
def test_missed_inverter_reading_does_not_count_as_no_sun(inverter_data, updates):
    monitor = MagicMock()
    monitor._publish_grid_readings.return_value = (True, 3)
    monitor.inverter.poll.return_value = inverter_data
    monitor._assess_battery.return_value = (True, 60, False, True)
    SolarMonitor._run_cycle(monitor, 1000)
    assert monitor._update_solar_charging_boost.call_count == updates


def test_npe_check_starts_before_the_slow_inverter_reads():
    monitor = MagicMock()
    monitor._run_cycle.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        SolarMonitor.run(monitor)
    calls = [call[0] for call in monitor.method_calls]
    assert calls.index("npe_supervisor.start") < calls.index("_load_initial_inverter_state")
