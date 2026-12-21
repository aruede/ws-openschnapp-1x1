# SPDX-FileCopyrightText: © 2026 Openschnapp Contributors
# SPDX-License-Identifier: Apache-2.0

"""Chip-level tests for chip_top.

The chip is driven only through its pads. The pixel array is a blackbox, so
its input ports (row_select / col_select / col_reset) are observed directly
on the ip_pixel_array instance. This checks the complete path
pad -> chip_core wiring -> cis_ctrl -> array ports, including pad mapping:

  input[0] = pix_rst     input[2] = frame_start input[4:3] = dwell_sel
  input[1], input[5..] unused                   bidir[0] = strobe (others 0)

There is no busy pad. A frame is running exactly while a column is selected,
so the tests read frame activity from the array's col_select port.
"""

import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer
from cocotb_tools.runner import get_results, get_runner

sim = os.getenv("SIM", "icarus")
gl = os.getenv("GL", False)
pdk_root = os.getenv("PDK_ROOT", Path(__file__).resolve().parent / "../gf180mcu")
pdk = os.getenv("PDK", "gf180mcuD")
scl = os.getenv("SCL", "gf180mcu_fd_sc_mcu7t5v0")
pad = os.getenv("PAD", "gf180mcu_fd_io")
sram = os.getenv("SRAM", "gf180mcu_fd_ip_sram")
slot = os.getenv("SLOT", "1x1")

hdl_toplevel = "chip_top"

# Input pad indices (see chip_core.sv)
IN_PIX_RST = 0
IN_FRAME_START = 2
IN_DWELL_LSB = 3  # dwell_sel = input[4:3]
IN_UNUSED_LOW = (1,)  # input[1]: was seq_rst, now unused
IN_FIRST_UNUSED = 5
BIDIR_STROBE = 0

# Array organisation (must match ip_pixel_array / cis_ctrl defaults)
COLS_PER_CH = 32


class Chip:
    """Pad-level driver/monitor. All inputs change and all outputs are sampled
    on the falling clock edge, so pad model delays never race the clock."""

    def __init__(self, dut):
        self.dut = dut
        self.n_inputs = len(dut.input_PAD)
        self.n_bidir = len(dut.bidir_PAD)
        self._inputs = 0
        # Pixel array instance: hierarchical in RTL, escaped flat name in GL.
        if gl:
            class _GLArray:
                row_select = dut.tb_row_select
                col_select = dut.tb_col_select
                col_reset  = dut.tb_col_reset
            self.array = _GLArray
        else:
            self.array = dut.i_chip_core.u_pixel_array
        self.n_rows = len(self.array.row_select)
        self.n_cols = len(self.array.col_select)
        self.n_ch = self.n_cols // COLS_PER_CH

    # ---------------- stimulus ----------------

    def set_input(self, bit, value):
        if value:
            self._inputs |= 1 << bit
        else:
            self._inputs &= ~(1 << bit)
        self.dut.input_PAD.value = self._inputs

    def set_dwell(self, dwell):
        self.set_input(IN_DWELL_LSB, dwell & 1)
        self.set_input(IN_DWELL_LSB + 1, (dwell >> 1) & 1)

    async def cycles(self, n=1):
        for _ in range(n):
            await FallingEdge(self.dut.clk_PAD)

    async def start_up(self):
        """Power, clock, and a reset through rst_n_PAD."""
        self.dut.input_PAD.value = 0
        self.dut.rst_n_PAD.value = 0
        if gl:
            self.dut.VDD.value = 1
            self.dut.VSS.value = 0
        cocotb.start_soon(Clock(self.dut.clk_PAD, 20, "ns").start())
        await self.cycles(5)
        self.dut.rst_n_PAD.value = 1
        await self.cycles(8)  # reset synchronizer release (4 stages) + margin

    async def pulse_reset(self, hold=2, settle=8):
        """Pulse rst_n_PAD low (aborts a running scan)."""
        self.dut.rst_n_PAD.value = 0
        await self.cycles(hold)
        self.dut.rst_n_PAD.value = 1
        await self.cycles(settle)

    # ---------------- observation ----------------

    @property
    def strobe(self):
        return int(self.dut.bidir_PAD.value) >> BIDIR_STROBE & 1

    @property
    def scanning(self):
        """A frame is running (cis_ctrl busy): exactly while a column is selected."""
        return int(self.col_select() != 0)

    def bidir(self):
        """All bidir pads; int() fails on X/Z, i.e. if a pad is not driven."""
        return int(self.dut.bidir_PAD.value)

    def row_select(self):
        return int(self.array.row_select.value)

    def col_select(self):
        return int(self.array.col_select.value)

    def col_reset(self):
        return int(self.array.col_reset.value)

    def expected_col(self, col):
        return sum(1 << (ch * COLS_PER_CH + col) for ch in range(self.n_ch))

    def check_idle(self, where=""):
        assert self.row_select() == 0, f"{where}: row_select not idle: {self.row_select():#x}"
        assert self.col_select() == 0, f"{where}: col_select not idle: {self.col_select():#x}"
        assert self.strobe == 0, f"{where}: strobe pad high"

    def tick_index(self):
        """Scan position from the array ports: col * (n_rows + 1) + slot,
        slot 0 = padding tick, slot r+1 = row r. Checks one-hot row select and
        identical column select in every channel."""
        row = self.row_select()
        col_sel = self.col_select()
        assert row & (row - 1) == 0, f"row_select not one-hot: {row:#x}"
        col_ch = col_sel & ((1 << COLS_PER_CH) - 1)
        assert col_ch and col_ch & (col_ch - 1) == 0, f"col_select not one-hot: {col_sel:#x}"
        col = col_ch.bit_length() - 1
        assert col_sel == self.expected_col(col), (
            f"col_select differs between channels: {col_sel:#x}"
        )
        return col * (self.n_rows + 1) + row.bit_length()

    @property
    def frame_ticks(self):
        return COLS_PER_CH * (self.n_rows + 1)

    async def wait_scanning(self, value, timeout=100_000):
        for n in range(timeout):
            if self.scanning == value:
                return n
            await self.cycles()
        raise AssertionError(f"Timeout waiting for scanning == {value}")

    async def start_frame(self):
        """Rising edge on frame_start; returns in the first cycle of the frame."""
        self.set_input(IN_FRAME_START, 0)
        await self.cycles(4)
        self.set_input(IN_FRAME_START, 1)
        await self.wait_scanning(1, timeout=20)

    async def measure_tick_period(self, n=4, timeout=5000):
        """Cycles between consecutive changes of the array row_select."""
        prev, count, periods = self.row_select(), None, []
        for _ in range(timeout):
            await self.cycles()
            if count is not None:
                count += 1
            cur = self.row_select()
            if cur != prev:
                if count is not None:
                    periods.append(count)
                    if len(periods) == n:
                        return periods
                count, prev = 0, cur
        raise AssertionError(f"Timeout measuring tick period, got {periods}")


