"""AXI4-Stream slave side of the VIP shim's cocotb front end."""
import ctypes
import logging
from ctypes import byref, c_int

from axi_vip_shims.axi_stream_vip_shim.src.cocotb_api.axis_vip_base import _BP_MODES, _ROLE_SLAVE, Transaction, _AxisVip


class AXIS_SLAVE_VIP(_AxisVip):
    """Receives through the Xilinx AXI4-Stream slave VIP; controls TREADY."""
    _ROLE = _ROLE_SLAVE
    _STATUS = "rx_count"

    # ------------- backpressure: plain calls, applied immediately
    def set_backpressure(self, mode="none", low=1, high=1):
        """Change TREADY behaviour while the simulation is running.

        mode : "none"   TREADY always high
               "osc"    low for `low` cycles, high for `high` cycles, repeat
               "random" low/high durations drawn from the (min, max) ranges
               "stall"  TREADY held low until the next set_backpressure()
        low, high : int, or (min, max) tuple (tuples are used by "random")
        """
        self._verify()
        if mode not in _BP_MODES:
            raise ValueError(f"mode must be one of {sorted(_BP_MODES)}")
        lo = (low, low) if isinstance(low, int) else tuple(low)
        hi = (high, high) if isinstance(high, int) else tuple(high)
        self._log.debug("set_backpressure %s low=%s high=%s", mode, lo, hi)
        rc = self._lib.axis_dpi_bp_set(self._inst, _BP_MODES[mode],
                                       lo[0], lo[1], hi[0], hi[1])
        if rc == -2:
            raise ValueError(f"bad backpressure arguments (low={low}, high={high})")
        if rc != 0:
            raise RuntimeError(f"{self.name}: set_backpressure failed ({rc})")

    def stall(self):
        self.set_backpressure("stall")

    def release(self):
        self.set_backpressure("none")

    # ------------- receive: one Transaction per transfer, nothing merged
    @property
    def pending(self):
        """Transfers collected by the VIP and not yet read by cocotb."""
        return int(self._status.value)

    def try_get_transaction(self):
        """Return the oldest Transaction, or None if nothing has arrived."""
        self._verify()
        nb, kb, ub = self.nbytes, self._keep_bytes, self._user_bytes
        data = ctypes.create_string_buffer(nb)
        keep = ctypes.create_string_buffer(kb)
        strb = ctypes.create_string_buffer(kb)
        user = ctypes.create_string_buffer(max(ub, 1))
        last, tid, dest = c_int(), c_int(), c_int()
        rc = self._lib.axis_dpi_rx_pop(
            self._inst,
            data, nb,
            keep, kb if self.has_tkeep else 0,
            strb, kb if self.has_tstrb else 0,
            user, ub if self.tuser_width else 0,
            byref(last), byref(tid), byref(dest))
        if rc == 0:
            self._log.debug("get: nothing received yet")
            return None
        if rc < 0:
            raise RuntimeError(f"{self.name}: get_transaction failed ({rc})")
        le = lambda b, n: int.from_bytes(b.raw[:n], "little")   # noqa: E731
        t = Transaction(
            tdata=le(data, nb),
            tkeep=le(keep, kb) if self.has_tkeep else None,
            tstrb=le(strb, kb) if self.has_tstrb else None,
            tlast=bool(last.value) if self.has_tlast else None,
            tid=tid.value if self.tid_width else None,
            tdest=dest.value if self.tdest_width else None,
            tuser=le(user, ub) if self.tuser_width else None,
        )
        if self._log.isEnabledFor(logging.DEBUG):
            self._log.debug("get %s", self._fmt_beat(**t._asdict()))
        return t

    async def get_transaction(self):
        """Wait for the next transfer and return it as a Transaction."""
        while True:
            t = self.try_get_transaction()
            if t is not None:
                return t
            await self._status_change()
