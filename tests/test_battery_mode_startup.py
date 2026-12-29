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
        low_battery_protection_soc_pct=10, grid_stop_charging_soc_pct=55, grid_quick_charge_soc_pct=80,
        economy_resume_soc_pct=25)
    monitor.battery_mode.select(mode_name)
    monitor.solar_house = MagicMock(is_solar_covering_house=False)
    monitor.inverter = MagicMock()
    monitor.inverter.last_data = None
    monitor.inverter.query_output_source_priority.side_effect = priority_reads
    monitor.last_applied_priority = None
    monitor.output_priority_fault = False
    monitor._last_output_priority_attempt_time = None
    monitor._last_mode_verify_time = None
    monitor.last_applied_charger_source = None
    monitor._apply_charger_source = MagicMock()
    monitor._apply_max_total_charging_current = MagicMock()
    monitor._is_total_charging_current_too_high = MagicMock(return_value=False)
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
        for soc in (10, 17, 24):
            run_cycle(monitor, soc)
        assert sent_priority_commands(monitor) == []
        run_cycle(monitor, 25)
        assert sent_priority_commands(monitor) == ["POP02"]

    def test_falling_battery_stays_on_battery_until_below_protection(self):
        monitor = create_monitor("SBU")
        for soc in (16, 11, 10):
            run_cycle(monitor, soc)
        assert sent_priority_commands(monitor) == []
        run_cycle(monitor, 9)
        assert sent_priority_commands(monitor) == ["POP01"]


class TestRestartDuringRescue:

    def test_running_rescue_continues_to_its_stop_soc(self):
        monitor = create_monitor("SUB")
        monitor.battery_mode.resume_charging_from_inverter("grid_charging")
        run_cycle(monitor, 8)
        assert monitor.battery_mode.state == "economy_grid_rescue"
        run_cycle(monitor, 10)
        assert monitor.battery_mode.state == "economy_grid"

    def test_rescue_continues_when_the_priority_is_read_late(self):
        monitor = create_monitor(None, "SUB")
        monitor.battery_mode.resume_charging_from_inverter("grid_charging")
        run_cycle(monitor, 5)
        assert monitor.battery_mode.state == "economy_grid_rescue"

    def test_resting_battery_does_not_start_charging(self):
        monitor = create_monitor("SUB")
        monitor.battery_mode.resume_charging_from_inverter("no_grid_charging")
        run_cycle(monitor, 8)
        assert monitor.battery_mode.state == "economy_grid"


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
