// SPDX-FileCopyrightText: © 2026 Openschnapp Contributors
// SPDX-License-Identifier: Apache-2.0

// dwell_tick: dwell-time prescaler for the frame scan sequencer.
//
// Produces a single-cycle clock-enable pulse (tick_o) that advances the
// sequencer by one pixel. During a scan (busy_i = 1) it ticks once every
// 4^dwell_sel_i clock cycles:
//
//   dwell_sel_i | 0 | 1 | 2  | 3
//   cycles/tick | 1 | 4 | 16 | 64
//
// Operation:
// - dwell_sel_i is an asynchronous board input, synchronized with 2-FF
//   synchronizers (see the CDC note below).
// - While idle, dwell_q follows the synchronized value. It is frozen while
//   busy_i is high, so the dwell cannot change mid-frame.
// - A 6-bit up-counter (pre_q) is held at 0 while idle and counts while busy.
//   A tick is issued when the low 2*dwell_sel bits of the next count are all
//   ones (thermometer mask compare). Because the counter starts from 0, the
//   first dwell of a scan is as long as all the others.
// - tick_o comes straight from a flop (glitch-free). Use it as an enable;
//   never use it as a clock. tick_next_o is the flop's D input (the value
//   tick_o will have in the next cycle), for registering signals that must
//   line up with tick_o.
//
// Notes:
// - With dwell_sel = 0, tick_o is also high while idle. The sequencer
//   ignores it then.
// - Every state is legal and the counter wraps, so an upset costs at most
//   one wrong dwell period and then clears itself.
// - Reset: rst_i must be an async-assert, sync-deassert reset (provided by
//   cis_ctrl). The synchronizer flops have no reset.

`default_nettype none

module dwell_tick (
    input logic       clk_i,
    input logic       rst_i,
    input logic       busy_i,
    input logic [1:0] dwell_sel_i,

    output logic      tick_o,
    output logic      tick_next_o  // value tick_o takes in the next cycle
);

  localparam integer        DwellPreWidth = 6;
  logic [DwellPreWidth-1:0] pre_q;
  logic [DwellPreWidth-1:0] pre_mask;
  logic                     pix_tick_q;
  logic                     pix_tick_d;

  (* keep = "true" *)
  logic [1:0]               dwell_meta_q;
  (* keep = "true" *)
  logic [1:0]               dwell_sync_q;
  logic [1:0]               dwell_q;

  // NOTE: dwell_sel_i is a multi-bit async bus synchronized bit by bit with
  // plain 2-FF synchronizers. This is not a correct multi-bit CDC.
  // Accepted as sufficient here: dwell_sel_i is quasi-static (set from the
  // board while idle) and is frozen into dwell_q for the whole scan. Usage
  // requirement: keep dwell_sel_i stable for a few clock cycles before the
  // frame_start rising edge, otherwise the wrong dwell may be latched.
  always_ff @(posedge clk_i) begin
    dwell_meta_q <= dwell_sel_i;
    dwell_sync_q <= dwell_meta_q;
  end

  // dwell_q is frozen during a scan, the dwell time cannot chage mid-frame!
  wire [1:0] dwell_eff = busy_i ? dwell_q : dwell_sync_q;

  always_comb begin
    case (dwell_eff)
      2'd0:    pre_mask = DwellPreWidth'(0);
      2'd1:    pre_mask = DwellPreWidth'(3);
      2'd2:    pre_mask = DwellPreWidth'(15);
      default: pre_mask = DwellPreWidth'(63);
    endcase
  end

  wire [DwellPreWidth-1:0] pre_d = busy_i ? pre_q + 1'b1 : '0;
  assign pix_tick_d = ((pre_d & pre_mask) == pre_mask);

  always_ff @(posedge clk_i or posedge rst_i) begin
      if (rst_i) begin
          pre_q   <= '0;
          pix_tick_q <= 1'b0;
          dwell_q <= '0;
      end else begin
          pre_q      <= pre_d;
          pix_tick_q <= pix_tick_d;
          if (!busy_i) dwell_q <= dwell_sync_q;
      end
  end

  assign tick_o      = pix_tick_q;
  assign tick_next_o = pix_tick_d;

endmodule

`default_nettype wire
