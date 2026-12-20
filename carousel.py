"""
Carousel for the 6 PM post: 1080x1350 slides in the light infographic style, saved as PNGs
and one PDF (LinkedIn shows a PDF post as a swipeable carousel).

    from carousel import make_carousel
    pdf, pngs = make_carousel(data, "drafts/2026-12-21_carousel")   # data: see SAMPLE below
"""

import os

from PIL import Image, ImageDraw

from card import (_font, _wrap, _clip, _background, _headline, _pill, _check_badge,
                  W, H, NAVY, NAVY_DARK, ORANGE, GOLD, GREY, INK, CARD, LINE, SOFT_BLUE, BLUE, WHITE)
from journey import emoji_tile

NAME = "Sunny Choby"
X, MAXW = 80, W - 160


def _footer(d, n, total, last=False):
    top = H - 110
    d.rectangle([0, top, W, H], fill=NAVY_DARK)
    d.rectangle([0, top, W, top + 6], fill=ORANGE)
    d.text((X, top + 58), f"{NAME}  ·  Export Consultant", font=_font("bold", 30), fill=WHITE, anchor="lm")
    right = f"{n} / {total}" + ("" if last else "    Swipe →")
    d.text((W - X, top + 58), right, font=_font("bold", 28), fill=GOLD, anchor="rm")


def _put_emoji(img, ch, cx, cy, px):
    tile = emoji_tile(ch, px)
    if tile is not None:
        img.paste(tile, (int(cx - tile.width / 2), int(cy - tile.height / 2)), tile)
        return True
    return False


def _text_block(d, txt, font, colour, x, y, width, max_lines, gap=1.3):
    for line in _clip(_wrap(d, txt, font, width), max_lines):
        d.text((x, y), line, font=font, fill=colour)
        y += int(font.size * gap)
    return y


def cover_slide(c, total):
    img = Image.new("RGB", (W, H))
    d = _background(img)
    _pill(d, (c.get("series") or "Export Basics").upper()[:40], X, 90, NAVY, WHITE)
    _put_emoji(img, c.get("emoji", "🚢"), W - X - 130, 250, 240)
    y = _headline(d, c.get("headline", ""), c.get("highlight", ""), X, 420, MAXW, True) + 30
    if c.get("subtitle"):
        y = _text_block(d, c["subtitle"], _font("regular", 40), GREY, X, y, MAXW, 3)
    y += 50
    d.rounded_rectangle([X, y, X + 420, y + 84], radius=42, fill=ORANGE)
    d.text((X + 210, y + 42), "Swipe to learn →", font=_font("bold", 36), fill=WHITE, anchor="mm")
    _footer(d, 1, total)
    return img


