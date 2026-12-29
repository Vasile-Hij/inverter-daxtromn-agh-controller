import json
from datetime import datetime, timezone

import websocket

HOME_ASSISTANT_PORT = 8123
TIMEOUT_SECONDS = 30


class HomeAssistantHistory:

    def __init__(self, host, token):
        self._socket = websocket.create_connection(
            f"ws://{host}:{HOME_ASSISTANT_PORT}/api/websocket", timeout=TIMEOUT_SECONDS)
        self._message_id = 0
        self._socket.recv()
        self._socket.send(json.dumps({"type": "auth", "access_token": token}))
        reply = json.loads(self._socket.recv())
        if reply["type"] != "auth_ok":
            raise ConnectionError(f"Home Assistant refused the login: {reply['type']}")

    def close(self):
        self._socket.close()

    def _call(self, **message):
        self._message_id += 1
        self._socket.send(json.dumps({"id": self._message_id, **message}))
        reply = json.loads(self._socket.recv())
        while reply.get("id") != self._message_id:
            reply = json.loads(self._socket.recv())
        if not reply["success"]:
            raise ConnectionError(f"{message['type']} failed: {reply['error']}")
        return reply["result"]

    def read_hours(self, statistic_ids, start_time):
        statistics = self._call(
            type="recorder/statistics_during_period", start_time=self._iso(start_time), period="hour",
            statistic_ids=statistic_ids, types=["state", "sum"], units={"energy": "kWh"})
        return {
            statistic_id: {row["start"] // 1000: (row["state"], row["sum"]) for row in rows
                           if row.get("state") is not None and row.get("sum") is not None}
            for statistic_id, rows in statistics.items()
        }

    def import_hours(self, statistic_id, hours):
        self._call(
            type="recorder/import_statistics",
            metadata={"statistic_id": statistic_id, "source": "recorder", "name": None, "has_mean": False,
                      "mean_type": 0, "has_sum": True, "unit_class": "energy", "unit_of_measurement": "kWh"},
            stats=[{"start": self._iso(hour_start), "state": kwh, "sum": sum_kwh} for hour_start, kwh, sum_kwh in hours])

    @staticmethod
    def _iso(timestamp):
        return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()
