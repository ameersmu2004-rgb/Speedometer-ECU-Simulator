# speedo_ecu.py — Speedometer Virtual ECU
# Handles UDS protocol for the Speedometer ECU with real simulation loop

import time
import threading
import random
import math

try:
    import can
    CAN_AVAILABLE = True
except ImportError:
    CAN_AVAILABLE = False

from speedo_state import SpeedoState
from uds_constants import (
    SID_DIAGNOSTIC_SESSION_CONTROL, SID_ECU_RESET,
    SID_SECURITY_ACCESS, SID_TESTER_PRESENT,
    SID_READ_DATA_BY_IDENTIFIER  as SID_READ_DATA_BY_ID,
    SID_WRITE_DATA_BY_IDENTIFIER as SID_WRITE_DATA_BY_ID,
    NRC_SERVICE_NOT_SUPPORTED, NRC_CONDITIONS_NOT_CORRECT,
    NRC_REQUEST_OUT_OF_RANGE, NRC_SECURITY_ACCESS_DENIED,
    NRC_INVALID_KEY, NRC_EXCEEDED_NUMBER_OF_ATTEMPTS,
    NRC_REQUIRED_TIME_DELAY_NOT_EXPIRED, NRC_RESPONSE_PENDING,
    NRC_SUBFUNCTION_NOT_SUPPORTED as NRC_SUB_FUNCTION_NOT_SUPPORTED,
)

# SIDs not defined in uds_constants — defined locally
SID_COMMUNICATION_CONTROL = 0x28
SID_READ_DTC_INFORMATION  = 0x19
SID_CLEAR_DTC             = 0x14
from uds_helpers import hex2, uds_sid_name, nrc_name

try:
    from logger import ECULogger
    _elog = ECULogger("speedo_ecu")
except ImportError:
    class _FakeLog:
        def __getattr__(self, _): return lambda *a, **k: None
    _elog = _FakeLog()

# Speedometer ECU identity
SPEEDO_ECU_NAME    = "SPEEDO-ECU-001"
SPEEDO_ECU_SW_VER  = "SW_2.4.1"
SPEEDO_ECU_HW_VER  = "HW_1.0.3"
SPEEDO_PART_NUM    = "8K0-920-931"

# Session constants
SESSION_DEFAULT     = 0x01
SESSION_EXTENDED    = 0x03
SESSION_PROGRAMMING = 0x02

# Positive response offset
POS_RESP_OFFSET = 0x40


