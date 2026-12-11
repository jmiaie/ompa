#!/usr/bin/env python3
"""Record the README quick start and render it as a GIF plus an asciicast v2 file.

Usage (from the repo root, with the package installed so its CLI is on PATH):

    python docs/assets/make_demo.py

Needs: Pillow and a monospace TrueType font (DejaVu Sans Mono by default; set DEMO_FONT to use
another). No network, no LLM calls, no recording service. The commands are run for real in a temporary
directory and every output line in the recording is what they printed; only the typing is simulated.
The same script serves the Locus and OMPA repos and picks its steps from pyproject.toml.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
_name = re.search(r'^name\s*=\s*"([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)
REPO = "locus" if _name.startswith("locus") else "ompa"

COLS, ROWS = 100, (26 if REPO == "locus" else 17)
FONT_SIZE = 15
PAD, BAR = 14, 30
BG, FG, DIM, GREEN, BAR_BG = "#0d1117", "#e6edf3", "#9198a1", "#3fb950", "#161b22"
TYPE_MS, PASTE_MS, LINE_MS, AFTER_CMD_MS, AFTER_OUT_MS, END_MS = 28, 8, 25, 350, 1100, 6000
FONTS = [
    os.environ.get("DEMO_FONT", ""),
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "C:/Windows/Fonts/consola.ttf",
]

NOTES = [
    ("auth", "# Auth\\n\\nJWT tokens are validated on every request by the gateway.\\n"),
    ("billing", "# Billing\\n\\nInvoices are sent on the first of the month.\\n"),
    ("deploy", "# Deploy\\n\\nProduction deploys require a green CI run.\\n"),
]
QUERY = "how are JWT tokens validated?"


class Shell:
    """Runs each command with bash in a temp directory and remembers the working directory."""

    def __init__(self, root: Path):
        self.root, self.cwd = root, root
        self.env = {**os.environ, "COLUMNS": str(COLS), "LINES": str(ROWS), "NO_COLOR": "1", "TERM": "dumb"}

    def run(self, cmd: str) -> str:
        marker = self.root / ".pwd"
        script = f'{cmd}\nstatus=$?\nprintf "%s" "$PWD" > "{marker}"\nexit $status'
        proc = subprocess.run(["bash", "-c", script], cwd=self.cwd, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.cwd = Path(marker.read_text(encoding="utf-8"))
        if proc.returncode != 0:
            sys.exit(f"demo command failed ({proc.returncode}): {cmd}\n{proc.stdout}")
        return proc.stdout.replace(str(self.root), "~")


def locus_steps(sh: Shell) -> list[tuple[str, str, bool]]:
    """(command, output, pasted) for the Locus quick start."""
    steps = [("mkdir notes", sh.run("mkdir notes"), False)]
    for stem, body in NOTES:
        cmd = f"printf '{body}' > notes/{stem}.md"
        steps.append((cmd, sh.run(cmd), True))
    for cmd in ("locus index ./notes", f'locus retrieve "{QUERY}"'):
        steps.append((cmd, sh.run(cmd), False))
    chunk_id = json.loads(sh.run(f'locus retrieve "{QUERY}" --raw'))[0]["chunk_id"]
    cmd = f'locus explain {chunk_id} --query "{QUERY}" | grep narrative'
    steps.append((cmd, sh.run(cmd), False))
    return steps


OMPA_PYTHON = """python -c "
from ompa import Ompa
ao = Ompa(vault_path='.')
ao.write(content='We decided to use Postgres for sessions.',
         file_path='work/decisions/postgres.md', date='2026-11-02')
for r in ao.search('Postgres sessions'):
    print(r.path, r.match_type, 'line', r.citation['line_start'])
