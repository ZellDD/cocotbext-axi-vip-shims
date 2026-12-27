"""Shared part of the AXI4-Stream VIP shim's cocotb front end: constants,
the Transaction record, loading of the DPI-C library, the common base class
of master and slave, and value encoding helpers.

Not meant to be used directly: see axis_master.py / axis_slave.py, or import
everything through axis_vip_dpi.
"""
import ctypes
import logging
import os
from collections import namedtuple
from ctypes import POINTER, c_char_p, c_int, c_void_p

from cocotb.triggers import ReadWrite


# --------------------------------------------------------------- local constants

MAX_TDATA_BITS : int = 4096          # = AXIS_VEC_BITS in axis_vip_dpi.sv
_BP_MODES : dict[str, int] = {"none": 0, "osc": 1, "random": 2, "stall": 3}   # = axis_dpi.cpp

_ROLE_MASTER : int = 0
_ROLE_SLAVE : int = 1

_CFG_FIELDS : tuple[str] = (
    "role",
    "tdata_bytes",
    "has_tkeep",
    "has_tstrb",
    "has_tlast",
    "tid_width",
    "tdest_width",
    "tuser_width"
)

# Fields of signals the interface does not have are None.
Transaction = namedtuple(
    "Transaction",
    "tdata tkeep tstrb tlast tid tdest tuser")


# --------------------------------------------------------------- load dpi_c
_libs : dict = {}


def load_lib(lib_path : os.PathLike =None):
    path =  (
        lib_path or
        os.environ.get("AXIS_DPI_LIB") or
        os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "libaxis_dpi.so"
        )
    )

    path = os.path.realpath(path)

    if path in _libs:
        return _libs[path]

    # loads contents of axis_dpi.cpp/.so
    lib = ctypes.CDLL(path)
    # integer pointer into the
    ip = POINTER(c_int)

    # defines available functions with associated signatures
    # and registers them in the library object
    def proto(name, res, *args):
        f = getattr(lib, name)
        f.restype, f.argtypes = res, list(args)

    cfg8 = [c_int] * 8
    proto("axis_dpi_open", c_int, c_char_p)
    proto("axis_dpi_py_config", None, c_int, *cfg8)
    proto("axis_dpi_cfg_check", c_int, c_int)
    proto("axis_dpi_sv_cfg_get", None, c_int, ip)
    proto("axis_dpi_flush", c_int, c_int)
    proto("axis_dpi_tx_push", c_int, c_int, c_char_p, c_int, c_char_p, c_int,
          c_char_p, c_int, c_char_p, c_int, c_int, c_int, c_int, c_int)
    proto("axis_dpi_rx_pop", c_int, c_int, c_void_p, c_int, c_void_p, c_int,
          c_void_p, c_int, c_void_p, c_int, ip, ip, ip)
    proto("axis_dpi_bp_set", c_int, c_int, c_int, c_int, c_int, c_int, c_int)
    proto("axis_dpi_debug", c_int)
    # called by the SV shim in a real simulation; declared so the unit test can
    # play the shim
    proto("axis_dpi_sv_register", c_int, c_char_p, *cfg8)

    _libs[path] = lib
    return lib


