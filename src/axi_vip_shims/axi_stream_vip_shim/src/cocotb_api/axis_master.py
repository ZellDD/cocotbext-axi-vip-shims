"""AXI4-Stream master side of the VIP shim's cocotb front end."""
import logging

from cocotb.triggers import ReadOnly, Timer, with_timeout

from axi_vip_shims.axi_stream_vip_shim.src.cocotb_api.axis_vip_base import _ROLE_MASTER, _AxisVip, _check_int, _enc_int, _vec_bytes


class AXIS_MASTER_VIP(_AxisVip):
    """Drives the Xilinx AXI4-Stream master VIP, one transfer per call."""
    _ROLE = _ROLE_MASTER
    _STATUS = "outstanding"

    def put_transaction(self, tdata, *, tkeep=None, tstrb=None, tlast=None,
                        tid=None, tdest=None, tuser=None, delay=0):
        """Queue ONE transfer in the shim. Returns immediately (no await, no
        sim time).

        tdata : int, or bytes of exactly tdata_width/8 (little endian)
        tlast : required if has_tlast; TypeError if the interface has no TLAST
        tkeep / tstrb : int bitmask, bit i = byte i. Only for interfaces that
                        have the signal. Omitted -> all bytes (all ones).
        tid / tdest / tuser : only for interfaces that have the signal.
                        Omitted -> 0.
        delay : idle cycles before this transfer's TVALID.

        A signal the interface does not have must not be passed (TypeError);
        values must fit the declared width (ValueError).
        """
        given = {"tkeep": tkeep, "tstrb": tstrb, "tlast": tlast, "tid": tid,
                 "tdest": tdest, "tuser": tuser}
        present = {"tkeep": self.has_tkeep, "tstrb": self.has_tstrb,
                   "tlast": self.has_tlast, "tid": self.tid_width > 0,
                   "tdest": self.tdest_width > 0, "tuser": self.tuser_width > 0}
        extra = [n for n, v in given.items() if v is not None and not present[n]]
        if extra:
            raise TypeError(
                f"{self.name}.put_transaction() got {extra} but the interface "
                f"was declared without {'/'.join(x.upper() for x in extra)}")
        if self.has_tlast and tlast is None:
            raise TypeError(f"{self.name}.put_transaction() missing 'tlast' "
                            "(required because has_tlast=True)")
        if not isinstance(delay, int) or delay < 0:
            raise ValueError("delay must be an int >= 0")

        kb = self._keep_bytes
        full = (1 << self.nbytes) - 1
        data_b = _vec_bytes("tdata", tdata, self.nbytes)
        keep_b = (_enc_int("tkeep", full if tkeep is None else tkeep,
                           self.nbytes, kb) if self.has_tkeep else b"")
        strb_b = (_enc_int("tstrb", full if tstrb is None else tstrb,
                           self.nbytes, kb) if self.has_tstrb else b"")
        user_b = (_enc_int("tuser", tuser or 0, self.tuser_width,
                           self._user_bytes) if self.tuser_width else b"")
        id_v = (_check_int("tid", tid or 0, self.tid_width)
                if self.tid_width else 0)
        dest_v = (_check_int("tdest", tdest or 0, self.tdest_width)
                  if self.tdest_width else 0)

        self._verify()
        if self._log.isEnabledFor(logging.DEBUG):
            self._log.debug("put %s", self._fmt_beat(
                tdata=tdata, tkeep=tkeep, tstrb=tstrb, tlast=tlast, tid=tid,
                tdest=tdest, tuser=tuser, delay=delay))
        rc = self._lib.axis_dpi_tx_push(
            self._inst, data_b, len(data_b), keep_b, len(keep_b),
            strb_b, len(strb_b), user_b, len(user_b),
            int(bool(tlast)), id_v, dest_v, delay)
        if rc != 0:
            raise RuntimeError(f"{self.name}: put_transaction failed ({rc})")

    @property
    def outstanding(self):
        """Transfers put but not yet fully sent by the VIP."""
        return int(self._status.value)

    async def wait_idle(self, timeout=-1, unit="ns"):
        """Wait until the VIP has put everything queued so far on the bus.
        Do not use while the sink is stalled.

        timeout : simulation time to wait at most, in `unit`. A negative
                  value (the default) waits forever.
        unit    : time unit of `timeout` ("fs" ... "sec", "step").
        Raises TimeoutError (cocotb's SimTimeoutError) if transfers are still
        outstanding when the timeout expires; they stay queued.
        """
        self._verify()
        if timeout <= 0:
            await self._wait_idle()
            return
        try:
            await with_timeout(self._wait_idle(), timeout, unit)
        except TimeoutError:
            self._log.debug("wait_idle: timeout, %d outstanding",
                            self.outstanding)
            raise

    async def _wait_idle(self):
        # `outstanding` is updated in the NBA region: let a put_transaction()
        # from this same time step show up first.
        await ReadOnly()
        self._log.debug("wait_idle: %d outstanding", self.outstanding)
        if self.outstanding == 0:
            # Don't hand ReadOnly back to the caller: it could not drive
            # signals or call into the shims, nor wait_idle() again.
            await Timer(1, "step")
            return
        while self.outstanding > 0:
            await self._status_change()             # ends outside ReadOnly
        self._log.debug("wait_idle: done")
