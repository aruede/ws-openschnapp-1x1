# cis_ctrl: readout controller for the Openschnapp pixel array

`cis_ctrl` is the digital block that drives the Openschnapp CMOS image sensor
(CIS) pixel array. It scans the array pixel by pixel. For each pixel it selects
one row and one column, so the pixel's voltage appears on an analog output pad
where an ADC on the board can sample it. It also passes a global pixel reset from
a pad to every column of the array.

It does **not** digitize anything. The pixel values leave the chip as analog
voltages. `cis_ctrl` only decides which pixel is connected to the outputs, and
when.

## At a glance

| | |
|---|---|
| Array size | 192 rows x 256 columns |
| Parallel outputs | 8 channels of 32 columns each, read at the same time |
| Scan order | column by column: all 192 rows of column 0, then column 1, ... (in all 8 channels at once) |
| Steps per frame | 32 x (1 + 192) = 6176 (one idle step at the start of each column) |
| Step length | 1, 4, 16 or 64 clock cycles, set by `dwell_sel` |
| Clock | 1 MHz nominal (`CLOCK_PERIOD` in `librelane/config.yaml`) |
| Reset | `rst_n` pad, active low, asynchronous |
| Outputs to the array | 192 row selects, 256 column selects, 256 column resets, all active high |
| Status to the board | `strobe`: high in the last clock cycle of every pixel step, the moment to sample |

## How the array is read

The array is split into 8 channels of 32 neighbouring columns. Each channel has
its own analog output. The controller uses the same column index in all 8
channels at the same time, so one step reads 8 pixels in parallel: column `c` of
every channel, that is physical columns `c`, `32+c`, `64+c`, ... `224+c`.

```
            channel 0          channel 1                channel 7
          cols 0..31         cols 32..63             cols 224..255
row 0    [ . . . . . ]      [ . . . . . ]    ...    [ . . . . . ]
row 1    [ . . . . . ]      [ . . . . . ]           [ . . . . . ]
 ...
row 191  [ . . . . . ]      [ . . . . . ]           [ . . . . . ]
              |                  |                        |
           sf_out[0]          sf_out[1]               sf_out[7]   -> analog pads
           buf_out[0]         buf_out[1]              buf_out[7]
```

One frame looks like this (`D` = clock cycles per step):

```
step        | idle | row 0 | row 1 | ... | row 191 | idle | row 0 | ... | row 191 |
column      |<------------- column 0 ------------->|<-- column 1 ...  column 31 ->|
            |<-D-->|
strobe    __________/‾\_____/‾\_ ... ______/‾\______________/‾\_ ... ______/‾\____
                    |<1>|  (last cycle of each row step; none in idle steps)
```

* The **idle step** (no row selected) at the start of each column gives the
  column line time to settle after the column switch changes. Without it, the
  first pixel of each column would be read while the bus is still recovering
  from the switch.
* Exactly one row and one column index are selected during every other step.
  Each select line comes straight from a flip-flop, so the select lines do not
  glitch.
* Outside a frame, no row and no column is selected, and `strobe` is low.

### The sample strobe

`strobe` goes high for the **last clock cycle of every row step** and is low in
idle steps and outside a frame. It comes straight from a flip-flop, so it does
not glitch.

* At `dwell_sel` 1 to 3 it is a one-cycle pulse per pixel. Its rising edge comes
  `D - 1` cycles after the row was selected, so the pixel has had as much
  time to settle as the step allows. Use the rising edge to trigger the ADC.
  The row changes at the end of that cycle, when `strobe` falls.
* At `dwell_sel` 0 a step is one cycle, so `strobe` stays high for all 192
  rows of a column and drops for one cycle in each idle step. Treat it as a
  "pixel valid" signal that the board reads on every clock: each clock cycle
  in which `strobe` is high carries one pixel.

### Frame time

`frame cycles = 32 x 193 x 4^dwell_sel = 6176 x 4^dwell_sel`

| `dwell_sel` | cycles per step | frame time at 1 MHz | max frame rate |
|---|---|---|---|
| 0 | 1 | 6.18 ms | 162 fps |
| 1 | 4 | 24.7 ms | 40 fps |
| 2 | 16 | 98.8 ms | 10 fps |
| 3 | 64 | 395 ms | 2.5 fps |

The frame time scales with the clock, so the board can also change the frame
rate by changing the clock frequency.

## Chip pins

These are the connections in `src/chip_core.sv`:

