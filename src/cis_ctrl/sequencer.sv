// SPDX-FileCopyrightText: © 2026 Openschnapp Contributors
// SPDX-License-Identifier: Apache-2.0

// sequencer: frame scan FSM for the pixel array readout.
//
// - A rising edge on frame_start_i (2-FF synchronized plus edge detect)
//   starts one frame. busy_o is high until the frame ends. Edges that
//   arrive while busy are ignored.
// - Column-major scan over COLS_PER_CH columns. Each column has one padding
//   tick (no row selected, so the column can settle), then rows
//   0..N_ROWS-1. That is COLS_PER_CH * (N_ROWS+1) ticks per frame.
// - row_sel_o and col_ch_sel_o are one-hot, driven straight from flops,
//   and all zero while idle.
// - Each tick lasts 4^dwell_sel_i clocks (see dwell_tick).
// - strobe_o is high in the last clock cycle of every row tick (never in a
//   padding tick), straight from a flop. Its rising edge marks the settled
//   point where the board should sample. At dwell 0 a tick is one cycle, so
//   strobe_o stays high for a whole column and only drops in padding ticks.
// - If the row or column register is ever empty during a scan (illegal
//   state, e.g. after an upset), the frame ends instead of hanging.
// - rst_i: async assert, sync deassert (from cis_ctrl).

`default_nettype none

module sequencer #(
    parameter integer N_ROWS      = 192,
    parameter integer COLS_PER_CH = 32
) (
    input logic       clk_i,
    input logic       rst_i,
    input logic       frame_start_i,
    input logic [1:0] dwell_sel_i,

    output logic [     N_ROWS-1:0] row_sel_o,
    output logic [COLS_PER_CH-1:0] col_ch_sel_o,
    output logic                   busy_o,
    output logic                   strobe_o
);

  // -------------------------------------------------------------
  // Frame start pulse synchronizer
  // -------------------------------------------------------------

  (* keep = "true" *)
  logic frame_start_meta_q;
  (* keep = "true" *)
  logic frame_start_sync_q;
  logic frame_start_sync_d_q;
  logic frame_start_pulse;

  always_ff @(posedge clk_i or posedge rst_i) begin
    if (rst_i) begin
      frame_start_meta_q   <= 1'b1;
      frame_start_sync_q   <= 1'b1;
      frame_start_sync_d_q <= 1'b1;
    end else begin
      frame_start_meta_q   <= frame_start_i;
      frame_start_sync_q   <= frame_start_meta_q;
      frame_start_sync_d_q <= frame_start_sync_q;
    end
  end

  assign frame_start_pulse = frame_start_sync_q && !frame_start_sync_d_q;

  // -------------------------------------------------------------
  // Frame scan sequencer
  // -------------------------------------------------------------

  // bit 0 = pad (no row selected), bits [N_ROWS:1] = rows 0..N_ROWS-1
  logic [       N_ROWS:0] row_sel_q, row_sel_d;
  logic [COLS_PER_CH-1:0] col_sel_q, col_sel_d;
  logic                   scan_q, scan_d;
  logic                   strobe_q, strobe_d;
  logic                   dwell_tick;       // high in the last cycle of a step
  logic                   dwell_tick_next;  // dwell_tick of the next cycle

  wire                    last_row = row_sel_q[N_ROWS];  // the real last row
  wire                    last_col = col_sel_q[COLS_PER_CH-1];

  // Illegal state: scanning, but the row or column one-hot register is empty
  // (e.g. after an upset). Without this check the scan would never reach the
  // last row/column and busy would stay high until reset. The frame is ended
  // instead. (Extra set bits need no check: they shift out within one frame.)
  wire                    scan_lost = scan_q && (~|row_sel_q || ~|col_sel_q);

  always_comb begin
    scan_d    = scan_q;
    row_sel_d = row_sel_q;
    col_sel_d = col_sel_q;

    if (!scan_q) begin
      // Idle: nothing selected, wait for a frame start pulse.
      row_sel_d = '0;
      col_sel_d = '0;
      if (frame_start_pulse) begin
        scan_d    = 1'b1;
        row_sel_d = (N_ROWS+1)'(1);  // start on the padding bit, so the first column also settles
        col_sel_d = COLS_PER_CH'(1);
      end
    end else if (scan_lost) begin
      // Recover from an illegal state: end the frame.
      scan_d    = 1'b0;
      row_sel_d = '0;
      col_sel_d = '0;
    end else if (dwell_tick) begin
      if (!last_row) begin
        // Advance to the next row.
        row_sel_d = row_sel_q << 1;
      end else if (!last_col) begin
        // Advance to the next column, starting on the padding bit.
        row_sel_d = (N_ROWS+1)'(1);
        col_sel_d = col_sel_q << 1;
      end else begin
        // Last row of the last column: frame done.
        scan_d    = 1'b0;
        row_sel_d = '0;
        col_sel_d = '0;
      end
    end

    // Sample strobe: high in the last cycle of every row step (not in the
    // padding steps), i.e. in the next cycle if that cycle is a row step
    // that ends with a dwell tick.
    strobe_d = scan_d && !row_sel_d[0] && dwell_tick_next;
  end

  always_ff @(posedge clk_i or posedge rst_i) begin
    if (rst_i) begin
      scan_q    <= 1'b0;
      row_sel_q <= '0;
      col_sel_q <= '0;
      strobe_q  <= 1'b0;
    end else begin
      scan_q    <= scan_d;
      row_sel_q <= row_sel_d;
      col_sel_q <= col_sel_d;
      strobe_q  <= strobe_d;
    end
  end

  assign row_sel_o = row_sel_q[N_ROWS:1];
  assign col_ch_sel_o = col_sel_q;
  assign busy_o = scan_q;
  assign strobe_o = strobe_q;

  dwell_tick i_dwell_tick (
      .clk_i(clk_i),
      .rst_i(rst_i),
      .busy_i(scan_q),
      .dwell_sel_i(dwell_sel_i),
      .tick_o(dwell_tick),
      .tick_next_o(dwell_tick_next)
  );

endmodule

`default_nettype wire
