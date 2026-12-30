# Solar Monitor

Raspberry Pi 4 controller for a Daxtromn AGH 10.2kW inverter, DAH 14.8kWh LiFePO4 battery, ZMAi-90 grid meter and N-PE bonding relay. Publishes to Home Assistant over MQTT; also works standalone.

## Safety

- **N-PE:** off-grid, the inverter leaves N floating (90V leak, fire hazard), so an SSR bonds N-PE about 3s after the grid is gone. In a TN-C-S system never bond N to PE while connected to the grid.
- **Charging current:** the inverter can ignore program 11 (seen: 102A at the battery, 29A from grid, with 50A and 20A set). Economy's 4% charge is therefore limited by program 02 (60A, under 20A from grid with the house); in the other modes only the MCB lockout protects the breaker.

## Hardware

| Device | Connection |
|---|---|
| Inverter | RS232 (PI30) through FTDI USB |
| Battery | CAN 500kbps (MCP2515), port `CAN` |
| Inverter ↔ battery | RS485, port `485` (program 05 = LIC/LIP) |
| ZMAi-90 meter | MQTT, [reflashed](https://www.elektroda.com/rtvforum/topic4014818.html) to OpenBeken |
| N-PE SSR 25A | GPIO 27 |

## Battery modes

Selected in HA. SBU = house on battery, SUB = house on solar + grid.

| Mode | When | Priority | Battery charges from |
|---|---|---|---|
| economy | down to Low Battery Protection (10%) | SBU | solar |
| economy | below it, until Economy Back To Battery (25%) | SUB | solar |
| economy | below 25%, but above 4% and solar covers the house and still charges the battery | SBU | solar |
| economy | 4% or less, until Low Battery Protection (10%), unless solar can take over, then solar only until 25% | SUB | grid + solar |
| normal | above Low Battery Protection | SBU | solar |
| normal | below it, until Grid Stop Charging | SUB | grid + solar |
| quick_grid | until Grid Quick Charge, again 5% below it | SUB | grid + solar |
| quick_grid | target reached | SBU | solar |
| any | no battery | SUB | - |
| normal, quick_grid | no BMS and no solar for 3h | SUB | grid + solar |

- Low Battery Protection (10%) and Economy Back To Battery (25%) are set in HA, at least 5% apart; the 4% where grid charging starts is fixed in `battery_mode.py`.
- On grid, the inverter still draws about 60W from the battery (about 10% per day), hence the 4% charge. It stops, or does not start, when solar can take over.
- On low battery, solar takes over the house when it would leave something for the battery (at least 500W below Low Battery Protection) for 3 min; the house returns to grid after 3 min of battery discharging, or at once at 4%.
- Program 02 (total charging) is 100A. When solar is over 4kW for 1 min, the house is on battery, nothing charges from grid and the BMS allows it, it goes to 120A; back to 100A after 30 min without 4kW, and always before grid charging starts.
- Charger source: PCP01 grid-charges, PCP02 is solar only, PCP03 is never sent (charges uncapped).
- Programs 12/13 can be edited in HA only while the house is on battery: 46-51V / 48-56V, at least 2V apart.
- Settings are kept in `soc_settings.json`; the inverter is re-checked every 10 min.

### Economy while the battery recovers

| Battery | Mode | Charging | Notes |
|---|---|---|---|
| 4% to Low Battery Protection (10% default, or the HA value, e.g. 12%) | SUB | solar first, grid helps | grid charging starts only at 4% |
| Low Battery Protection to Economy Back To Battery (25% default) | SUB | solar only | the grid carries the house |
| from Economy Back To Battery | SBU | solar only | the grid does not charge in SBU |

## MCB lockout

When grid current reaches the MCB rating (HA, 32A) during grid charging, charging pauses for 30 min, then 1h, 2h, then until midnight. Overload from house load alone only raises an alert.

## PV2 estimation

The inverter does not report PV2, so it is calculated:

- House on solar/battery (grid under 20W): `pv2 = house / 0.93 + battery charging − pv1`
- On grid (20W or more): `pv2 = max(house − grid, 0) / 0.93 + battery charging − pv1`
- Grid charging the battery: `pv2 = pv1 × 0.60`, a guess

Battery charging (negative when discharging) comes from the BMS, or from the inverter when the BMS is silent. PV2 is never below 0. Both factors are adjustable over MQTT.

## Setup

```bash
uv venv && source .venv/bin/activate && uv pip install -e .
sudo bash setup_can.sh && sudo reboot
```

`.env` needs `MQTT_HOST`, `MQTT_PORT`, `MQTT_USER`, `MQTT_PASSWORD`.

MCP2515: VCC 5V, GND, CS GPIO8, MOSI GPIO10, MISO GPIO9, SCK GPIO11, INT GPIO25; CAN_H RJ45 pin 4, CAN_L pin 5, 120Ω terminator.

## Commands

```bash
sudo systemctl {start|stop|restart|status} solar-monitor   # restarts itself when src/ changes
journalctl -u solar-monitor -f
./bin/pytest tests/ -q
candump can0                                               # check CAN
sudo ip link set can0 down && sudo ip link set can0 type can bitrate 500000 restart-ms 100 && sudo ip link set can0 up   # recover CAN
```
