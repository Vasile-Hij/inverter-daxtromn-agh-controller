from types import SimpleNamespace

import pytest

import settings
from inverter.battery_mode import BatteryMode
from inverter.solar_charging import SolarHouseDetector, solar_surplus_after_house_w
from solar_monitor import SolarMonitor


def create_low_battery_economy_mode():
    mode = BatteryMode(10, 55, 80, economy_resume_soc_pct=25)
    mode.select("economy")
    mode.update(9, battery_present=True, bms_available=True)
    return mode


def update(mode, soc, is_solar_covering_house, bms_available=True):
    mode.update(soc, battery_present=True, bms_available=bms_available,
                is_solar_covering_house=is_solar_covering_house)
    return mode.state


def test_solar_carries_the_house_above_rescue_start_until_resume():
    mode = create_low_battery_economy_mode()
    for soc, is_solar_covering_house, expected_state in (
            (4, True, "economy_grid"), (5, True, "economy_grid_solar"), (9, True, "economy_grid_solar"),
            (9, False, "economy_grid"), (16, True, "economy_grid_solar"), (16, False, "economy_grid"),
            (24, True, "economy_grid_solar"), (25, True, "economy_battery")):
        assert update(mode, soc, is_solar_covering_house) == expected_state, soc


def test_grid_charges_from_4_to_10_until_solar_can_take_over():
    mode = create_low_battery_economy_mode()
    for soc, is_solar_covering_house, expected_state in (
            (4, False, "economy_grid_rescue"), (7, False, "economy_grid_rescue"), (7, True, "economy_grid_solar"),
            (7, False, "economy_grid"), (4, False, "economy_grid_rescue"), (9, False, "economy_grid_rescue"),
            (10, False, "economy_grid")):
        assert update(mode, soc, is_solar_covering_house) == expected_state, soc


def test_solar_house_uses_sbu_without_grid_charging():
    mode = create_low_battery_economy_mode()
    update(mode, 16, True)
    assert (mode.desired_output_priority, mode.desired_charger_source) == ("SBU", "no_grid_charging")
    assert mode.holds_load_on_grid is False
    assert mode.is_grid_charging_wanted is False


def test_falling_to_rescue_start_returns_to_grid_at_once():
    mode = create_low_battery_economy_mode()
    update(mode, 5, True)
    assert update(mode, 4, True) == "economy_grid"


def test_lost_bms_returns_to_grid():
    mode = create_low_battery_economy_mode()
    update(mode, 16, True)
    assert update(mode, 16, True, bms_available=False) == "economy_grid"


def test_other_modes_keep_the_house_on_grid():
    mode = create_low_battery_economy_mode()
    update(mode, 9, True)
    mode.select("normal")
    assert update(mode, 16, True) == "normal_grid"
    mode.select("quick_grid")
    assert update(mode, 16, True) == "quick_grid_grid"


@pytest.mark.parametrize("battery_charging_w, grid_w, expected_w", [
    (2050, 735, 1260), (1578, 3, 1575), (-400, 0, -400), (500, 640, -188), (3000, 3300, -548)])
def test_surplus_is_what_the_battery_keeps_without_grid(battery_charging_w, grid_w, expected_w):
    assert solar_surplus_after_house_w(battery_charging_w, grid_w, 0.93) == pytest.approx(expected_w, abs=1)


def create_monitor(grid_w, soc=9):
    monitor = SolarMonitor.__new__(SolarMonitor)
    monitor.pv_efficiency = 0.93
    monitor.zmai_meter = SimpleNamespace(power_w=grid_w)
    monitor.solar_house = SolarHouseDetector(settings.SOLAR_HOUSE_STOP_SURPLUS_W, settings.SOLAR_HOUSE_STABLE_SECONDS)
    monitor.battery_mode = BatteryMode(10, 55, 80, economy_resume_soc_pct=25)
    monitor.can_battery = SimpleNamespace(get_data=lambda: {"bms_soc_pct": soc})
    return monitor


def run(monitor, battery_charging_w, start, seconds, zmai_online=True):
    for now in range(start, start + seconds + 1, 5):
        monitor._update_solar_house(-battery_charging_w, zmai_online, now)
    return monitor.solar_house.is_solar_covering_house


def test_starts_after_three_minutes_and_ignores_a_short_load():
    monitor = create_monitor(662)
    assert run(monitor, 2172, 0, 175) is False
    assert run(monitor, 2172, 180, 5) is True
    monitor.zmai_meter.power_w = 3
    assert run(monitor, 200, 190, 600) is True
    assert run(monitor, -2000, 795, 120) is True
    assert run(monitor, 300, 920, 5) is True
    assert run(monitor, -300, 930, 180) is False


def test_weak_sun_and_grid_charging_do_not_start_it():
    assert run(create_monitor(662), 900, 0, 900) is False
    assert run(create_monitor(3300), 3000, 0, 900) is False


def test_missing_meter_does_not_start_it():
    assert run(create_monitor(None), 3000, 0, 900) is False
    assert run(create_monitor(3), 3000, 0, 900, zmai_online=False) is False


@pytest.mark.parametrize("soc, expected", [(9, False), (10, True), (20, True), (None, False)])
def test_one_kilowatt_of_sun_is_enough_from_low_battery_protection_up(soc, expected):
    assert run(create_monitor(740, soc), 850, 0, 900) is expected


def test_no_surplus_keeps_the_house_on_grid_at_any_soc():
    assert run(create_monitor(740, 20), 700, 0, 900) is False


def test_grid_charging_stops_at_the_low_battery_protection_set_in_home_assistant():
    mode = create_low_battery_economy_mode()
    mode.low_battery_protection_soc_pct = 12
    for soc, expected_state in (
            (4, "economy_grid_rescue"), (10, "economy_grid_rescue"), (11, "economy_grid_rescue"),
            (12, "economy_grid"), (24, "economy_grid"), (25, "economy_battery")):
        assert update(mode, soc, False) == expected_state, soc
