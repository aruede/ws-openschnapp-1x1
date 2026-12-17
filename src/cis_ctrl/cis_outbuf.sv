// SPDX-FileCopyrightText: © 2026 Openschnapp Authors
// SPDX-License-Identifier: Apache-2.0

`default_nettype none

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
