"""Tests for _apply_max_total_charging_current: program 02 limits economy's rescue charge."""

import os
from unittest.mock import MagicMock

os.environ.setdefault("MQTT_HOST", "127.0.0.1")
os.environ.setdefault("MQTT_PORT", "1883")
os.environ.setdefault("MQTT_USER", "test")
os.environ.setdefault("MQTT_PASSWORD", "test")

import settings
from inverter.battery_mode import BatteryMode
from solar_monitor import SolarMonitor


def make_monitor(soc, actual_amps, command_accepted=True):
    monitor = MagicMock(spec=SolarMonitor)
    monitor.battery_mode = BatteryMode(10, 55, 80, economy_resume_soc_pct=25)
    monitor.battery_mode.select("economy")
    monitor.battery_mode.update(soc, battery_present=True, bms_available=True)
    monitor.inverter = MagicMock()
    monitor.inverter.set_max_total_charge_current.return_value = command_accepted
    monitor.actual_total_charging_current_a = actual_amps
    monitor._failed_total_charging_current_a = None
    monitor.solar_charging_boost = MagicMock(is_active=False)
    monitor._desired_total_charging_current_a = lambda: SolarMonitor._desired_total_charging_current_a(monitor)
    return monitor


class TestProgram02:

    def test_rescue_lowers_the_limit(self):
        monitor = make_monitor(3, 100)
        SolarMonitor._apply_max_total_charging_current(monitor)
        assert monitor.actual_total_charging_current_a == settings.RESCUE_TOTAL_CHARGING_CURRENT_A

    def test_limit_is_lifted_outside_the_rescue(self):
        monitor = make_monitor(10, 60)
        SolarMonitor._apply_max_total_charging_current(monitor)
        monitor.inverter.set_max_total_charge_current.assert_called_once_with(settings.MAX_TOTAL_CHARGING_CURRENT_A)

    def test_rejected_value_is_sent_once(self):
        monitor = make_monitor(3, 100, command_accepted=False)
        SolarMonitor._apply_max_total_charging_current(monitor)
        SolarMonitor._apply_max_total_charging_current(monitor)
        assert monitor.inverter.set_max_total_charge_current.call_count == 1
        assert monitor.actual_total_charging_current_a == 100
