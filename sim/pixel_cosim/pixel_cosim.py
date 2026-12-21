#!/usr/bin/env python3
# SPDX-FileCopyrightText: © 2026 Openschnapp Contributors
# SPDX-License-Identifier: Apache-2.0
"""Mixed-signal simulation of a small crop of the Openschnapp pixel array.

The real cis_ctrl RTL (compiled with Verilator into an ngspice d_cosim model)
drives a transistor-level array built from the analog cells' LVS netlists and
the gf180mcu device models. A source image sets the photocurrent of every
pixel. The script samples the channel outputs on the cis_ctrl sample strobe
and writes the captured image.

Run it inside the project's Nix shell (ngspice, Verilator, g++), e.g.

    python3 sim/pixel_cosim/pixel_cosim.py --rows 8 --cols 8
    python3 sim/pixel_cosim/pixel_cosim.py --image photo.png --rows 16 --cols 16

See sim/pixel_cosim/README.md for the model, its parameters and its limits.
Only the Python standard library is used.
"""

import argparse
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent

RTL = [REPO / "src/cis_ctrl" / f for f in ("cis_ctrl.sv", "sequencer.sv", "dwell_tick.sv", "cis_outbuf.sv")]
WRAPPER = HERE / "cis_cosim.v"
CELLS_DEFAULT = REPO / "openschnapp/technologies/gf180mcuD/nd2ps_15um/xschem/lvs"

VDD = 3.3
# Photodiode node capacitance, measured with this script on the LVS netlist
# (typical corner): slope of the photodiode voltage under a known photocurrent.
C_PD_FF = 55.0


# ---------------------------------------------------------------------------
# Image input/output (PNG and PGM, stdlib only)
# ---------------------------------------------------------------------------

def read_png(path):
    """Non-interlaced PNG (gray, gray+alpha, RGB, RGBA at 8 or 16 bit; palette
    at 8 bit) -> rows of luma 0..1. Pure Python: large images take a while."""
    data = Path(path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path}: not a PNG file")
    pos, idat, hdr, palette = 8, [], None, None
    while pos < len(data):
        n, typ = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if typ == b"IHDR":
            hdr = struct.unpack(">IIBBBBB", body)
        elif typ == b"PLTE":
            palette = [body[i:i + 3] for i in range(0, len(body), 3)]
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            break
    w, h, depth, ctype, _, _, interlace = hdr
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if channels is None or interlace or depth not in (8, 16) or (ctype == 3 and depth != 8):
        raise ValueError(f"{path}: unsupported PNG (need non-interlaced, 8/16-bit, or 8-bit palette)")
    bpp = channels * depth // 8          # bytes per pixel
    stride = w * bpp
    raw = zlib.decompress(b"".join(idat))
    prev = bytearray(stride)
    img, p = [], 0
    for _ in range(h):
        f, line = raw[p], bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        if f == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif f == 2:
            line = bytearray((x + y) & 255 for x, y in zip(line, prev))
        elif f == 3:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + (a + prev[i]) // 2) & 255
        elif f == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 255
        prev = line
        step = depth // 8                # use the high byte of 16-bit samples
        if ctype == 3:
            px = [palette[i] for i in line]
            img.append([(0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255 for c in px])
        elif channels >= 3:
            img.append([(0.2126 * line[x] + 0.7152 * line[x + step] + 0.0722 * line[x + 2 * step]) / 255
                        for x in range(0, stride, bpp)])
        else:
            img.append([line[x] / 255 for x in range(0, stride, bpp)])
    return img


def read_pgm(path):
    data = Path(path).read_bytes()
    tokens, pos = [], 0
    while len(tokens) < 4:
        m = re.compile(rb"\s*(#[^\n]*\n\s*)*(\S+)").match(data, pos)
        tokens.append(m.group(2))
        pos = m.end()
    magic, w, h, maxval = tokens[0], int(tokens[1]), int(tokens[2]), int(tokens[3])
    if magic == b"P5":
        pix = data[pos + 1:pos + 1 + w * h]
    elif magic == b"P2":
        pix = [int(t) for t in data[pos:].split()][:w * h]
    else:
        raise ValueError(f"{path}: only P2/P5 PGM is supported")
    return [[pix[y * w + x] / maxval for x in range(w)] for y in range(h)]


def write_png(path, img, scale=1):
    """img: rows of values 0..1 -> 8-bit gray PNG, each pixel scale x scale."""
    rows = []
    for r in img:
        line = bytes(max(0, min(255, round(v * 255))) for v in r for _ in range(scale))
        rows.extend([line] * scale)
    w, h = len(rows[0]), len(rows)
    raw = b"".join(b"\x00" + r for r in rows)

    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xFFFFFFFF)

    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def resample(img, rows, cols):
    """Area-average an image to rows x cols."""
    h, w = len(img), len(img[0])
    out = []
    for y in range(rows):
        y0, y1 = y * h / rows, (y + 1) * h / rows
        line = []
        for x in range(cols):
            x0, x1 = x * w / cols, (x + 1) * w / cols
            acc = area = 0.0
            for yy in range(int(y0), min(h, math.ceil(y1))):
                fy = min(y1, yy + 1) - max(y0, yy)
                for xx in range(int(x0), min(w, math.ceil(x1))):
                    fx = min(x1, xx + 1) - max(x0, xx)
                    acc += img[yy][xx] * fx * fy
                    area += fx * fy
            line.append(acc / area)
        out.append(line)
    return out


