# Nocta

A homemade DJ effects box, inspired by the Pioneer RMX, that drives the effects of Serato DJ Pro over MIDI. It sits next to a Pioneer DDJ-1000SRT and runs entirely on a Raspberry Pi 5.

- 6 faders for effect depth
- 8 lit buttons: 6 FX ON, 2 LOOP
- 2 push encoders: loop size and FX beat count
- a 7-inch screen (display in progress)
- a 3D-printed PLA enclosure with a 1.6 mm 5052 aluminium top plate

The Pi sends MIDI to the Mac over the network (RTP-MIDI), so there is no USB cable to the computer.

## Repository layout

| Folder | Contents |
| --- | --- |
| `code/` | Controls script (`nocta_controls.py`), systemd service, install script |
| `hardware/impression-3d/` | v8 enclosure parts as STL |
| `hardware/impression-3d/outils/` | Assembly jigs (screen window, aluminium bending) and the PLA test copy of the top plate |
| `hardware/decoupe-alu/` | Top plate and side panels as DXF, ready for SendCutSend (5052, 1.6 mm) |
| `docs/` | Fader wiring diagram |

## Hardware

| Part | Qty | Role |
| --- | --- | --- |
| Raspberry Pi 5 | 1 | Brain, network MIDI, screen |
| MCP3008 | 1 | 10-bit SPI ADC, reads the faders |
| B10K linear fader | 6 | Effect depth |
| MCP23017 (module) | 1 | I2C expander (0x20): buttons on port A, LEDs on port B |
| ULN2803A | 1 | Switches the 12 V button LEDs |
| 19 mm LED push button | 8 | FX ON ×6, LOOP ×2 |
| EC11 push encoder | 2 | Loop size and FX beats |
| 7-inch HDMI touchscreen | 1 | Display |

Fasteners: M3 screws and M3 hex nuts (5.5 mm across flats, 2.4 mm thick), no heat-set inserts. Stock M2.5 for the Pi.

| Joint | Screw | Nut |
| --- | --- | --- |
| Side panels into the front piece (×6) | M3 × 10 countersunk | in the slot of each end rib, pushed in from below |
| Floor into the front piece (×3) | M3 × 10 countersunk | in the slot of each hook, pushed in from the back |
| Fader cradle (×6) | M3, length = cradle thickness + 5 mm at most | dropped into the hex pocket on top of the front piece, before the aluminium plate goes on |

## Wiring

![Fader wiring to the MCP3008 and the Pi](docs/cablage_faders_mcp3008.png)

Breadboard supplies: 3.3 V for the faders and chips, 12 V for the button LEDs (through the ULN2803A), 5 V on its own rail. All grounds are common. Nothing but 3.3 V ever touches a Pi pin.

| Part | Pi pins |
| --- | --- |
| MCP3008 (SPI0) | SCLK GPIO11, MISO GPIO9, MOSI GPIO10, CE0 GPIO8 |
| MCP23017 (I2C1) | SDA GPIO2, SCL GPIO3 |
| Left encoder | A GPIO5, B GPIO6, push GPIO13 |
| Right encoder | A GPIO25, B GPIO26, push GPIO27 |

Faders seen from below: pin 1 = wiper (to CH0 to CH5), pin 2 = +3.3 V, pin X = ground. A fader that reads upside down: swap its wires 1 and 2, or set `FADER_INVERT = True`.

## MIDI messages (channel 1)

| Control | Message |
| --- | --- |
| Faders FX1-1 to FX2-3 | CC 20 to 25 |
| FX ON buttons | Notes 36 to 41 |
| LOOP buttons deck 1 / 2 | Notes 42 / 43 |
| Left encoder: turn, push + turn, click | Notes 50-51, 52-53, 54 |
| Right encoder: turn, push + turn, click | Notes 60-61, 62-63, 64 |

Map them once in Serato's MIDI mapping.

## Install

On the Pi (Raspberry Pi OS 64-bit):

1. `sudo raspi-config`: enable SPI and I2C, then reboot.
2. Install [rtpmidid](https://github.com/davidmoreno/rtpmidid) (the .deb from the releases), then `sudo systemctl enable --now rtpmidid`.
3. In `code/`: `./install.sh`. It creates `~/nocta` with its venv and installs the `nocta` service.
4. Check: `i2cdetect -y 1` shows `20`, `aconnect -l` shows the Nocta port linked to rtpmidid.

On the Mac: Audio MIDI Setup, Network window, connect to the Pi.

## Printing

PLA, printed on a Bambu Lab X2D. The front piece (`Nocta_facade_v9_avant.stl`) prints standing on its end, like v8, with no supports.

- Under each 19 mm button (FX and LOOP) a 27 mm counterbore leaves 1.2 mm of plastic: the nut clamps the aluminium and that thin skin together, with thread to spare (M19 × 1, 9 mm of thread).
- The fader cradle screws into six 9 mm bosses. An M3 nut sits in a hex pocket on top of each boss, under the aluminium plate.
- `Nocta_entretoise_faders_2-5mm.stl` replaces the old shim: same 2.5 mm, round holes around the bosses. Print it flat.

![Front piece seen from below](docs/Nocta_facade_v9_dessous.png)

- `Nocta_renfort_boutons.stl` and `Nocta_renfort_loop_encodeurs.stl`: supports that sit on the floor and back up the two button rows from below, with 27 mm holes for the button nuts. Print plate down, legs up.
- `outils/Nocta_test_plaque_alu_1.6mm_PLA.stl`: a 1.6 mm PLA copy of the flat part of the aluminium top plate (same holes and slots, up to the screen), to check alignment before the metal arrives.

## License

[MIT](LICENSE)
