# Pixel array co-simulation: a simulated image from RTL and transistors

This tool simulates a small crop of the Openschnapp sensor and produces an
image. The real `cis_ctrl` RTL drives a transistor-level model of one output
channel of the pixel array. A source image sets how much light falls on each
pixel. The tool samples the channel outputs on the `cis_ctrl` sample strobe,
as the board would, and writes the captured frame as a PNG.

![scene | sf_out | buf_out](example_disk16.png)

*16 x 16 pixels, dwell 1, 1 MHz. Left: the scene. Middle: the raw
source-follower output `sf_out`. Right: the amplified output `buf_out`. Both
outputs get brighter from left to right because the pixel reset is global: the
last column is exposed twice as long as the first (see
[Reading the result](#reading-the-result)).*

## Quick start

Inside the project's Nix shell:

```
make sim-pixel-cosim                                     # 8 x 8 disk, about 15 s
make sim-pixel-cosim COSIM_ARGS="--rows 16 --cols 16"    # about 2 min
make sim-pixel-cosim COSIM_ARGS="--image photo.png --rows 24 --cols 32 --dwell 0"
make sim-pixel-cosim COSIM_ARGS="--help"                 # all options
```

Results are written to `sim/pixel_cosim/build/run/` (change it with `--out`):

| File | Content |
|---|---|
| `compare.png` | Scene, `sf_out` image and `buf_out` image side by side |
| `image_sf_out.png`, `image_buf_out.png`, `scene.png` | The same images on their own |
| `pixels.csv` | Per pixel: light level, photocurrent, sample time, exposure time, sampled `sf_out` and `buf_out` voltages |
| `waves.txt` | Waveforms: clock, strobe, busy, `sf_out`, `buf_out`, dummy pixel, column 0 reset, photodiode of pixel (0,0) |
| `array.cir` | The generated ngspice netlist |
| `ngspice.log` | Simulator output |

Each image is normalized to its own minimum and maximum, so brightness can't be
compared between runs. Use `pixels.csv` for absolute voltages. Row 0 is at the
top of the image and column 0 on the left.

## What is real and what is modelled

| Part | How it is simulated |
|---|---|
| Readout controller | The **real `cis_ctrl` RTL**, unchanged, including the `cis_outbuf` standard-cell buffers (functional Verilog models). It is compiled with Verilator into an ngspice `d_cosim` model, so it runs inside the SPICE simulation. |
| Pixel, column switch, current sink, dummy pixel, `ip_sigproc` | **Transistor level**, from the analog cells' LVS netlists (`openschnapp/technologies/gf180mcuD/nd2ps_15um/xschem/lvs/`). They use the gf180mcu device models at the typical corner, with the same model sections as the analog team's xschem testbenches. |
| Array wiring | One output channel, wired as in the array generator (`openschnapp/scripts/generator/nd2ps.py`). Every pixel of column `i` shares column line `col_i` and reset `col_reset_i`. The column switches connect the lines to the bus `sf_out`, which also feeds `ip_sigproc`. The dummy pixel is reset by column 1, as on the chip. |
| Light | An ideal current source across each photodiode. This is how `tb_pixel_nd2ps_tran` models light. |
| Board | Clock, `rst`, `pix_rst` and `frame_start` are ideal sources. The ADC samples `sf_out` and `buf_out` 20 ns before the end of every clock cycle in which `strobe` is high. |

These parts are **estimates**. Each one is a command-line option:

| Option | Default | Meaning |
|---|---|---|
| `--c-col-pf` | 0.7 pF | Lumped capacitance of each column line. Each line represents the full 192-row line (about 2.9 mm), even in a small crop. |
| `--c-bus-pf` | 5 pF | Load on `sf_out`: pad, PCB trace, ADC input. |
| `--c-buf-pf` | 5 pF | Load on `buf_out`. |
| `--t-edge-ns` | 2 ns | Rise and fall time of the row, column and reset lines. |
| `--swing-v` | 0.5 V | Photodiode voltage drop of a white pixel at the mean exposure time. It sets the photocurrent using a photodiode capacitance of 55 fF, which was measured with this tool. `--iph-max-pa` sets the current directly instead. |
| `--iph-dark-pa` | 0.5 pA | Dark current added to every pixel. |
| `--corner` | typical | Device model corner. |

Not modelled:

* **Noise.** The simulation is deterministic: there is no shot, kTC, thermal or
  1/f noise.
* **Fixed-pattern noise.** All transistors are identical, with no mismatch.
* **Parasitics inside the cells.** The LVS netlists have none. Extracted
  netlists exist in `xschem/parax/`, but are not used yet.
* **Supply and coupling effects.** Supplies are ideal, with no pads, bond wires
  or substrate coupling.
* **Optics.** Light is a current, with no spectral response or crosstalk.
* **The rest of the array.** Only one channel is simulated. The other 7
  channels, and the 192 − rows pixels missing from each column, are left out.
  Only their column-line capacitance is included.

## Reading the result

A few effects appear in every run. They come from the circuit and the
controller, not from the tool:

* **Exposure grows across the frame.** `pix_rst` resets all pixels at once, but
  the readout goes column by column. A pixel keeps integrating light until it
  is read, so later columns appear brighter. The `exposure_us` column in
  `pixels.csv` shows the exposure time of each pixel. By default the exposure
  before `frame_start` is one frame time (`--t-exp-us`), so the last pixel gets
  twice the exposure of the first. A longer `--t-exp-us` reduces the skew but
  takes longer to simulate.
* **Settling is uneven.** The pixel source follower pulls `sf_out` up quickly,
  but only the current sink pulls it down. After a column change, or after a
  dark pixel is followed by a bright one, `sf_out` is still moving at the end
  of a short step. Compare `--dwell 0` with `--dwell 1`, or look at `sf_out`
  in `waves.txt`.
* **`buf_out` clips.** `ip_sigproc` amplifies `sf_out − dummy` by about 10, so
  a large swing drives `buf_out` to a rail. The tool reports how many samples
  are within 0.2 V of a rail. Lower `--swing-v` to avoid it.
* **The photodiode keeps integrating while it is read.** A bright pixel's
  output drifts down during its own step.

The correlation with the scene that the tool prints is a quick plausibility
check, not a quality metric. The exposure skew alone lowers it.

## Size and run time

The crop is one channel: `--rows` up to 64, and `--cols` from 2 to 64 (column 1
resets the dummy pixel). Run time grows with the number of pixels times the
frame length:

| Crop | Dwell | Circuit time | Run time (one core) |
|---|---|---|---|
| 8 x 8 | 1 | 0.6 ms | about 15 s |
| 16 x 16 | 1 | 2.2 ms | about 2 min |
| 24 x 32 | 0 | 1.6 ms | about 4 min |

`--points-per-cycle` sets the largest time step (clock period / N, default
20). Going from 20 to 50 changed the sampled values by less than 1 mV.

## How it works

1. **Build the controller model.** `cis_cosim.v` wraps `cis_ctrl` with one
   channel (`COLS_PER_CH = N_COLS`) and a fixed port order. ngspice's
   `vlnggen` script compiles it with Verilator into
   `build/lib_<rows>x<cols>/cis_cosim.so`. The library is rebuilt when the RTL
   changes.
2. **Generate the netlist.** The script reads the cell netlists and adds a copy
   of the pixel with a photocurrent source across its photodiode. It then
   instantiates the crop, connects the digital model through
   `adc_bridge`/`dac_bridge` elements, and writes `array.cir`.
3. **Simulate.** It runs one ngspice transient simulation: reset, a `pix_rst`
   pulse, the exposure, then one complete frame.
4. **Read out.** For every clock cycle in which the strobe is high, it samples
   `sf_out` and `buf_out` just before the cycle ends. Sample `j` is pixel
   (row `j % rows`, column `j // rows`), the `cis_ctrl` scan order. The script
   checks that exactly `rows x cols` samples were taken.

ngspice can also co-simulate with Icarus Verilog (`ivlng`). That needs an
Icarus build with `libvvp`, which the project's Nix shell doesn't provide, so
this tool uses the Verilator path.

The script needs only the Python standard library. PNG input may be 8-bit or
16-bit gray/RGB(A) or 8-bit palette, non-interlaced. PGM input is also
accepted. Without `--image`, a built-in pattern is used: `--pattern disk`,
`gradient`, `checker` or `flat`.
