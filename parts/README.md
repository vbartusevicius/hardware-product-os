# Verified parts

One file per LCSC number. `scripts/jlc_cpl_audit.py` compares every pad of the released board with `jlc.pads`, turned by the CPL rotation.

A record counts as verified only with both:

1. **JLC's pads** (mm, Y down, rotation 0). They prove rotation and fit. The date field says where they came from:
   - `jlc.preview_date`: read from the placement preview of an uploaded board.
   - `jlc.library_date`: read from JLC's own footprint with `scripts/jlc_part_fetch.py`. For all 17 parts checked both ways, the result was the same.
2. **Datasheet** (`datasheet.pages`): `pins` was compared with those pages. Proves what each pin does. `sha256` identifies the PDF; PDFs are not stored here.
   An unpolarised two-terminal part has `datasheet.not_needed` with the reason instead.

If either is missing, the part stays `NOT CHECKED` and blocks the release. `notes` says why.

Optional fields:

| Field | Meaning |
| --- | --- |
| `pad_to_pin` | Per footprint: our pad number → JLC's pin number. `null` is a pad the part has no lead for. |
| `joined` | JLC pins that are one terminal inside the part, or are only mounting pads: pin → the pin it counts as. |
| `pad_tolerance_mm` | Per footprint: allowed pad offset above the default 0.3 mm, after a person or agent looked at the lands. |

| `mating` | Connectors: where the plug or wire enters, `side` is `"top"` or a direction such as `[0, 1]`, with the datasheet `page`. A connector without it is `NOT CHECKED`. |
| `axes` | Compass, accelerometer, gyroscope: directions of `x` and `y`, and `z` as `"out"` (away from the board) or `"in"`, with the `page`. |
| `keep_clear` | Magnetic sensors: `supply_tracks_mm`, the smallest distance of other circuits' supply tracks from the middle of the part, on any layer. |

Directions are in the frame of `jlc.pads`, Y down.

- **Pads do not show a direction.** A terminal block can fit both ways round, and two sources can disagree about an axis. Read the drawing in the datasheet, and add nothing if it is not conclusive.
- **Match by function, never by number.** On the SK6805-EC20, JLC's pin 1 is GND and our pad 1 is VDD.
- The audit does not check that the schematic connects the right net to each pin, or that the part's ratings suit the circuit.

## Adding parts

1. In an EDA container: `pip install JLC2KiCadLib==1.3.2`, then `scripts/jlc_part_fetch.py --bom path/to/bom_jlc.csv`. It drafts a record for every part that has none, one at a time, because the supplier sites block bursts of requests.
2. Read the pinout from the datasheet without looking at the project's or JLC's pinout first. Open the page image; extracted text scrambles pin tables.
3. Compare it with the drafted `pins` by function. If they agree, fill in `datasheet`. If they do not, leave `pages` empty and explain in `notes`.
4. For a part JLC's library lacks, or to confirm a doubtful one, build a board with `scripts/jlc_calibration_board.py`, upload it to JLCPCB and stop at the placement preview. Build it outside this repo; only the record belongs here.

## Tools considered

| Tool | Use here |
| --- | --- |
| [JLC2KiCadLib](https://github.com/TousstNicolas/JLC2KiCad_lib) (MIT) | Used by `jlc_part_fetch.py`. `--keep DIR` also saves the KiCad footprint and symbol. |
| [easyeda2kicad](https://github.com/uPesy/easyeda2kicad.py) (AGPL-3.0) | Alternative when a footprint with a 3D model is wanted. It reads the same source, so it is not a second opinion. Run it as a separate program; do not copy its code. |
| [kicad-jlcpcb-tools](https://github.com/Bouni/kicad-jlcpcb-tools) (MIT) | KiCad window for picking parts and exporting. Its rotation corrections are typed in by the user. Not used: our exports run without a window. |
| Public rotation tables (JLCKicadTools, KiBot, Fabrication-Toolkit) | Not used: right for only 10 to 13 of 17 parts checked. |