def point_slide(p, n, total, number):
    img = Image.new("RGB", (W, H))
    d = _background(img)
    tf, bf, lf, ef = _font("head", 84), _font("regular", 44), _font("regular", 40), _font("regular", 36)
    title = _clip(_wrap(d, p.get("title", "").upper(), tf, MAXW), 3)
    body = _clip(_wrap(d, p.get("text", ""), bf, MAXW), 5) if p.get("text") else []
    bullets = [_clip(_wrap(d, b, lf, MAXW - 76), 2) for b in (p.get("bullets") or [])[:4]]
    example = _clip(_wrap(d, p.get("example", ""), ef, MAXW - 60), 3) if p.get("example") else []

    blocks_h = (150 + len(title) * 92 + 70 + len(body) * 58 + (20 if body else 0)
                + sum(len(b) * 52 + 18 for b in bullets) + (90 + len(example) * 46 + 30 if example else 0))
    y = max(90, (H - 110 - blocks_h) // 2)

    d.ellipse([X, y, X + 130, y + 130], fill=GOLD)
    d.text((X + 65, y + 65), f"{number:02d}", font=_font("head", 70), fill=NAVY, anchor="mm")
    _put_emoji(img, p.get("emoji", ""), W - X - 90, y + 65, 160)
    y += 160
    for line in title:
        d.text((X, y), line, font=tf, fill=NAVY)
        y += 92
    y += 14
    d.rectangle([X, y, X + 140, y + 10], fill=ORANGE)
    y += 50
    for line in body:
        d.text((X, y), line, font=bf, fill=INK)
        y += 58
    y += 20 if body else 0
    for lines in bullets:
        _check_badge(d, X, y + 4, 22)
        for line in lines:
            d.text((X + 70, y), line, font=lf, fill=INK)
            y += 52
        y += 18
    if example:
        y += 30
        d.rounded_rectangle([X, y, W - X, y + 70 + len(example) * 46], radius=20, fill=SOFT_BLUE,
                            outline=(178, 205, 236), width=2)
        d.text((X + 30, y + 20), "EXAMPLE", font=_font("bold", 28), fill=BLUE)
        for i, line in enumerate(example):
            d.text((X + 30, y + 60 + i * 46), line, font=ef, fill=INK)
    _footer(d, n, total)
    return img


def summary_slide(c, n, total):
    img = Image.new("RGB", (W, H))
    d = _background(img)
    _pill(d, "QUICK RECAP", X, 90, NAVY, WHITE)
    y = 200
    for line in _clip(_wrap(d, (c.get("summary_title") or "Save this checklist").upper(), _font("head", 72), MAXW), 2):
        d.text((X, y), line, font=_font("head", 72), fill=NAVY)
        y += 80
    y += 30
    items = [p.get("title", "") for p in c.get("points", [])][:7]
    box_h = 50 + len(items) * 86
    d.rounded_rectangle([X, y, W - X, y + box_h], radius=24, fill=CARD, outline=LINE, width=2)
    yy = y + 30
    for it in items:
        _check_badge(d, X + 30, yy + 4, 22)
        _text_block(d, it, _font("bold", 36), NAVY, X + 100, yy + 2, MAXW - 140, 1)
        yy += 86
    y += box_h + 40
    if c.get("takeaway"):
        tf = _font("regular", 34)
        lines = _clip(_wrap(d, c["takeaway"], tf, MAXW - 60), 3)
        d.rounded_rectangle([X, y, W - X, y + 80 + len(lines) * 44], radius=20, fill=SOFT_BLUE)
        d.text((X + 30, y + 22), "KEY TAKEAWAY", font=_font("bold", 30), fill=BLUE)
        for i, line in enumerate(lines):
            d.text((X + 30, y + 66 + i * 44), line, font=tf, fill=INK)
    _footer(d, n, total)
    return img


def end_slide(c, n, total):
    img = Image.new("RGB", (W, H))
    d = _background(img)
    _put_emoji(img, "🌍", W // 2, 330, 220)
    y = 520
    for line in ["FOUND THIS USEFUL?"]:
        d.text((W // 2, y), line, font=_font("head", 90), fill=NAVY, anchor="ma")
    y += 140
    for em, t in (("💾", "Save it for your next shipment"), ("🔁", "Share it with your team"),
                  ("➕", f"Follow {NAME}")):
        _put_emoji(img, em, X + 60, y + 30, 56)
        _text_block(d, t, _font("bold", 40), INK, X + 120, y + 6, MAXW - 140, 1)
        y += 100
    if c.get("question"):
        y += 30
        qf = _font("regular", 34)
        lines = _clip(_wrap(d, c["question"], qf, MAXW - 60), 3)
        d.rounded_rectangle([X, y, W - X, y + 50 + len(lines) * 44], radius=20, fill=ORANGE)
        for i, line in enumerate(lines):
            d.text((W // 2, y + 25 + i * 44), line, font=qf, fill=WHITE, anchor="ma")
    _footer(d, n, total, last=True)
    return img


def make_carousel(c: dict, base: str):
    """Returns (pdf_path, [png paths])."""
    points = (c.get("points") or [])[:7]
    total = len(points) + 3
    slides = [cover_slide(c, total)]
    for i, p in enumerate(points, 1):
        slides.append(point_slide(p, i + 1, total, i))
    slides.append(summary_slide(c, total - 1, total))
    slides.append(end_slide(c, total, total))
    os.makedirs(os.path.dirname(os.path.abspath(base)), exist_ok=True)
    pngs = []
    for i, im in enumerate(slides, 1):
        path = f"{base}_{i:02d}.png"
        im.save(path, "PNG", optimize=True)
        pngs.append(path)
    pdf = f"{base}.pdf"
    slides[0].save(pdf, "PDF", save_all=True, append_images=slides[1:], resolution=150)
    return pdf, pngs


SAMPLE = {
    "series": "First Shipment Series",
    "headline": "5 Steps To Ship Your First Export Order",
    "highlight": "5 Steps",
    "subtitle": "From signed order to money in your bank, in the right order",
    "emoji": "🚢",
    "points": [
        {"title": "Confirm the order in writing", "emoji": "📝",
         "text": "Send a Proforma Invoice and get it signed before you buy raw material.",
         "bullets": ["Product, HS code, quantity", "Price and Incoterm (FOB / CIF)", "Payment terms"],
         "example": "Buyer signs PI for 1,000 kg at USD 2.10/kg FOB Mundra, 30% advance."},
        {"title": "Fix safe payment terms", "emoji": "🏦",
         "text": "With a new buyer, never ship on open credit.",
         "bullets": ["Advance payment, or", "Letter of Credit (LC) from a good bank"]},
        {"title": "Book freight early", "emoji": "🚢",
         "text": "Get the booking confirmation and note both cut-off dates.",
         "bullets": ["Cargo cut-off", "Document cut-off"]},
        {"title": "Clear customs through your CHA", "emoji": "🛃",
         "text": "Your CHA files the Shipping Bill. Goods load only after Let Export Order."},
        {"title": "Check the B/L draft", "emoji": "📄",
         "text": "A wrong name or port on the Bill of Lading can block your payment.",
         "example": "Consignee name must match the LC exactly, letter by letter."},
    ],
    "summary_title": "First shipment checklist",
    "takeaway": "One mismatch between invoice, packing list and B/L can delay both cargo and money.",
    "question": "Which step confused you the most?",
}

if __name__ == "__main__":
    pdf, pngs = make_carousel(SAMPLE, "drafts/sample_carousel")
    print(pdf, len(pngs))
