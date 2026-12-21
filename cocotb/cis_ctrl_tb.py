# SPDX-FileCopyrightText: © 2026 Openschnapp Contributors
# SPDX-License-Identifier: Apache-2.0

import os
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer
from cocotb_tools.runner import get_results, get_runner

# Parameter sets the DUT is built and tested with. The tests read the array
# dimensions from the DUT itself, so they work for any entry here.
#   full:  the real chip configuration (cis_ctrl defaults)
#   small: tiny array so full scans run at every dwell setting in milliseconds
CONFIGS = {
    "small": {"N_ROWS": 16, "N_COLS": 32, "COLS_PER_CH": 8},
    "full": {},
}

# Upper bound (clock cycles) for a single full-frame scan in test_frame_scan_order.
# Dwell settings whose frame would exceed this are skipped; dwell 0 always runs.
# Full config: dwell 0/1/2/3 = 6176/24704/98816/395264 cycles.
SCAN_CYCLE_BUDGET = int(os.getenv("SCAN_CYCLE_BUDGET", "50000"))


class Testbench:
    def __init__(self, dut):
        self.dut = dut
        self.dut.clk_i.value = 0
        self.dut.rst_i.value = 0
        self.dut.pix_rst_i.value = 0
        self.dut.frame_start_i.value = 0
        self.dut.dwell_sel_i.value = 0
        cocotb.start_soon(Clock(self.dut.clk_i, 10, "ns").start())
        self.clock_cycle_count = 0

        # Array dimensions, derived from the DUT port widths
        self.n_rows = len(dut.row_sel_o)
        self.n_cols = len(dut.col_sel_o)
        self.cols_per_ch = len(dut.i_sequencer.col_ch_sel_o)
        self.n_ch = self.n_cols // self.cols_per_ch

    def frame_cycles(self, dwell):
        """Clock cycles of one full frame: per column one padding tick + n_rows ticks."""
        return self.cols_per_ch * (self.n_rows + 1) * 4**dwell

    async def reset_cycle(self):
        self.dut.frame_start_i.value = 0
        self.dut.pix_rst_i.value = 1
        self.dut.rst_i.value = 1
        await RisingEdge(self.dut.clk_i)
        await RisingEdge(self.dut.clk_i)
        self.dut.pix_rst_i.value = 0
        self.dut.rst_i.value = 0
        for _ in range(4):
            await RisingEdge(self.dut.clk_i)
            await Timer(1, "ps")

    async def clock_cycle(self, scale=False):
        # Automatically scales with the dwell factor (expoinential of 4)
        for _ in range(4**(int(self.dut.dwell_sel_i.value))):
            await RisingEdge(self.dut.clk_i)
            await Timer(1, "ps")
            self.clock_cycle_count += 1
            if not scale:
                break

    def check_no_selection(self, row=0, col=0):
        assert int(self.dut.row_sel_o.value) == row, f"check_no_selection: Expected row {row}, got {int(self.dut.row_sel_o.value)}"
        assert int(self.dut.col_sel_o.value) == col, f"check_no_selection: Expected row {col}, got {int(self.dut.col_sel_o.value)}"

    def expected_col(self, col):
        return sum(
            1 << (channel * self.cols_per_ch + col)
            for channel in range(self.n_ch)
        )

    def check_selection(self, row, col):
        assert int(self.dut.row_sel_o.value) == 1 << row, f"Expected row_sel_o to be {1 << row}, but got {int(self.dut.row_sel_o.value)}"
        expected_col = self.expected_col(col)
        assert int(self.dut.col_sel_o.value) == expected_col, f"Expected col_sel_o to be {expected_col}, but got {int(self.dut.col_sel_o.value)}"

    async def wait_busy(self, value, timeout=1_000_000):
        """Wait until busy_o equals value. Returns the number of clock cycles waited."""
        for cycles in range(timeout):
            if int(self.dut.busy_o.value) == value:
                return cycles
            await RisingEdge(self.dut.clk_i)
            await Timer(1, "ps")
        raise AssertionError(f"Timeout waiting for busy_o == {value}")

    def tick_index(self):
        """Decode the current scan position from the outputs as a linear tick
        index: col * (n_rows + 1) + slot, where slot 0 is the padding tick and
        slot r+1 is row r. Also checks the outputs are well-formed one-hot."""
        row_sel = int(self.dut.row_sel_o.value)
        col_sel = int(self.dut.col_sel_o.value)
        assert row_sel & (row_sel - 1) == 0, f"row_sel_o not one-hot/zero: {row_sel:#x}"
        col_ch = col_sel & ((1 << self.cols_per_ch) - 1)
        assert col_ch != 0 and col_ch & (col_ch - 1) == 0, f"col_sel_o not one-hot: {col_sel:#x}"
        col = col_ch.bit_length() - 1
        assert col_sel == self.expected_col(col), f"col_sel_o differs between channels: {col_sel:#x}"
        return col * (self.n_rows + 1) + row_sel.bit_length()

    async def measure_tick_periods(self, n, timeout=10_000):
        """Return the number of clock cycles between n+1 consecutive row_sel_o
        changes. Every scan tick changes row_sel_o (row advance or padding slot),
        so this is the dwell time per tick. The first (partial) interval is
        discarded."""
        prev = int(self.dut.row_sel_o.value)
        periods = []
        count = None  # None until the first change aligns us to a tick boundary
        for _ in range(timeout):
            await RisingEdge(self.dut.clk_i)
            await Timer(1, "ps")
            if count is not None:
                count += 1
            cur = int(self.dut.row_sel_o.value)
            if cur != prev:
                if count is not None:
                    periods.append(count)
                    if len(periods) == n:
                        return periods
                count = 0
                prev = cur
        raise AssertionError(f"Timeout measuring tick periods, got {periods}")


