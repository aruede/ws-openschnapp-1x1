// SPDX-FileCopyrightText: © 2026 Openschnapp Authors
// SPDX-License-Identifier: Apache-2.0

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
    output logic                   busy_o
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

  // Reset to 1 (not 0): if frame_start_i is still held high when reset is
  // released, the synchronizer must not see a 0->1 transition, otherwise a
  // frame would start without a new frame_start edge. A fresh rising edge
  // (input low, then high) is always required after reset.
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
  // Dwell counter
  // -------------------------------------------------------------

  // -------------------------------------------------------------
  // Frame scan sequencer
  // -------------------------------------------------------------

  // bit 0 = pad (no row selected), bits [N_ROWS:1] = rows 0..N_ROWS-1
  logic [       N_ROWS:0] row_sel_q;
  logic [COLS_PER_CH-1:0] col_sel_q;
  logic                   scan_q;
  logic                   dwell_tick;

  wire                    last_row = row_sel_q[N_ROWS];  // the real last row
  wire                    last_col = col_sel_q[COLS_PER_CH-1];

  always_ff @(posedge clk_i or posedge rst_i) begin
    if (rst_i) begin
      scan_q    <= 1'b0;
      row_sel_q <= '0;
      col_sel_q <= '0;
    end else if (!scan_q) begin
      // Idle state: wait for frame start pulse to begin scan.
      row_sel_q <= '0;
      col_sel_q <= '0;
      if (frame_start_pulse) begin
        scan_q    <= 1'b1;
        row_sel_q <= (N_ROWS+1)'(1); // start on padding bit, so first column also settles
        col_sel_q <= COLS_PER_CH'(1);
      end
    end else if (dwell_tick) begin
      if (!last_row) begin
        // Scan active: advance row until last row
        scan_q    <= 1'b1;
        row_sel_q <= row_sel_q << 1;
        col_sel_q <= col_sel_q;
      end else if (!last_col) begin
        // Scan active: advance column and reset the row to the padding bit
        scan_q    <= 1'b1;
        row_sel_q <= (N_ROWS+1)'(1);
        col_sel_q <= col_sel_q << 1;
      end else begin
        scan_q    <= 1'b0;
        row_sel_q <= '0;
        col_sel_q <= '0;
      end
    end
  end

  assign row_sel_o = row_sel_q[N_ROWS:1];
  assign col_ch_sel_o = col_sel_q;
  assign busy_o = scan_q;

  dwell_tick i_dwell_tick (
      .clk_i(clk_i),
      .rst_i(rst_i),
      .busy_i(scan_q),
      .dwell_sel_i(dwell_sel_i),
      .tick_o(dwell_tick)
  );

endmodule

`default_nettype wire
