from energy.energy_ledger import EnergyLedger, open_database
from energy.energy_sync import EnergySync, compare_hours

HOUR = 3600
START = 1798495200


class FakeHistory:

    def __init__(self, hours):
        self.hours = hours

    def read_hours(self, statistic_ids, start_time):
        return {name: {start: row for start, row in self.hours[name].items() if start >= start_time}
                for name in statistic_ids if name in self.hours}

    def import_hours(self, statistic_id, hours):
        for start, kwh, sum_kwh in hours:
            self.hours[statistic_id][start] = (kwh, sum_kwh)


def make_sync(database_file):
    sync = EnergySync(database_file, "host", "token", {"house": "sensor.house"})
    sync._connection = open_database(database_file)
    return sync


class TestEnergyLedger:

    def test_totals_survive_a_restart(self, tmp_path):
        ledger = EnergyLedger(tmp_path / "energy.db", ["house"])
        ledger.add_power("house", 1000, 1800)
        ledger.save(START)
        assert EnergyLedger(tmp_path / "energy.db", ["house"]).totals_kwh["house"] == 0.5

    def test_finished_hour_is_saved(self, tmp_path):
        ledger = EnergyLedger(tmp_path / "energy.db", ["house"])
        ledger.save(START)
        ledger.add_power("house", 2000, HOUR)
        ledger.save(START + HOUR)
        rows = open_database(tmp_path / "energy.db").execute("SELECT name, hour_start, kwh FROM hours").fetchall()
        assert rows == [("house", START, 2.0)]

    def test_grid_import_follows_the_meter_over_a_gap(self, tmp_path):
        ledger = EnergyLedger(tmp_path / "energy.db", ["grid_import"])
        ledger.follow_grid_meter(100.0)
        ledger.follow_grid_meter(117.0)
        assert ledger.totals_kwh["grid_import"] == 17.0

    def test_meter_reset_adds_nothing(self, tmp_path):
        ledger = EnergyLedger(tmp_path / "energy.db", ["grid_import"])
        ledger.follow_grid_meter(117.0)
        ledger.follow_grid_meter(0.0)
        ledger.follow_grid_meter(1.0)
        assert ledger.totals_kwh["grid_import"] == 1.0

    def test_damaged_file_does_not_stop_the_service(self, tmp_path):
        (tmp_path / "energy.db").write_bytes(b"not a database" * 100)
        ledger = EnergyLedger(tmp_path / "energy.db", ["house"])
        ledger.save(START)
        assert (tmp_path / "energy.db.damaged").exists()

    def test_failed_save_does_not_stop_the_service(self, tmp_path):
        ledger = EnergyLedger(tmp_path / "energy.db", ["house"])
        ledger._connection.close()
        ledger._connection = open_database(tmp_path / "energy.db")
        ledger._connection.execute("DROP TABLE totals")
        ledger.save(START)
        assert ledger.totals_kwh == {"house": 0.0}


class TestCompareHours:

    def test_flat_hours_are_replaced_with_continuing_sums(self):
        history = {START - HOUR: (10.0, 110.0), START: (10.0, 110.0), START + HOUR: (10.0, 110.0)}
        confirmed, missing, offset = compare_hours({START: 11.0, START + HOUR: 12.5}, history, None)
        assert confirmed == []
        assert missing == [(START, 11.0, 111.0), (START + HOUR, 12.5, 112.5)]
        assert offset == 100.0

    def test_no_history_sends_nothing(self):
        assert compare_hours({START: 11.0}, {}, None) == ([], [], None)

    def test_matching_hour_is_confirmed(self):
        assert compare_hours({START: 11.0}, {START: (11.01, 111.01)}, None)[0] == []
        assert compare_hours({START: 11.0}, {START: (11.01, 111.01)}, 100.0)[0] == [START]


class TestEnergySync:

    def test_night_without_home_assistant(self, tmp_path):
        database_file = tmp_path / "energy.db"
        ledger = EnergyLedger(database_file, ["house"])
        ledger.save(START)
        for hour in range(1, 9):
            ledger.add_power("house", 1000, HOUR)
            ledger.save(START + hour * HOUR)

        history = FakeHistory({"sensor.house": {START + hour * HOUR: (0.0, 50.0) for hour in range(-1, 8)}})
        sync = make_sync(database_file)
        returned_at = START + 9 * HOUR
        sync.sync(history, sync._pending_hours(returned_at), returned_at)
        assert history.hours["sensor.house"][START + 7 * HOUR] == (8.0, 58.0)

        sync.delete_confirmed(returned_at + 200 * 60)
        assert len(sync._pending_hours(returned_at)["house"]) == 8

        confirmed_at = returned_at + 300
        sync.sync(history, sync._pending_hours(confirmed_at), confirmed_at)
        assert sync._pending_hours(confirmed_at) == {}

        count = "SELECT COUNT(*) FROM hours"
        sync.delete_confirmed(confirmed_at + 99 * 60)
        assert sync._connection.execute(count).fetchone()[0] == 8
        sync.delete_confirmed(confirmed_at + 100 * 60)
        assert sync._connection.execute(count).fetchone()[0] == 0
        assert EnergyLedger(database_file, ["house"]).totals_kwh["house"] == 8.0
