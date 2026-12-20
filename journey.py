"""
"Trade journey" infographic for the 9 AM photo post (1600x1250), drawn fully in code:
seller warehouse + truck -> cargo ship on the sea -> buyer truck + warehouse, with the
Incoterm at each stage, key products, ports, transit time, the trade value and key terms.

    from journey import make_journey
    make_journey(data, "out.png")      # data: see SAMPLE at the bottom

Icons are emoji (Apple Color Emoji on a Mac, Noto Color Emoji on Linux). Flags come from
flagcdn.com (cached in drafts/flags/); if a flag cannot be loaded it is simply left out.
"""

import math
import os

import requests
from PIL import Image, ImageDraw, ImageFont

from card import _font, _wrap, _clip, NAVY, ORANGE, GREY, INK, WHITE

S = 2                      # draw at 2x, then scale down (smooth edges)
W, H = 1600, 1250
BLUE = (28, 98, 178)
SEA_DEEP, SEA_MID, SEA_LIGHT = (38, 120, 196), (74, 156, 222), (150, 205, 240)
SKY_TOP, SKY_BOTTOM = (226, 239, 250), (246, 250, 255)
WALL, WALL_SIDE = (244, 178, 52), (214, 146, 30)
ROOF, PANEL = (148, 160, 174), (46, 72, 120)
GREEN = (34, 150, 96)
HERE = os.path.dirname(os.path.abspath(__file__))
FLAG_DIR = os.path.join(HERE, "drafts", "flags")

_EMOJI = [("/System/Library/Fonts/Apple Color Emoji.ttc", 160),
          ("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", 109)]


def s(*v):
    """Scale base coordinates to the 2x canvas."""
    return [int(round(x * S)) for x in v] if len(v) > 1 else int(round(v[0] * S))


def F(kind, size):
    return _font(kind, int(size * S))


# ---------------------------------------------------------------------------
# Emoji, flags, text helpers
# ---------------------------------------------------------------------------
def emoji_tile(ch, px):
    """A colour emoji as an RGBA image whose longest side is px, or None."""
    ch = (ch or "").replace("\ufe0f", "").strip()
    if not ch:
        return None
    for path, native in _EMOJI:
        if not os.path.exists(path):
            continue
        try:
            f = ImageFont.truetype(path, native)
            tile = Image.new("RGBA", (native * 3, native * 3), (0, 0, 0, 0))
            ImageDraw.Draw(tile).text((native, native), ch[0], font=f, embedded_color=True)
            box = tile.getbbox()
            if not box:
                return None
            tile = tile.crop(box)
            k = px / max(tile.size)
            return tile.resize((max(1, int(tile.width * k)), max(1, int(tile.height * k))), Image.LANCZOS)
        except Exception:
            return None
    return None


