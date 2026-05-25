# speedo_state.py — Speedometer ECU State
# Holds all live data for the Speedometer ECU simulation

import time
import random
import math


class SpeedoState:
    """Live state for the Speedometer ECU."""

    # DID map — UDS Data Identifiers for speedometer
    DID_VEHICLE_SPEED       = 0xF40D   # km/h  (0–300)
    DID_ENGINE_RPM          = 0xF40C   # rpm   (0–8000)
    DID_ODOMETER            = 0xF4A3   # km    (0–999999)
    DID_GEAR_POSITION       = 0xF4A4   # 0=N 1-8=gear R=9 P=10
    DID_FUEL_LEVEL          = 0xF4A5   # 0–100 %
    DID_COOLANT_TEMP        = 0xF4A6   # °C   (–40 to 215)
    DID_TRIP_DISTANCE       = 0xF4A7   # km
    DID_SPEED_LIMIT_WARN    = 0xF4A8   # 0=off 1=on
    DID_TRACTION_CONTROL    = 0xF4A9   # 0=off 1=active
    DID_ABS_STATUS          = 0xF4AA   # 0=off 1=active
    DID_BATTERY_VOLTAGE     = 0xF4AB   # mV  (10000–15000)
    DID_AMBIENT_TEMP        = 0xF4AC   # °C
    DID_TURN_SIGNAL         = 0xF4AD   # 0=none 1=left 2=right 3=hazard

    def __init__(self):
        # --- Live sensor values ---
        self.speed_kmh          = 0.0
        self.engine_rpm         = 800.0
        self.odometer_km        = 87432.0
        self.gear                = 0        # 0=N
        self.fuel_pct           = 72.0
        self.coolant_temp_c     = 88.0
        self.trip_km            = 0.0
        self.speed_limit_warn   = False
        self.traction_active    = False
        self.abs_active         = False
        self.battery_mv         = 12600
        self.ambient_temp_c     = 22.0
        self.turn_signal        = 0

        # --- Simulation targets (smooth interpolation) ---
        self._speed_target      = 0.0
        self._rpm_target        = 800.0

        # --- Warning thresholds ---
        self.speed_limit_kmh    = 120.0
        self.overheat_threshold = 110.0
        self.low_fuel_threshold = 15.0

        # --- Fault / DTC codes ---
        self.dtcs: list[dict]   = []

        # --- UDS session / security (re-used from original) ---
        self.session            = 0x01   # DEFAULT
        self.security_level     = 0
        self.auth_failures_ram  = 0
        self.max_attempts       = 3
        self.required_delay_s   = 3.0
        self.locked_until       = 0.0
        self.persistent_lockout = False
        self.p2_ms              = 50
        self.p2_star_ms         = 2000
        self.faulted            = False
        self.fault_reason       = ""
        self.fault_until        = 0.0
        self.hang_until         = 0.0
        self.last_seed_level    = None
        self.last_seed_value    = 0

        # Simulation mode: "idle", "accelerating", "cruising", "braking", "parked"
        self.sim_mode           = "parked"

        self._last_tick         = time.monotonic()

    # ------------------------------------------------------------------
    def tick(self):
        """Advance simulation by one step. Called ~20 Hz from ECU thread."""
        now  = time.monotonic()
        dt   = min(now - self._last_tick, 0.1)
        self._last_tick = now

        self._simulate_drive(dt)
        self._update_derived(dt)

    # ------------------------------------------------------------------
    def _simulate_drive(self, dt: float):
        """Smooth driving physics simulation."""
        spd = self.speed_kmh
        rpm = self.engine_rpm

        # Randomly drift mode
        r = random.random()
        if self.sim_mode == "parked":
            self._speed_target = 0.0
            self._rpm_target   = 820.0 + random.uniform(-30, 30)
            if r < 0.003:
                self.sim_mode = "accelerating"
                self.trip_km  = 0.0

        elif self.sim_mode == "accelerating":
            self._speed_target = min(self._speed_target + random.uniform(0, 15), 160.0)
            self._rpm_target   = 2000 + (self._speed_target / 160.0) * 4500
            if self._speed_target >= 140 or r < 0.02:
                self.sim_mode = "cruising"

        elif self.sim_mode == "cruising":
            # Gentle speed variation
            self._speed_target += random.uniform(-3, 3)
            self._speed_target  = max(60.0, min(180.0, self._speed_target))
            self._rpm_target    = 1800 + (self._speed_target / 180.0) * 2000
            if r < 0.01:
                self.sim_mode = "braking"
            elif r < 0.005:
                self.sim_mode = "accelerating"

        elif self.sim_mode == "braking":
            self._speed_target = max(0.0, self._speed_target - random.uniform(5, 20))
            self._rpm_target   = max(800, 800 + (self._speed_target / 160.0) * 3000)
            if self._speed_target <= 5:
                self.sim_mode = "parked"
                self._speed_target = 0.0

        # Smooth interpolation
        alpha_spd = 1.0 - math.exp(-dt * 2.5)
        alpha_rpm = 1.0 - math.exp(-dt * 3.0)
        self.speed_kmh    += (self._speed_target  - spd) * alpha_spd
        self.engine_rpm   += (self._rpm_target    - rpm) * alpha_rpm
        self.speed_kmh     = max(0.0, min(320.0, self.speed_kmh))
        self.engine_rpm    = max(750.0, min(8200.0, self.engine_rpm))

        # Gear logic
        self.gear = self._calc_gear(self.speed_kmh, self.engine_rpm)

    def _calc_gear(self, spd, rpm) -> int:
        if spd < 3:     return 0  # Neutral/Park
        if spd < 20:    return 1
        if spd < 40:    return 2
        if spd < 65:    return 3
        if spd < 90:    return 4
        if spd < 120:   return 5
        if spd < 155:   return 6
        return 7

    def _update_derived(self, dt: float):
        """Update secondary sensors from speed/rpm."""
        # Odometer & trip
        dist = (self.speed_kmh / 3600.0) * dt
        self.odometer_km += dist
        self.trip_km     += dist

        # Fuel consumption (rough model)
        if self.engine_rpm > 850:
            consumption = 0.0001 + (self.engine_rpm / 8000.0) * 0.0008
            self.fuel_pct = max(0.0, self.fuel_pct - consumption * dt)

        # Coolant temp
        target_temp = 88.0 + (self.engine_rpm / 8000.0) * 25.0
        self.coolant_temp_c += (target_temp - self.coolant_temp_c) * dt * 0.05

        # Speed limit warn
        self.speed_limit_warn = self.speed_kmh > self.speed_limit_kmh

        # Traction / ABS (brief random events)
        if self.sim_mode == "braking" and self.speed_kmh > 30 and random.random() < 0.002:
            self.abs_active = True
        else:
            self.abs_active = False

        if self.sim_mode == "accelerating" and random.random() < 0.001:
            self.traction_active = True
        else:
            self.traction_active = False

        # Battery voltage (slight variation)
        self.battery_mv = int(12400 + (self.engine_rpm / 8000.0) * 800
                              + random.uniform(-50, 50))

        # Ambient temp (very slow drift)
        self.ambient_temp_c += random.uniform(-0.01, 0.01)

        # Turn signal random
        if random.random() < 0.0005:
            self.turn_signal = random.choice([0, 0, 0, 1, 2])

    # ------------------------------------------------------------------
    def read_did(self, did: int) -> bytes | None:
        """Return byte encoding of a DID value, or None if unsupported."""
        if did == self.DID_VEHICLE_SPEED:
            v = int(self.speed_kmh * 100)
            return v.to_bytes(3, "big")
        if did == self.DID_ENGINE_RPM:
            v = int(self.engine_rpm * 4)   # OBD encoding: rpm = raw/4
            return v.to_bytes(2, "big")
        if did == self.DID_ODOMETER:
            v = int(self.odometer_km)
            return v.to_bytes(4, "big")
        if did == self.DID_GEAR_POSITION:
            return bytes([self.gear])
        if did == self.DID_FUEL_LEVEL:
            return bytes([int(self.fuel_pct)])
        if did == self.DID_COOLANT_TEMP:
            return bytes([int(self.coolant_temp_c + 40)])   # offset encoding
        if did == self.DID_TRIP_DISTANCE:
            v = int(self.trip_km * 10)
            return v.to_bytes(3, "big")
        if did == self.DID_SPEED_LIMIT_WARN:
            return bytes([1 if self.speed_limit_warn else 0])
        if did == self.DID_TRACTION_CONTROL:
            return bytes([1 if self.traction_active else 0])
        if did == self.DID_ABS_STATUS:
            return bytes([1 if self.abs_active else 0])
        if did == self.DID_BATTERY_VOLTAGE:
            return self.battery_mv.to_bytes(2, "big")
        if did == self.DID_AMBIENT_TEMP:
            return bytes([int(self.ambient_temp_c + 40)])
        if did == self.DID_TURN_SIGNAL:
            return bytes([self.turn_signal])
        return None

    def write_did(self, did: int, data: bytes) -> bool:
        """Write a DID value. Returns True on success."""
        if did == self.DID_VEHICLE_SPEED:
            self.speed_kmh = int.from_bytes(data[:3], "big") / 100.0
            return True
        if did == self.DID_ENGINE_RPM:
            self.engine_rpm = int.from_bytes(data[:2], "big") / 4.0
            return True
        if did == self.DID_FUEL_LEVEL:
            self.fuel_pct = min(100.0, max(0.0, data[0]))
            return True
        if did == self.DID_SPEED_LIMIT_WARN:
            self.speed_limit_warn = bool(data[0])
            return True
        return False

    def reset_volatile(self):
        self.session        = 0x01
        self.security_level = 0
        self.last_seed_level = None
        self.last_seed_value = 0
        self.locked_until   = 0.0
        self.auth_failures_ram = 0
        self.faulted        = False
        self.fault_reason   = ""
        self.fault_until    = 0.0
        self.hang_until     = 0.0

    @property
    def gear_label(self) -> str:
        if self.gear == 0: return "N"
        if self.gear == 9: return "R"
        if self.gear == 10: return "P"
        return str(self.gear)
