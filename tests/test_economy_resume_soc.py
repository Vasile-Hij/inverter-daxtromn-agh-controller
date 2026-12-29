"""Tests for the Economy Back To Battery setting."""

import json
import os
from unittest.mock import patch

os.environ.setdefault("MQTT_HOST", "127.0.0.1")
os.environ.setdefault("MQTT_PORT", "1883")
os.environ.setdefault("MQTT_USER", "test")
os.environ.setdefault("MQTT_PASSWORD", "test")

import settings
from inverter.battery_mode import BatteryMode
from solar_monitor import SolarMonitor


def create_monitor():
    monitor = SolarMonitor.__new__(SolarMonitor)
    monitor.battery_mode = BatteryMode(10, 55, 80, 25)
    monitor._save_soc_settings = lambda: None
    return monitor


def test_resume_soc_is_adjustable():
    monitor = create_monitor()
    monitor._handle_economy_resume_soc("40")
    assert monitor.battery_mode.economy_resume_soc_pct == 40


def test_resume_soc_stays_above_the_minimum():
    monitor = create_monitor()
    monitor.battery_mode.low_battery_protection_soc_pct = 20
    for payload in ("24", "101", "abc"):
        monitor._handle_economy_resume_soc(payload)
        assert monitor.battery_mode.economy_resume_soc_pct == 25


def test_minimum_stays_below_the_resume_soc():
    monitor = create_monitor()
    monitor._handle_low_battery_protection_soc("21")
    assert monitor.battery_mode.low_battery_protection_soc_pct == 10
    monitor._handle_low_battery_protection_soc("20")
    assert monitor.battery_mode.low_battery_protection_soc_pct == 20


def test_economy_uses_the_adjusted_resume_soc():
    mode = create_monitor().battery_mode
    mode.select("economy")
    mode.economy_resume_soc_pct = 40
    for soc, expected in ((9, "economy_grid"), (39, "economy_grid"), (40, "economy_battery")):
        mode.update(soc, True, bms_available=True)
        assert mode.state == expected


def test_saved_settings_without_the_new_key_keep_the_default(tmp_path):
    settings_file = tmp_path / "soc_settings.json"
    settings_file.write_text(json.dumps({"low_battery_protection_soc_pct": 12}))
    monitor = create_monitor()
    with patch.object(settings, "SOC_SETTINGS_FILE", str(settings_file)):
        monitor._load_soc_settings()
    assert monitor.battery_mode.low_battery_protection_soc_pct == 12
    assert monitor.battery_mode.economy_resume_soc_pct == 25