@cocotb.test()
async def test_reset_sync(dut):
    tb = Testbench(dut)

    dut.rst_i.value = 0
    assert dut.seq_rst_sync.value == 'X'

    # Check seq reset asynchronous assertion
    await RisingEdge(dut.clk_i)
    await Timer(3, "ns")
    dut.rst_i.value = 1
    await Timer(1, "ps")
    assert int(dut.seq_rst_sync.value) == 1

    # Check seq reset synchronous deassertion: rst_i is released between clock
    # edges; the synchronized reset must stay high for the next 3 rising edges
    # and drop exactly at the 4th one.
    await RisingEdge(dut.clk_i)
    await Timer(3, "ns")
    dut.rst_i.value = 0
    await Timer(1, "ps")
    assert int(dut.seq_rst_sync.value) == 1, "seq reset released without a clock edge"
    for edge in range(1, 5):
        await tb.clock_cycle()
        expected = 0 if edge == 4 else 1
        assert int(dut.seq_rst_sync.value) == expected, (
            f"seq_rst_sync after rising edge {edge}: {int(dut.seq_rst_sync.value)}, expected {expected}"
        )

    # It stays released.
    for _ in range(4):
        await tb.clock_cycle()
        assert int(dut.seq_rst_sync.value) == 0


async def scan_one_frame(tb, dwell):
    """Run one complete frame at the given dwell setting and check the
    row/column selection at every tick, then check a restart."""
    dut = tb.dut
    await tb.reset_cycle()
    dut.dwell_sel_i.value = dwell

    # After reset, the selection outputs are all zeros
    tb.check_no_selection()
    for _ in range(4):
        await tb.clock_cycle()
        tb.check_no_selection()

    # A one-cycle frame_start pulse is synchronized before scanning begins.
    dut.frame_start_i.value = 1
    await RisingEdge(dut.i_sequencer.frame_start_pulse)
    await tb.clock_cycle()

    # Scan through all rows and columns, checking that the selection outputs are correct.
    tb.clock_cycle_count = 0
    for col in range(tb.cols_per_ch):
        for row in range(tb.n_rows + 1):
            # One padding cycle (where row is all 0) at the start of each row cycle
            if row == 0:
                assert int(dut.row_sel_o.value) == 0, f"Expected row_sel_o to be 0, but got {int(dut.row_sel_o.value)}"
                expected_col = tb.expected_col(col)
                assert int(dut.col_sel_o.value) == expected_col, f"Expected col_sel_o to be {expected_col}, but got {int(dut.col_sel_o.value)}"
            else:
                tb.check_selection(row - 1, col)
            await tb.clock_cycle(scale=True)
    dut._log.info(f"Total clock cycles for scan: {tb.clock_cycle_count} (dwell config {dwell})")
    assert tb.clock_cycle_count == tb.frame_cycles(dwell)

    # After the scan is complete, the selection outputs are all zeros (although frame_start_i is still high).
    tb.check_no_selection()
    for _ in range(10):
        await tb.clock_cycle()
        tb.check_no_selection()

    # After frame_start_i goes low, the selection outputs remain all zeros.
    dut.frame_start_i.value = 0
    for _ in range(10):
        await tb.clock_cycle()
        tb.check_no_selection()

    # After another frame_start_i pulse, the scan starts again from the beginning.
    dut.frame_start_i.value = 1
    await RisingEdge(dut.i_sequencer.frame_start_pulse)
    await tb.clock_cycle()

    # Check the first column of the restarted scan.
    for row in range(tb.n_rows + 1):
        if row == 0:
            assert int(dut.row_sel_o.value) == 0
            assert int(dut.col_sel_o.value) == tb.expected_col(0)
        else:
            tb.check_selection(row - 1, 0)
        await tb.clock_cycle(scale=True)


