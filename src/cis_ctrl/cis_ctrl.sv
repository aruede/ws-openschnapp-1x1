// SPDX-FileCopyrightText: © 2026 Openschnapp Contributors
// SPDX-License-Identifier: Apache-2.0

// cis_ctrl: digital readout control for the CIS pixel array.
//
// - Reset: rst_i (the only reset, from rst_n) goes through a 4-FF
//   synchronizer (async assert, sync deassert) that resets the sequencer.
// - The sequencer scans one column index across all channels in parallel:
//   col_sel_o[ch*COLS_PER_CH + c] = col_ch_sel[c], for N_COLS/COLS_PER_CH
//   channels.
// - strobe_o (sample strobe) is high in the last cycle of every row step;
//   busy_o is high while a frame is scanned. Both come straight from flops.
// - pix_rst_i is a global level with no synchronizer. A buffer tree
//   (root -> channel blocks -> groups of 8) fans it out to every pix_rst_o.
// - All array outputs are driven by cis_outbuf cells, which are
//   hard-instantiated gf180mcu_as_sc_mcu7t3v3 buffers.

`default_nettype none

module cis_ctrl #(
    parameter integer N_ROWS      = 192,
    parameter integer N_COLS      = 256,
    parameter integer COLS_PER_CH = 32
) (
    input logic clk_i,
    input logic rst_i,
    input logic pix_rst_i,
    input logic frame_start_i,
    input logic [1:0] dwell_sel_i,

    output logic [N_COLS-1:0] pix_rst_o,
    output logic [N_ROWS-1:0] row_sel_o,
    output logic [N_COLS-1:0] col_sel_o,
    output logic              busy_o,
    output logic              strobe_o
);

  // -------------------------------------------------------------
  // Parameters
  // -------------------------------------------------------------

  localparam integer NumCh          = N_COLS / COLS_PER_CH;
  localparam integer PixGroup       = 8;
  localparam integer GroupsPerBlock = (COLS_PER_CH + PixGroup - 1) / PixGroup;

  // -------------------------------------------------------------
  // Parameter validation
  // -------------------------------------------------------------

  generate
    if ((N_COLS % COLS_PER_CH) != 0) begin : g_param_err
      ERROR_N_COLS_not_multiple_of_COLS_PER_CH u_err ();
    end
  endgenerate

  // -------------------------------------------------------------
  // Reset synchronizer: async assert, sync deassert
  // -------------------------------------------------------------

  (* keep = "true" *)
  logic [3:0] rst_sync_q;

  always_ff @(posedge clk_i or posedge rst_i) begin
    if (rst_i) rst_sync_q <= '1;
    else rst_sync_q <= {rst_sync_q[2:0], 1'b0};
  end

  wire                    seq_rst_sync = rst_sync_q[3];

  // -------------------------------------------------------------
  // Sequencer Instance
  // -------------------------------------------------------------

  logic [     N_ROWS-1:0] row_sel;
  logic [COLS_PER_CH-1:0] col_ch_sel;

  sequencer #(
      .N_ROWS(N_ROWS),
      .COLS_PER_CH(COLS_PER_CH)
  ) i_sequencer (
      .clk_i(clk_i),
      .rst_i(seq_rst_sync),
      .frame_start_i(frame_start_i),
      .dwell_sel_i(dwell_sel_i),
      .row_sel_o(row_sel),
      .col_ch_sel_o(col_ch_sel),
      .busy_o(busy_o),
      .strobe_o(strobe_o)
  );

  // -------------------------------------------------------------
  // Pixel reset hierarchical distribution tree
  // Input -> root -> channel blocks -> groups -> output columns
  // Each group contains at most PixGroup outputs.
  // -------------------------------------------------------------

  logic                            pix_rst_root;
  logic [               NumCh-1:0] pix_rst_blk;
  logic [NumCh*GroupsPerBlock-1:0] pix_rst_grp;

  cis_outbuf i_pix_root (
      .a(pix_rst_i),
      .y(pix_rst_root)
  );

  // Root -> channel blocks
  for (genvar i = 0; i < NumCh; i++) begin : g_pix_blk
    cis_outbuf i_buf (
        .a(pix_rst_root),
        .y(pix_rst_blk[i])
    );
  end

  // Channel blocks -> output groups
  for (genvar i = 0; i < NumCh * GroupsPerBlock; i++) begin : g_PixGroup
    cis_outbuf i_buf (
        .a(pix_rst_blk[i/GroupsPerBlock]),
        .y(pix_rst_grp[i])
    );
  end

  // Output groups -> individual pixel reset outputs
  for (genvar i = 0; i < N_COLS; i++) begin : g_pix
    cis_outbuf i_buf (
        .a(pix_rst_grp[(i/COLS_PER_CH)*GroupsPerBlock+((i%COLS_PER_CH)/PixGroup)]),
        .y(pix_rst_o[i])
    );
  end

  // -------------------------------------------------------------
  // Column select distribution tree
  //
  // One stem buffer per virtual detector column.
  // One output buffer per physical column.
  //
  // col_sel_o[ch*COLS_PER_CH+c] = col_sel_q[c]
  // -------------------------------------------------------------

  logic [COLS_PER_CH-1:0] col_sel_stem;

  for (genvar i = 0; i < COLS_PER_CH; i++) begin : g_col_stem
    cis_outbuf u_buf (
        .a(col_ch_sel[i]),
        .y(col_sel_stem[i])
    );
  end

  for (genvar i = 0; i < N_COLS; i++) begin : g_col
    cis_outbuf u_buf (
        .a(col_sel_stem[i%COLS_PER_CH]),
        .y(col_sel_o[i])
    );
  end

  // -------------------------------------------------------------
  // Row select output drivers
  // -------------------------------------------------------------

  for (genvar i = 0; i < N_ROWS; i++) begin : g_row
    cis_outbuf u_buf (
        .a(row_sel[i]),
        .y(row_sel_o[i])
    );
  end

endmodule

`default_nettype wire