# ---------------------------------------------------------------- common base
class _AxisVip:
    _ROLE = None
    _STATUS = None          # status signal the shim drives

    def __init__(self, name, shim, *, tdata_width, has_tkeep=False,
                 has_tstrb=False, has_tlast=False, tid_width=0, tdest_width=0,
                 tuser_width=0, lib_path=None):
        """Describe the interface. Widths of 0 mean the signal is absent.

        name  : the shim's NAME parameter
        shim  : cocotb handle of the shim instance (e.g. dut.mst_shim)
        tdata_width : bits, multiple of 8, up to 4096
        has_tkeep / has_tstrb / has_tlast : signal present?
        tid_width / tdest_width : bits (0..32)
        tuser_width : bits (0..4096)
        Must match the VIP customisation and the shim's parameters; a mismatch
        is reported on first use.
        """
        if tdata_width % 8 or not 8 <= tdata_width <= MAX_TDATA_BITS:
            raise ValueError("tdata_width must be a multiple of 8 in 8..4096")
        for what, w, hi in (("tid_width", tid_width, 32),
                            ("tdest_width", tdest_width, 32),
                            ("tuser_width", tuser_width, MAX_TDATA_BITS)):
            if not 0 <= w <= hi:
                raise ValueError(f"{what} must be in 0..{hi}")
        try:
            self._status = getattr(shim, self._STATUS)
        except AttributeError:
            raise TypeError(
                f"{name!r}: shim handle has no '{self._STATUS}' signal -- pass "
                f"the {'axis_vip_dpi_mst' if self._ROLE == 0 else 'axis_vip_dpi_slv'}"
                " instance") from None

        self.name = name
        self.tdata_width = tdata_width
        self.nbytes = tdata_width // 8
        self.has_tkeep, self.has_tstrb = bool(has_tkeep), bool(has_tstrb)
        self.has_tlast = bool(has_tlast)
        self.tid_width, self.tdest_width = tid_width, tdest_width
        self.tuser_width = tuser_width
        self._keep_bytes = (self.nbytes + 7) // 8      # one bit per data byte
        self._user_bytes = (tuser_width + 7) // 8

        self._cfg = (self._ROLE, self.nbytes, int(self.has_tkeep),
                     int(self.has_tstrb), int(self.has_tlast),
                     tid_width, tdest_width, tuser_width)
        self._lib = load_lib(lib_path)
        self._log = logging.getLogger(f"cocotb.axis_vip_dpi.{name}")
        if self._lib.axis_dpi_debug():
            self._log.setLevel(logging.DEBUG)
        self._inst = self._lib.axis_dpi_open(name.encode())
        if self._inst < 0:
            raise RuntimeError(f"axis_dpi_open({name!r}) failed (table full?)")
        self._lib.axis_dpi_py_config(self._inst, *self._cfg)
        self._verified = False
        self._log.debug("created: inst %d, %s", self._inst, ", ".join(
            f"{f}={v}" for f, v in zip(_CFG_FIELDS, self._cfg)))

    def _verify(self):
        """Python description == SV shim parameters? Runs once, on first use
        (the SV shim may not have started yet when the constructor runs)."""
        if self._verified:
            return
        rc = self._lib.axis_dpi_cfg_check(self._inst)
        if rc == -1:
            raise RuntimeError(
                f"SV shim {self.name!r} has not registered with the DPI library. "
                "Either the simulation has not started the shim yet, the NAME "
                "parameter differs, or Python loaded a different copy of "
                "libaxis_dpi.so than the simulator did (compare AXIS_DPI_LIB "
                "with the -sv_lib path).")
        if rc > 0:
            sv = (c_int * 8)()
            self._lib.axis_dpi_sv_cfg_get(self._inst, sv)
            diffs = [f"{f}: python={self._cfg[i]} shim={sv[i]}"
                     for i, f in enumerate(_CFG_FIELDS) if rc & (1 << i)]
            raise RuntimeError(
                f"{self.name!r}: constructor does not match the SV shim -- "
                + "; ".join(diffs))
        self._log.debug("constructor matches the SV shim")
        self._verified = True

    def _fmt_beat(self, **fields):
        """Debug text of one transfer: the given (present) signals, vectors in
        hex padded to their width, bytes as the little-endian number."""
        digits = {"tdata": self.nbytes * 2, "tkeep": (self.nbytes + 3) // 4,
                  "tstrb": (self.nbytes + 3) // 4,
                  "tuser": (self.tuser_width + 3) // 4}
        out = []
        for k, v in fields.items():
            if v is None:
                continue
            if isinstance(v, (bytes, bytearray)):
                v = int.from_bytes(v, "little")
            if k in digits:
                out.append(f"{k}=0x{v:0{digits[k]}x}")
            else:
                out.append(f"{k}={int(v)}")
        return " ".join(out)

    async def _status_change(self):
        """Wait for the shim's status signal to change.

        Then leave its value-change callback before going on: on Questa a
        value-change wait re-armed from inside the callback is never woken.
        """
        await self._status.value_change
        await ReadWrite()

    def check(self):
        """Verify the constructor against the SV shim now (raises on mismatch)."""
        self._verify()

    def flush(self):
        """Drop transfers queued in the shim but not yet taken by the VIP
        (master) / not yet read by cocotb (slave)."""
        self._verify()
        self._log.debug("flush")
        rc = self._lib.axis_dpi_flush(self._inst)
        if rc != 0:
            raise RuntimeError(f"{self.name}: flush failed ({rc})")


def _check_int(what, value, bits):
    if not isinstance(value, int):
        raise TypeError(f"{what}: expected int, got {type(value).__name__}")
    if not 0 <= value < (1 << bits):
        raise ValueError(f"{what}={value:#x} does not fit in {bits} bit(s)")
    return int(value)


def _enc_int(what, value, bits, nbytes):
    return _check_int(what, value, bits).to_bytes(nbytes, "little")


def _vec_bytes(what, value, nbytes):
    if isinstance(value, (bytes, bytearray)):
        if len(value) != nbytes:
            raise ValueError(f"{what}: expected {nbytes} bytes, got {len(value)}")
        return bytes(value)
    return _enc_int(what, value, nbytes * 8, nbytes)
