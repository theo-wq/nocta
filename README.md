# Nocta

A homemade DJ effects unit, inspired by the Pioneer RMX, that plays Serato DJ Pro's effects, loops and drum rolls from real faders and buttons. It sits next to a Pioneer DDJ-1000SRT, runs on a Raspberry Pi 5 and has its own 7-inch screen.

**Current version: V1 "Dusk" (complete, played live).** V2 is on the way, with custom-made PCBs, a knob front panel and a redesigned enclosure (see [Versions](#versions)).

![How Nocta talks to Serato](docs/diagrams/nocta_signal_chain.svg)

## What it does

![Control layout, deck 1 and deck 2](docs/diagrams/nocta_controls.svg)

Each half of the box drives one deck:

| Control | What it does |
| --- | --- |
| Encoder, turn | Loop size (halve / double) |
| Encoder, push + turn | Beat length of the deck's effects; the 3 FX LEDs blink while held |
| LOOP button | Starts and stops the loop; its LED blinks on the beat while the loop runs |
| FX1, FX2, FX3 buttons | Effect on / off; only the LED of that effect changes, and it follows Serato's real state |
| Faders FX1, FX2 | Effect depth |
| Fader ROLL | Beat-synced drum roll |

The screen shows, for each deck, the track, artist, BPM, key (Camelot), loop size, effect levels and roll, with the master tempo, beat and phrase in the middle.

## How it works

1. **The Pi reads the controls.** A Python service on the Raspberry Pi 5 reads the faders (MCP3008 over SPI), the buttons (MCP23017 over I2C) and the encoders (GPIO) about 500 times a second. Faders are oversampled, smoothed and calibrated end to end, so they give 128 stable steps with no jitter.
2. **It sends OSC to the Mac** over a direct Ethernet link.
3. **Open Stage Control turns OSC into MIDI.** A small custom module (`code/mac/nocta-module.js`) forwards each message to a virtual MIDI port that Serato listens to, on **channel 16**, so Nocta never collides with the DDJ-1000SRT.
4. **Serato answers.** Its MIDI output (effect and loop state) goes back through the module to the Pi, which lights the right LEDs.
5. **A tempo bridge keeps everything on the beat.** `code/mac/tempo_bridge.py` reads the DDJ in parallel with Serato, plus Serato's logs and metadata, to know which track plays on which deck, its BPM and key. It sends tempo and beat to the Pi (the LOOP LED blinks in time) and track info to the screen.

The physical wiring order does not have to match the logical order: a JSON map, written once by a calibration tool, tells the Pi which fader, button and LED is which. Nothing needs rewiring.

## Repository layout

| Folder | Contents |
| --- | --- |
| `code/` | Raspberry Pi side: `nocta.py` (the service), `nocta_live.py` (live monitor and wiring calibration), `nocta_test.py` (component-by-component tests), `nocta_map.json` (wiring map), install script and systemd service |
| `code/mac/` | Mac side: Open Stage Control module, tempo bridge, launcher |
| `hardware/impression-3d/` | Enclosure parts as STL, ready to slice |
| `hardware/impression-3d/outils/` | Assembly jigs (screen window, aluminium bending) and the PLA test copy of the top plate |
| `hardware/decoupe-alu/` | Top plate and side panels as DXF, ready for SendCutSend (5052, 1.6 mm) |
| `docs/` | Diagrams, wiring, renders and sections of the enclosure |

## Hardware

![Hardware blocks around the Raspberry Pi 5](docs/diagrams/nocta_hardware.svg)

| Part | Qty | Role |
| --- | --- | --- |
| Raspberry Pi 5 | 1 | Brain: reads the controls, drives the LEDs and the screen |
| MCP3008 | 1 | 10-bit SPI ADC, reads the faders |
| B10K linear fader | 6 | FX1 and FX2 depth, drum roll (×2 decks) |
| MCP23017 (module) | 1 | I2C expander (0x20): buttons on port A, LEDs on port B |
| ULN2803A | 1 | Switches the 12 V button LEDs |
| 19 mm LED push button | 8 | FX ON ×6, LOOP ×2 |
| EC11 push encoder | 2 | Loop size and FX beats |
| 7-inch HDMI touchscreen | 1 | Live deck info |

Fasteners: M3 screws and M3 hex nuts (5.5 mm across flats, 2.4 mm thick), no heat-set inserts. Stock M2.5 for the Pi.

| Joint | Screw | Nut |
| --- | --- | --- |
| Side panels into the front piece (×6) | M3 × 10 countersunk | in the slot of each end rib, pushed in from below |
| Floor into the front piece (×3) | M3 × 10 countersunk | in the slot of each hook, pushed in from the back |
| Fader cradle (×6) | M2.5, from below into the 2.2 mm holes | optional, in the hex pocket on top of the front piece, before the aluminium plate goes on |
| Rear piece to front piece (×5) | M3 × 16 countersunk, from the top | under the ledge of the rear piece, with a washer |
| Screen tabs (×4) | M3 × 6 self-tapping into a 2.5 mm pilot hole | none |

## Wiring

![Fader wiring to the MCP3008 and the Pi](docs/wiring_faders.svg)

Supplies: 3.3 V for the faders and chips, 12 V for the button LEDs (through the ULN2803A), 5 V on its own rail. All grounds are common. Nothing but 3.3 V ever touches a Pi pin.

| Part | Pi pins |
| --- | --- |
| MCP3008 (SPI0) | SCLK GPIO11, MISO GPIO9, MOSI GPIO10, CE0 GPIO8 |
| MCP23017 (I2C1) | SDA GPIO2, SCL GPIO3 |
| Left encoder | A GPIO5, B GPIO6, push GPIO13 |
| Right encoder | A GPIO25, B GPIO26, push GPIO27 |

Faders seen from below: pin 1 = wiper (to CH0 to CH5), pin 2 = +3.3 V, pin X = ground. A fader that reads upside down is fixed in the wiring map, not with a soldering iron.

> **V1 note.** In this first version everything is wired on a breadboard: it was the fastest way to test, swap and fix parts while the design was moving. V2 replaces the breadboard with PCBs I designed and had manufactured, so every control plugs in with a connector and the wiring becomes clean and solid.

![From breadboard wiring in V1 to custom PCBs in V2](docs/diagrams/nocta_breadboard_to_pcb.svg)

## MIDI

Everything Nocta sends is on **MIDI channel 16**. The DDJ-1000SRT uses only one note on that channel, which Nocta leaves alone, so the two controllers never trigger each other. The mapping is loaded once in Serato as a MIDI preset (Setup > MIDI).

## Install

On the Pi (Raspberry Pi OS 64-bit):

1. `sudo raspi-config`: enable SPI and I2C, then reboot.
2. In `code/`: `./install.sh`. It creates `~/nocta` with its venv and installs the `nocta` service, which starts at boot.
3. Check: `i2cdetect -y 1` shows `20`, and `systemctl is-active nocta` says `active`.
4. If a fader, button or LED is in the wrong place: `~/nocta/venv/bin/python ~/nocta/nocta_live.py`, then `m` to record the real wiring. No rewiring needed.

On the Mac:

1. Install Open Stage Control.
2. Run `code/mac/start_nocta.command`: it starts Open Stage Control in the background with the Nocta module and a virtual MIDI port, and restarts it at every login.
3. Start the tempo bridge: `python3 code/mac/tempo_bridge.py`.
4. In Serato, load the Nocta MIDI preset.

The Pi and the Mac talk over a direct Ethernet cable (Pi at 10.0.0.2).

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

## Versions

![Prototypes, V1 Dusk, V2](docs/diagrams/nocta_roadmap.svg)

| Version | Status | What it is |
| --- | --- | --- |
| Prototypes | Done | Front piece v8 to v10: inserts replaced by nut traps, built-in fader pad, legs under the buttons |
| **V1 "Dusk"** | **Complete, played live** | Pi 5 + Mac bridge, beat-synced LEDs and drum rolls, live screen, breadboard wiring |
| V2 | In progress | Custom-made PCBs instead of the breadboard, a knob front panel, a redesigned enclosure |

## License

[MIT](LICENSE)
