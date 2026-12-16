// SPDX-FileCopyrightText: © 2025 XXX Authors
// SPDX-License-Identifier: Apache-2.0

`default_nettype none

module cis_ctrl #(
    parameter integer N_ROWS      = 192,
    parameter integer N_COLS      = 256,
    parameter integer COLS_PER_CH = 32
) (
    input logic clk_i,
    input logic rst_i,
    input logic pix_rst_i,
    input logic seq_rst_i,
    input logic frame_start_i,
    input logic [1:0] dwell_sel_i,

    output logic [N_COLS-1:0] pix_rst_o,
    output logic [N_ROWS-1:0] row_sel_o,
    output logic [N_COLS-1:0] col_sel_o,
    output logic              busy_o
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

  wire rst = rst_i | seq_rst_i;

  (* keep = "true" *)
  logic [3:0] rst_sync_q;

  always_ff @(posedge clk_i or posedge rst) begin
    if (rst) rst_sync_q <= '1;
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
      .busy_o(busy_o)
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

// =============================================================
// GF180MCU AS 3.3V output driver
// Two-stage tapered driver:
//     buff_4 -> buff_16
// =============================================================

module cis_outbuf (
    input  logic a,
    output logic y
);

  logic obuf_mid;

  /* verilator lint_off PINMISSING */
  gf180mcu_as_sc_mcu7t3v3__buff_4 u_obuf_pre (
      .A(a),
      .Y(obuf_mid)
  );

  gf180mcu_as_sc_mcu7t3v3__buff_16 u_obuf_drv (
      .A(obuf_mid),
      .Y(y)
  );
  /* verilator lint_on PINMISSING */

endmodule

`default_nettype wire