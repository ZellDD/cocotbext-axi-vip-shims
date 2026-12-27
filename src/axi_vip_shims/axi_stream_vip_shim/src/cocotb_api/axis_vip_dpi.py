"""cocotb front end for the DPI-C version of the AXI4-Stream VIP shim.

One put_transaction() call == one AXI4-Stream transfer. Nothing is added on
your behalf: TLAST, TKEEP, packet boundaries, ... are whatever you pass. The
constructor says which signals the interface has; calls are checked against
that, and the description is verified against the SV shim's parameters on
first use.

    mst = AXIS_MASTER_VIP("mst0", dut.mst_shim, tdata_width=32, has_tkeep=True,
                          has_tlast=True, tid_width=4)
    slv = AXIS_SLAVE_VIP("slv0", dut.slv_shim, tdata_width=32, has_tkeep=True,
                         has_tlast=True, tid_width=4)

    mst.put_transaction(tdata=0x1111, tlast=False, tid=2)    # plain call
    mst.put_transaction(tdata=0x2222, tlast=True, tkeep=0b0011, tid=2)
    slv.set_backpressure("random", low=(0, 8), high=(1, 4))  # plain call
    t = await slv.get_transaction()   # Transaction(tdata, tkeep, ..., tlast)
    await mst.wait_idle()

`name` must equal the shim's NAME parameter; `shim` is the cocotb handle of
the shim instance. Waiting (get_transaction / wait_idle) sleeps on a status
signal the shim drives, so a quiet interface costs no clock-edge wakeups.
wait_idle() takes an optional timeout; get_transaction() does not: wrap it
with cocotb.triggers.with_timeout().

The library must be the same file the simulator loads with -sv_lib. Point
AXIS_DPI_LIB at it (the Makefile does), or pass lib_path=.

Debug log: AXIS_DPI_DEBUG=1 makes all three layers log every call -- this
module (logger "cocotb.axis_vip_dpi.<name>", set to DEBUG), the C library and
the SV shims -- so one transfer can be followed cocotb -> DPI -> SV -> VIP.
COCOTB_LOG_LEVEL=DEBUG alone enables only the Python lines.
"""
# Public entry point. The implementation is split over:
#   _axis_vip_base.py  constants, Transaction, load_lib(), common base class
#   axis_master.py     AXIS_MASTER_VIP
#   axis_slave.py      AXIS_SLAVE_VIP
from axi_vip_shims.axi_stream_vip_shim.src.cocotb_api.axis_vip_base import MAX_TDATA_BITS, Transaction, _libs, load_lib  # noqa: F401
from axis_master import AXIS_MASTER_VIP  # noqa: F401
from axis_slave import AXIS_SLAVE_VIP  # noqa: F401

__all__ = ["AXIS_MASTER_VIP", "AXIS_SLAVE_VIP", "Transaction", "load_lib",
           "MAX_TDATA_BITS"]
