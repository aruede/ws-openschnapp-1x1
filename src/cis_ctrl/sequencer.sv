// SPDX-FileCopyrightText: © 2026 Openschnapp Authors
// SPDX-License-Identifier: Apache-2.0

`default_nettype none

module sequencer #(
    parameter integer N_ROWS        = 192,
    parameter integer COLS_PER_CH   = 32
) (
    input  logic                    clk_i,
    input  logic                    rst_i,
    input  logic                    frame_start_i,

    output logic [N_ROWS-1:0]       row_sel_o,
    output logic [COLS_PER_CH-1:0]  col_ch_sel_o,
    output logic                    busy_o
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
            frame_start_meta_q <= 1'b0;
            frame_start_sync_q <= 1'b0;
            frame_start_sync_d_q <= 1'b0;
        end else begin
            frame_start_meta_q <= frame_start_i;
            frame_start_sync_q <= frame_start_meta_q;
            frame_start_sync_d_q <= frame_start_sync_q;
        end
    end

    assign frame_start_pulse = frame_start_sync_q && !frame_start_sync_d_q;

    // -------------------------------------------------------------
    // Frame scan sequencer
    // -------------------------------------------------------------

    logic                       scan_q;
    logic [N_ROWS:0]            row_sel_q;   // bit 0 = pad (no row selected), bits [N_ROWS:1] = rows 0..N_ROWS-1
    logic [COLS_PER_CH-1:0]     col_sel_q;
    logic [N_ROWS-1:0]          row_sel_d;

    wire last_row = row_sel_q[N_ROWS];  // the real last row
    wire last_col = col_sel_q[COLS_PER_CH-1];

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
                row_sel_q <= (N_ROWS+1)'(1); // start on the padding bit, so the first column also settles
                col_sel_q <= COLS_PER_CH'(1);
            end
        end else if (!last_row) begin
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

    assign row_sel_o = row_sel_q[N_ROWS:1];
    assign col_ch_sel_o = col_sel_q;
    assign busy_o = scan_q | rst_i;

endmodule

`default_nettype wire
