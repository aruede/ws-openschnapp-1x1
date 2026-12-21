// SPDX-FileCopyrightText: © 2026 Openschnapp Contributors
// SPDX-License-Identifier: Apache-2.0

// cis_cosim: wrapper that exposes cis_ctrl to ngspice through the d_cosim
// XSPICE model (built with ngspice's vlnggen script, which uses Verilator).
//
// The real cis_ctrl RTL, including the gf180mcu standard-cell output buffers,
// is used unchanged. The wrapper only fixes the port order that the SPICE
// netlist relies on (inputs first, then outputs; vectors MSB first) and is
// built with one channel: N_COLS = COLS_PER_CH.
//
// vlnggen limits each port to 64 bits, so N_ROWS and N_COLS must be <= 64.

`default_nettype none

module cis_cosim #(
    parameter integer N_ROWS = 8,
    parameter integer N_COLS = 8
) (
    input  wire              clk,
    input  wire              rst,
    input  wire              pix_rst,
    input  wire              frame_start,
    input  wire [       1:0] dwell_sel,
    output wire [N_ROWS-1:0] row_sel,
    output wire [N_COLS-1:0] col_sel,
    output wire [N_COLS-1:0] col_reset,
    output wire              strobe,
    output wire              busy
);

  cis_ctrl #(
      .N_ROWS     (N_ROWS),
      .N_COLS     (N_COLS),
      .COLS_PER_CH(N_COLS)
  ) i_cis_ctrl (
      .clk_i        (clk),
      .rst_i        (rst),
      .pix_rst_i    (pix_rst),
      .frame_start_i(frame_start),
      .dwell_sel_i  (dwell_sel),
      .pix_rst_o    (col_reset),
      .row_sel_o    (row_sel),
      .col_sel_o    (col_sel),
      .busy_o       (busy),
      .strobe_o     (strobe)
  );

endmodule

`default_nettype wire
