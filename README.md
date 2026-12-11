# Nocta

A homemade DJ effects box, inspired by the Pioneer RMX, that drives the effects of Serato DJ Pro over MIDI. It sits next to a Pioneer DDJ-1000SRT and runs entirely on a Raspberry Pi 5.

- 6 faders for effect depth
- 8 lit buttons: 6 FX ON, 2 LOOP
- 2 push encoders: loop size and FX beat count
- a 7-inch screen (display in progress)
- a 3D-printed PLA enclosure designed in Fusion 360, with a 1.6 mm 5052 aluminium top plate

The Pi sends MIDI to the Mac over the network (RTP-MIDI), so there is no USB cable to the computer.

## Repository layout

| Folder | Contents |
| --- | --- |
| `code/` | Controls script (`nocta_controls.py`), systemd service, install script |
| `hardware/impression-3d/` | Enclosure parts as STL, ready to slice |
| `hardware/impression-3d/outils/` | Assembly jigs (screen window, aluminium bending) and the PLA test copy of the top plate |
| `hardware/decoupe-alu/` | Top plate and side panels as DXF, ready for SendCutSend (5052, 1.6 mm) |
| `docs/` | Wiring diagram, renders and sections of the enclosure (`docs/3d/`) |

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
| Fader cradle (×6) | M2.5, from below into the 2.2 mm holes | optional, in the hex pocket on top of the front piece, before the aluminium plate goes on |
| Rear piece to front piece (×5) | M3 × 16 countersunk, from the top | under the ledge of the rear piece, with a washer |
| Screen tabs (×4) | M3 × 6 self-tapping into a 2.5 mm pilot hole | none |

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

## 3D design and printing

![Nocta enclosure, all printed parts assembled](docs/3d/nocta_assembly.png)

The whole enclosure was designed in **Fusion 360**: one parametric model holds the printed parts, the aluminium top plate and side panels, and the real components (faders, buttons, encoders, screen, Pi) in place, so every hole and pocket is placed against the part it receives. Each printed part is exported as an STL, sliced in Bambu Studio and printed in PLA on a Bambu Lab X2D.

### Workflow

![From Fusion 360 to the assembled box](docs/3d/nocta_workflow.png)

### The parts

![Exploded view of the enclosure](docs/3d/nocta_exploded.png)

The box is six printed parts held together by M3 screws and nuts, plus small accessories. The aluminium plate (1.6 mm 5052, cut by SendCutSend) lies on top and carries the controls.

![Every printed part](docs/3d/nocta_parts.png)

| Part | File | Size (mm) | Role |
| --- | --- | --- | --- |
| Front piece v10 | `Nocta_facade_v10_avant.stl` | 50 x 176 x 211 | Buttons, faders, fader pad, legs, nut traps |
| Rear piece | `Nocta_facade_v8_arriere.stl` | 112 x 155 x 211 | Sloped screen frame, rear ports |
| Floor v9 | `Nocta_fond_v9.stl` | 210 x 252 x 9 | Base for the Pi and the breadboards |
| Side panels (x2) | `Nocta_joue_gauche_v8.stl`, `Nocta_joue_droite_v8.stl` | 231 x 112 x 12 | Close the sides, under the aluminium cheeks |
| Screen bezel | `Nocta_facade_ecran.stl` | 170 x 109 x 6 | Holds the 7-inch glass |
| Screen tabs (x4) | `Nocta_pattes_ecran_x4.stl` | 26 x 12 x 3 each | Clamp the screen; M3 slot with 6 mm of adjustment |
| Rear cap | `Nocta_bouchon_arriere.stl` | 26 x 26 x 5 | Closes the cable hole |

### Print orientation and settings

![Print orientation on the plate](docs/3d/nocta_print_plate.png)

| Part | Orientation | Layer | Supports | Notes |
| --- | --- | --- | --- | --- |
| Front piece v10 | Standing on its end, 211 mm tall | 0.22 mm | Tree (slim), everywhere | Outer walls 100 mm/s, inner 150 mm/s; speed and acceleration drop from 80 mm up to 150 mm/s and 6000 mm/s² at the top so the tall part does not shake. About 6 h 40, 209 g |
| Rear piece | Standing upright | 0.20 mm | Tree | |
| Floor v9 | Flat | 0.24 mm | None | Fast profile |
| Side panels | On their edge, diagonal on the plate | 0.20 mm | As needed | Diagonal to fit the 231 mm length |
| Screen tabs, bezel, cap | Flat | 0.20 mm | None | |

### Details that make the assembly work

![Sections through the front piece](docs/3d/nocta_sections.png)

- **Button recess.** Under each 19 mm button (FX and LOOP) a 27 mm recess leaves only 1.2 mm of plastic, so the M19 x 1 nut clamps the aluminium and that skin with enough thread left.
- **Built-in fader pad.** The existing fader cradle bears directly on a pad moulded into the front piece, at the right height, with no separate spacer. M2.5 screws go up from the cradle into 2.2 mm holes; an optional M2.5 nut sits in a hex pocket on top, under the aluminium.
- **Legs.** Diamond-shaped legs under both button rows rest on the floor, so pressing a button never flexes the top. They replace the separate supports of v8 and v9.
- **Nut traps, no inserts.** Every joint uses an M3 nut slid into a printed hex pocket: side panels into the end ribs, floor into the hooks. No heat-set inserts.
- **Rear joint.** The 5 holes of the rear piece's ledge are drilled through at 3.4 mm; an M3 x 16 countersunk screw goes in from the top, with a nut and washer under the ledge, before the aluminium plate is laid.

![Front piece seen from below](docs/Nocta_facade_v10_dessous.png)

### Versions of the front piece

| Version | What changed |
| --- | --- |
| v8 | First complete box: heat-set inserts, separate supports under the buttons |
| v9 | Counterbores under the buttons, M3 nut pockets instead of inserts, separate fader spacer |
| v10 | Thinner skin under the buttons, fader pad built in (no spacer), legs instead of supports, nut traps for the rear joint |

### Tools

- `outils/Nocta_test_plaque_alu_1.6mm_PLA.stl`: a 1.6 mm PLA copy of the flat part of the aluminium top plate, to check alignment before the metal arrives.
- `outils/Nocta_gabarit_fenetre_ecran_PLA.stl`: the screen part of the plate in PLA, to test-fit the screen.
- `outils/Nocta_gabarit_pliage_alu.stl`: bending jig for the aluminium.

## License

[MIT](LICENSE)
