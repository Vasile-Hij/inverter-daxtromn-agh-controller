"""Tests for PV2 estimation: _estimate_total_pv_watts and _pv_total_from_ratio."""

import os
import sys
from unittest.mock import MagicMock

os.environ.setdefault("MQTT_HOST", "127.0.0.1")
os.environ.setdefault("MQTT_PORT", "1883")
os.environ.setdefault("MQTT_USER", "test")
os.environ.setdefault("MQTT_PASSWORD", "test")

import settings
from solar_monitor import SolarMonitor


def make_monitor(pv_efficiency=0.93, pv2_pv1_ratio=0.60):
    monitor = MagicMock(spec=SolarMonitor)
    monitor.pv_efficiency = pv_efficiency
    monitor.pv2_pv1_ratio = pv2_pv1_ratio
    monitor._is_grid_charging = SolarMonitor._is_grid_charging
    monitor._pv_total_from_ratio = SolarMonitor._pv_total_from_ratio.__get__(monitor)
    monitor._estimate_total_pv_watts = SolarMonitor._estimate_total_pv_watts.__get__(monitor)
    return monitor


def inverter_data(ac_output_w=2000, pv1_power_w=800, device_status="00000000"):
    return {
        "ac_output_power_w": ac_output_w,
        "pv1_power_w": pv1_power_w,
        "device_status": device_status,
    }


class TestGridActiveNotCharging:

    def test_sunny_day_grid_idle(self):
        monitor = make_monitor()
        data = inverter_data(ac_output_w=2000, pv1_power_w=800)
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=0, grid_power_w=3)
        assert total > 800

    def test_cloudy_day_grid_provides_most(self):
        monitor = make_monitor()
        data = inverter_data(ac_output_w=2000, pv1_power_w=30)
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=0, grid_power_w=1980)
        pv2 = max(total - 30, 0)
        assert pv2 < 50

    def test_grid_slightly_over_ac_output_does_not_inflate(self):
        """ZMAi reads slightly more than ac_output — PV2 must not explode."""
        monitor = make_monitor()
        data = inverter_data(ac_output_w=2000, pv1_power_w=10)
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=0, grid_power_w=2050)
        pv2 = max(total - 10, 0)
        assert pv2 < 50

    def test_battery_discharging_with_grid(self):
        monitor = make_monitor()
        data = inverter_data(ac_output_w=3000, pv1_power_w=500)
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=500, grid_power_w=1000)
        expected = (3000 - 1000) / 0.93 - 500
        assert abs(total - expected) < 1


class TestGridChargingBattery:

    def test_grid_charging_uses_ratio(self):
        """When grid charges battery, energy balance is skipped for ratio."""
        monitor = make_monitor()
        data = inverter_data(ac_output_w=2000, pv1_power_w=200, device_status="00000001")
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=-1560, grid_power_w=3500)
        expected_ratio = 200 * (1 + 0.60)
        assert abs(total - expected_ratio) < 1

    def test_grid_charging_low_pv1_returns_pv1(self):
        """PV1 below ratio threshold: total PV = PV1 only."""
        monitor = make_monitor()
        data = inverter_data(ac_output_w=1500, pv1_power_w=10, device_status="00000001")
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=-1000, grid_power_w=2500)
        assert total == 10

    def test_grid_charging_zmai_lag_no_inflation(self):
        """ZMAi lags behind (reads low) during grid charging — must not inflate PV2."""
        monitor = make_monitor()
        data = inverter_data(ac_output_w=2000, pv1_power_w=30, device_status="00000001")
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=-1560, grid_power_w=2500)
        assert total == 30

    def test_grid_charging_zero_pv1(self):
        monitor = make_monitor()
        data = inverter_data(ac_output_w=1000, pv1_power_w=0, device_status="00000001")
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=-800, grid_power_w=2000)
        assert total == 0


class TestGridOffline:

    def test_no_grid_data_uses_ac_output(self):
        monitor = make_monitor()
        data = inverter_data(ac_output_w=2000, pv1_power_w=800)
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=0, grid_power_w=None)
        expected = 2000 / 0.93
        assert abs(total - expected) < 1

    def test_no_grid_with_battery_discharge(self):
        monitor = make_monitor()
        data = inverter_data(ac_output_w=1500, pv1_power_w=600)
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=300, grid_power_w=None)
        expected = 1500 / 0.93 - 300
        assert abs(total - expected) < 1


