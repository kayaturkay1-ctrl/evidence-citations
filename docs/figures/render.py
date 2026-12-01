"""Redraw the four README figures. Requires Python and Pillow; run from any directory.

The two case diagrams are original redraws. No source-page image is embedded.
The SEE fragment and span endpoints are the horizontal vector marks in the
study's Fig. 3, at its nominal placement, rounded to one figure point decimal.
The P1 diagram uses a common vertical scale for the reference and the proposal.
The comparison figure reads the public study aggregates in this repository.
"""
import json
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parents[1] / "evaluation" / "results"
W, SCALE = 1040, 2
PAPER, INK, SOFT = "#f7f6f1", "#172824", "#435a53"
HAIR, GREEN = "#c4cec4", "#1a634f"
DARK, WHITE, MINT, LILAC = "#122923", "#f3f5e9", "#c5e99b", "#ddc9fb"
FONTS = {
    "body": ("segoeui.ttf", "DejaVuSans.ttf"),
    "bold": ("segoeuib.ttf", "DejaVuSans-Bold.ttf"),
    "serif": ("georgia.ttf", "DejaVuSerif.ttf"),
    "mono": ("consola.ttf", "DejaVuSansMono.ttf"),
}


@lru_cache(maxsize=None)
def font(size, face):
    for name in FONTS[face]:
        for candidate in (name, f"C:/Windows/Fonts/{name}",
                          f"/usr/share/fonts/truetype/dejavu/{name}"):
            try:
                return ImageFont.truetype(candidate, size * SCALE)
            except OSError:
                continue
    raise RuntimeError(f"Install a font from {FONTS[face]}")


class Plate:
    def __init__(self, height, background):
        self.im = Image.new("RGB", (W * SCALE, height * SCALE), background)
        self.d = ImageDraw.Draw(self.im)

    def xy(self, *coordinates):
        return tuple(round(p * SCALE) for p in coordinates)

    def text(self, x, y, value, size=22, face="body", color=INK, anchor="lm"):
        f = font(size, face)
        pos = self.xy(x, y)
        box = self.d.textbbox(pos, str(value), font=f, anchor=anchor)
        if box[0] < 0 or box[1] < 0 or box[2] > self.im.width or box[3] > self.im.height:
            raise ValueError(f"Text outside canvas: {value}")
        self.d.text(pos, str(value), font=f, fill=color, anchor=anchor)

    def box(self, x, y, x1, y1, fill=None, edge=None, width=1, radius=0):
        self.d.rounded_rectangle(self.xy(x, y, x1, y1), fill=fill, outline=edge,
                                 width=width * SCALE, radius=radius * SCALE)

    def line(self, x, y, x1, y1, color=HAIR, width=1):
        self.d.line(self.xy(x, y, x1, y1), fill=color, width=width*SCALE)

    def save(self, stem):
        self.im.save(HERE / f"{stem}.png", optimize=True)


def indonesia():
    p = Plate(470, DARK)
    p.text(45, 37, "ICDAR 2013   /   US-020   /   PAGE 4", 17, "mono", "#a9cab7")
    p.text(42, 105, "Which 158 did the claim cite?", 56, "serif", WHITE)
    p.line(46, 159, 994, 159, "#4e675b")
    p.text(48, 213, "Country", 23, color="#c6d6c9")
    for x, label in ((518, "Schools in the"), (830, "Eligible schools in the")):
        p.text(x, 200, label, 23, "body", WHITE, "mm")
        p.text(x, 230, "original sample", 23, "body", WHITE, "mm")
    p.line(46, 260, 994, 260, "#4e675b")
    p.text(46, 312, "Indonesia", 37, "serif", WHITE)
    for x, fill, border, letters in ((518, MINT, MINT, DARK), (830, None, LILAC, LILAC)):
        p.box(x-85, 276, x+85, 350, fill, border, 2, 8)
        p.text(x, 309, "158", 50, "serif", letters, "mm")
        p.line(x, 351, x, 375, border, 2)
    p.text(518, 398, "Local · reference cell", 23, "bold", MINT, "mm")
    p.text(830, 398, "Docling grid · next cell", 23, "bold", LILAC, "mm")
    p.text(518, 435, "PDF word 198", 19, "mono", WHITE, "mm")
    p.text(830, 435, "PDF word 199", 19, "mono", WHITE, "mm")
    p.save("which-158")