@cocotb.test()
async def test_frame_scan_order(dut):
    """Full-frame scan order for every dwell setting that fits SCAN_CYCLE_BUDGET."""
    tb = Testbench(dut)

    dwells = [d for d in range(4) if d == 0 or tb.frame_cycles(d) <= SCAN_CYCLE_BUDGET]
    skipped = sorted(set(range(4)) - set(dwells))
    dut._log.info(
        f"Array {tb.n_rows}x{tb.n_cols} ({tb.n_ch} ch x {tb.cols_per_ch} cols): "
        f"scanning dwell {dwells}"
        + (f", skipping {skipped} (> SCAN_CYCLE_BUDGET={SCAN_CYCLE_BUDGET})" if skipped else "")
    )

    for dwell in dwells:
        await scan_one_frame(tb, dwell)


@cocotb.test()
async def test_sequencer_reset(dut):
    tb = Testbench(dut)

    await tb.reset_cycle()
    tb.check_no_selection()

    await tb.clock_cycle()
    tb.check_no_selection()
    assert int(dut.pix_rst_o.value) == 0


@cocotb.test()
async def test_pixel_reset(dut):
    tb = Testbench(dut)

    # Assert pixel reset and check that the output is all ones.
    dut.pix_rst_i.value = 1
    await tb.clock_cycle()
    assert int(dut.pix_rst_o.value) == (1 << tb.n_cols) - 1

    # Deassert pixel reset and check that the output is all zeros.
    dut.pix_rst_i.value = 0
    await tb.clock_cycle()
    assert int(dut.pix_rst_o.value) == 0


