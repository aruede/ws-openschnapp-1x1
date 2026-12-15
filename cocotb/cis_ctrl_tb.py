# SPDX-FileCopyrightText: © 2025 Project Template Contributors
# SPDX-License-Identifier: Apache-2.0

import os
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer
from cocotb_tools.runner import get_runner

N_ROWS = 192
N_COLS = 256
COLS_PER_CH = 32

class Testbench:
    def __init__(self, dut):
        self.dut = dut
        self.dut.clk_i.value = 0
        self.dut.pix_rst_i.value = 0
        self.dut.seq_rst_i.value = 0
        self.dut.frame_start_i.value = 0
        cocotb.start_soon(Clock(self.dut.clk_i, 10, "ns").start())

    async def reset_cycle(self):
        self.dut.pix_rst_i.value = 1
        self.dut.seq_rst_i.value = 1
        await RisingEdge(self.dut.clk_i)
        await RisingEdge(self.dut.clk_i)
        self.dut.pix_rst_i.value = 0
        self.dut.seq_rst_i.value = 0
        for _ in range(4):
            await RisingEdge(self.dut.clk_i)
            await Timer(1, "ps")

    async def clock_cycle(self):
        await RisingEdge(self.dut.clk_i)
        await Timer(1, "ps")

    def check_no_selection(self):
        assert int(self.dut.row_sel_o.value) == 0
        assert int(self.dut.col_sel_o.value) == 0

    def check_selection(self, row, col):
        assert int(self.dut.row_sel_o.value) == 1 << row
        expected_col = sum(
            1 << (channel * COLS_PER_CH + col)
            for channel in range(N_COLS // COLS_PER_CH)
        )
        assert int(self.dut.col_sel_o.value) == expected_col


@cocotb.test()
async def test_reset_sync(dut):
    tb = Testbench(dut)

    dut.seq_rst_i.value = 0
    assert dut.seq_rst_sync.value == 'X'

    # Check seq reset asynchronous assertion
    await RisingEdge(dut.clk_i)
    await Timer(3, "ns")
    dut.seq_rst_i.value = 1
    await Timer(1, "ps")
    assert int(dut.seq_rst_sync.value) == 1

    # Check seq reset synchronous deassertion (should take 4 clock cycles)
    await RisingEdge(dut.clk_i)
    await Timer(3, "ns")
    dut.seq_rst_i.value = 0
    for _ in range(4):
        await tb.clock_cycle()
    assert int(dut.seq_rst_sync.value) == 0


@cocotb.test()
async def test_frame_scan_order(dut):
    tb = Testbench(dut)

    await tb.reset_cycle()

    # After reset, the selection outputs are all zeros
    tb.check_no_selection()
    for _ in range(4):
        await tb.clock_cycle()
        tb.check_no_selection()

    # A one-cycle frame_start pulse is synchronized before scanning begins.
    dut.frame_start_i.value = 1
    await RisingEdge(dut.frame_start_pulse)
    await tb.clock_cycle()

    # Scan through all rows and columns, checking that the selection outputs are correct.
    for col in range(COLS_PER_CH):
        for row in range(N_ROWS):
            tb.check_selection(row, col)
            await tb.clock_cycle()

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
    await RisingEdge(dut.frame_start_pulse)
    await tb.clock_cycle()

    # Scan through all rows and columns, checking that the selection outputs are correct.
    for row in range(N_ROWS):
        tb.check_selection(row, 0)
        await tb.clock_cycle()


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
    assert int(dut.pix_rst_o.value) == (1 << N_COLS) - 1

    # Deassert pixel reset and check that the output is all zeros.
    dut.pix_rst_i.value = 0
    await tb.clock_cycle()
    assert int(dut.pix_rst_o.value) == 0


def cis_ctrl_runner():
    proj_path = Path(__file__).resolve().parent
    runner = get_runner(os.getenv("SIM", "icarus"))
    runner.build(
        sources=[
            proj_path / "../src/cis_ctrl.sv",
            proj_path / "cis_ctrl_cell_models.v",
        ],
        hdl_toplevel="cis_ctrl",
        always=True,
        waves=True,
    )
    runner.test(
        hdl_toplevel="cis_ctrl",
        test_module=Path(__file__).stem,
        waves=True,
    )


if __name__ == "__main__":
    cis_ctrl_runner()
