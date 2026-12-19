import os
from unittest.mock import MagicMock

import pytest

for variable_name in ("MQTT_HOST", "MQTT_USER", "MQTT_PASSWORD"):
    os.environ.setdefault(variable_name, "unit-test")
os.environ.setdefault("MQTT_PORT", "1883")

from inverter.battery_mode import BatteryMode
from solar_monitor import SolarMonitor


def create_monitor(*priority_reads, mode_name="economy"):
    """A monitor just after start, with the inverter answering each priority query in turn."""
    monitor = SolarMonitor.__new__(SolarMonitor)
    monitor.battery_mode = BatteryMode(
        low_battery_protection_soc_pct=16, grid_stop_charging_soc_pct=55, grid_quick_charge_soc_pct=80)
    monitor.battery_mode.select(mode_name)
    monitor.inverter = MagicMock()
    monitor.inverter.last_data = None
    monitor.inverter.query_output_source_priority.side_effect = priority_reads
    monitor.last_applied_priority = None
    monitor.output_priority_fault = False
    monitor._last_output_priority_attempt_time = None
    monitor._last_mode_verify_time = None
    monitor._apply_charger_source = MagicMock()
    monitor._publish_battery_mode_state = MagicMock()
    monitor._load_initial_output_priority()
    return monitor


def run_cycle(monitor, soc, battery_present=True):
    monitor._apply_battery_mode(soc, battery_present, bms_available=True)


def sent_priority_commands(monitor):
    return [call.args[0] for call in monitor.inverter.set_output_priority.call_args_list]


class TestRestartKeepsDirection:

    def test_rising_battery_waits_on_grid_until_resume_soc(self):
        monitor = create_monitor("SUB")
        for soc in (17, 20, 25):
            run_cycle(monitor, soc)
        assert sent_priority_commands(monitor) == []
        run_cycle(monitor, 26)
        assert sent_priority_commands(monitor) == ["POP02"]

    def test_falling_battery_stays_on_battery_until_below_protection(self):
        monitor = create_monitor("SBU")
        for soc in (18, 17, 16):
            run_cycle(monitor, soc)
        assert sent_priority_commands(monitor) == []
        run_cycle(monitor, 15)
        assert sent_priority_commands(monitor) == ["POP01"]


class TestInverterSilentAtStart:

    def test_hold_resumes_once_the_inverter_answers(self):
        monitor = create_monitor(None, None, "SUB")
        run_cycle(monitor, 17)
        assert monitor.last_applied_priority is None
        run_cycle(monitor, 17)
        assert monitor.last_applied_priority == "SUB"
        assert monitor.battery_mode.state == "economy_grid"
        assert sent_priority_commands(monitor) == []

    def test_verify_leaves_the_first_priority_read_to_the_resume(self):
        monitor = create_monitor(None, "SUB")
        monitor._verify_inverter_mode(17, True, now=0)
        assert monitor.last_applied_priority is None

    def test_no_command_before_the_first_battery_reading(self):
        monitor = create_monitor("SBU")
        monitor.last_applied_priority = "SUB"
        run_cycle(monitor, 0, battery_present=False)
        assert sent_priority_commands(monitor) == []


@pytest.mark.parametrize("soc, expected_state", [(54, "normal_grid"), (55, "normal_battery")])
def test_normal_mode_resumes_grid_charging_after_restart(soc, expected_state):
    monitor = create_monitor("SUB", mode_name="normal")
    run_cycle(monitor, soc)
    assert monitor.battery_mode.state == expected_state
