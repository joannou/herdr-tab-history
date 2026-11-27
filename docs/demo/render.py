"""Turn capture.py's recording into the README's GIF: emulate the terminal with pyte, draw
each changed screen with Pillow (macOS's Menlo, with Apple Symbols for the glyphs it lacks;
gruvbox colours; box lines as pixel spans so they join) in a window, and each key pressed
as keycaps on the screen itself for a moment, where the eye already is: no captions.

Drawn at four times the size it is shown and scaled down to two (the README sets the
width), so text is smooth and stays sharp on a Retina screen. The format follows the
name: .webp is lossless (every colour kept, and GitHub plays it like an image); .gif
shares one palette across all frames, undithered, so text edges stay clean; .mp4 is for
GitHub's video player. Usage: render.py <events.json> <out.webp|.gif|.mp4|.png> [popup]
(.png: a still of the list as it first opens; with popup, cropped to the list alone)"""
import base64, json, re, sys
import pyte
from PIL import Image, ImageDraw, ImageFont

SRC, OUT = sys.argv[1], sys.argv[2]
d = json.load(open(SRC))
COLS, ROWS, START, END = d["cols"], d["rows"], d["start"], d["end"]

S = 4                                   # drawn at 4x, written at 2x, shown at 1x
OUT_SCALE = 2
SIZE = 15 * S
MENLO = "/System/Library/Fonts/Menlo.ttc"
SYMBOLS = "/System/Library/Fonts/Apple Symbols.ttf"
SANS = "/System/Library/Fonts/SFNS.ttf"
reg, bold = ImageFont.truetype(MENLO, SIZE, index=0), ImageFont.truetype(MENLO, SIZE, index=1)
sym = ImageFont.truetype(SYMBOLS, SIZE + 2 * S)
CW = round(reg.getlength("M"))
asc, desc = reg.getmetrics()
CH = asc + desc + 3 * S
PAD = 14 * S
BAR, CAP = 30 * S, 0
W, H = COLS * CW + 2 * PAD, BAR + ROWS * CH + 2 * PAD + CAP

# gruvbox, as herdr's theme, on a terminal a shade darker than herdr's panels
BG, FG = "#1d2021", "#ebdbb2"
ANSI = {"black": "#282828", "red": "#cc241d", "green": "#98971a", "brown": "#d79921",
        "yellow": "#d79921", "blue": "#458588", "magenta": "#b16286", "cyan": "#689d6a",
        "white": "#a89984", "brightblack": "#928374", "brightred": "#fb4934",
        "brightgreen": "#b8bb26", "brightbrown": "#fabd2f", "brightyellow": "#fabd2f",
        "brightblue": "#83a598", "brightmagenta": "#d3869b", "brightcyan": "#8ec07c",
        "brightwhite": "#ebdbb2"}


def colour(c, default):
    if c == "default":
        return default
    if re.fullmatch(r"[0-9a-fA-F]{6}", c):
        return "#" + c
    return ANSI.get(c, default)


def _mask(f, ch):
    m = f.getmask(ch)
    return (m.size, bytes(m))


_MISSING = {}
def has(f, ch):
    """Whether the font draws `ch` itself rather than its missing-glyph box."""
    if ord(ch) < 128:
        return True
    key = (id(f), ch)
    if key not in _MISSING:
        _MISSING[key] = _mask(f, ch) != _mask(f, "\U0010fffd")
    return _MISSING[key]


BOX = {"─": "lr", "│": "ud", "┌": "rd", "┐": "ld", "└": "ru", "┘": "lu", "├": "udr", "┤": "udl",
       "┬": "lrd", "┴": "lru", "┼": "udlr", "╭": "rd", "╮": "ld", "╰": "ru", "╯": "lu"}
LINE = 2 * S // 2                        # half a box line's thickness


