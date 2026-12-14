# SPDX-FileCopyrightText: © 2025 Project Template Contributors
# SPDX-License-Identifier: Apache-2.0

import os
import random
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
        self.row = 0
        self.col = 0

        # Initialize input values and start the clock
        self.dut.clk_i.value = 0
        self.dut.pix_rst_i.value = 0
        self.dut.cnt_rst_i.value = 0
        self.dut.row_adv_i.value = 0
        self.dut.col_adv_i.value = 0
        cocotb.start_soon(Clock(self.dut.clk_i, 10, "ns").start())

    async def cycle(self, cnt_rst=0, row_adv=0, col_adv=0, pix_rst=0):
        self.dut.cnt_rst_i.value = cnt_rst
        self.dut.row_adv_i.value = row_adv
        self.dut.col_adv_i.value = col_adv
        self.dut.pix_rst_i.value = pix_rst

        await RisingEdge(self.dut.clk_i)
        await Timer(1, "ns")

        if cnt_rst:
            self.row = 0
            self.col = 0
        else:
            if row_adv:
                self.row = (self.row + 1) % N_ROWS
            if col_adv:
                self.col = (self.col + 1) % COLS_PER_CH

        assert int(self.dut.row_sel_o.value) == 1 << self.row
        expected_col = sum(1 << (channel * COLS_PER_CH + self.col)  for channel in range(N_COLS // COLS_PER_CH))
        assert int(self.dut.col_sel_o.value) == expected_col
        assert int(self.dut.pix_rst_o.value) == ((1 << N_COLS) - 1 if pix_rst else 0)


@cocotb.test()
async def test_reset_priority(dut):
    tb = Testbench(dut)
    # Reset cycle
    await tb.cycle(cnt_rst=1, pix_rst=1)
    await tb.cycle()

    # A synchronous counter reset must take priority over both advances.
    await tb.cycle(row_adv=1, col_adv=1)
    await tb.cycle(cnt_rst=1, row_adv=1, col_adv=1)
    await tb.cycle()


@cocotb.test()
async def test_counter_control_simple(dut):
    tb = Testbench(dut)
    # Reset cycle
    await tb.cycle(cnt_rst=1, pix_rst=1)
    await tb.cycle()

    # Simple row advance
    for _ in range(N_ROWS*2):
        await tb.cycle(row_adv=1)

    # Simple column advance
    for _ in range(COLS_PER_CH*2):
        await tb.cycle(col_adv=1)

    # Simple pixel reset
    for _ in range(COLS_PER_CH*2):
            await tb.cycle(col_adv=1, pix_rst=1)


@cocotb.test()
async def test_counter_control_monkey(dut):
    tb = Testbench(dut)
    # Reset cycle
    await tb.cycle(cnt_rst=1, pix_rst=1)
    await tb.cycle()

    rng = random.Random(0xC15C)
    for _ in range(150):
        await tb.cycle(
            row_adv=rng.randrange(2),
            col_adv=rng.randrange(2),
            pix_rst=rng.randrange(2),
        )


def cis_ctrl_runner():
    proj_path = Path(__file__).resolve().parent
    runner = get_runner(os.getenv("SIM", "icarus"))
    runner.build(
        sources=[
            proj_path / "../src/cis_ctrl.v",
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