| Pad | Signal | Direction | Function |
|---|---|---|---|
| `clk` | `clk_i` | in | System clock. Every step is a whole number of cycles of it. |
| `rst_n` | `rst_i` (inverted) | in | Active-low reset. Stops a running frame immediately. |
| `input[0]` | `pix_rst_i` | in | Pixel reset, active high. Passed to all 256 column resets. |
| `input[1]` | – | in | Unused. |
| `input[2]` | `frame_start_i` | in | A rising edge starts one frame. |
| `input[4:3]` | `dwell_sel_i` | in | Step length: 4^`dwell_sel` clock cycles. |
| `bidir[0]` | `strobe_o` | out | Sample strobe: high in the last cycle of every row step. |
| `analog[2*ch]` | `sf_out[ch]` | analog | Raw pixel output (source follower) of channel `ch`. |
| `analog[2*ch+1]` | `buf_out[ch]` | analog | Amplified output of channel `ch` (pixel minus dummy pixel). |

The analog outputs come from the pixel array, not from `cis_ctrl`. They are
listed here because the board needs them to read a frame.

## Using it from the board

### Start-up

1. Hold `rst_n` low for at least one clock cycle while the clock runs, then
   release it. The block becomes active 4 clock cycles later.
2. Set `dwell_sel` to the step length you want.

### Taking an image

1. **Reset the pixels.** Raise `pix_rst` and keep it high long enough for the
   pixels to reset, then lower it. Exposure starts when `pix_rst` falls. The
   pulse width is set entirely by the board; `cis_ctrl` does not time it.
2. **Wait** for the exposure time you want.
3. **Start the readout.** Make a rising edge on `frame_start`. Keep
   `dwell_sel` stable from a few clock cycles before this edge until the frame
   ends.