def draw_screen(img, screen):
    dr = ImageDraw.Draw(img)
    top = BAR + PAD
    for y in range(ROWS):
        row = screen.buffer[y]
        for x in range(COLS):
            ch = row[x]
            fg, bg = colour(ch.fg, FG), colour(ch.bg, BG)
            if ch.reverse:
                fg, bg = bg, fg
            px, py = PAD + x * CW, top + y * CH
            if bg != BG:
                dr.rectangle([px, py, px + CW - 1, py + CH - 1], fill=bg)
            data = ch.data
            if not data or data == " ":
                continue
            if data in BOX:                 # pixel spans on fixed rows and columns, so cells join
                cx, cy = px + CW // 2, py + CH // 2
                for side in BOX[data]:
                    box = {"l": [px, cy - LINE, cx + LINE - 1, cy + LINE - 1],
                           "r": [cx - LINE, cy - LINE, px + CW - 1, cy + LINE - 1],
                           "u": [cx - LINE, py, cx + LINE - 1, cy + LINE - 1],
                           "d": [cx - LINE, cy - LINE, cx + LINE - 1, py + CH - 1]}[side]
                    dr.rectangle(box, fill=fg)
                continue
            f = bold if ch.bold else reg
            if has(f, data):
                dr.text((px, py + 2 * S), data, font=f, fill=fg)
            else:
                w = sym.getlength(data)
                dr.text((px + (CW - w) / 2, py + S), data, font=sym, fill=fg)


keys_font = ImageFont.truetype(MENLO, 30 * S, index=1)
keys_sym = ImageFont.truetype(SYMBOLS, 34 * S)
title_font = ImageFont.truetype(SANS, 14 * S)
SHOW = 0.85                              # seconds a keycap stays up after its press
SIDEBAR = 0                              # herdr's sidebar, folded for this demo


def glyph_font(c):
    return keys_font if has(keys_font, c) else keys_sym


def chrome():
    img = Image.new("RGB", (W, H), BG)
    dr = ImageDraw.Draw(img)
    dr.rectangle([0, 0, W, BAR], fill="#2a2d2e")
    for i, c in enumerate(("#fb4934", "#fabd2f", "#b8bb26")):
        cx, cy, r = (18 + i * 20) * S, BAR // 2, 6 * S
        dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)
    title = "herdr-tab-history"
    dr.text(((W - title_font.getlength(title)) / 2, 7 * S), title, font=title_font, fill="#a89984")
    return img


def keycaps(img, keys):
    """The keys just pressed, as keycaps in the open middle of the pane area (right of
    herdr's sidebar, clear of the tab bar above and a toast below): what KeyCastr shows."""
    dr = ImageDraw.Draw(img)
    pad, gap, h = 14 * S, 10 * S, 52 * S
    widths = [max(sum(glyph_font(c).getlength(c) for c in k) + 2 * pad, h) for k in keys]
    total = sum(widths) + gap * (len(keys) - 1)
    mid = PAD + (SIDEBAR + (COLS - SIDEBAR) / 2) * CW
    x, y = mid - total / 2, BAR + PAD + ROWS * CH * 0.86 - h / 2
    back = 12 * S
    dr.rounded_rectangle([x - back, y - back, x + total + back, y + h + back], radius=14 * S,
                         fill="#151718")
    for k, w in zip(keys, widths):
        dr.rounded_rectangle([x, y, x + w, y + h], radius=9 * S, fill="#32302f",
                             outline="#665c54", width=S)
        tx = x + (w - sum(glyph_font(c).getlength(c) for c in k)) / 2
        for c in k:
            f = glyph_font(c)
            dr.text((tx, y + (h - 34 * S) / 2 - (2 * S if f is keys_sym else 0)), c, font=f,
                    fill="#fabd2f")
            tx += f.getlength(c)
        x += w + gap


KITTY = re.compile(rb"\x1b\[[<>=?][0-9;]*[un]")   # keyboard-protocol talk pyte would print
screen = pyte.Screen(COLS, ROWS)
stream = pyte.ByteStream(screen)
events = [(t, KITTY.sub(b"", base64.b64decode(b))) for t, b in d["events"]]
presses = d["keys"]

def up(t):
    """The keys on screen at time t: the last press, for SHOW seconds or until the next."""
    last = next(((pt, k) for pt, k in reversed(presses) if pt <= t), None)
    return last[1] if last and t < last[0] + SHOW else []