def pattern(name, rows, cols):
    """Built-in test scenes, values 0..1 (1 = brightest)."""
    img = []
    for y in range(rows):
        line = []
        for x in range(cols):
            u, v = (x + 0.5) / cols, (y + 0.5) / rows
            if name == "gradient":
                val = u
            elif name == "checker":
                n = max(1, min(rows, cols) // 4)
                val = 0.9 if (x // n + y // n) % 2 else 0.1
            elif name == "disk":
                val = 0.9 if (u - 0.5) ** 2 + (v - 0.5) ** 2 < 0.33 ** 2 else 0.15
            elif name == "flat":
                val = 0.5
            else:
                raise ValueError(f"unknown pattern {name}")
            line.append(val)
        img.append(line)
    return img


def composite(images, gap=1):
    """Place equally sized images side by side, separated by a white gap."""
    h = len(images[0])
    out = []
    for y in range(h):
        line = []
        for i, im in enumerate(images):
            if i:
                line += [1.0] * gap
            line += im[y]
        out.append(line)
    return out


# ---------------------------------------------------------------------------
# SPICE cell library
# ---------------------------------------------------------------------------

def read_subckts(cells_dir):
    """All .subckt blocks of the *.spice files in cells_dir: name -> (ports, lines).
    The first definition of a name wins (cells embed copies of their children)."""
    subckts = {}
    for f in sorted(Path(cells_dir).glob("*.spice")):
        lines = []
        for ln in f.read_text().splitlines():
            if ln.startswith("+") and lines:
                lines[-1] += " " + ln[1:].strip()
            else:
                lines.append(ln)
        cur = None
        for ln in lines:
            t = ln.split()
            if not t or ln.startswith("*"):
                continue
            if t[0].lower() == ".subckt":
                cur = (t[1].lower(), [p for p in t[2:] if "=" not in p], [ln])
            elif cur:
                cur[2].append(ln)
                if t[0].lower() == ".ends":
                    subckts.setdefault(cur[0], (cur[1], cur[2]))
                    cur = None
    return subckts


def lit_pixel(subckts, base="ip_pixel_nd2ps", name="ip_pixel_lit"):
    """Copy of the pixel with a photocurrent source across its photodiode.
    The diode is found by its model name; the source discharges the cathode
    (the photodiode node), exactly like the analog team's tb_pixel_nd2ps_tran."""
    ports, lines = subckts[base]
    diodes = [ln.split() for ln in lines if ln[:1].upper() == "D" and "diode" in ln.lower()]
    if len(diodes) != 1:
        raise ValueError(f"{base}: expected exactly one photodiode, found {len(diodes)}")
    anode, cathode = diodes[0][1], diodes[0][2]
    body = [f".subckt {name} {' '.join(ports)} iph=0"]
    body += lines[1:-1]
    body += [f"Iph {cathode} {anode} {{iph}}", ".ends"]
    return ports, body, cathode


def inst(subckts, cell, name, nets, params=""):
    ports = subckts[cell][0]
    missing = [p for p in ports if p.lower() not in nets]
    if missing:
        raise ValueError(f"{name}: no net for port(s) {missing} of {cell}")
    return f"X{name} {' '.join(nets[p.lower()] for p in ports)} {cell} {params}".rstrip()


# ---------------------------------------------------------------------------
# Netlist
# ---------------------------------------------------------------------------

def build_netlist(a, light, lib_so, pdk_models, timeline, data_file):
    R, C = a.rows, a.cols
    T = 1e-6 / a.clk_mhz
    sub = read_subckts(a.cells_dir)
    for need in ("ip_pixel_nd2ps", "ip_pixel_nd2ps_dummy", "ip_column_switch",
                 "ip_column_switch_first", "ip_current_source", "ip_sigproc"):
        if need not in sub:
            raise SystemExit(f"Cell {need} not found in {a.cells_dir}")
    _, lit_lines, pd_node = lit_pixel(sub)
    sub["ip_pixel_lit"] = (sub["ip_pixel_nd2ps"][0], lit_lines)

    n = []
    n.append(f"* Openschnapp pixel array crop {R}x{C} co-simulated with cis_ctrl RTL")
    n.append(f"* generated by {Path(__file__).name}; do not edit")
    n.append(f".include {pdk_models}/design.ngspice")
    # Same model sections as the analog team's xschem testbenches; the MIM
    # capacitors are used by the amplifiers in ip_sigproc.
    for section in ("typical", "res_typical", "moscap_typical", "diode_typical", "mimcap_typical"):
        n.append(f".lib {pdk_models}/sm141064.ngspice {section.replace('typical', a.corner)}")
    n.append(f".lib {pdk_models}/sm141064.ngspice cap_mim")
    n.append("")
    for cell in ("ip_pixel_nd2ps", "ip_pixel_lit"):
        n += sub[cell][1]
    for cell in ("ip_pixel_nd2ps_dummy", "ip_column_switch", "ip_column_switch_first",
                 "ip_current_source", "ip_sigproc"):
        n += [ln for ln in sub[cell][1]]
    # Children used by the cells above (e.g. ip_amplifier in ip_sigproc).
    used = {t.split()[-1].lower() for name in list(sub) for t in sub[name][1]
            if t[:1].upper() == "X" and not t.split()[-1].count("=")}
    emitted = {"ip_pixel_nd2ps", "ip_pixel_lit", "ip_pixel_nd2ps_dummy", "ip_column_switch",
               "ip_column_switch_first", "ip_current_source", "ip_sigproc"}
    for name in sorted(used & set(sub) - emitted):
        n += sub[name][1]
    n.append("")

    # Supplies
    n.append(f"VDD vdd 0 {VDD}")
    n.append("")

    # Digital stimulus (board side) -> adc_bridge -> cis_ctrl RTL (d_cosim)
    tl = timeline
    v = VDD
    n.append(f"Vclk clk_a 0 PULSE(0 {v} {T / 2} 1n 1n {T / 2 - 1e-9} {T})")
    n.append(f"Vrst rst_a 0 PWL(0 {v} {tl['rst_off']} {v} {tl['rst_off'] + 1e-9} 0)")
    n.append(f"Vpixrst pixrst_a 0 PWL(0 0 {tl['pr_on']} 0 {tl['pr_on'] + 1e-9} {v} "
             f"{tl['pr_off']} {v} {tl['pr_off'] + 1e-9} 0)")
    n.append(f"Vfs fs_a 0 PWL(0 0 {tl['fs_on']} 0 {tl['fs_on'] + 1e-9} {v})")
    n.append(f"Vd1 d1_a 0 {v if a.dwell & 2 else 0}")
    n.append(f"Vd0 d0_a 0 {v if a.dwell & 1 else 0}")
    n.append("Abr_in [clk_a rst_a pixrst_a fs_a d1_a d0_a] [clk rst pixrst fs d1 d0] a2d")
    n.append(f".model a2d adc_bridge in_low={v / 2} in_high={v / 2}")
    rows_d = " ".join(f"rs{j}" for j in reversed(range(R)))
    cols_d = " ".join(f"cs{i}" for i in reversed(range(C)))
    rst_d = " ".join(f"cr{i}" for i in reversed(range(C)))
    n.append(f"Adut [clk rst pixrst fs d1 d0] [{rows_d} {cols_d} {rst_d} strobe busy] cis")
    n.append(f'.model cis d_cosim simulation="{lib_so}"')
    # Array control lines: cis_outbuf (buff_4 -> buff_16) modelled as a DAC
    # bridge with a finite edge rate.
    dig = [f"rs{j}" for j in range(R)] + [f"cs{i}" for i in range(C)] + [f"cr{i}" for i in range(C)]
    ana = [f"row_select_{j}" for j in range(R)] + [f"col_select_{i}" for i in range(C)] + \
          [f"col_reset_{i}" for i in range(C)]
    n.append(f"Abr_out [{' '.join(dig)} strobe busy] [{' '.join(ana)} strobe_a busy_a] d2a")
    n.append(f".model d2a dac_bridge out_low=0 out_high={v} t_rise={a.t_edge_ns}n t_fall={a.t_edge_ns}n")
    n.append("")

    # One channel of the array (same wiring as the generator's connections())
    pix_params = []
    for i in range(C):
        for j in range(R):
            iph = (a.iph_dark_pa + light[j][i] * a.iph_max_pa) * 1e-12
            nets = {"vdd": "vdd", "vss": "0", "col_reset": f"col_reset_{i}",
                    "row_select": f"row_select_{j}", "col": f"col_{i}", "col_select": f"col_select_{i}"}
            n.append(inst(sub, "ip_pixel_lit", f"p_{i}_{j}", nets, f"iph={iph:.6g}"))
            pix_params.append(iph)
    for i in range(C):
        cell = "ip_column_switch" if i else "ip_column_switch_first"
        nets = {"vdd": "vdd", "vss": "0", "bus": "sf_out", "col": f"col_{i}",
                "col_select": f"col_select_{i}", "col_reset": f"col_reset_{i}"}
        n.append(inst(sub, cell, f"sw_{i}", nets))
        # Column line: the real line spans all 192 rows (~2.9 mm), lumped here.
        n.append(f"Ccol_{i} col_{i} 0 {a.c_col_pf}p")
    n.append(inst(sub, "ip_current_source", "isink",
                  {"vdd": "vdd", "vss": "0", "src_a": "sf_out", "src_b": "dummy"}))
    dummy_col = 1 if C > 1 else 0
    n.append(inst(sub, "ip_pixel_nd2ps_dummy", "dummy",
                  {"vdd": "vdd", "vss": "0", "col_reset": f"col_reset_{dummy_col}", "dummy": "dummy",
                   "col_select": f"col_select_{dummy_col}", "signal": "sf_out"}))
    n.append(inst(sub, "ip_sigproc", "sigproc",
                  {"vdd": "vdd", "vss": "0", "outp": "buf_out", "sig": "sf_out", "ref": "dummy"}))
    # Off-chip loads: pad, PCB trace and ADC input
    n.append(f"Cbus sf_out 0 {a.c_bus_pf}p")
    n.append(f"Cbuf buf_out 0 {a.c_buf_pf}p")
    n.append("")

    probe_pd = f"v(xp_0_0.{pd_node})"
    n.append(".control")
    n.append(f"tran {T / a.points_per_cycle:.6g} {tl['stop']:.6g}")
    n.append("set wr_singlescale")
    n.append("set wr_vecnames")
    n.append("option numdgt=7")
    n.append(f"wrdata {data_file} v(clk_a) v(strobe_a) v(busy_a) v(sf_out) v(buf_out) v(dummy) "
             f"v(col_reset_0) {probe_pd}")
    n.append("quit")
    n.append(".endc")
    n.append(".end")
    return "\n".join(n) + "\n"


# ---------------------------------------------------------------------------
# Build, run, post-process
# ---------------------------------------------------------------------------

def tool(name):
    p = shutil.which(name)
    if not p:
        raise SystemExit(f"'{name}' not found: run inside the project's Nix shell")
    return p


def build_lib(a, pdk_dir):
    """Compile cis_ctrl + wrapper into an ngspice d_cosim library (cached)."""
    d = a.out.parent / f"lib_{a.rows}x{a.cols}"
    so = d / "cis_cosim.so"
    srcs = RTL + [WRAPPER]
    if so.exists() and all(so.stat().st_mtime > s.stat().st_mtime for s in srcs):
        return so
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    ngspice = Path(tool("ngspice")).resolve()
    vlnggen = ngspice.parent.parent / "share/ngspice/scripts/vlnggen"
    tool("verilator")
    cells = pdk_dir / "libs.ref/gf180mcu_as_sc_mcu7t3v3/verilog/gf180mcu_as_sc_mcu7t3v3.v"
    cmd = [str(ngspice), "-b", "--", str(vlnggen), str(WRAPPER), "--top-module", "cis_cosim",
           f"-GN_ROWS={a.rows}", f"-GN_COLS={a.cols}", "-Wno-fatal",
           *map(str, RTL), "-v", str(cells)]
    print(f"Building cis_ctrl co-simulation library ({a.rows} rows x {a.cols} cols) ...")
    r = subprocess.run(cmd, cwd=d, capture_output=True, text=True)
    if not so.exists():
        sys.stderr.write(r.stdout[-4000:] + r.stderr[-4000:])
        raise SystemExit("vlnggen failed (log above)")
    return so


def read_wrdata(path):
    lines = Path(path).read_text().split("\n")
    names = lines[0].split()
    cols = {k: [] for k in names}
    for ln in lines[1:]:
        t = ln.split()
        if len(t) == len(names):
            for k, x in zip(names, t):
                cols[k].append(float(x))
    return cols


def interp(ts, vs, t):
    """Linear interpolation of a waveform at time t (ts sorted)."""
    lo, hi = 0, len(ts) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if ts[mid] <= t:
            lo = mid
        else:
            hi = mid
    t0, t1 = ts[lo], ts[hi]
    return vs[lo] if t1 == t0 else vs[lo] + (vs[hi] - vs[lo]) * (t - t0) / (t1 - t0)


def sample_frame(w, a, tl):
    """Board-side readout: in every clock cycle in which the strobe is high,
    sample the outputs just before the cycle ends (the next rising clock edge)."""
    T = 1e-6 / a.clk_mhz
    ts = w["time"]
    delta = a.sample_before_edge_ns * 1e-9
    samples = []
    k = 0
    while True:
        edge = (k + 0.5) * T
        if edge > ts[-1]:
            break
        t = edge - delta
        if t > tl["fs_on"] and interp(ts, w["v(strobe_a)"], t) > VDD / 2:
            samples.append((t, interp(ts, w["v(sf_out)"], t), interp(ts, w["v(buf_out)"], t)))
        k += 1
    return samples


def normalize(m, invert):
    flat = [x for r in m for x in r]
    lo, hi = min(flat), max(flat)
    span = (hi - lo) or 1.0
    return [[((hi - x) if invert else (x - lo)) / span for x in r] for r in m]


def correlation(p, q):
    a = [x for r in p for x in r]
    b = [x for r in q for x in r]
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    sab = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    sa = math.sqrt(sum((x - ma) ** 2 for x in a))
    sb = math.sqrt(sum((y - mb) ** 2 for y in b))
    return sab / (sa * sb) if sa and sb else float("nan")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    g = p.add_argument_group("scene")
    g.add_argument("--image", type=Path, help="source image (8-bit PNG or PGM); overrides --pattern")
    g.add_argument("--pattern", default="disk", choices=["disk", "gradient", "checker", "flat"])
    g.add_argument("--swing-v", type=float, default=0.5,
                   help="photodiode voltage drop of a white pixel at the mean exposure time "
                        "(sets the photocurrent; ignored with --iph-max-pa)")
    g.add_argument("--iph-max-pa", type=float, help="photocurrent of a white pixel (pA)")
    g.add_argument("--iph-dark-pa", type=float, default=0.5, help="dark current added to every pixel (pA)")
    g = p.add_argument_group("array crop (one channel)")
    g.add_argument("--rows", type=int, default=8)
    g.add_argument("--cols", type=int, default=8, help="columns of the channel (>= 2, dummy pixel uses column 1)")
    g = p.add_argument_group("readout timing")
    g.add_argument("--dwell", type=int, default=1, choices=range(4), help="dwell_sel: 4^dwell cycles per step")
    g.add_argument("--clk-mhz", type=float, default=1.0)
    g.add_argument("--t-reset-us", type=float, default=5.0, help="pix_rst pulse width")
    g.add_argument("--t-exp-us", type=float,
                   help="time from end of pix_rst to frame_start (default: one frame time, so the "
                        "exposure of the last pixel is twice that of the first)")
    g.add_argument("--sample-before-edge-ns", type=float, default=20.0,
                   help="board ADC samples this long before the clock edge that ends a strobe cycle")
    g = p.add_argument_group("electrical (estimates, see README)")
    g.add_argument("--c-col-pf", type=float, default=0.7, help="lumped column line capacitance (full 192-row line)")
    g.add_argument("--c-bus-pf", type=float, default=5.0, help="sf_out load: pad + PCB + ADC")
    g.add_argument("--c-buf-pf", type=float, default=5.0, help="buf_out load: pad + PCB + ADC")
    g.add_argument("--t-edge-ns", type=float, default=2.0, help="rise/fall time of row/column/reset lines")
    g.add_argument("--corner", default="typical", help="model corner: typical, ff, ss, ...")
    g = p.add_argument_group("simulation")
    g.add_argument("--points-per-cycle", type=int, default=20, help="max transient step = clock period / N")
    g.add_argument("--cells-dir", type=Path, default=CELLS_DEFAULT, help="analog cell netlists")
    g.add_argument("--out", type=Path, default=HERE / "build/run", help="output directory")
    g.add_argument("--scale", type=int, default=0, help="upscaling of output PNGs (0 = auto)")
    a = p.parse_args()

    if not 2 <= a.cols <= 64 or not 1 <= a.rows <= 64:
        raise SystemExit("--rows must be 1..64 and --cols 2..64 (vlnggen port width limit)")
    a.out = a.out.resolve()
    a.out.mkdir(parents=True, exist_ok=True)

    pdk_dir = Path(os.getenv("PDK_ROOT", REPO / "gf180mcu")) / os.getenv("PDK", "gf180mcuD")
    pdk_models = pdk_dir / "libs.tech/ngspice"
    if not (pdk_models / "sm141064.ngspice").exists():
        raise SystemExit(f"PDK models not found in {pdk_models}: run 'make clone-pdk' or set PDK_ROOT/PDK")

    # Scene
    if a.image:
        src = read_png(a.image) if a.image.suffix.lower() == ".png" else read_pgm(a.image)
        light = resample(src, a.rows, a.cols)
        scene = a.image.name
    else:
        light = pattern(a.pattern, a.rows, a.cols)
        scene = f"pattern '{a.pattern}'"

    # Timeline (all board inputs change at falling clock edges, t = n*T)
    T = 1e-6 / a.clk_mhz
    steps = a.cols * (a.rows + 1)
    frame = steps * 4 ** a.dwell * T
    tl = {"rst_off": 3 * T, "pr_on": 5 * T}
    tl["pr_off"] = tl["pr_on"] + math.ceil(a.t_reset_us * 1e-6 / T) * T
    if a.t_exp_us is None:
        a.t_exp_us = frame * 1e6
    tl["fs_on"] = tl["pr_off"] + math.ceil(a.t_exp_us * 1e-6 / T) * T
    tl["stop"] = tl["fs_on"] + frame + 6 * T

    if a.iph_max_pa is None:
        t_mean = tl["fs_on"] - tl["pr_off"] + frame / 2
        a.iph_max_pa = a.swing_v * C_PD_FF * 1e-15 / t_mean * 1e12

    so = build_lib(a, pdk_dir)
    data_file = a.out / "waves.txt"
    cir = a.out / "array.cir"
    cir.write_text(build_netlist(a, light, so, pdk_models, tl, data_file))

    print(f"Simulating {a.rows}x{a.cols} pixels, {scene}, dwell {a.dwell} "
          f"({4 ** a.dwell} cycles/step), {a.clk_mhz:g} MHz, "
          f"{tl['stop'] * 1e6:.0f} us of circuit time, white = {a.iph_max_pa:.1f} pA ...")
    t0 = time.time()
    log = a.out / "ngspice.log"
    with open(log, "w") as fh:
        r = subprocess.run([tool("ngspice"), "-b", str(cir)], cwd=a.out, stdout=fh, stderr=subprocess.STDOUT)
    if r.returncode != 0 or not data_file.exists():
        raise SystemExit(f"ngspice failed, see {log}")
    print(f"  ngspice finished in {time.time() - t0:.0f} s")

    w = read_wrdata(data_file)
    samples = sample_frame(w, a, tl)
    expected = a.rows * a.cols
    if len(samples) != expected:
        raise SystemExit(f"Got {len(samples)} strobe samples, expected {expected}: see {data_file}")

    # Sample j -> column j // rows, row j % rows (cis_ctrl scan order)
    sf = [[0.0] * a.cols for _ in range(a.rows)]
    bo = [[0.0] * a.cols for _ in range(a.rows)]
    tsamp = [[0.0] * a.cols for _ in range(a.rows)]
    for j, (t, vsf, vbo) in enumerate(samples):
        col, row = divmod(j, a.rows)
        sf[row][col], bo[row][col], tsamp[row][col] = vsf, vbo, t

    # Brighter pixel -> photodiode discharged more -> lower sf_out.
    img_sf = normalize(sf, invert=True)
    # buf_out polarity is taken from the data: pick the sign that matches sf_out.
    img_bo_pos = normalize(bo, invert=False)
    img_bo = img_bo_pos if correlation(img_bo_pos, img_sf) >= 0 else normalize(bo, invert=True)

    scale = a.scale or max(1, 256 // max(a.rows, a.cols))
    write_png(a.out / "scene.png", light, scale)
    write_png(a.out / "image_sf_out.png", img_sf, scale)
    write_png(a.out / "image_buf_out.png", img_bo, scale)
    write_png(a.out / "compare.png", composite([light, img_sf, img_bo]), scale)
    with open(a.out / "pixels.csv", "w") as fh:
        fh.write("row,col,light,iph_pA,t_sample_us,exposure_us,v_sf_out,v_buf_out\n")
        for y in range(a.rows):
            for x in range(a.cols):
                iph = a.iph_dark_pa + light[y][x] * a.iph_max_pa
                fh.write(f"{y},{x},{light[y][x]:.4f},{iph:.3f},{tsamp[y][x] * 1e6:.3f},"
                         f"{(tsamp[y][x] - tl['pr_off']) * 1e6:.3f},{sf[y][x]:.6f},{bo[y][x]:.6f}\n")

    flat_sf = [x for r in sf for x in r]
    flat_bo = [x for r in bo for x in r]
    print(f"  sf_out  {min(flat_sf):.3f} .. {max(flat_sf):.3f} V   correlation with scene "
          f"{correlation(img_sf, light):+.3f}")
    print(f"  buf_out {min(flat_bo):.3f} .. {max(flat_bo):.3f} V   correlation with scene "
          f"{correlation(img_bo, light):+.3f}")
    clipped = sum(1 for x in flat_bo if x > VDD - 0.2 or x < 0.2)
    if clipped:
        print(f"  note: {clipped} of {len(flat_bo)} buf_out samples are within 0.2 V of a rail "
              f"(amplifier clipping); lower --swing-v to avoid it")
    print(f"  exposure {(tsamp[0][0] - tl['pr_off']) * 1e6:.0f} us (first pixel) .. "
          f"{(tsamp[-1][-1] - tl['pr_off']) * 1e6:.0f} us (last pixel)")
    print(f"Wrote {a.out}/compare.png (scene | sf_out | buf_out), image_*.png, pixels.csv, "
          f"waves.txt, array.cir")


if __name__ == "__main__":
    main()