def emoji(img, ch, cx, cy, size):
    """Paste a colour emoji centred at (cx, cy) base coords, `size` base px. Returns True if drawn."""
    tile = emoji_tile(ch, s(size))
    if tile is None:
        return False
    img.alpha_composite(tile, (s(cx) - tile.width // 2, s(cy) - tile.height // 2))
    return True


def flag(img, code, x, y, h):
    """Paste a country flag with its left-top corner at (x, y), height h. Returns its width."""
    code = (code or "").lower().strip()
    if len(code) != 2:
        return 0
    path = os.path.join(FLAG_DIR, f"{code}.png")
    try:
        if not os.path.exists(path):
            r = requests.get(f"https://flagcdn.com/w160/{code}.png", timeout=15)
            r.raise_for_status()
            os.makedirs(FLAG_DIR, exist_ok=True)
            with open(path, "wb") as f:
                f.write(r.content)
        fl = Image.open(path).convert("RGBA")
    except Exception:
        return 0
    k = s(h) / fl.height
    fl = fl.resize((int(fl.width * k), s(h)), Image.LANCZOS)
    d = ImageDraw.Draw(img)
    d.rectangle([s(x) - 2, s(y) - 2, s(x) + fl.width + 2, s(y) + fl.height + 2], fill=(210, 218, 228))
    img.alpha_composite(fl, (s(x), s(y)))
    return fl.width / S


def text(d, xy, t, font, fill, anchor="la"):
    d.text((s(xy[0]), s(xy[1])), t, font=font, fill=fill, anchor=anchor)


def tw(d, t, font):
    return d.textlength(t, font=font) / S


def fit(d, t, kind, max_w, sizes):
    for size in sizes:
        f = F(kind, size)
        if tw(d, t, f) <= max_w:
            return f
    return F(kind, sizes[-1])


def pill(d, cx, y, t, font, fill, colour, pad=16):
    w = tw(d, t, font) + 2 * pad
    h = font.size / S + 16
    d.rounded_rectangle(s(cx - w / 2, y, cx + w / 2, y + h), radius=s(h / 2), fill=fill)
    text(d, (cx, y + h / 2), t, font, colour, "mm")
    return h


def arrow(d, pts, colour, width=5, dashed=False):
    """Smooth curve through 3 points (quadratic bezier) with an arrow head at the end."""
    (x0, y0), (x1, y1), (x2, y2) = pts
    line = [((1 - t) ** 2 * x0 + 2 * (1 - t) * t * x1 + t * t * x2,
             (1 - t) ** 2 * y0 + 2 * (1 - t) * t * y1 + t * t * y2) for t in [i / 40 for i in range(41)]]
    for i in range(len(line) - 1):
        if dashed and i % 4 >= 2:
            continue
        d.line([*s(*line[i]), *s(*line[i + 1])], fill=colour, width=s(width))
    (ax, ay), (bx, by) = line[-3], line[-1]
    ang = math.atan2(by - ay, bx - ax)
    head = [(bx, by), (bx - 22 * math.cos(ang - 0.45), by - 22 * math.sin(ang - 0.45)),
            (bx - 22 * math.cos(ang + 0.45), by - 22 * math.sin(ang + 0.45))]
    d.polygon([tuple(s(*p)) for p in head], fill=colour)


# ---------------------------------------------------------------------------
# Sprites (drawn facing right; mirrored for the buyer side)
# ---------------------------------------------------------------------------
def warehouse_sprite(w=300):
    h, dep, top = int(w * 0.46), int(w * 0.32), int(w * 0.22)
    im = Image.new("RGBA", (s(w + dep + 10), s(h + top + 30)), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fy = top  # front face top
    d.ellipse(s(-10, fy + h - 14, w + dep + 10, fy + h + 26), fill=(0, 0, 0, 28))
    d.rectangle(s(0, fy, w, fy + h), fill=WALL)
    for k in range(1, 12):  # wall ribs
        d.line(s(k * w / 12, fy + 6, k * w / 12, fy + h), fill=(226, 158, 40), width=s(2))
    side = [(w, fy), (w + dep, fy - dep * 0.5), (w + dep, fy - dep * 0.5 + h), (w, fy + h)]
    d.polygon([tuple(s(*p)) for p in side], fill=WALL_SIDE)
    roof = [(0, fy), (w, fy), (w + dep, fy - dep * 0.5), (dep, fy - dep * 0.5)]
    d.polygon([tuple(s(*p)) for p in roof], fill=ROOF)
    d.line([*s(0, fy), *s(w, fy)], fill=(110, 120, 132), width=s(4))
    for r in range(2):  # solar panels on the roof
        for c in range(3):
            px = dep * 0.2 + c * w * 0.27 + r * dep * 0.32
            py = fy - 6 - r * dep * 0.2
            pw, pd = w * 0.22, dep * 0.18
            panel = [(px, py), (px + pw, py), (px + pw + pd, py - pd * 0.55), (px + pd, py - pd * 0.55)]
            d.polygon([tuple(s(*p)) for p in panel], fill=PANEL, outline=(150, 175, 215))
    for dx in (0.12, 0.52):  # two rolling doors
        x0, x1 = w * dx, w * dx + w * 0.3
        d.rectangle(s(x0, fy + h * 0.36, x1, fy + h), fill=(120, 130, 142))
        for k in range(8):
            yy = fy + h * 0.36 + k * h * 0.08
            d.line([*s(x0, yy), *s(x1, yy)], fill=(98, 108, 120), width=s(2))
    return im


def truck_sprite(w=230, colour=(244, 176, 30)):
    h = int(w * 0.46)
    im = Image.new("RGBA", (s(w + 20), s(h + 40)), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse(s(0, h + 8, w + 10, h + 34), fill=(0, 0, 0, 30))
    box_w = w * 0.7
    d.rounded_rectangle(s(0, 0, box_w, h), radius=s(6), fill=colour)
    for k in range(1, 9):
        d.line([*s(k * box_w / 9, 6), *s(k * box_w / 9, h - 6)], fill=tuple(max(0, c - 30) for c in colour), width=s(2))
    cab = [(box_w + 6, h * 0.25), (w * 0.9, h * 0.25), (w, h * 0.55), (w, h), (box_w + 6, h)]
    d.polygon([tuple(s(*p)) for p in cab], fill=(232, 236, 242), outline=(150, 160, 172))
    win = [(box_w + 18, h * 0.33), (w * 0.88, h * 0.33), (w * 0.96, h * 0.55), (box_w + 18, h * 0.55)]
    d.polygon([tuple(s(*p)) for p in win], fill=(84, 150, 214))
    d.rectangle(s(0, h - 6, w, h + 4), fill=(60, 66, 76))
    for wx in (w * 0.14, w * 0.32, w * 0.84):
        d.ellipse(s(wx - 17, h - 8, wx + 17, h + 26), fill=(36, 40, 46))
        d.ellipse(s(wx - 8, h + 1, wx + 8, h + 17), fill=(168, 176, 186))
    return im


def ship_sprite(w=520):
    h = int(w * 0.42)
    im = Image.new("RGBA", (s(w + 40), s(h + 40)), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    deck = h * 0.55
    colours = [(214, 64, 52), (36, 110, 196), (46, 160, 100), (240, 146, 30), (26, 150, 160), (244, 196, 40),
               (120, 90, 180)]
    cw, ch = w * 0.072, h * 0.13
    for row in range(3):  # container stacks
        for col in range(9):
            if row == 2 and col in (0, 8):
                continue
            x0 = w * 0.1 + col * (cw + 2)
            y0 = deck - (row + 1) * (ch + 2)
            c = colours[(col * 3 + row * 5) % len(colours)]
            d.rectangle(s(x0, y0, x0 + cw, y0 + ch), fill=c, outline=tuple(max(0, v - 50) for v in c))
            d.line([*s(x0 + cw * 0.5, y0 + 3), *s(x0 + cw * 0.5, y0 + ch - 3)], fill=tuple(max(0, v - 35) for v in c), width=s(1))
    bx = w * 0.1 + 9 * (cw + 2) + 8  # bridge
    d.rectangle(s(bx, deck - h * 0.5, bx + w * 0.11, deck), fill=(246, 248, 250), outline=(170, 180, 190))
    for k in range(3):
        d.rectangle(s(bx + 6, deck - h * 0.46 + k * h * 0.12, bx + w * 0.11 - 6, deck - h * 0.42 + k * h * 0.12),
                    fill=(70, 120, 170))
    d.rectangle(s(bx + w * 0.03, deck - h * 0.66, bx + w * 0.07, deck - h * 0.5), fill=(214, 64, 52))
    hull = [(0, deck), (w, deck), (w * 0.93, h * 0.92), (w * 0.05, h * 0.92)]
    d.polygon([tuple(s(*p)) for p in hull], fill=(24, 52, 98))
    band = [(w * 0.025, h * 0.8), (w * 0.955, h * 0.8), (w * 0.93, h * 0.92), (w * 0.05, h * 0.92)]
    d.polygon([tuple(s(*p)) for p in band], fill=(196, 48, 44))
    d.line([*s(0, deck), *s(w, deck)], fill=(240, 244, 248), width=s(4))
    for k in range(3):  # bow wave
        d.arc(s(w * 0.86 + k * 14, h * 0.78, w * 1.02 + k * 14, h * 1.02), 200, 340, fill=WHITE, width=s(3))
    return im


def paste(img, sprite, x, y, mirror=False):
    if mirror:
        sprite = sprite.transpose(Image.FLIP_LEFT_RIGHT)
    img.alpha_composite(sprite, (s(x), s(y)))


# ---------------------------------------------------------------------------
def make_journey(data: dict, path: str) -> str:
    img = Image.new("RGBA", (s(W), s(H)), SKY_BOTTOM + (255,))
    d = ImageDraw.Draw(img)
    for y in range(s(H)):
        t = min(1, y / s(700))
        d.line([(0, y), (s(W), y)], fill=tuple(int(SKY_TOP[i] + (SKY_BOTTOM[i] - SKY_TOP[i]) * t) for i in range(3)))

    origin, dest = data.get("origin", {}), data.get("dest", {})
    inc = (data.get("incoterms") or [])[:3]
    while len(inc) < 3:
        inc.append({"code": "", "meaning": ""})

    # Title
    title = data.get("title") or f"{origin.get('country', 'India')} → {dest.get('country', '')} Trade Journey"
    tf = fit(d, title.upper(), "head", W - 160, [78, 70, 62, 56])
    text(d, (W / 2, 28), title.upper(), tf, NAVY, "ma")
    if data.get("subtitle"):
        text(d, (W / 2, 28 + tf.size / S + 10), data["subtitle"], F("regular", 26), GREY, "ma")

    # Sea
    sea_box = (280, 320, 1320, 800)
    for k in range(60):
        t = k / 59
        c = tuple(int(SEA_LIGHT[i] + (SEA_DEEP[i] - SEA_LIGHT[i]) * (0.25 + 0.75 * t)) for i in range(3))
        inset = k * 2.2
        d.ellipse(s(sea_box[0] + inset * 1.8, sea_box[1] + inset, sea_box[2] - inset * 1.8, sea_box[3] - inset), fill=c)
    for (x, y) in [(470, 460), (1050, 470), (520, 700), (1020, 690), (760, 735), (640, 420), (930, 420)]:
        d.arc(s(x, y, x + 60, y + 22), 200, 340, fill=(230, 244, 252), width=s(3))

    # Seller / buyer headers
    for side, info, x in (("Seller", origin, 60), ("Buyer", dest, W - 60)):
        label = f"{side} • {info.get('country', '').upper()}"
        hf = fit(d, label, "bold", 330, [38, 34, 30])
        w = tw(d, label, hf) + 62
        x0 = x if side == "Seller" else x - w
        text(d, (x0, 150), label, hf, NAVY)
        flag(img, info.get("code", ""), x0 + tw(d, label, hf) + 12, 152, 30)
        place = info.get("place", "")
        if place:
            sf = F("regular", 21)
            lines = _clip(_wrap(d, place, sf, s(320)), 2)
            for i, ln in enumerate(lines):
                text(d, (x0, 196 + i * 25), ln, sf, GREY)

    # Warehouses, trucks, ship
    paste(img, warehouse_sprite(300), 40, 250)
    paste(img, warehouse_sprite(300), W - 40 - 300 - 106, 250, mirror=True)
    paste(img, truck_sprite(230), 150, 470)
    paste(img, truck_sprite(230, colour=(64, 130, 205)), W - 150 - 250, 470, mirror=True)
    paste(img, ship_sprite(520), 530, 470)

    # Journey arrows and Incoterm labels
    arrow(d, [(395, 545), (450, 560), (510, 590)], NAVY)
    arrow(d, [(1090, 590), (1150, 560), (1205, 545)], NAVY)
    lab_b, lab_s = F("head", 40), F("bold", 21)
    for k, ((cx, y), item) in enumerate(zip([(265, 628), (800, 330), (1335, 628)], inc)):
        if not item.get("code"):
            continue
        lines = _clip(_wrap(d, item.get("meaning", ""), lab_s, s(230)), 2)
        if k != 1:  # white label card under each truck
            d.rounded_rectangle(s(cx - 135, y - 8, cx + 135, y + 52 + len(lines) * 24), radius=s(14),
                                fill=WHITE, outline=(205, 218, 235), width=s(2))
        text(d, (cx, y), item["code"], lab_b, NAVY if k != 1 else WHITE, "ma")
        for i, ln in enumerate(lines):
            text(d, (cx, y + 44 + i * 24), ln, lab_s, INK if k != 1 else WHITE, "ma")
    arrow(d, [(800, 436), (801, 452), (800, 472)], NAVY, width=4)
    if data.get("route"):
        pill(d, 800, 752, data["route"], F("bold", 21), (24, 78, 140), WHITE)

    # Products (seller side) and received (buyer side)
    prods = (data.get("products") or [])[:3]
    pf, pd_ = F("bold", 25), F("regular", 18)
    for side_x, received in ((40, False), (W - 40 - 470, True)):
        for i, p in enumerate(prods):
            cx = side_x + 78 + i * 157
            d.ellipse(s(cx - 40, 800, cx + 40, 880), fill=WHITE, outline=(205, 218, 235), width=s(2))
            if not emoji(img, p.get("emoji", ""), cx, 840, 50):
                text(d, (cx, 840), p.get("name", "?")[:1], F("head", 44), ORANGE, "mm")
            if received:
                d.ellipse(s(cx + 22, 796, cx + 46, 820), fill=GREEN)
                d.line([*s(cx + 28, 808), *s(cx + 33, 814), *s(cx + 41, 802)], fill=WHITE, width=s(3))
            name_f = fit(d, p.get("name", ""), "bold", 150, [25, 22, 19])
            text(d, (cx, 888), p.get("name", ""), name_f, ORANGE if not received else GREEN, "ma")
            det = "Received by buyers" if received and not p.get("detail") else p.get("detail", "")
            for k, ln in enumerate(_clip(_wrap(d, det, pd_, s(150)), 2)):
                text(d, (cx, 918 + k * 21), ln, pd_, GREY, "ma")

    # Logistics box (centre, under the sea)
    box = (545, 805, 1055, 945)
    d.rounded_rectangle(s(*box), radius=s(16), fill=(236, 244, 252), outline=(176, 202, 232), width=s(2))
    rows = [("🚢", "O/F", "Ocean Freight"), ("📦", "FCL / LCL", "Full / Less than Container Load"),
            ("📐", "CBM", "Cubic Metre (volume)"), ("⏱", "T.T (Transit Time)", data.get("transit", "") or "Varies")]
    for i, (em, code, mean) in enumerate(rows):
        cx = box[0] + 20 + (i % 2) * 255
        cy = box[1] + 38 + (i // 2) * 62
        emoji(img, em, cx + 12, cy, 28)
        text(d, (cx + 34, cy - 16), code, F("bold", 21), NAVY)
        for k, ln in enumerate(_clip(_wrap(d, mean, F("regular", 16), s(200)), 2)):
            text(d, (cx + 34, cy + 8 + k * 18), ln, F("regular", 16), GREY)

    # Ports
    for x, label, port, al in ((40, "POL - Port of Loading", origin.get("port", ""), "l"),
                               (W - 40, "POD - Port of Destination", dest.get("port", ""), "r")):
        bw = 330
        x0 = x if al == "l" else x - bw
        d.rounded_rectangle(s(x0, 975, x0 + bw, 1060), radius=s(14), fill=WHITE, outline=(205, 218, 235), width=s(2))
        emoji(img, "⚓", x0 + 34, 1017, 34)
        text(d, (x0 + 64, 988), label, F("bold", 20), NAVY)
        for k, ln in enumerate(_clip(_wrap(d, port, F("regular", 19), s(bw - 80)), 2)):
            text(d, (x0 + 64, 1014 + k * 21), ln, F("regular", 19), INK)

    # Trade value banner
    value = data.get("value", "")
    if value:
        vt = f"TOTAL TRADE VALUE: {value}".upper()
        vf = fit(d, vt, "head", 520, [52, 46, 40, 36])
        text(d, (W / 2, 968), vt, vf, NAVY, "ma")
        d.rectangle(s(W / 2 - tw(d, vt, vf) / 2, 968 + vf.size / S + 4, W / 2 + tw(d, vt, vf) / 2, 968 + vf.size / S + 9),
                    fill=ORANGE)
        if data.get("value_note"):
            nf = F("bold", 19)
            for k, ln in enumerate(_clip(_wrap(d, data["value_note"], nf, s(560)), 2)):
                text(d, (W / 2, 1030 + k * 22), ln, nf, INK, "ma")

    # Key terms row
    terms = (data.get("terms") or [])[:5]
    if terms:
        cw = (W - 80) / len(terms)
        for i, t in enumerate(terms):
            x0 = 40 + i * cw
            emoji(img, t.get("emoji", "📄"), x0 + 24, 1098, 30)
            text(d, (x0 + 48, 1080), t.get("code", ""), F("bold", 21), NAVY)
            mf = F("regular", 17)
            for k, ln in enumerate(_clip(_wrap(d, t.get("meaning", ""), mf, s(cw - 60)), 2)):
                text(d, (x0 + 48, 1104 + k * 19), ln, mf, GREY)

    # Incoterms key + footer
    d.rounded_rectangle(s(40, 1146, W - 40, 1184), radius=s(19), fill=(228, 236, 246))
    key = "Incoterms key:   " + "    ".join(f"{i['code']} – {i['meaning']}" for i in inc if i.get("code"))
    kf = fit(d, key, "bold", W - 120, [19, 17, 15])
    text(d, (W / 2, 1165), key, kf, INK, "mm")
    d.rectangle(s(0, 1196, W, H), fill=NAVY)
    d.rectangle(s(0, 1196, W, 1200), fill=ORANGE)
    text(d, (40, 1223), "Sunny Choby  ·  Export Consultant  ·  Your First Export Order", F("bold", 22), WHITE, "lm")
    src = data.get("source", "")
    if src:
        text(d, (W - 40, 1223), f"Source: {src}"[:90], F("regular", 18), (190, 206, 228), "rm")

    out = img.resize((W, H), Image.LANCZOS).convert("RGB")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    out.save(path, "PNG", optimize=True)
    return path


SAMPLE = {
    "title": "India → USA Trade Journey",
    "subtitle": "Trade route • Key products • Incoterms • Value",
    "origin": {"country": "India", "code": "in", "place": "Pharma hub, Mumbai", "port": "Nhava Sheva (JNPT), Mumbai"},
    "dest": {"country": "USA", "code": "us", "place": "Distribution centre, Los Angeles",
             "port": "Port of Los Angeles / Long Beach"},
    "route": "Arabian Sea → Suez Canal → Atlantic Ocean",
    "transit": "~25-35 days",
    "products": [{"name": "Pharma", "detail": "Medicines, vaccines, API", "emoji": "💊"},
                 {"name": "Smartphones", "detail": "Mobiles, components", "emoji": "📱"},
                 {"name": "Engineering", "detail": "Machinery, auto parts", "emoji": "⚙️"}],
    "value": "USD 77.5 Billion",
    "value_note": "India's merchandise exports to the USA, FY 2023-24",
    "incoterms": [{"code": "FCA", "meaning": "Seller hands goods to the carrier"},
                  {"code": "FOB", "meaning": "Seller delivers goods onto the ship"},
                  {"code": "DDP", "meaning": "Seller delivers to buyer, duties paid"}],
    "terms": [{"code": "B/L", "meaning": "Bill of Lading", "emoji": "📄"},
              {"code": "THC", "meaning": "Terminal Handling Charges", "emoji": "🏗️"},
              {"code": "COO", "meaning": "Certificate of Origin", "emoji": "📜"},
              {"code": "HS Code", "meaning": "Product code for customs", "emoji": "🔢"},
              {"code": "LUT", "meaning": "Export without paying IGST", "emoji": "🧾"}],
    "source": "Ministry of Commerce (sample data)",
}

if __name__ == "__main__":
    print(make_journey(SAMPLE, "drafts/sample_journey.png"))
