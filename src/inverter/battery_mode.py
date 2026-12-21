"""Battery modes, selected from Home Assistant. Battery mode is the global trigger: every state sets
output priority, charger source, the program 12/13 hold and whether program 11 grid-charges.

- normal: house on battery (SBU); below Low Battery Protection SOC the house moves to grid (SUB) and
  grid-charges up to Grid Stop Charging SOC, then back to battery
- economy: below Low Battery Protection SOC the house moves to grid and the battery takes solar only, until
  it is ECONOMY_RESUME_MARGIN_PCT above Low Battery Protection SOC, then back to battery (SBU, solar only);
  the inverter still draws ~60W from the battery on grid, so at ECONOMY_RESCUE_START_SOC_PCT the battery
  grid-charges up to ECONOMY_RESCUE_STOP_SOC_PCT while the house stays on grid; above the start SOC, solar
  carries the house (SBU, no grid charging) whenever it can also charge the battery
- quick_grid: house on grid, grid-charging whenever SOC is below Grid Quick Charge SOC; at the target
  the house runs on battery with solar only, and grid charging resumes QUICK_GRID_RESUME_MARGIN_PCT below

Under SBU the inverter leaves the battery only below program 12 (51V maximum), where a LiFePO4 pack still
rests at about 10%, and in battery mode it never grid-charges, so every on-grid state uses SUB (POP01).
Charger source codes are named by live-tested behaviour: grid_charging (PCP01, follows program 11) and
no_grid_charging (PCP02); see settings.CHARGER_SOURCE_TO_PCP.
"""

BATTERY_MODES = ("normal", "economy", "quick_grid")
BATTERY_MODE_DEFAULT = "normal"

ON_BATTERY_GRID_READY = {"output_priority": "SBU", "charger_source": "grid_charging",
                          "hold_load_on_grid": False, "grid_charging": False}
ON_BATTERY_SOLAR_ONLY = {"output_priority": "SBU", "charger_source": "no_grid_charging",
                         "hold_load_on_grid": False, "grid_charging": False}
ON_GRID_CHARGING = {"output_priority": "SUB", "charger_source": "grid_charging",
                    "hold_load_on_grid": True, "grid_charging": True}
ON_GRID_RESTING = {"output_priority": "SUB", "charger_source": "no_grid_charging",
                   "hold_load_on_grid": True, "grid_charging": False}

STATE_SETTINGS = {
    "normal_battery": {"description": "normal: house on battery", **ON_BATTERY_GRID_READY},
    "normal_grid": {"description": "normal: low battery, house on grid, grid charging", **ON_GRID_CHARGING},
    "economy_battery": {"description": "economy: house on battery", **ON_BATTERY_SOLAR_ONLY},
    "economy_grid": {"description": "economy: low battery, house on grid, battery resting", **ON_GRID_RESTING},
    "economy_grid_solar": {"description": "economy: low battery, house on solar, battery charging",
                           **ON_BATTERY_SOLAR_ONLY},
    "economy_grid_rescue": {"description": "economy: battery nearly empty, house on grid, grid charging",
                            **ON_GRID_CHARGING},
    "quick_grid_grid": {"description": "quick grid: house on grid, grid charging", **ON_GRID_CHARGING},
    "quick_grid_battery": {"description": "quick grid: charged, house on battery", **ON_BATTERY_SOLAR_ONLY},
    "no_battery": {"description": "no battery, house on grid", **ON_GRID_RESTING},
}

INVERTER_CAPACITY_STOP_MARGIN_PCT = 10
NO_BATTERY_CONFIRM_CYCLES = 12
QUICK_GRID_RESUME_MARGIN_PCT = 5
# economy returns to battery this far above Low Battery Protection SOC; the gap stops SBU/SUB flapping
ECONOMY_RESUME_MARGIN_PCT = 15
ECONOMY_RESCUE_START_SOC_PCT = 4
ECONOMY_RESCUE_STOP_SOC_PCT = 10