class TestRecordedLiveReadings:
    """5-minute averages recorded on 2026-12-20, battery power from the BMS."""

    def test_on_battery_grid_idle(self):
        monitor = make_monitor()
        data = inverter_data(ac_output_w=1489, pv1_power_w=1073)
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=-551, grid_power_w=None)
        assert abs(total - 1073 - 1079) < 2

    def test_on_grid_solar_charging_strong_sun(self):
        monitor = make_monitor()
        data = inverter_data(ac_output_w=396, pv1_power_w=1122)
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=-3080, grid_power_w=531)
        assert total == 3080

    def test_on_grid_weak_sun_reports_no_guessed_pv2(self):
        monitor = make_monitor()
        data = inverter_data(ac_output_w=392, pv1_power_w=430)
        total = monitor._estimate_total_pv_watts(data, battery_contribution_w=-317, grid_power_w=542)
        assert total < 430


class TestMeasureBatteryPower:

    def make_battery_monitor(self, present=True, recent=True, bms_data=None):
        monitor = MagicMock(spec=SolarMonitor)
        monitor.inverter = MagicMock()
        monitor.can_battery = MagicMock()
        monitor._inverter_battery_power.return_value = -371
        monitor.inverter.is_battery_present.return_value = present
        monitor.can_battery.has_recent_data.return_value = recent
        monitor.can_battery.get_data.return_value = bms_data
        return monitor

    def test_bms_charging_is_negative(self):
        monitor = self.make_battery_monitor(bms_data={"bms_current_a": 10.0, "bms_voltage_v": 53.0})
        assert SolarMonitor._measure_battery_power(monitor, {}, 0) == -530

    def test_stale_bms_uses_inverter(self):
        monitor = self.make_battery_monitor(recent=False)
        assert SolarMonitor._measure_battery_power(monitor, {}, 0) == -371

    def test_bms_without_current_uses_inverter(self):
        monitor = self.make_battery_monitor(bms_data={"bms_soc_pct": 25})
        assert SolarMonitor._measure_battery_power(monitor, {}, 0) == -371

    def test_no_battery_is_zero(self):
        monitor = self.make_battery_monitor(present=False)
        assert SolarMonitor._measure_battery_power(monitor, {}, 0) == 0.0

    def test_inverter_power_is_net_current_times_voltage(self):
        data = {"battery_voltage_v": 50.0, "battery_charging_current_a": 3.0, "battery_discharge_current_a": 0.0}
        assert SolarMonitor._inverter_battery_power(data) == -150

    def test_inverter_power_needs_all_fields(self):
        assert SolarMonitor._inverter_battery_power({"battery_voltage_v": 50.0}) is None


class TestPublishBatteryPower:

    def test_charging_is_published_and_counted(self):
        monitor = MagicMock(spec=SolarMonitor)
        monitor.client = MagicMock()
        SolarMonitor._publish_battery_power(monitor, -900.0, 10)
        published = {call.args[0]: call.args[1] for call in monitor.client.publish.call_args_list}
        assert published[f"{settings.BASE_TOPIC}/derived/battery_power_w"] == 900
        assert published[f"{settings.BASE_TOPIC}/derived/battery_charge_power_w"] == 900
        assert published[f"{settings.BASE_TOPIC}/derived/battery_discharge_power_w"] == 0
        monitor._accumulate_battery_energy.assert_called_once_with(-900.0, 10)

    def test_unknown_power_is_not_published(self):
        monitor = MagicMock(spec=SolarMonitor)
        monitor.client = MagicMock()
        SolarMonitor._publish_battery_power(monitor, None, 10)
        monitor.client.publish.assert_not_called()


class TestPvTotalFromRatio:

    def test_above_threshold(self):
        monitor = make_monitor()
        assert abs(monitor._pv_total_from_ratio(200) - 320) < 1

    def test_below_threshold(self):
        monitor = make_monitor()
        assert monitor._pv_total_from_ratio(30) == 30

    def test_zero(self):
        monitor = make_monitor()
        assert monitor._pv_total_from_ratio(0) == 0


class TestMeterOffline:

    def estimate(self, zmai_online, ac_output_w, pv1_power_w):
        monitor = make_monitor()
        monitor.client = MagicMock()
        data = inverter_data(ac_output_w=ac_output_w, pv1_power_w=pv1_power_w)
        return SolarMonitor._estimate_pv_power(monitor, data, 0, None, zmai_online)

    def test_house_load_at_night_is_not_counted_as_solar(self):
        assert self.estimate(False, ac_output_w=1000, pv1_power_w=2) == 2

    def test_daytime_uses_ratio(self):
        assert abs(self.estimate(False, ac_output_w=1000, pv1_power_w=500) - 800) < 1

    def test_online_meter_keeps_energy_balance(self):
        assert abs(self.estimate(True, ac_output_w=1000, pv1_power_w=500) - 1000 / 0.93) < 1
