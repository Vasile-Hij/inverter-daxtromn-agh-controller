import os
import sqlite3

SECONDS_PER_HOUR = 3600
SAVE_INTERVAL_SECONDS = 60
CURRENT_HOUR_KEY = "current_hour"
GRID_METER_KEY = "grid_meter"
SCHEMA = """
CREATE TABLE IF NOT EXISTS totals (name TEXT PRIMARY KEY, value REAL NOT NULL);
CREATE TABLE IF NOT EXISTS offsets (name TEXT PRIMARY KEY, value REAL NOT NULL);
CREATE TABLE IF NOT EXISTS hours (
    name TEXT NOT NULL, hour_start INTEGER NOT NULL, kwh REAL NOT NULL, confirmed_at REAL,
    PRIMARY KEY (name, hour_start));
"""


def open_database(database_file):
    connection = sqlite3.connect(database_file, timeout=30)
    connection.executescript(SCHEMA)
    return connection


def open_or_replace_database(database_file):
    try:
        return open_database(database_file)
    except sqlite3.DatabaseError as error:
        print(f"energy ledger: {database_file} is damaged, starting a new one ({error})", flush=True)
        os.replace(database_file, f"{database_file}.damaged")
        return open_database(database_file)


class EnergyLedger:

    def __init__(self, database_file, names):
        self._connection = open_or_replace_database(database_file)
        saved = dict(self._connection.execute("SELECT name, value FROM totals"))
        self.totals_kwh = {name: saved.get(name, 0.0) for name in names}
        self._grid_meter_kwh = saved.get(GRID_METER_KEY)
        self._current_hour = saved.get(CURRENT_HOUR_KEY)
        self._last_save_time = None

    def add_power(self, name, power_w, elapsed_seconds):
        if power_w > 0:
            self.totals_kwh[name] += power_w * elapsed_seconds / SECONDS_PER_HOUR / 1000

    def follow_grid_meter(self, meter_kwh):
        if self._grid_meter_kwh is not None and meter_kwh > self._grid_meter_kwh:
            self.totals_kwh["grid_import"] += meter_kwh - self._grid_meter_kwh
        self._grid_meter_kwh = meter_kwh

    def save(self, now):
        hour_start = int(now // SECONDS_PER_HOUR * SECONDS_PER_HOUR)
        hour_finished = self._current_hour is not None and hour_start > self._current_hour
        save_due = self._last_save_time is None or now - self._last_save_time >= SAVE_INTERVAL_SECONDS
        if not hour_finished and not save_due:
            return

        self._last_save_time = now
        try:
            self._write(hour_start, hour_finished)
        except sqlite3.Error as error:
            print(f"energy ledger: save failed, trying again in a minute ({error})", flush=True)

    def _write(self, hour_start, hour_finished):
        totals = dict(self.totals_kwh)
        if self._grid_meter_kwh is not None:
            totals[GRID_METER_KEY] = self._grid_meter_kwh
        with self._connection:
            if hour_finished:
                self._connection.executemany(
                    "INSERT OR REPLACE INTO hours (name, hour_start, kwh) VALUES (?, ?, ?)",
                    [(name, int(self._current_hour), round(kwh, 3)) for name, kwh in totals.items()])
            self._connection.executemany(
                "INSERT OR REPLACE INTO totals VALUES (?, ?)", [*totals.items(), (CURRENT_HOUR_KEY, hour_start)])
        self._current_hour = hour_start