times = sorted({START + 0.3} | {t for t, _ in events if START < t < END}
               | {t for t, _ in presses if START <= t < END}
               | {t + SHOW for t, _ in presses if START <= t + SHOW < END})
frames, durations, last = [], [], None
stamps, still_frames, popups = [], [], []
ei = 0
for n, t in enumerate(times):
    while ei < len(events) and events[ei][0] <= t + 0.04:   # a burst lands in one frame
        stream.feed(events[ei][1]); ei += 1
    cap = up(t)
    key = (tuple(tuple((c.data, c.fg, c.bg, c.bold, c.reverse) for c in (screen.buffer[y][x]
           for x in range(COLS))) for y in range(ROWS)), json.dumps(cap))
    nxt = times[n + 1] if n + 1 < len(times) else END
    if key == last and frames:
        durations[-1] += nxt - t
        continue
    img = chrome()
    draw_screen(img, screen)
    if cap:
        keycaps(img, cap)
    frames.append(img); durations.append(nxt - t); last = key
    stamps.append(t); still_frames.append(img)
    corners = {c.data: (x, y) for y in range(ROWS) for x, c in screen.buffer[y].items()
               if c.data in "┌┘" and c.fg != "default"}
    popups.append((corners["┌"], corners["┘"]) if len(corners) == 2 else None)
durations[-1] += 1.0
ms = [max(int(round(s * 1000)), 40) for s in durations]

if OUT.endswith(".png"):                 # a still: the list as it first opens, keycaps gone
    first = presses[0][0] + SHOW + 0.25
    still_at = max(n for n, t in enumerate(stamps) if t <= first)
    frames = [still_frames[still_at]]
    OUT_SCALE = 3                       # shown at half, a cell's text is ~22 px and sharp on Retina
frames = [f.resize((W * OUT_SCALE // S, H * OUT_SCALE // S), Image.LANCZOS) for f in frames]
if OUT.endswith(".png"):
    if "popup" in sys.argv[3:]:          # just the list: the popup's own frame, nothing of herdr
        (x0, y0), (x1, y1) = popups[still_at]
        k = OUT_SCALE / S
        box = [round((PAD + x0 * CW) * k), round((BAR + PAD + y0 * CH) * k),
               round((PAD + (x1 + 1) * CW) * k), round((BAR + PAD + (y1 + 1) * CH) * k)]
        frames[0] = frames[0].crop(box)
    frames[0].save(OUT, optimize=True)
    print(f"still at {first - START:.1f} s, {frames[0].width}x{frames[0].height}")
    sys.exit(0)
OW, OH = frames[0].size
if OUT.endswith(".webp"):
    frames[0].save(OUT, save_all=True, append_images=frames[1:], duration=ms, loop=0,
                   lossless=True, quality=100, method=6)
elif OUT.endswith(".mp4"):
    import os, subprocess, tempfile
    tmp = tempfile.mkdtemp(prefix="th-frames")
    with open(os.path.join(tmp, "list.txt"), "w") as lst:
        for i, (f, d_ms) in enumerate(zip(frames, ms)):
            f.save(os.path.join(tmp, f"{i:03}.png"))
            lst.write(f"file '{i:03}.png'\nduration {d_ms / 1000:.3f}\n")
        lst.write(f"file '{len(frames) - 1:03}.png'\n")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", os.path.join(tmp, "list.txt"), "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2:color=0x151718,fps=30,format=yuv420p",
                    "-c:v", "libx264", "-crf", "12", "-preset", "slow", "-tune", "stillimage",
                    "-movflags", "+faststart", os.path.abspath(OUT)], check=True)
else:
    # One palette for the whole animation, chosen from every frame, and no dithering.
    strip = Image.new("RGB", (OW, OH * len(frames)))
    for i, f in enumerate(frames):
        strip.paste(f, (0, OH * i))
    palette = strip.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    paletted = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    paletted[0].save(OUT, save_all=True, append_images=paletted[1:], duration=ms, loop=0,
                     optimize=False, disposal=1)
print(f"{len(frames)} frames, {sum(ms) / 1000:.1f} s, {OW}x{OH}, shown at {OW // 2}x{OH // 2}")