class SpeedoECU:
    """Speedometer ECU — UDS service handler + simulation loop."""

    def __init__(self, log_cb, oracle_cb, raw_can_cb=None):
        self.log       = log_cb
        self.oracle    = oracle_cb
        self.raw_log   = raw_can_cb or (lambda m: None)

        self.state     = SpeedoState()
        self.running   = True

        # Vulnerability engine (optional JSON loading)
        self.cfg         = None
        self.vuln_engine = None

        # Simulation tick thread
        self._sim_thread = threading.Thread(target=self._sim_loop, daemon=True)

        # tester-present timeout tracking
        self._last_tester_present = time.monotonic()

        _elog.info("[SYSTEM] SpeedoECU initialised")

    # ------------------------------------------------------------------
    # Threading
    # ------------------------------------------------------------------
    def start(self):
        self.log("[SYSTEM] Speedometer ECU Online — awaiting tester connection")
        self.oracle("[SYSTEM] Oracle monitoring active")
        self._sim_thread.start()
        _elog.info("[SYSTEM] Speedometer ECU started")

    def stop(self):
        self.running = False
        _elog.info("[SYSTEM] SpeedoECU stopped")

    # ------------------------------------------------------------------
    # Simulation loop
    # ------------------------------------------------------------------
    def _sim_loop(self):
        """Advance physics simulation and check tester-present timeout."""
        while self.running:
            self.state.tick()

            # Tester-present timeout: drop back to DEFAULT after 5s
            if (self.state.session != SESSION_DEFAULT and
                    time.monotonic() - self._last_tester_present > 5.0):
                old = self.state.session
                self.state.session = SESSION_DEFAULT
                self.log(f"[STATE] Session timeout → DEFAULT (was 0x{old:02X})")

            time.sleep(0.05)   # 20 Hz

    # ------------------------------------------------------------------
    # UDS Request dispatcher
    # ------------------------------------------------------------------
    def handle_request(self, req: bytes) -> bytes | None:
        """Process a raw UDS request. Returns response bytes or None."""
        if not req:
            return None
        if time.monotonic() < self.state.hang_until:
            return None   # silent hang

        sid = req[0]
        self.log(f"[RX][UDS] {hex2(sid)} {uds_sid_name(sid)} | {req.hex().upper()}")
        _elog.info(f"[UDS-RX] SID=0x{sid:02X} payload={req.hex().upper()}")

        # Vulnerability engine evaluation
        if self.vuln_engine:
            action = self.vuln_engine.evaluate_uds(req)
            resp   = self._apply_vuln_action(action, req, sid)
            if resp is not None:
                return resp

        # Dispatch
        handlers = {
            SID_DIAGNOSTIC_SESSION_CONTROL: self._h_session_control,
            SID_ECU_RESET:                  self._h_ecu_reset,
            SID_SECURITY_ACCESS:            self._h_security_access,
            SID_READ_DATA_BY_ID:            self._h_read_did,
            SID_WRITE_DATA_BY_ID:           self._h_write_did,
            SID_TESTER_PRESENT:             self._h_tester_present,
            SID_READ_DTC_INFORMATION:       self._h_read_dtc,
            SID_CLEAR_DTC:                  self._h_clear_dtc,
            SID_COMMUNICATION_CONTROL:      self._h_comm_control,
        }
        handler = handlers.get(sid)
        if handler:
            try:
                resp = handler(req)
            except Exception as exc:
                _elog.warning(f"[UDS] Handler exception SID=0x{sid:02X}: {exc}")
                resp = self._nrc(sid, NRC_CONDITIONS_NOT_CORRECT)
        else:
            resp = self._nrc(sid, NRC_SERVICE_NOT_SUPPORTED)

        time.sleep(self.state.p2_ms / 1000.0)
        return resp

    # ------------------------------------------------------------------
    # Service handlers
    # ------------------------------------------------------------------
    def _h_session_control(self, req: bytes) -> bytes:
        if len(req) < 2:
            return self._nrc(req[0], NRC_CONDITIONS_NOT_CORRECT)
        sub = req[1]
        if sub == SESSION_DEFAULT:
            self.state.session = SESSION_DEFAULT
            self.log("[STATE] Session → DEFAULT")
            return bytes([0x50, 0x01, 0x00, 0x32, 0x01, 0xF4])
        if sub == SESSION_EXTENDED:
            self.state.session = SESSION_EXTENDED
            self.log("[STATE] Session → EXTENDED")
            self._last_tester_present = time.monotonic()
            return bytes([0x50, 0x03, 0x00, 0x32, 0x01, 0xF4])
        if sub == SESSION_PROGRAMMING:
            if self.state.session != SESSION_EXTENDED:
                self.oracle("[ORACLE] Programming session attempted from non-Extended state!")
                return self._nrc(req[0], NRC_CONDITIONS_NOT_CORRECT)
            self.state.session = SESSION_PROGRAMMING
            self.log("[STATE] Session → PROGRAMMING")
            return bytes([0x50, 0x02, 0x00, 0x32, 0x01, 0xF4])
        return self._nrc(req[0], NRC_SUB_FUNCTION_NOT_SUPPORTED)

    def _h_ecu_reset(self, req: bytes) -> bytes:
        sub = req[1] if len(req) >= 2 else 0x01
        self.log(f"[ECU] ECU Reset requested (type=0x{sub:02X})")
        self.oracle(f"[ORACLE] ECU Reset — type=0x{sub:02X}")
        resp = bytes([0x51, sub])
        # Schedule reset
        def _do_reset():
            time.sleep(0.1)
            self.state.reset_volatile()
            self.state.sim_mode = "parked"
            self.state.speed_kmh = 0.0
            self.state.engine_rpm = 820.0
            self.log("[ECU] Speedometer ECU reset complete")
        threading.Thread(target=_do_reset, daemon=True).start()
        return resp

    def _h_security_access(self, req: bytes) -> bytes:
        if len(req) < 2:
            return self._nrc(req[0], NRC_CONDITIONS_NOT_CORRECT)

        sub = req[1]
        st  = self.state
        now = time.monotonic()

        # Lockout check
        if now < st.locked_until:
            remain = st.locked_until - now
            self.oracle(f"[ORACLE] Security lockout — {remain:.1f}s remaining")
            return self._nrc(req[0], NRC_REQUIRED_TIME_DELAY_NOT_EXPIRED)

        if sub % 2 == 1:   # Seed request
            seed = random.getrandbits(32).to_bytes(4, "big")
            st.last_seed_value = int.from_bytes(seed, "big")
            st.last_seed_level = sub
            self.log(f"[SEC] Seed issued: {seed.hex().upper()}")
            return bytes([0x67, sub]) + seed

        elif sub % 2 == 0:   # Key response
            if st.last_seed_level is None:
                return self._nrc(req[0], NRC_CONDITIONS_NOT_CORRECT)
            expected_key = (st.last_seed_value ^ 0xDEADBEEF) & 0xFFFFFFFF
            received_key = int.from_bytes(req[2:6], "big") if len(req) >= 6 else 0

            if received_key == expected_key:
                st.security_level = sub
                st.auth_failures_ram = 0
                st.last_seed_level = None
                self.log(f"[SEC] Security unlocked (level={sub})")
                self.oracle(f"[ORACLE] Security Access granted level={sub}")
                return bytes([0x67, sub])
            else:
                st.auth_failures_ram += 1
                self.oracle(
                    f"[ORACLE] Invalid key attempt {st.auth_failures_ram}/{st.max_attempts} "
                    f"(expected={expected_key:08X} got={received_key:08X})"
                )
                if st.auth_failures_ram >= st.max_attempts:
                    st.locked_until = now + st.required_delay_s
                    self.oracle(f"[ORACLE] Security lockout triggered for {st.required_delay_s:.0f}s")
                    return self._nrc(req[0], NRC_EXCEEDED_NUMBER_OF_ATTEMPTS)
                return self._nrc(req[0], NRC_INVALID_KEY)

        return self._nrc(req[0], NRC_SUB_FUNCTION_NOT_SUPPORTED)

    def _h_read_did(self, req: bytes) -> bytes:
        if len(req) < 3:
            return self._nrc(req[0], NRC_REQUEST_OUT_OF_RANGE)

        did  = int.from_bytes(req[1:3], "big")
        data = self.state.read_did(did)

        # Hardcoded identity DIDs
        identity = {
            0xF186: self.state.session.to_bytes(1, "big"),
            0xF187: SPEEDO_PART_NUM.encode(),
            0xF189: SPEEDO_ECU_SW_VER.encode(),
            0xF191: SPEEDO_ECU_HW_VER.encode(),
            0xF18C: SPEEDO_ECU_NAME.encode(),
        }
        if did in identity:
            data = identity[did]

        if data is None:
            return self._nrc(req[0], NRC_REQUEST_OUT_OF_RANGE)

        self.log(f"[TX][UDS] ReadDID 0x{did:04X} → {data.hex().upper()}")
        return bytes([0x62]) + req[1:3] + data

    def _h_write_did(self, req: bytes) -> bytes:
        if len(req) < 4:
            return self._nrc(req[0], NRC_REQUEST_OUT_OF_RANGE)
        if self.state.session == SESSION_DEFAULT:
            return self._nrc(req[0], NRC_CONDITIONS_NOT_CORRECT)

        did  = int.from_bytes(req[1:3], "big")
        data = req[3:]
        ok   = self.state.write_did(did, data)
        if ok:
            self.log(f"[TX][UDS] WriteDID 0x{did:04X} ← {data.hex().upper()} OK")
            return bytes([0x6E]) + req[1:3]
        return self._nrc(req[0], NRC_REQUEST_OUT_OF_RANGE)

    def _h_tester_present(self, req: bytes) -> bytes:
        self._last_tester_present = time.monotonic()
        sub = req[1] if len(req) >= 2 else 0x00
        self.log("[TX][UDS] TesterPresent acknowledged")
        return bytes([0x7E, sub])

    def _h_read_dtc(self, req: bytes) -> bytes:
        sub = req[1] if len(req) >= 2 else 0x02
        # Return active DTCs
        resp = bytes([0x59, sub, 0xFF])   # statusAvailabilityMask
        for dtc in self.state.dtcs:
            code = dtc.get("code", 0)
            resp += code.to_bytes(3, "big") + bytes([0x08])
        self.log(f"[TX][UDS] ReadDTC — {len(self.state.dtcs)} DTC(s)")
        return resp

    def _h_clear_dtc(self, req: bytes) -> bytes:
        count = len(self.state.dtcs)
        self.state.dtcs.clear()
        self.log(f"[TX][UDS] ClearDTC — cleared {count} code(s)")
        self.oracle(f"[ORACLE] DTC buffer cleared ({count} codes removed)")
        return bytes([0x54])

    def _h_comm_control(self, req: bytes) -> bytes:
        sub = req[1] if len(req) >= 2 else 0x00
        self.log(f"[TX][UDS] CommunicationControl sub=0x{sub:02X}")
        return bytes([0x68, sub])

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _nrc(sid: int, nrc: int) -> bytes:
        return bytes([0x7F, sid, nrc])

    def _apply_vuln_action(self, action, req, sid):
        if not action:
            return None
        atype = action.get("type")
        if atype == "FORCED_RESPONSE":
            resp = action["response"]
            self._log_response(resp)
            return resp
        if atype == "FAULTED":
            return None
        if atype == "HANG":
            return None
        if atype == "BYPASS_WRITE_DID" and len(req) >= 3:
            resp = bytes([0x6E, req[1], req[2]])
            self._log_response(resp)
            return resp
        if atype == "ACCEPT_PROGRAMMING_SESSION":
            self.state.session = SESSION_PROGRAMMING
            resp = bytes([0x50, 0x02, 0x00, 0x32, 0x01, 0xF4])
            self._log_response(resp)
            return resp
        return None

    def _log_response(self, resp: bytes):
        if resp and resp[0] == 0x7F and len(resp) >= 3:
            self.log(
                f"[TX][UDS] 7F {hex2(resp[1])} {hex2(resp[2])} "
                f"({nrc_name(resp[2])}) | {resp.hex().upper()}"
            )
        elif resp:
            self.log(f"[TX][UDS] {resp.hex().upper()}")
