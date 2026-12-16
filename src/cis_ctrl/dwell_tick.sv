// SPDX-FileCopyrightText: © 2026 Openschnapp Authors
// SPDX-License-Identifier: Apache-2.0

`default_nettype none

module dwell_tick (
    input logic       clk_i,
    input logic       rst_i,
    input logic       busy_i,
    input logic [1:0] dwell_sel_i,

    output logic      tick_o
);

  logic [1:0] dwell_meta_q, dwell_sync_q, dwell_q;

  // NOTE: dwell_sel_i is a multi-bit async bus synchronized bit by bit with
  // plain 2-FF synchronizers. This is not a correct multi-bit CDC: on a
  // change (e.g. 01 -> 10) the bits can resolve in different cycles, so
  // dwell_sync_q may show a transient wrong value (00 or 11) for one cycle.
  // Accepted as sufficient here: dwell_sel_i is quasi-static (set from the
  // board while idle) and is frozen into dwell_q for the whole scan. Usage
  // requirement: keep dwell_sel_i stable for a few clock cycles before the
  // frame_start rising edge, otherwise the wrong dwell may be latched for
  // that frame. A proper fix would be a stability check (latch only after
  // N equal samples) or a handshake.
  always_ff @(posedge clk_i) begin
    dwell_meta_q <= dwell_sel_i;
    dwell_sync_q <= dwell_meta_q;
  end

  // dwell_q tracks the synchronized input while idle and is frozen
  // for the duration of a scan, so the dwell time cannot change mid-frame.
  // In idle, use the value about to be latched.
  logic [1:0] dwell_eff;
  assign dwell_eff = busy_i ? dwell_q : dwell_sync_q;

  localparam integer DwellPreWidth = 6;
  logic [DwellPreWidth-1:0] pre_q;
  logic [DwellPreWidth-1:0] pre_mask;

  always_comb begin
    case (dwell_eff)
      2'd0:    pre_mask = DwellPreWidth'(0);
      2'd1:    pre_mask = DwellPreWidth'(3);
      2'd2:    pre_mask = DwellPreWidth'(15);
      default: pre_mask = DwellPreWidth'(63);
    endcase
  end

  wire [DwellPreWidth-1:0] pre_d = busy_i ? pre_q + 1'b1 : '0;
  logic pix_tick_q;

  always_ff @(posedge clk_i or posedge rst_i) begin
      if (rst_i) begin
          pre_q   <= '0;
          pix_tick_q <= 1'b0;
          dwell_q <= '0;
      end else begin
          pre_q      <= pre_d;
          pix_tick_q <= ((pre_d & pre_mask) == pre_mask);
          if (!busy_i) dwell_q <= dwell_sync_q;
      end
  end

  assign tick_o = pix_tick_q;

endmodule

`default_nettype wire
