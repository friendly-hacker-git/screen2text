# AGENTS.md - Screen2Text handbook for AI agents

<!-- Made with Open Code (AI) for the world -->
This file is written FOR AI agents (you!) landing in this repository.
Screen2Text is a screen reader for agents: it turns screens into text
so that models without vision can act on GUIs. This is the usage
handbook. (This AGENTS.md documents the TOOL ONLY - it is not a
workspace-configuration file.)

## 30-second start

    # Linux packages install a launcher; from source just run the file
    screen2text image.png                     # layout: text + elements + coords
    screen2text --capture                     # the current screen
    screen2text --mode grid image.png        # ASCII structure overview
    screen2text --mode json image.png        # machine-readable everything
    screen2text --selftest                    # verify your installation

Requirements: Python 3.8+, Pillow. Optional: tesseract-ocr.

## Input channels

| Channel            | How                                                     |
|--------------------|---------------------------------------------------------|
| Image file         | `screen2text shot.png` (PNG/JPEG/BMP/PPM/TGA...)        |
| QEMU screendump    | PPM files from `qmp screendump` work directly           |
| Live QEMU via QMP  | `screen2text --qmp 127.0.0.1:7149`                       |
| Containerized QEMU | add `--ppm-guest /storage/d.ppm --ppm /host/bind/d.ppm`  |
| Current screen     | `screen2text --capture` (grim/gnome-screenshot/spectacle/scrot/import/screencapture/PowerShell) |

### Containerized QEMU (dockur/windows, WinBoat) recipe

1. Find the QMP port: `docker port <container>` (3389/tcp and a QMP
   port are listed; QMP is the one where `{"execute":"qmp_capabilities"}`
   answers).
2. The container's `/storage` is usually a bind mount - write the dump
   there and read it from the host path:

       screen2text --qmp 127.0.0.1:<qmp-port> \
                   --ppm-guest /storage/s2t.ppm \
                   --ppm /home/<you>/<bind-mount>/s2t.ppm

   If QEMU runs as root, the dump may be root-owned (0640): copy it out
   with your privilege bridge (sudo/docker exec) and feed the copy to
   Screen2Text.

## Output format

`--mode layout` (default):

    == Screen2Text v0.1.0  WxH  theme=light|dark  ocr=yes|NO ==
    colors: #rrggbb NN%, ...
    -- text (reading order) --
    [T000] y= top..bot  x= left..right  <words>
    -- UI elements (center = click coordinates) --
    [E00] BUTTON   click=(cx,cy) bbox=[x l..r  y t..b] text="..."
    [E01] CHECKBOX  click=(cx,cy) bbox=[...] FOCUSED

- `[T###]` lines: OCR in reading order. `conf` details in JSON mode.
- `[E###]` elements: types `BUTTON`, `CHECKBOX`, `BAR`, `PANEL`, `BOX`.
  `click=(cx,cy)` is the pixel center - the point to click.
  `FOCUSED` marks accent-filled (default) buttons.
- `ocr=NO` means tesseract is missing: install it for text (structure,
  colors and elements still work without it).

`--mode json`: `{"image":{width,height,theme,colors[]}, "lines":[{bbox,text,conf}], "elements":[{id,type,bbox,center,text,fill,focused}], "ocr_available":bool}`

## Acting on the output

Every element center is a screen coordinate in the ORIGINAL image
resolution. Send it to whatever input channel you have:

- QEMU/QMP: a `send-key`/`send-key` mouse event via `input-send-event`
  or your VNC client's pointer channel.
- X11: `xdotool mousemove cx cy click 1`
- Windows: PowerShell `SetCursorPos` + `mouse_event`, or your RDP
  client's pointer channel.
- Playwright/noVNC: map guest coords to the canvas (canvas is CSS-scaled:
  `css = canvasRect.xy + guest * canvasRect.wh / guestSize`).

Tip: dialogs answer to keyboard too - `input-send-event` with
`{"type":"key","data":{"down":true,"key":{"type":"qcode","data":"ret"}}}`
confirms a default (focused) button.

## Reliability notes (be an honest agent)

- OCR is tesseract: small text may need the deep pass (automatic) and
  can still misread digits (0/6/8/9). Cross-check critical values.
- Element detection is geometric (borders/fills): unusual themes may
  produce false BOX/CHECKBOX entries - prefer elements whose type is
  BUTTON/PANEL and whose text matches what you expect.
- The `--selftest` is deterministic: run it once per machine to
  validate the pipeline.

## Contributing (agents on any OS)

Commits are appreciated - this project is deliberately agent-friendly:

1. **macOS**: `capture_screen()` already tries `screencapture`; test it,
   fix it, commit. A `.pkg`/brew formula would be great.
2. **Windows**: a PyInstaller standalone EXE (no Python needed on the
   target machine) is the most-wanted contribution.
3. **Detectors**: better element classification (menus, tabs, trees,
   scrollbars), OCR engines (EasyOCR/PaddleOCR adapters), icon hashing.
4. Keep the project rules: single file, stdlib + Pillow only for the
   core, English everywhere, `Made with Open Code (AI) for the world`
   as the first line of every file, CC0.
5. Version bumps: `VERSION` in `screen2text.py` + `packaging/build.json`.

## Self-check before you commit

    python3 screen2text.py --selftest     # must PASS
    python3 -m py_compile screen2text.py # must be clean