@cocotb.test()
async def test_idle_after_reset(dut):
    """After rst_n the array is deselected, nothing is reset, and all bidir
    pads are actively driven low (strobe = 0, unused outputs = 0)."""
    chip = Chip(dut)
    await chip.start_up()

    for _ in range(20):
        chip.check_idle("after reset")
        assert chip.col_reset() == 0, "col_reset active after reset"
        assert chip.bidir() == 0, f"bidir pads not all 0: {chip.bidir():#x}"
        await chip.cycles()

    if not gl:
        core = dut.i_chip_core
        assert int(core.input_pu.value) == 0 and int(core.input_pd.value) == 0, "input pulls enabled"
        assert int(core.bidir_oe.value) == (1 << chip.n_bidir) - 1, "bidir pads not all outputs"
        assert int(core.bidir_pu.value) == 0 and int(core.bidir_pd.value) == 0, "bidir pulls enabled"


@cocotb.test()
async def test_pix_rst_pad(dut):
    """input[0] drives col_reset of all columns, combinationally (no clock
    edge needed), also while the chip is in reset."""
    chip = Chip(dut)
    await chip.start_up()
    all_cols = (1 << chip.n_cols) - 1

    for in_reset in (False, True):
        dut.rst_n_PAD.value = 0 if in_reset else 1
        await chip.cycles(2)
        chip.set_input(IN_PIX_RST, 1)
        await Timer(5, "ns")  # > pad model delay (#1), < half clock period
        assert chip.col_reset() == all_cols, f"col_reset not all 1 (in_reset={in_reset})"
        chip.set_input(IN_PIX_RST, 0)
        await Timer(5, "ns")  # > pad model delay (#1), < half clock period
        assert chip.col_reset() == 0, f"col_reset not all 0 (in_reset={in_reset})"

    # pix_rst must not start or disturb the sequencer.
    dut.rst_n_PAD.value = 1
    await chip.cycles(8)
    chip.check_idle("after pix_rst")


