// SPDX-FileCopyrightText: © 2025 XXX Authors
// SPDX-License-Identifier: Apache-2.0

`default_nettype none

module chip_core #(
    parameter NUM_INPUT_PADS,
    parameter NUM_BIDIR_PADS,
    parameter NUM_ANALOG_PADS
)(
    `ifdef USE_POWER_PINS
    inout wire VDD,
    inout wire VSS,
    `endif

    input wire clk,
    input wire rst_n,

    input  wire [NUM_INPUT_PADS-1:0] input_in,
    output wire [NUM_INPUT_PADS-1:0] input_pu,
    output wire [NUM_INPUT_PADS-1:0] input_pd,

    input  wire [NUM_BIDIR_PADS-1:0] bidir_in,
    output wire [NUM_BIDIR_PADS-1:0] bidir_out,
    output wire [NUM_BIDIR_PADS-1:0] bidir_oe,
    output wire [NUM_BIDIR_PADS-1:0] bidir_cs,
    output wire [NUM_BIDIR_PADS-1:0] bidir_sl,
    output wire [NUM_BIDIR_PADS-1:0] bidir_ie,
    output wire [NUM_BIDIR_PADS-1:0] bidir_pu,
    output wire [NUM_BIDIR_PADS-1:0] bidir_pd,

    inout wire [NUM_ANALOG_PADS-1:0] analog
);

    // Disable pull-up and pull-down for inputs.
    assign input_pu = '0;
    assign input_pd = '0;

    // Configure bidirectional pads as outputs.
    assign bidir_oe = '1;
    assign bidir_cs = '0;
    assign bidir_sl = '0;
    assign bidir_ie = ~bidir_oe;
    assign bidir_pu = '0;
    assign bidir_pd = '0;

    logic _unused;
    assign _unused = &{bidir_in};

    // bidir[0] = cis_ctrl sample strobe (high in the last cycle of every
    // row step), others unused
    logic strobe;
    assign bidir_out = {{(NUM_BIDIR_PADS-1){1'b0}}, strobe};

    // Must be a net (not logic): connected to inout ports of the macros
    wire [NUM_ANALOG_PADS-1:0] analog_shim;

    wire [191:0] row_sel;
    wire [255:0] col_sel;
    wire [255:0] pix_rst;

    ip_pixel_array u_pixel_array (
        `ifdef USE_POWER_PINS
            .VDD     (VDD),
            .VSS     (VSS),
        `endif
        .sf_out({
                    analog_shim[14],
                    analog_shim[12],
                    analog_shim[10],
                    analog_shim[8],
                    analog_shim[6],
                    analog_shim[4],
                    analog_shim[2],
                    analog_shim[0]
                }),
        .buf_out({
                    analog_shim[15],
                    analog_shim[13],
                    analog_shim[11],
                    analog_shim[9],
                    analog_shim[7],
                    analog_shim[5],
                    analog_shim[3],
                    analog_shim[1]
                }),
        .col_reset(pix_rst),
        .col_select(col_sel),
        .row_select(row_sel)
    );

    wire rst = ~rst_n;

    // input[1] is unused (was seq_rst, merged into rst_n).
    cis_ctrl ctrl (
        .clk_i         (clk),
        .rst_i         (rst),
        .pix_rst_i     (input_in[0]),
        .frame_start_i (input_in[2]),
        .dwell_sel_i   (input_in[4:3]),

        .row_sel_o (row_sel),
        .col_sel_o (col_sel),
        .pix_rst_o (pix_rst),
        .busy_o    (),
        .strobe_o  (strobe)
    );

    (* keep *) analog_shim u_shim_analog0 ( .pad(analog[0]), .route(analog_shim[0]));
    (* keep *) analog_shim u_shim_analog1 ( .pad(analog[1]), .route(analog_shim[1]));
    (* keep *) analog_shim u_shim_analog2 ( .pad(analog[2]), .route(analog_shim[2]));
    (* keep *) analog_shim u_shim_analog3 ( .pad(analog[3]), .route(analog_shim[3]));
    (* keep *) analog_shim u_shim_analog4 ( .pad(analog[4]), .route(analog_shim[4]));
    (* keep *) analog_shim u_shim_analog5 ( .pad(analog[5]), .route(analog_shim[5]));
    (* keep *) analog_shim u_shim_analog6 ( .pad(analog[6]), .route(analog_shim[6]));
    (* keep *) analog_shim u_shim_analog7 ( .pad(analog[7]), .route(analog_shim[7]));
    (* keep *) analog_shim u_shim_analog8 ( .pad(analog[8]), .route(analog_shim[8]));
    (* keep *) analog_shim u_shim_analog9 ( .pad(analog[9]), .route(analog_shim[9]));
    (* keep *) analog_shim u_shim_analog10 ( .pad(analog[10]), .route(analog_shim[10]));
    (* keep *) analog_shim u_shim_analog11 ( .pad(analog[11]), .route(analog_shim[11]));
    (* keep *) analog_shim u_shim_analog12 ( .pad(analog[12]), .route(analog_shim[12]));
    (* keep *) analog_shim u_shim_analog13 ( .pad(analog[13]), .route(analog_shim[13]));
    (* keep *) analog_shim u_shim_analog14 ( .pad(analog[14]), .route(analog_shim[14]));
    (* keep *) analog_shim u_shim_analog15 ( .pad(analog[15]), .route(analog_shim[15]));


endmodule

`default_nettype wire