\""""


def ompa_steps(sh: Shell) -> list[tuple[str, str, bool]]:
    """(command, output, pasted) for the OMPA quick start."""
    init = "mkdir my-vault && cd my-vault && ompa init"
    return [(init, sh.run(init), False), (OMPA_PYTHON, sh.run(OMPA_PYTHON), True)]


def events(steps: list[tuple[str, str, bool]]) -> list[tuple[float, str]]:
    """Asciicast output events: a green prompt, the typed command (with `>` on continuation lines), then its real output."""
    out, t = [], 0.4
    prompt = "\x1b[32m$\x1b[0m "
    for cmd, output, pasted in steps:
        out.append((t, prompt))
        for ch in cmd:
            t += (PASTE_MS if pasted else TYPE_MS) / 1000
            out.append((t, "\r\n\x1b[2m>\x1b[0m " if ch == "\n" else ch))
        t += AFTER_CMD_MS / 1000
        out.append((t, "\r\n"))
        for line in output.rstrip("\n").split("\n") if output.strip() else []:
            t += LINE_MS / 1000
            out.append((t, line + "\r\n"))
        t += (AFTER_OUT_MS if output.strip() else 250) / 1000
    out.append((t, prompt))
    return out


def write_cast(path: Path, evs: list[tuple[float, str]], title: str) -> None:
    header = {"version": 2, "width": COLS, "height": ROWS, "duration": round(evs[-1][0] + END_MS / 1000, 3),
              "title": title, "env": {"TERM": "xterm-256color", "SHELL": "/bin/bash"}}
    lines = [json.dumps(header)] + [json.dumps([round(t, 3), "o", data]) for t, data in evs]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class Screen:
    """Just enough of a terminal: text, CR/LF, wrapping, scrolling and the green, dim and reset colour codes."""

    def __init__(self) -> None:
        self.rows = [[(" ", FG)] * COLS for _ in range(ROWS)]
        self.r = self.c = 0
        self.color = FG

    def _newline(self) -> None:
        self.r += 1
        if self.r >= ROWS:
            self.rows.pop(0)
            self.rows.append([(" ", FG)] * COLS)
            self.r = ROWS - 1

    def feed(self, data: str) -> None:
        for part in re.split(r"(\x1b\[[0-9;]*m)", data):
            if part.startswith("\x1b["):
                self.color = {"\x1b[32m": GREEN, "\x1b[2m": DIM}.get(part, FG)
                continue
            for ch in part:
                if ch == "\r":
                    self.c = 0
                elif ch == "\n":
                    self._newline()
                else:
                    if self.c >= COLS:
                        self.c = 0
                        self._newline()
                    self.rows[self.r][self.c] = (ch, self.color)
                    self.c += 1


DOTS = ("#ff5f56", "#ffbd2e", "#27c93f")


def _palette() -> Image.Image:
    """One fixed palette for every frame: each colour pair that meets on screen, with anti-aliasing steps."""
    def rgb(h: str) -> tuple[int, int, int]:
        return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))

    pairs = [(BG, FG), (BG, GREEN), (BG, DIM), (BAR_BG, DIM)] + [(BAR_BG, d) for d in DOTS]
    colours: list[int] = []
    for a, b in pairs:
        for step in range(8):
            colours += [round(x + (y - x) * step / 7) for x, y in zip(rgb(a), rgb(b))]
    pal = Image.new("P", (1, 1))
    pal.putpalette(colours + colours[:3] * (256 - len(colours) // 3))
    return pal


def render(path: Path, evs: list[tuple[float, str]], title: str) -> None:
    font_path = next((f for f in FONTS if f and Path(f).exists()), None)
    if font_path is None:
        sys.exit("No monospace font found; set DEMO_FONT to a .ttf file.")
    font = ImageFont.truetype(font_path, FONT_SIZE)
    cw, ch = round(font.getlength("M")), round(FONT_SIZE * 1.4)
    size = (COLS * cw + 2 * PAD, ROWS * ch + 2 * PAD + BAR)
    palette = _palette()

    def draw(screen: Screen) -> Image.Image:
        img = Image.new("RGB", size, BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, size[0], BAR], fill=BAR_BG)
        for i, colour in enumerate(DOTS):
            d.ellipse([PAD + i * 20, 9, PAD + i * 20 + 12, 21], fill=colour)
        d.text((size[0] / 2, BAR / 2), title, font=font, fill=DIM, anchor="mm")
        for r, row in enumerate(screen.rows):
            for c, (char, colour) in enumerate(row):
                if char != " ":
                    d.text((PAD + c * cw, BAR + PAD + r * ch), char, font=font, fill=colour)
        x, y = PAD + min(screen.c, COLS - 1) * cw, BAR + PAD + screen.r * ch
        d.rectangle([x, y + 2, x + cw - 1, y + ch - 3], fill=DIM)
        return img.quantize(palette=palette, dither=Image.Dither.NONE)

    screen, frames, durations = Screen(), [], []
    frames.append(draw(screen))
    last = 0.0
    for i, (t, data) in enumerate(evs):
        screen.feed(data)
        nxt = evs[i + 1][0] if i + 1 < len(evs) else t
        if nxt - last < 0.06 and i + 1 < len(evs):
            continue  # coalesce fast typing into one frame
        durations.append(max(20, round((t - last) * 1000)))
        frames.append(draw(screen))
        last = t
    durations.append(END_MS)
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=True)


def main() -> None:
    title = "Locus quick start" if REPO == "locus" else "OMPA quick start"
    with tempfile.TemporaryDirectory(prefix="demo-") as tmp:
        sh = Shell(Path(tmp).resolve())
        steps = locus_steps(sh) if REPO == "locus" else ompa_steps(sh)
    evs = events(steps)
    assets = ROOT / "docs" / "assets"
    cast = assets / "demo.cast" if REPO == "locus" else ROOT / "demo.cast"
    write_cast(cast, evs, title)
    render(assets / "demo.gif", evs, title)
    print(f"wrote {cast.relative_to(ROOT)} and docs/assets/demo.gif ({(assets / 'demo.gif').stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