4. **Sample.** The frame starts 2 to 3 clock cycles after the edge. Sample
   the analog outputs once for every clock cycle in which `strobe` is high
   (see [The sample strobe](#the-sample-strobe)). Count these samples from 0
   since the `frame_start` edge. Sample `j` is:
   * `col = j / 192` (integer division), `row = j % 192`;
   * channel `ch` carries the pixel at physical column `ch*32 + col`.
5. **End.** The frame ends after 32 x 192 = 6144 samples, 6176 x `D` cycles
   after it started. Nothing is selected after that, and `strobe` stays low.

To capture the next frame, bring `frame_start` low for at least 2 clock cycles
and raise it again.

### Rules and behaviour

* `frame_start` is **edge triggered**. Holding it high does not repeat frames,
  and a rising edge during a frame is ignored (not stored). The input is
  synchronized internally, so it can be driven without regard to the clock.
* If `frame_start` is already high when reset is released, no frame starts. A
  new rising edge is needed.
* `dwell_sel` is read once, when a frame starts. Changing it during a frame has
  no effect until the next frame.
* `rst_n` low stops a frame at once: `strobe` and all selects go low without
  waiting for a clock edge. The next frame starts from the beginning.
* If the board sees fewer than 6144 samples, the frame was cut short, either by
  `rst_n` or by the illegal-state recovery (see
  [Limitations](#limitations)). Use a timeout of 6176 x `D` cycles to detect it.
* `pix_rst` is **not** synchronized to the clock and is not tied to the scan.
  It goes through buffers only, so its effect on the array does not depend on
  the clock. Raising it during a frame resets the pixels while they are being
  read.
* Stopping the clock between edges is allowed: the design is fully static, so
  it holds its state.

## Inside the block

```
              +----------------------------------------------------------+
 rst_i ------>| reset sync (4 FF)                                        |
              |      |                                                   |
              |      v                                                   |
              | +-----------------------------+                          |
frame_start ->| | sequencer                   |  row_sel (192) --[buf]---|--> row_sel_o
              | |  2-FF sync + edge detect    |                          |
              | |  one-hot row counter (193)  |  col_ch_sel (32) -[buf]--|-+ (x8 fan-out)
              | |  one-hot column counter (32)|                          | +-[buf]--> col_sel_o (256)
dwell_sel --->| |  +-------------------------+|                          |
              | |  | dwell_tick: prescaler   ||  strobe -----------------|--> strobe_o
              | |  | 1/4/16/64 cycles a step ||  busy -------------------|--> busy_o (no pad)
              | |  +-------------------------+|                          |
              | +-----------------------------+                          |
              |                                                          |
 pix_rst_i -->| [buf] -> 8 x [buf] -> 32 x [buf] -> 256 x [buf] ---------|--> pix_rst_o (256)
              +----------------------------------------------------------+
```

| File | Purpose |
|---|---|
| `cis_ctrl.sv` | Top level: reset synchronizer, sequencer instance, output buffer trees. |
| `sequencer.sv` | Frame scan state machine: `frame_start` synchronizer and edge detector, one-hot row and column registers, `strobe`, `busy`, illegal-state recovery. |
| `dwell_tick.sv` | Prescaler: a one-cycle pulse that advances the sequencer every 4^`dwell_sel` cycles. Synchronizes `dwell_sel` and holds it for the whole frame. |
| `cis_outbuf.sv` | Output driver: a `buff_4` followed by a `buff_16` from the `gf180mcu_as_sc_mcu7t3v3` library, instantiated directly so synthesis keeps them. |

Design choices:

* **One-hot registers instead of binary counters and decoders.** Every select
  line is driven straight from its own flip-flop, so the select lines cannot
  glitch while the counter changes. The cost is about 225 flip-flops, which
  is small compared with the array.
* **Hard-instantiated output drivers.** The row, column and reset lines are long
  wires across the array. Each one has its own two-stage driver, which is
  instantiated directly rather than left to synthesis. `pix_rst` and the column
  selects use buffer trees, so no driver has more than 8 loads.
* **Synchronizers.** `rst_i` is asserted asynchronously and released
  synchronously (4 flip-flops). `frame_start_i` and `dwell_sel_i` pass through
  2-flip-flop synchronizers. `dwell_sel_i` is synchronized bit by bit. That is
  safe only because the value is held for the whole frame and must be stable
  before the frame starts.

### Parameters

| Parameter | Default | Meaning |
|---|---|---|
| `N_ROWS` | 192 | Rows in the array. |
| `N_COLS` | 256 | Columns in the array. |
| `COLS_PER_CH` | 32 | Columns per output channel. `N_COLS` must be a multiple of it; otherwise elaboration fails. |

Frame length in steps is `COLS_PER_CH x (N_ROWS + 1)`.

## Limitations

These are the known limitations of the current version.

* **No frame or line marker on a pad.** `busy` is not connected to a pad any
  more. The board tells pixels apart only by counting `strobe` samples from
  its own `frame_start` edge. The idle step at each column start shows up as a
  gap in `strobe`, but there is no explicit marker for the frame start.
* **The strobe is a single fixed cycle.** At `dwell_sel` 0 it gives no
  settling time and no edge between pixels. The board has to sample on the
  clock instead.
* **Rows switch on the same clock edge.** When the scan moves from row `r` to
  row `r+1`, one row turns off as the next turns on. Small delay differences
  can leave both briefly connected to the column line. Sample late in the step.
  There is an idle step between columns but not between rows.
* **Fixed step timing.** Steps can only be 1, 4, 16 or 64 cycles. There are no
  separate settle and sample phases, and no programmable gap between rows.
* **Pixel reset is global and controlled by the board.** All 256 columns reset
  together, so each row gets a different exposure time: the last pixel of a
  frame is exposed one frame time longer than the first. The reset pulse
  width depends on board timing.
* **No continuous mode.** Each frame needs its own rising edge on
  `frame_start`.
* **Full frame only.** There is no region of interest, single-pixel hold or
  other debug mode.
* **A corrupted counter ends the frame early.** If a disturbance (for example
  a supply glitch) clears the row or column register during a frame, the
  sequencer ends the frame on the next clock edge instead of hanging. The
  board sees fewer than 6144 samples and must start a new frame. If a
  disturbance sets extra bits, the wrong pixels are selected until those bits
  shift out, within one frame. Nothing flags this case.
* **No configuration interface.** All settings come from pads.

## Verification

| Command | What it does |
|---|---|
| `make lint-cis-ctrl` | Verilator lint with `-Wall`. Waivers, each with a reason, are in `lint/cis_ctrl.vlt`. |
| `make sim-cis-ctrl` | cocotb unit tests in `cocotb/cis_ctrl_tb.py`, run on a small array (16 x 32, 8 columns per channel) and on the full 192 x 256 array. |

The unit tests check:
* the full scan order and frame length at every dwell setting the time budget
  allows;
* that a frame restarts correctly;
* that `dwell_sel` is latched at frame start;
* that a rising edge on `frame_start` during a frame is ignored;
* that reset stops a frame immediately;
* `strobe`, cycle by cycle, over a whole frame at every dwell setting the time
  budget allows;
* that a cleared row or column register ends the frame, and the next frame
  starts normally;
* the reset synchronizer;
* `pix_rst` fan-out.

`cocotb/chip_top_tb.py` (`make sim`, `make sim-gl`) checks the block inside the
whole chip.

Run all commands from the repository root inside the project's Nix shell.

## AI Disclaimer

Cis_ctrl is an AI-assisted development (Claude Code Opus 5.5 and Sonnet 4.5).