def gutter():
    p = Plate(577, PAPER)
    p.text(42, 36, "FINTABNET   /   SEE 2012   /   PAGE FILE 129", 17, "mono", GREEN)
    p.text(40, 100, "How whitespace defines a column", 48, "serif")
    p.text(43, 155, "Each horizontal mark is the width of printed ink on one body line.", 23, color=SOFT)
    # One affine transform for the two spans and every retained body fragment.
    def x(v):
        return 378 + (v - 549.7) * 4.12

    a, b = x(549.7), x(589.3)
    c, d = x(650.5), x(685.1)
    left, right = (a+b)/2, (c+d)/2
    p.box(a, 205, b, 453, "#dceccf")
    p.box(c, 205, d, 453, "#e5e8e1")
    p.line(a, 205, a, 454, "#80a77b")
    p.line(b, 205, b, 454, "#80a77b")
    p.text(44, 225, "Heading", 21, "body", SOFT)
    p.text(left, 225, "2012", 28, "bold", GREEN, "mm")
    p.text(right, 225, "Adjacent", 20, "body", SOFT, "mm")
    p.line(44, 252, 991, 252)
    pairs = ((549.7,579.4,650.5,685.1), (559.6,579.4,660.4,685.1),
             (564.5,589.3,660.4,685.1), (549.7,589.3,650.5,685.1))
    for i, (l,r,s,t) in enumerate(pairs):
        y = 282 + i*31
        if i < 3:
            p.text(44,y, f"Peer row {i+1}", 20, color=SOFT)
        else:
            p.text(44,y,"Cited row · Total",22,"bold")
        p.box(x(l), y-4, x(r), y+4, GREEN, radius=3)
        p.box(x(s), y-4, x(t), y+4, "#6f7d76", radius=3)
    p.line(44, 401, 991, 401)
    p.text(44, 429, "Printed entry", 21, color=SOFT)
    p.text(left,429,"$4.6",31,"serif",INK,"mm")
    p.text(right,429,"$9.8",31,"serif",INK,"mm")
    mid=(b+c)/2
    p.line(b, 478, c, 478, "#6d8477", 1)
    p.line(b, 472, b, 484, "#6d8477", 1)
    p.line(c, 472, c, 484, "#6d8477", 1)
    p.text(mid, 500, "persistent gutter", 18, "mono", GREEN, "mm")
    p.line(44, 523, 991, 523)
    p.text(44, 548, "Horizontal positions follow the reported projection. Row spacing is schematic.", 18, color=SOFT)
    p.save("body-gutter")


def wrong_row():
    p = Plate(419, "#ecf2f3")
    p.text(42, 36, "PUBTABLES-1M   /   P1 HOLDOUT", 17, "mono", "#375f70")
    p.text(40, 99, "Right heading. Different row.", 51, "serif")
    p.text(44, 157, "Both proposals used this column.", 23, color=SOFT)
    x = 440
    p.box(x-52, 189, x+52, 381, "#dbe6e7")
    p.line(x, 193, x, 381, "#8da6aa")
    # Same y scale for the two marks. Reference row centre is about 224 pt.
    def y(v):
        return 242 + (v-224)*2
    for yy, claim, tag, fill in (
        (y(224), "Reference row", "Local · approved", GREEN),
        (y(277.7), "Lower row", "Docling grid · withheld", "#695281"),
    ):
        p.line(45, yy, 990, yy, "#afc0c1")
        p.box(39, yy-25, 253, yy+25, "#ecf2f3")
        p.text(44, yy, claim, 24)
        p.box(x-26, yy-10, x+26, yy+10, fill, radius=3)
        p.box(600, yy-24, 995, yy+24, "#ecf2f3")
        p.text(610, yy, tag, 25, "bold", fill)
    p.save("different-row")


def results():
    p = Plate(525, PAPER)
    p.text(42, 36, "THREE PANELS HELD OUT FROM VERIFIER DEVELOPMENT", 17, "mono", GREEN)
    p.text(40, 100, "Claims approved at the audited cell", 47, "serif")
    p.text(43, 153, "Counts out of eligible claims. Whiskers show the paired 95% cluster interval.", 22, color=SOFT)
    for xh, label in ((352,"Local"), (492,"Docling grid"), (783,"Difference (pp)")):
        p.text(xh, 199, label, 19, "bold", INK, "mm")
    x=lambda v: 630 + 4.2*v
    p.line(x(0), 216, x(0), 395, "#7d9185", 2)
    for v in (0,20,40,60):
        p.text(x(v), 420, str(v), 18, "mono", SOFT, "mm")
        if v:
            p.line(x(v), 216, x(v), 395, "#d3d9d0")
    for i,(panel,name) in enumerate((("P1","Article holdout"),("P2","Issuer holdout"),("P3","Journal holdout"))):
        data=json.loads((RESULTS/f"{panel}.json").read_bytes())
        s=data["primary_local_minus_docling"]
        v=s["pp"]; lo,hi=s["ci95_pp"]; y=236+66*i
        p.text(44,y,panel,22,"mono",GREEN)
        p.text(94,y,name,21)
        for arm, col in (("local",352),("docling",492)):
            n=data["arms"][arm]["simple_plain"]["approved_strict"]
            p.text(col,y,f"{n}/{s['n']}",22,"mono",INK,"mm")
        p.line(x(lo),y,x(hi),y,GREEN,4)
        for a in (lo,hi): p.line(x(a),y-9,x(a),y+9,GREEN,2)
        p.box(x(v)-8,y-8,x(v)+8,y+8,DARK,radius=8)
        p.text(991,y,f"{v:+.1f}",25,"bold",INK,"rm")
    p.line(44, 452, 991, 452)
    p.text(44, 481, "Positive values favor local lookup over the Docling grid.", 21, color=INK)
    p.text(44, 508, "P2 all-word sensitivity: +39.5 points. The P3 interval includes zero.", 18, color=SOFT)
    p.save("audited-coverage")


if __name__ == "__main__":
    indonesia()
    gutter()
    wrong_row()
    results()