@cocotb.test()
async def test_dwell_latched_at_frame_start(dut):
    """dwell_sel_i changes during a scan must be ignored; the new value is
    only applied when the next frame starts."""
    tb = Testbench(dut)
    await tb.reset_cycle()

    # Number of ticks to measure per phase; scaled so all three phases fit
    # inside one frame even for a small array.
    ticks_per_frame = tb.cols_per_ch * (tb.n_rows + 1)
    n = max(2, min(8, ticks_per_frame // 8))

    # Start a frame with dwell 1 (4 clocks per tick).
    dut.dwell_sel_i.value = 1
    for _ in range(4):
        await tb.clock_cycle()
    dut.frame_start_i.value = 1
    await tb.wait_busy(1)

    periods = await tb.measure_tick_periods(n)
    assert all(p == 4 for p in periods), f"Frame 1 before change: expected 4, got {periods}"

    # Change dwell mid-scan, both shorter and longer: timing must not change.
    for new_dwell in (0, 3):
        dut.dwell_sel_i.value = new_dwell
        # Give the input synchronizer ample time to propagate.
        for _ in range(10):
            await tb.clock_cycle()
        periods = await tb.measure_tick_periods(n)
        assert int(dut.busy_o.value) == 1, "Scan ended unexpectedly"
        assert all(p == 4 for p in periods), (
            f"Frame 1 after dwell_sel_i={new_dwell} mid-scan: expected 4, got {periods}"
        )

    # Let the frame finish, then start a new one: dwell 3 (64 clocks) now applies.
    dut.frame_start_i.value = 0
    await tb.wait_busy(0)
    for _ in range(4):
        await tb.clock_cycle()
    tb.check_no_selection()

    dut.frame_start_i.value = 1
    await tb.wait_busy(1)
    periods = await tb.measure_tick_periods(4)
    assert all(p == 64 for p in periods), f"Frame 2: expected 64, got {periods}"


async def check_scan_starts_from_beginning(tb):
    """After busy_o rises, the scan must begin with the padding tick of
    column 0 and walk all rows of column 0 into the padding tick of column 1.
    Assumes dwell 0 (one tick per clock)."""
    await tb.wait_busy(1)
    n_ticks = tb.n_rows + 2 if tb.cols_per_ch > 1 else tb.n_rows + 1
    for expected in range(n_ticks):
        idx = tb.tick_index()
        assert idx == expected, f"Scan restart: expected tick {expected}, got {idx}"
        await tb.clock_cycle()


@cocotb.test()
async def test_abort_mid_scan(dut):
    """Asserting rst_i in the middle of a frame must abort the
    scan immediately (async reset), keep the sequencer idle afterwards, and
    the next frame must start again from row 0 / column 0."""
    tb = Testbench(dut)
    frame_ticks = tb.frame_cycles(0)

    for abort_sig in (dut.rst_i,):
        name = abort_sig._name
        await tb.reset_cycle()
        dut.dwell_sel_i.value = 0
        for _ in range(4):
            await tb.clock_cycle()

        # Start a frame and run to the middle of it.
        dut.frame_start_i.value = 1
        await tb.wait_busy(1)
        for _ in range(frame_ticks // 2):
            await tb.clock_cycle()
        assert int(dut.busy_o.value) == 1
        mid = tb.tick_index()
        assert 0 < mid < frame_ticks - 1, f"Not mid-scan (tick {mid})"
        dut._log.info(f"Aborting with {name} at tick {mid}/{frame_ticks}")

        # Assert the abort between clock edges: outputs must clear without a clock edge.
        await Timer(3, "ns")
        abort_sig.value = 1
        dut.frame_start_i.value = 0
        await Timer(1, "ns")
        assert int(dut.busy_o.value) == 0, f"{name}: busy_o still high after async abort"
        tb.check_no_selection()

        # Hold reset for a few cycles, then release; the sequencer stays idle.
        for _ in range(3):
            await tb.clock_cycle()
            tb.check_no_selection()
        abort_sig.value = 0
        for _ in range(20):
            await tb.clock_cycle()
            tb.check_no_selection()
            assert int(dut.busy_o.value) == 0, f"{name}: scan resumed without frame_start"

        # A new frame starts from the very beginning.
        dut.frame_start_i.value = 1
        await check_scan_starts_from_beginning(tb)


@cocotb.test()
async def test_frame_start_ignored_during_scan(dut):
    """A new frame_start rising edge while a scan is running must neither
    restart nor skip the scan: the frame continues tick by tick and lasts
    exactly frame_cycles(0) clocks."""
    tb = Testbench(dut)
    await tb.reset_cycle()
    dut.dwell_sel_i.value = 0
    for _ in range(4):
        await tb.clock_cycle()

    frame_ticks = tb.frame_cycles(0)
    dut.frame_start_i.value = 1
    await tb.wait_busy(1)
    elapsed = 0

    # Move to the middle of the frame, then re-trigger frame_start twice
    # (low for a few cycles, high again -> synchronized rising edge).
    for _ in range(frame_ticks // 3):
        await tb.clock_cycle()
    elapsed += frame_ticks // 3

    for _ in range(2):
        start_idx = tb.tick_index()
        start_elapsed = elapsed
        dut.frame_start_i.value = 0
        for _ in range(4):
            await tb.clock_cycle()
        dut.frame_start_i.value = 1
        # Wait well past the synchronizer + edge detector latency.
        for _ in range(6):
            await tb.clock_cycle()
        elapsed += 10
        idx = tb.tick_index()
        assert int(dut.busy_o.value) == 1, "Scan ended after frame_start re-trigger"
        assert idx == start_idx + (elapsed - start_elapsed), (
            f"Scan disturbed by frame_start: expected tick {start_idx + elapsed - start_elapsed}, got {idx}"
        )

    # The frame runs to completion with exactly the nominal length.
    elapsed += await tb.wait_busy(0)
    assert elapsed == frame_ticks, f"Frame length {elapsed} cycles, expected {frame_ticks}"

    # frame_start is still high: no new scan must start on its own.
    for _ in range(20):
        await tb.clock_cycle()
        tb.check_no_selection()
        assert int(dut.busy_o.value) == 0


@cocotb.test()
async def test_frame_start_high_through_reset(dut):
    """frame_start_i held high while reset is released must not start a
    frame: only a rising edge after reset starts one. Checked with
    frame_start_i high before reset is asserted and rising during reset."""
    tb = Testbench(dut)
    await tb.reset_cycle()  # defined state, also when this test runs alone
    dut.dwell_sel_i.value = 0

    for case in ("high before reset", "rises during reset"):
        if case == "high before reset":
            dut.frame_start_i.value = 1
            for _ in range(4):
                await tb.clock_cycle()
        dut.rst_i.value = 1
        for _ in range(3):
            await tb.clock_cycle()
        if case == "rises during reset":
            dut.frame_start_i.value = 1
            for _ in range(3):
                await tb.clock_cycle()
        dut.rst_i.value = 0

        # Reset synchronizer release plus ample margin: still idle.
        for _ in range(30):
            await tb.clock_cycle()
            assert int(dut.busy_o.value) == 0, f"{case}: frame started without a rising edge"
            assert int(dut.strobe_o.value) == 0, f"{case}: strobe_o high"
            tb.check_no_selection()

        # A real rising edge starts a frame from the beginning.
        dut.frame_start_i.value = 0
        for _ in range(4):
            await tb.clock_cycle()
        dut.frame_start_i.value = 1
        await check_scan_starts_from_beginning(tb)
        dut.frame_start_i.value = 0


@cocotb.test()
async def test_strobe(dut):
    """strobe_o is high exactly in the last clock cycle of every row step,
    never in a padding step, and never outside a frame. Checked cycle by
    cycle for every dwell setting that fits SCAN_CYCLE_BUDGET."""
    tb = Testbench(dut)
    dwells = [d for d in range(4) if d == 0 or tb.frame_cycles(d) <= SCAN_CYCLE_BUDGET]

    for dwell in dwells:
        await tb.reset_cycle()
        dut.dwell_sel_i.value = dwell
        steps_per_col = tb.n_rows + 1
        cycles_per_step = 4**dwell

        # Idle: no strobe (at dwell 0 the prescaler ticks while idle).
        for _ in range(8):
            await tb.clock_cycle()
            assert int(dut.strobe_o.value) == 0, f"dwell {dwell}: strobe_o high while idle"

        dut.frame_start_i.value = 1
        await tb.wait_busy(1)

        n_strobes = 0
        for n in range(tb.frame_cycles(dwell)):
            step, phase = divmod(n, cycles_per_step)
            is_row_step = step % steps_per_col != 0
            expected = int(is_row_step and phase == cycles_per_step - 1)
            got = int(dut.strobe_o.value)
            assert got == expected, (
                f"dwell {dwell}: cycle {n} (step {step}, phase {phase}): "
                f"strobe_o {got}, expected {expected}"
            )
            if got:
                # The strobe must coincide with a selected row.
                assert int(dut.row_sel_o.value) != 0, f"dwell {dwell}: strobe_o without a row at cycle {n}"
                n_strobes += 1
            await tb.clock_cycle()

        assert n_strobes == tb.cols_per_ch * tb.n_rows, f"dwell {dwell}: {n_strobes} strobes"
        assert int(dut.busy_o.value) == 0, f"dwell {dwell}: frame did not end on time"
        for _ in range(8):
            assert int(dut.strobe_o.value) == 0, f"dwell {dwell}: strobe_o high after frame"
            await tb.clock_cycle()
        dut.frame_start_i.value = 0


@cocotb.test()
async def test_illegal_state_recovery(dut):
    """If the row or column one-hot register is cleared during a scan (e.g.
    by an upset), the frame must end instead of hanging with busy_o high,
    and the next frame must start normally from the beginning."""
    tb = Testbench(dut)
    seq = dut.i_sequencer
    frame_ticks = tb.frame_cycles(0)

    for reg in (seq.row_sel_q, seq.col_sel_q):
        name = reg._name
        await tb.reset_cycle()
        dut.dwell_sel_i.value = 0
        for _ in range(4):
            await tb.clock_cycle()

        dut.frame_start_i.value = 1
        await tb.wait_busy(1)
        for _ in range(frame_ticks // 2):
            await tb.clock_cycle()
        assert int(dut.busy_o.value) == 1

        # Corrupt the register between clock edges.
        await Timer(3, "ns")
        reg.value = 0
        await tb.clock_cycle()
        await tb.clock_cycle()
        assert int(dut.busy_o.value) == 0, f"{name} cleared: scan did not end"
        tb.check_no_selection()
        assert int(dut.strobe_o.value) == 0

        # Stays idle until a new rising edge on frame_start.
        for _ in range(20):
            await tb.clock_cycle()
            assert int(dut.busy_o.value) == 0
            tb.check_no_selection()

        dut.frame_start_i.value = 0
        for _ in range(4):
            await tb.clock_cycle()
        dut.frame_start_i.value = 1
        await check_scan_starts_from_beginning(tb)
        dut.frame_start_i.value = 0


def stdcell_model():
    """Verilog model of the gf180mcu_as_sc_mcu7t3v3 cells used by cis_outbuf.

    Taken from the PDK selected by PDK_ROOT and PDK (as the Makefile passes
    them). If PDK_COMMIT is set, that exact ciel version is used; otherwise the
    currently enabled version (PDK_ROOT/PDK)."""
    pdk_root = Path(os.getenv("PDK_ROOT", Path(__file__).resolve().parent / "../gf180mcu"))
    pdk = os.getenv("PDK", "gf180mcuD")
    pdk_commit = os.getenv("PDK_COMMIT")
    pdk_dir = pdk_root / "ciel" / "gf180mcu" / "versions" / pdk_commit / pdk if pdk_commit else pdk_root / pdk
    model = pdk_dir / "libs.ref" / "gf180mcu_as_sc_mcu7t3v3" / "verilog" / "gf180mcu_as_sc_mcu7t3v3.v"
    if not model.is_file():
        sys.exit(f"Standard-cell model not found: {model}\n"
                 f"Run 'make clone-pdk', or set PDK_ROOT / PDK / PDK_COMMIT.")
    return model


def cis_ctrl_runner():
    """Build and test cis_ctrl once per selected parameter set.

    Select configs with CIS_CFG (comma-separated, default: all), e.g.
        CIS_CFG=small python3 cis_ctrl_tb.py
    Each config gets its own build dir: sim_build/cis_ctrl_<cfg>/ (waves: cis_ctrl.fst).
    Exits non-zero if any test fails.
    """
    proj_path = Path(__file__).resolve().parent
    sources = [
        proj_path / "../src/cis_ctrl/cis_ctrl.sv",
        proj_path / "../src/cis_ctrl/sequencer.sv",
        proj_path / "../src/cis_ctrl/dwell_tick.sv",
        proj_path / "../src/cis_ctrl/cis_outbuf.sv",
        stdcell_model(),
    ]

    selected = os.getenv("CIS_CFG", ",".join(CONFIGS)).split(",")
    unknown = [c for c in selected if c not in CONFIGS]
    if unknown:
        sys.exit(f"Unknown CIS_CFG {unknown}, available: {list(CONFIGS)}")

    summary = []
    for name in selected:
        params = CONFIGS[name]
        build_dir = proj_path / "sim_build" / f"cis_ctrl_{name}"
        runner = get_runner(os.getenv("SIM", "icarus"))
        runner.build(
            sources=sources,
            hdl_toplevel="cis_ctrl",
            parameters=params,
            build_dir=build_dir,
            always=True,
            waves=True,
            timescale=("1ns", "1ps"),
        )
        results = runner.test(
            hdl_toplevel="cis_ctrl",
            test_module=Path(__file__).stem,
            build_dir=build_dir,
            waves=True,
        )
        summary.append((name, *get_results(results)))

    failed = 0
    for name, n_tests, n_fail in summary:
        print(f"cis_ctrl[{name}]: {n_tests - n_fail}/{n_tests} passed")
        failed += n_fail
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    cis_ctrl_runner()