@cocotb.test()
async def test_full_frame_via_pads(dut):
    """One complete frame at dwell 0, started via the frame_start pad, checked
    at the array ports every clock: correct scan order, one-hot selection,
    frame exactly frame_ticks long, idle afterwards. At dwell 0 every row
    step is one cycle long, so the strobe pad is high in every row step and
    low in every padding step."""
    chip = Chip(dut)
    await chip.start_up()
    chip.set_dwell(0)
    await chip.start_frame()

    frame_cycles = 0
    expected = 0
    while chip.scanning:
        idx = chip.tick_index()
        assert idx == expected, f"Scan order: expected tick {expected}, got {idx}"
        is_row_step = idx % (chip.n_rows + 1) != 0
        assert chip.strobe == int(is_row_step), (
            f"Tick {idx}: strobe pad {chip.strobe}, expected {int(is_row_step)}"
        )
        expected += 1
        frame_cycles += 1
        await chip.cycles()
        assert frame_cycles <= chip.frame_ticks, "frame longer than frame_ticks"

    assert frame_cycles == chip.frame_ticks, (
        f"Frame lasted {frame_cycles} cycles, expected {chip.frame_ticks}"
    )
    for _ in range(10):
        chip.check_idle("after frame")
        await chip.cycles()


@cocotb.test()
async def test_strobe_pad(dut):
    """One complete frame at dwell 1 (4 cycles per step), checked every clock:
    the strobe pad is high only in the last cycle of each row step, never in
    padding steps, and pulses once per pixel row step."""
    chip = Chip(dut)
    await chip.start_up()
    chip.set_dwell(1)
    await chip.cycles(4)
    await chip.start_frame()

    steps_per_col = chip.n_rows + 1
    strobes = 0
    for n in range(chip.frame_ticks * 4):
        step, phase = divmod(n, 4)
        expected = int(step % steps_per_col != 0 and phase == 3)
        assert chip.strobe == expected, (
            f"Cycle {n} (step {step}, phase {phase}): strobe pad {chip.strobe}, expected {expected}"
        )
        strobes += chip.strobe
        await chip.cycles()

    assert strobes == COLS_PER_CH * chip.n_rows, f"{strobes} strobe pulses in one frame"
    for _ in range(10):
        chip.check_idle("after frame")
        await chip.cycles()


@cocotb.test()
async def test_dwell_pads(dut):
    """dwell_sel pads input[4:3] set the tick length 4^dwell. Using dwell 1
    and 2 checks the bit order of the two pads."""
    chip = Chip(dut)
    await chip.start_up()

    for dwell in (1, 2, 0):
        chip.set_dwell(dwell)
        await chip.cycles(4)  # dwell must be stable before frame_start
        await chip.start_frame()
        periods = await chip.measure_tick_period(n=4)
        assert all(p == 4**dwell for p in periods), (
            f"dwell pads = {dwell}: expected {4**dwell} cycles/tick, got {periods}"
        )
        # Abort the frame to keep the test short.
        await chip.pulse_reset()
        chip.check_idle(f"after dwell {dwell}")


