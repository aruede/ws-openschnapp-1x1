// SPDX-FileCopyrightText: © 2025 XXX Authors
// SPDX-License-Identifier: Apache-2.0

`default_nettype none

module cis_ctrl #(
    parameter integer N_ROWS      = 192,
    parameter integer N_COLS      = 256,
    parameter integer COLS_PER_CH = 32
) (
    input  wire                  clk_i,
    input  wire                  pix_rst_i,
    input  wire                  seq_rst_i,
    input  wire                  frame_start_i,

    output wire [N_COLS-1:0]     pix_rst_o,
    output wire [N_ROWS-1:0]     row_sel_o,
    output wire [N_COLS-1:0]     col_sel_o,
    output wire                  busy_o
);

    // -------------------------------------------------------------
    // Parameters
    // -------------------------------------------------------------

    localparam integer N_CH  = N_COLS / COLS_PER_CH;
    localparam integer PIX_GRP   = 8;
    localparam integer GRP_P_BLK = (COLS_PER_CH + PIX_GRP - 1) / PIX_GRP;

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
    reg [3:0] rst_sync_q;

    always_ff @(posedge clk_i or posedge seq_rst_i) begin
        if (seq_rst_i) rst_sync_q <= '1;
        else           rst_sync_q <= {rst_sync_q[2:0], 1'b0};
    end

    wire seq_rst_sync = rst_sync_q[3];

    // -------------------------------------------------------------
    // Frame start pulse synchronizer
    // -------------------------------------------------------------

    (* keep = "true" *)
    reg frame_start_meta_q;
    (* keep = "true" *)
    reg frame_start_sync_q;
    reg frame_start_sync_d_q;

    always_ff @(posedge clk_i or posedge seq_rst_sync) begin
        if (seq_rst_sync) begin
            frame_start_meta_q <= 1'b0;
            frame_start_sync_q <= 1'b0;
            frame_start_sync_d_q <= 1'b0;
        end
        else begin
            frame_start_meta_q <= frame_start_i;
            frame_start_sync_q <= frame_start_meta_q;
            frame_start_sync_d_q <= frame_start_sync_q;
        end
    end

    wire frame_start_pulse = frame_start_sync_q && !frame_start_sync_d_q;

    // -------------------------------------------------------------
    // Frame scan sequencer
    // -------------------------------------------------------------

    reg scan_q;
    reg [N_ROWS:0]         row_sel_q;   // bit 0 = pad (no row selected), bits [N_ROWS:1] = rows 0..N_ROWS-1
    reg [COLS_PER_CH-1:0]  col_sel_q;
    wire [N_ROWS-1:0]      row_sel_d;

    wire last_row = row_sel_q[N_ROWS];  // the real last row
    wire last_col = col_sel_q[COLS_PER_CH-1];

    always_ff @(posedge clk_i or posedge seq_rst_sync) begin
        if (seq_rst_sync) begin
            scan_q    <= 1'b0;
            row_sel_q <= '0;
            col_sel_q <= '0;
        end
        // Idle state: wait for frame start pulse to begin scan.
        else if (!scan_q) begin
            row_sel_q <= '0;
            col_sel_q <= '0;
            if (frame_start_pulse) begin
                scan_q    <= 1'b1;
                row_sel_q <= (N_ROWS+1)'(1);      // start on the padding bit, so the first column also settles
                col_sel_q <= COLS_PER_CH'(1);
            end
        end
        // Scan active: advance row until last row
        else if (!last_row) begin
            scan_q    <= 1'b1;
            row_sel_q <= row_sel_q << 1;
            col_sel_q <= col_sel_q;
        end
        // Scan active: advance column and reset the row
        else if (!last_col) begin
            scan_q    <= 1'b1;
            row_sel_q <= (N_ROWS+1)'(1);          // back to the padding bit, column advances in the same edge
            col_sel_q <= col_sel_q << 1;
        end
        else begin
            scan_q    <= 1'b0;
            row_sel_q <= '0;
            col_sel_q <= '0;
        end
    end

    assign row_sel_d = row_sel_q[N_ROWS:1];

    assign busy_o = scan_q | seq_rst_sync;

    // -------------------------------------------------------------
    // Pixel reset hierarchical distribution tree
    //
    // Input -> root -> channel blocks -> groups -> output columns
    //
    // Each group contains at most PIX_GRP outputs.
    // -------------------------------------------------------------

    (* keep = "true" *) wire pix_rst_root;

    (* keep = "true" *) wire [N_CH-1:0] pix_rst_blk;

    (* keep = "true" *)
    wire [N_CH*GRP_P_BLK-1:0] pix_rst_grp;

    cis_outbuf u_pix_root (
        .a(pix_rst_i),
        .y(pix_rst_root)
    );

    genvar i;

    generate

        // Root -> channel blocks
        for (i = 0; i < N_CH; i = i + 1) begin : g_pix_blk

            cis_outbuf u_buf (
                .a(pix_rst_root),
                .y(pix_rst_blk[i])
            );

        end

        // Channel blocks -> output groups
        for (i = 0; i < N_CH*GRP_P_BLK; i = i + 1) begin : g_pix_grp

            cis_outbuf u_buf (
                .a(pix_rst_blk[i/GRP_P_BLK]),
                .y(pix_rst_grp[i])
            );

        end

        // Output groups -> individual pixel reset outputs
        for (i = 0; i < N_COLS; i = i + 1) begin : g_pix

            cis_outbuf u_buf (
                .a(pix_rst_grp[(i/COLS_PER_CH)*GRP_P_BLK
                              + ((i % COLS_PER_CH)/PIX_GRP)]),
                .y(pix_rst_o[i])
            );

        end

    endgenerate

    // -------------------------------------------------------------
    // Column select distribution tree
    //
    // One stem buffer per virtual detector column.
    // One output buffer per physical column.
    //
    // col_sel_o[ch*COLS_PER_CH+c] = col_sel_q[c]
    // -------------------------------------------------------------

    (* keep = "true" *)
    wire [COLS_PER_CH-1:0] col_sel_stem;

    generate

        for (i = 0; i < COLS_PER_CH; i = i + 1) begin : g_col_stem

            cis_outbuf u_buf (
                .a(col_sel_q[i]),
                .y(col_sel_stem[i])
            );

        end

        for (i = 0; i < N_COLS; i = i + 1) begin : g_col

            cis_outbuf u_buf (
                .a(col_sel_stem[i % COLS_PER_CH]),
                .y(col_sel_o[i])
            );

        end

    endgenerate

    // -------------------------------------------------------------
    // Row select output drivers
    // -------------------------------------------------------------

    generate

        for (i = 0; i < N_ROWS; i = i + 1) begin : g_row

            cis_outbuf u_buf (
                .a(row_sel_d[i]),
                .y(row_sel_o[i])
            );

        end

    endgenerate

endmodule


// =============================================================
// GF180MCU AS 3.3V output driver
//
// Two-stage tapered driver:
//     buff_4 -> buff_16
//
// Both stages and intermediate net explicitly preserved.
// =============================================================

module cis_outbuf (
    input  wire a,
    output wire y
);

    (* keep = "true" *) wire obuf_mid;

    /* verilator lint_off PINMISSING */

    (* keep = "true" *)
    gf180mcu_as_sc_mcu7t3v3__buff_4 u_obuf_pre (
        .A(a),
        .Y(obuf_mid)
    );

    (* keep = "true" *)
    gf180mcu_as_sc_mcu7t3v3__buff_16 u_obuf_drv (
        .A(obuf_mid),
        .Y(y)
    );

    /* verilator lint_on PINMISSING */

endmodule

`default_nettype wire
