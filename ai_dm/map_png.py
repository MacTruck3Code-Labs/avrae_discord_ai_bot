"""Original local cartography. Only a filtered PartyMap crosses this boundary."""

from functools import lru_cache
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from ai_dm.party_map import PartyMap

INK = "#142D3B"
PAPER = "#FFF5DC"
GOLD = "#F9C96B"
TEAL = "#006960"
RED = "#AA3038"
WIDTH = 1080


def render(view: PartyMap) -> bytes:
    cols, rows = len(view.rows[0]), len(view.rows)
    step = min(140, 940 // cols)
    left, top = (WIDTH - cols * step + 36) // 2, 214
    footer = top + step * rows + 40
    legend = list(view.legend())
    height = footer + 55 + 98 * ((len(legend) + 1) // 2)
    image = Image.new("RGB", (WIDTH, height), INK)
    draw = ImageDraw.Draw(image)

    @lru_cache(None)
    def font(size):
        return ImageFont.load_default(size=size)

    def text(x, y, value, size, fill=PAPER, anchor="mm"):
        draw.text((x, y), str(value), fill, font=font(size), anchor=anchor, stroke_width=1, stroke_fill=fill)

    def symbol(x, y, mark, label, r):
        def box(d):
            return x - d, y - d, x + d, y + d

        def diamond(d):
            return [(x, y - d), (x + d, y), (x, y + d), (x - d, y)]

        if not label and mark in ("D", "L", "H"):
            draw.rounded_rectangle((x - r, y - r + 6, x + r, y + r - 6), 5, "#B86B2F", INK, 5)
            if mark == "D":
                for a in (-1, 1):
                    draw.line((x - r + 5, y + a * r // 4, x + r - 5, y + a * r // 4), "#71371E", 4)
                    draw.rectangle((x + a * r * 2 // 3 - 5, y - r, x + a * r * 2 // 3 + 5, y + r), GOLD, INK, 3)
            else:
                text(x, y, mark, r)
        elif mark == "#":
            draw.rectangle(box(r), INK)
            draw.line((x - r, y, x + r, y), PAPER, 4)
            draw.line((x, y, x, y - r), PAPER, 4)
        elif mark == "=":
            draw.rectangle(box(r), "#9DE1EE", INK, 4)
            draw.line((x - r // 2, y + r // 2, x + r // 2, y - r // 2), INK, 5)
        elif mark == "~":
            for a in (-1, 0, 1):
                draw.ellipse(
                    (x + a * r // 2 - r // 2, y - 2 * r // 3 + a * a * r // 3, x + a * r // 2 + r // 2, y + r // 2),
                    "#69758A",
                    INK,
                    3,
                )
        elif mark == "^":
            for a in (-1, 0, 1):
                draw.line((x - r // 2 + a * r // 2, y + r // 2, x + a * r // 2, y - r // 2), "#824924", 8)
        else:
            for d, color in ((r, INK), (r - 4, PAPER), (r - 8, RED if label == "Goblin" else TEAL)):
                if label == "Goblin":
                    draw.polygon(diamond(d), color)
                else:
                    draw.ellipse(box(d), color)
            text(x, y, mark, r - 1, "white")

    # Compass and scale stay outside the authorized grid.
    text(52, 70, "BATTLE MAP", 66, anchor="lm")
    text(574, 71, "5 ft / square", 44, GOLD, "lm")
    text(978, 39, "N", 39, GOLD)
    draw.polygon([(978, 66), (1008, 118), (978, 106), (948, 118)], GOLD)
    draw.polygon([(978, 66), (978, 106), (948, 118)], "#DE8C45")
    draw.line((46, 138, WIDTH - 46, 138), GOLD, 3)

    x0, y0 = view.origin
    for i in range(cols):
        text(left + i * step + step // 2, top - 39, x0 + i, 42)
    for j, row in enumerate(view.rows):
        text(left - 44, top + j * step + step // 2, y0 + j, 42)
        for i, mark in enumerate(row):
            x, y = left + i * step, top + j * step
            tile = (PAPER, "#F3E5C9")[(i + j) % 2] if mark != " " else "#334957"
            draw.rectangle((x, y, x + step, y + step), tile, "#968D79", 2)
            if mark not in (" ", "."):
                symbol(x + step // 2, y + step // 2, mark, "", step // 2 - 9)

    draw.line((46, footer, WIDTH - 46, footer), GOLD, 3)
    for k, (mark, label, cell) in enumerate(legend):
        if cell:
            x = left + (cell[0] - x0) * step + step // 2
            y = top + (cell[1] - y0) * step + step // 2
            symbol(x, y, mark, label, step // 2 - 3)
        x, y = 86 + (k % 2) * 502, footer + 75 + (k // 2) * 98
        symbol(x, y, mark, label if cell else "", 39)
        text(x + 58, y, label, 42, anchor="lm")
        if cell:
            text(x + 402, y, f"{cell[0]},{cell[1]}", 39, GOLD, "rm")

    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
