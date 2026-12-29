import sqlite3
import threading
import time

import websocket

from energy.energy_ledger import SECONDS_PER_HOUR, open_database
from energy.home_assistant_history import HomeAssistantHistory

SYNC_INTERVAL_SECONDS = 300
HOUR_SETTLE_SECONDS = 600
KEEP_AFTER_CONFIRMED_SECONDS = 100 * 60
LOOKBACK_SECONDS = 48 * SECONDS_PER_HOUR
MATCH_TOLERANCE_KWH = 0.02


def compare_hours(saved_hours, history_hours, offset_kwh):
    if offset_kwh is None:
        earlier_hours = [hour_start for hour_start in history_hours if hour_start < min(saved_hours)]
        if not earlier_hours:
            return [], [], None
        state_kwh, sum_kwh = history_hours[max(earlier_hours)]
        offset_kwh = sum_kwh - state_kwh

    confirmed, missing = [], []
    for hour_start, kwh in sorted(saved_hours.items()):
        state_kwh, sum_kwh = history_hours.get(hour_start, (None, None))
        if state_kwh is not None and abs(state_kwh - kwh) <= MATCH_TOLERANCE_KWH:
            confirmed.append(hour_start)
            offset_kwh = sum_kwh - state_kwh
        else:
            missing.append((hour_start, kwh, round(kwh + offset_kwh, 3)))
    return confirmed, missing, offset_kwh


class EnergySync:

    def __init__(self, database_file, host, token, statistic_ids):
        self._database_file = database_file
        self._host = host
        self._token = token
        self._statistic_ids = statistic_ids
        self._connection = None
        self._was_reachable = True
        self._thread = threading.Thread(target=self._run, name="energy-sync", daemon=True)

    def start(self):
        self._thread.start()

    def _run(self):
        self._connection = open_database(self._database_file)
        while True:
            self._sync_when_reachable(time.time())
            time.sleep(SYNC_INTERVAL_SECONDS)

    def _sync_when_reachable(self, now):
        pending = self._pending_hours(now)
        if pending:
            try:
                history = HomeAssistantHistory(self._host, self._token)
                self.sync(history, pending, now)
                history.close()
                self._was_reachable = True
            except (OSError, sqlite3.Error, websocket.WebSocketException) as error:
                if self._was_reachable:
                    print(f"energy sync: not sent, keeping the hours here ({error})", flush=True)
                self._was_reachable = False
        self.delete_confirmed(now)

    def _pending_hours(self, now):
        pending = {}
        rows = self._connection.execute(
            "SELECT name, hour_start, kwh FROM hours WHERE confirmed_at IS NULL AND hour_start <= ?",
            (now - SECONDS_PER_HOUR - HOUR_SETTLE_SECONDS,))
        for name, hour_start, kwh in rows:
            pending.setdefault(name, {})[hour_start] = kwh
        return pending

    def sync(self, history, pending, now):
        first_hour = min(min(hours) for hours in pending.values())
        history_hours = history.read_hours(
            [self._statistic_ids[name] for name in pending], first_hour - LOOKBACK_SECONDS)
        offsets = dict(self._connection.execute("SELECT name, value FROM offsets"))
        for name, saved_hours in pending.items():
            statistic_id = self._statistic_ids[name]
            confirmed, missing, offset_kwh = compare_hours(
                saved_hours, history_hours.get(statistic_id, {}), offsets.get(name))
            if missing:
                history.import_hours(statistic_id, missing)
                print(f"energy sync: sent {len(missing)} hours of {name}", flush=True)
            with self._connection:
                self._connection.executemany(
                    "UPDATE hours SET confirmed_at = ? WHERE name = ? AND hour_start = ?",
                    [(now, name, hour_start) for hour_start in confirmed])
                if offset_kwh is not None:
                    self._connection.execute("INSERT OR REPLACE INTO offsets VALUES (?, ?)", (name, offset_kwh))

    def delete_confirmed(self, now):
        if self._pending_hours(now):
            return
        with self._connection:
            self._connection.execute(
                "DELETE FROM hours WHERE confirmed_at <= ?", (now - KEEP_AFTER_CONFIRMED_SECONDS,))