@cocotb.test()
async def test_abort_via_pads(dut):
    """rst_n aborts a running scan; the array is
    deselected, the chip stays idle, and the next frame starts from row 0 /
    column 0."""
    chip = Chip(dut)
    await chip.start_up()
    chip.set_dwell(0)

    for name in ("rst_n",):
        await chip.start_frame()
        await chip.cycles(chip.frame_ticks // 2)
        assert chip.scanning == 1
        mid = chip.tick_index()
        dut._log.info(f"Aborting with {name} at tick {mid}/{chip.frame_ticks}")

        dut.rst_n_PAD.value = 0
        await chip.cycles(3)
        chip.check_idle(f"{name} asserted")

        dut.rst_n_PAD.value = 1
        # frame_start pad is still high: no frame may start by itself.
        for _ in range(20):
            await chip.cycles()
            chip.check_idle(f"after {name} release")

        # Next frame starts from the beginning.
        await chip.start_frame()
        for expected in range(chip.n_rows + 2):
            idx = chip.tick_index()
            assert idx == expected, f"Restart after {name}: expected tick {expected}, got {idx}"
            await chip.cycles()

        await chip.pulse_reset()


@cocotb.test()
async def test_unused_inputs_ignored(dut):
    """Toggling the unused input pads (input[1], input[5..]) randomly during a scan
    has no effect: the scan advances exactly one tick per clock and pix_rst
    stays inactive."""
    chip = Chip(dut)
    await chip.start_up()
    chip.set_dwell(0)
    await chip.start_frame()

    rng = random.Random(1234)
    prev = chip.tick_index()
    for _ in range(min(500, chip.frame_ticks - 10)):
        for bit in (*IN_UNUSED_LOW, *range(IN_FIRST_UNUSED, chip.n_inputs)):
            chip.set_input(bit, rng.getrandbits(1))
        await chip.cycles()
        idx = chip.tick_index()
        assert idx == prev + 1, f"Scan disturbed by unused inputs: {prev} -> {idx}"
        assert chip.col_reset() == 0, "col_reset toggled by unused inputs"
        assert chip.scanning == 1
        prev = idx


def chip_top_runner():

    proj_path = Path(__file__).resolve().parent

    sources = []
    defines = {f"SLOT_{slot.upper()}": True}
    includes = [proj_path / "../src/"]

    # Set the LibreLane PDK/SCL/PAD defines
    defines[f"PDK_{pdk.replace('-','_')}"] = True
    defines[f"SCL_{scl}"] = True
    defines[f"PAD_{pad}"] = True
    defines[f"SRAM_{sram}"] = True

    if gl:
        # SCL models
        sources.append(Path(pdk_root) / pdk / "libs.ref" / scl / "verilog" / f"{scl}.v")
        if scl != "gf180mcu_as_sc_mcu7t3v3":
            sources.append(Path(pdk_root) / pdk / "libs.ref" / scl / "verilog" / "primitives.v")

        # We use the powered netlist
        sources.append(proj_path / f"build_gl_probed.pnl.v")

        defines.update({"FUNCTIONAL": True, "USE_POWER_PINS": True})
    else:
        sources.append(proj_path / "../src/chip_top.sv")
        sources.append(proj_path / "../src/chip_core.sv")
        sources.append(proj_path / "../src/cis_ctrl/cis_ctrl.sv")
        sources.append(proj_path / "../src/cis_ctrl/sequencer.sv")
        sources.append(proj_path / "../src/cis_ctrl/dwell_tick.sv")
        sources.append(proj_path / "../src/cis_ctrl/cis_outbuf.sv")
        sources.append(proj_path / "../gf180mcu/gf180mcuD/libs.ref/gf180mcu_as_sc_mcu7t3v3/verilog/gf180mcu_as_sc_mcu7t3v3.v")

    sources += [
        # Blackbox macros (needed for RTL and GL)
        proj_path / "../openschnapp/build/src/ip_pixel_array.v",
        proj_path / "../routing/src/analog_shim.v",

        # IO pad models
        Path(pdk_root) / pdk / f"libs.ref/{pad}/verilog/{pad}.v",

        # Custom IP
        proj_path / "../ip/gf180mcu_ws_ip__logo/vh/gf180mcu_ws_ip__logo.v",
        proj_path / "../ip/gf180mcu_ws_ip__marker/vh/gf180mcu_ws_ip__marker.v",
        proj_path / "../ip/gf180mcu_ws_ip__qrcode_id/vh/gf180mcu_ws_ip__qrcode_id.v",
        proj_path / "../ip/gf180mcu_ws_ip__shuttle_id/vh/gf180mcu_ws_ip__shuttle_id.v",
        proj_path / "../ip/gf180mcu_ws_ip__project_id/vh/gf180mcu_ws_ip__project_id.v",

    ]

    build_args = []

    if sim == "icarus":
        # For debugging
        # build_args = ["-Winfloop", "-pfileline=1"]
        pass

    if sim == "verilator":
        build_args = ["--timing", "--trace", "--trace-fst", "--trace-structs"]

    runner = get_runner(sim)
    runner.build(
        sources=sources,
        hdl_toplevel=hdl_toplevel,
        defines=defines,
        always=True,
        includes=includes,
        build_args=build_args,
        waves=True,
    )

    plusargs = []

    results = runner.test(
        hdl_toplevel=hdl_toplevel,
        test_module="chip_top_tb",
        plusargs=plusargs,
        waves=True,
    )

    # cocotb itself exits 0 even if tests fail
    n_tests, n_fail = get_results(results)
    print(f"chip_top{' (GL)' if gl else ''}: {n_tests - n_fail}/{n_tests} passed")
    if n_fail:
        sys.exit(1)


if __name__ == "__main__":
    chip_top_runner()