class BatteryMode:
    """Chooses output priority, charger source and grid holds from the selected mode and SOC."""

    def __init__(self, low_battery_protection_soc_pct, grid_stop_charging_soc_pct, grid_quick_charge_soc_pct):
        self.selected_mode = BATTERY_MODE_DEFAULT
        self.low_battery_protection_soc_pct = low_battery_protection_soc_pct
        self.grid_stop_charging_soc_pct = grid_stop_charging_soc_pct
        self.grid_quick_charge_soc_pct = grid_quick_charge_soc_pct
        self._on_grid = False
        self._economy_rescue_active = False
        self._economy_solar_house_active = False
        self._bms_available = False
        self._is_solar_covering_house = False
        self._quick_grid_target_reached = False
        self._no_battery_active = False
        self._battery_absent_cycles = 0
        self._battery_present_cycles = 0
        self._first_update_done = False
        self._last_decision_inputs = None
        self._state_decided = False

    @property
    def state(self):
        if self._no_battery_active:
            return "no_battery"
        # without the BMS the SOC is only a voltage estimate, so a rescue pauses instead of charging blind
        if self._on_grid and self._economy_rescue_active and self._bms_available:
            return "economy_grid_rescue"
        if self._on_grid and self._economy_solar_house_active:
            return "economy_grid_solar"
        if self._on_grid:
            return f"{self.selected_mode}_grid"
        return f"{self.selected_mode}_battery"

    @property
    def desired_output_priority(self):
        return STATE_SETTINGS[self.state]["output_priority"]

    @property
    def desired_charger_source(self):
        return STATE_SETTINGS[self.state]["charger_source"]

    @property
    def holds_load_on_grid(self):
        return STATE_SETTINGS[self.state]["hold_load_on_grid"]

    @property
    def is_grid_charging_wanted(self):
        return STATE_SETTINGS[self.state]["grid_charging"]

    @property
    def is_rescue_charging(self):
        return self.state == "economy_grid_rescue"

    @property
    def status_description(self):
        state_settings = STATE_SETTINGS[self.state]
        return (f"{state_settings['description']} "
                f"({state_settings['output_priority']} + {state_settings['charger_source']})")

    @property
    def skips_fallback_grid_charging(self):
        return self.selected_mode == "economy"

    @property
    def is_low_battery_active(self):
        return self._on_grid and self.selected_mode != "quick_grid"

    @property
    def is_no_battery_active(self):
        return self._no_battery_active

    @property
    def is_state_decided(self):
        # until a real reading decides the state, the default (house on battery) must never reach the inverter
        return self._state_decided

    def select(self, mode_name):
        if mode_name not in BATTERY_MODES:
            return False
        if mode_name == self.selected_mode:
            return True
        self.selected_mode = mode_name
        self._quick_grid_target_reached = False
        # decide the new mode's state now from the last reading, so the inverter never gets the old one for a cycle;
        # before any reading the hold resumed from the inverter stays
        if self._last_decision_inputs is not None and not self._no_battery_active:
            self._on_grid = False
            self._on_grid = self._decide_on_grid(*self._last_decision_inputs)
            self._economy_rescue_active = False
            self._update_economy_rescue(self._last_decision_inputs[0])
            self._update_economy_solar_house(self._last_decision_inputs[0])
        return True

    def resume_from_inverter(self, output_priority):
        # every on-grid state uses SUB, so an inverter already on SUB at start keeps the grid hold and its
        # resume threshold instead of jumping to battery on the first reading above Low Battery Protection
        if output_priority == "SUB":
            self._on_grid = True

    def resume_charging_from_inverter(self, charger_source):
        # between the rescue's start and stop SOC only the inverter knows whether a rescue was running;
        # the first BMS reading drops it when the mode or the SOC does not call for one
        # the priority may be read later than this, so the grid hold is not required here
        if charger_source == "grid_charging":
            self._economy_rescue_active = True

    def accept_inverter_protection(self):
        if self.selected_mode != "quick_grid":
            self._on_grid = True
            self._state_decided = True

    def update(self, estimated_soc_pct, battery_present, inverter_capacity_pct=None, bms_available=False,
               is_solar_covering_house=False):
        previous_state = self.state
        self._bms_available = bms_available
        self._is_solar_covering_house = is_solar_covering_house
        presence_change = self._update_battery_presence(battery_present, bms_available)
        if self._no_battery_active:
            self._state_decided = True
        if presence_change is not None or self._no_battery_active or not battery_present:
            return presence_change
        self._state_decided = True
        self._last_decision_inputs = (estimated_soc_pct, inverter_capacity_pct, bms_available)
        self._on_grid = self._decide_on_grid(*self._last_decision_inputs)
        self._update_economy_rescue(estimated_soc_pct)
        self._update_economy_solar_house(estimated_soc_pct)
        if self.state == previous_state:
            return None
        return f"SOC {estimated_soc_pct}%, now {self.status_description}"

    def _update_economy_rescue(self, soc_pct):
        if self.selected_mode != "economy" or not self._on_grid or self._is_solar_covering_house:
            self._economy_rescue_active = False
            return
        if not self._bms_available:
            return
        if soc_pct <= ECONOMY_RESCUE_START_SOC_PCT:
            self._economy_rescue_active = True
        if soc_pct >= ECONOMY_RESCUE_STOP_SOC_PCT:
            self._economy_rescue_active = False

    def _update_economy_solar_house(self, soc_pct):
        self._economy_solar_house_active = (
            self.selected_mode == "economy" and self._on_grid and self._bms_available
            and self._is_solar_covering_house and soc_pct > ECONOMY_RESCUE_START_SOC_PCT)

    def _decide_on_grid(self, estimated_soc_pct, inverter_capacity_pct, bms_available):
        soc_is_low = self._is_soc_low(estimated_soc_pct, inverter_capacity_pct, bms_available)
        if self.selected_mode == "quick_grid":
            return self._decide_quick_grid_on_grid(estimated_soc_pct)
        if not self._on_grid:
            return soc_is_low
        if self.selected_mode == "economy":
            return estimated_soc_pct < self.low_battery_protection_soc_pct + ECONOMY_RESUME_MARGIN_PCT
        return estimated_soc_pct < self.grid_stop_charging_soc_pct

    def _decide_quick_grid_on_grid(self, estimated_soc_pct):
        if estimated_soc_pct >= self.grid_quick_charge_soc_pct:
            self._quick_grid_target_reached = True
            return False
        if not self._quick_grid_target_reached or self._on_grid:
            return True
        return estimated_soc_pct <= self.grid_quick_charge_soc_pct - QUICK_GRID_RESUME_MARGIN_PCT

    def _update_battery_presence(self, battery_present, bms_available):
        # Decide immediately on the first reading after start; debounce only later changes.
        confirm_cycles = NO_BATTERY_CONFIRM_CYCLES if self._first_update_done else 1
        self._first_update_done = True
        if not battery_present and not bms_available:
            self._battery_absent_cycles += 1
            self._battery_present_cycles = 0
            if self._no_battery_active or self._battery_absent_cycles < confirm_cycles:
                return None
            self._no_battery_active = True
            return f"no battery detected, now {self.status_description}"
        self._battery_absent_cycles = 0
        if not self._no_battery_active:
            return None
        self._battery_present_cycles += 1
        if self._battery_present_cycles < NO_BATTERY_CONFIRM_CYCLES:
            return None
        self._no_battery_active = False
        self._on_grid = False
        return f"battery returned, now {self.status_description}"

    def _is_soc_low(self, estimated_soc_pct, inverter_capacity_pct, bms_available):
        if bms_available:
            return estimated_soc_pct < self.low_battery_protection_soc_pct
        inverter_stop_threshold = self.low_battery_protection_soc_pct + INVERTER_CAPACITY_STOP_MARGIN_PCT
        return (inverter_capacity_pct is not None
                and inverter_capacity_pct <= inverter_stop_threshold)
