"""Redraw the README figures. Requires Python and Pillow; run from any directory.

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


# Horizontal extents of the retained ink in the SEE example at nominal placement.
SEE_BODY = ((549.7, 579.4, 650.5, 685.1), (559.6, 579.4, 660.4, 685.1),
            (564.5, 589.3, 660.4, 685.1), (549.7, 589.3, 650.5, 685.1))


def architecture():
    p = Plate(756, PAPER)
    p.text(43, 36, "FINTABNET   /   SEE 2012   /   LOCAL LOOKUP", 17, "mono", GREEN)
    p.text(40, 88, "How the verifier finds one cell", 48, "serif")

    # Page-coordinate widths use one scale. Vertical spacing and text are schematic.
    p.box(40, 146, 532, 477, "#ffffff", HAIR, radius=12)
    p.text(63, 180, "Printed table", 26, "bold")
    p.text(63, 216, "Word positions on the PDF page", 20, color=SOFT)

    def x(v):
        return 250 + (v - 549.7) * 1.72

    a, b, c, d = (x(v) for v in SEE_BODY[-1])
    left, right = (a + b) / 2, (c + d) / 2
    p.box(a, 243, b, 422, "#e1efd5")
    p.box(c, 243, d, 422, "#edf0ed")
    p.line(a, 243, a, 422, "#8fae84")
    p.line(b, 243, b, 422, "#8fae84")
    for middle, label, colour in ((left, "2012", GREEN), (right, "2011", SOFT)):
        p.text(middle, 260, label, 23, "bold", colour, "mm")
    p.line(63, 283, 507, 283)
    p.text(63, 322, "Peer rows", 20, color=SOFT)
    for y, (lo, hi, lo2, hi2) in zip((303, 325, 347), SEE_BODY[:3]):
        p.box(x(lo), y-3, x(hi), y+3, GREEN, radius=2)
        p.box(x(lo2), y-3, x(hi2), y+3, "#77857e", radius=2)
    p.text((b+c)/2, 317, "gutter", 17, "mono", SOFT, "mm")
    p.line(b+6, 335, c-6, 335, "#91a198")
    for edge in (b+6, c-6):
        p.line(edge, 331, edge, 339, "#91a198")
    p.line(63, 369, 507, 369)
    p.text(63, 397, "Total", 24, "bold")
    p.text(left, 397, "$4.6", 27, "bold", GREEN, "mm")
    p.text(right, 397, "$9.8", 26, "serif", INK, "mm")
    p.text(63, 451, "Shading shows the inferred column spans.", 20, color=SOFT)

    def arrow_right(x0, x1, y):
        p.line(x0, y, x1, y, GREEN, 2)
        p.line(x1-8, y-5, x1, y, GREEN, 2)
        p.line(x1-8, y+5, x1, y, GREEN, 2)

    def arrow_down(x, y0, y1):
        p.line(x, y0, x, y1, GREEN, 2)
        p.line(x-5, y1-8, x, y1, GREEN, 2)
        p.line(x+5, y1-8, x, y1, GREEN, 2)

    p.box(580, 146, 999, 222, "#ffffff", HAIR, radius=10)
    p.text(603, 170, "Locate the row", 24, "bold")
    p.text(603, 200, "Row label + quotation select Total.", 20, color=SOFT)
    arrow_down(790, 223, 246)
    p.box(580, 250, 999, 361, "#ebf2e6", "#a9c2a2", radius=10)
    p.text(603, 277, "Test the virtual column", 24, "bold", GREEN)
    p.text(603, 309, "Project the body ink onto the x-axis.", 20, color=INK)
    p.text(603, 336, "2012 and $4.6 meet the same span.", 20, color=INK)
    arrow_right(533, 576, 305)
    arrow_down(790, 362, 385)
    p.box(580, 389, 999, 477, "#ffffff", HAIR, radius=10)
    p.text(603, 417, "Select the printed entry", 24, "bold")
    p.text(603, 450, "$4.6", 25, "bold", GREEN)
    p.text(686, 451, "PDF words 359 and 360", 20, color=SOFT)
    arrow_down(790, 478, 508)

    p.box(40, 513, 999, 723, DARK, radius=12)
    p.text(64, 551, "Compare after selection", 32, "serif", WHITE)
    for x0, label in ((67, "Claimed amount"), (374, "Selected entry"), (712, "Verdict")):
        p.text(x0, 596, label, 19, "body", "#c5d5c9")
    p.line(65, 618, 971, 618, "#496055")
    for y, claim, result, tone in ((647, "$4.6", "Approved", MINT), (690, "$9.8", "Withheld", LILAC)):
        p.text(66, y, claim, 24, "mono", WHITE)
        p.text(374, y, "$4.6", 24, "mono", WHITE)
        p.text(712, y, result, 23, "bold", tone)
    p.save("table-lookup-architecture")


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
    for i, (l,r,s,t) in enumerate(SEE_BODY):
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


def rag_pipeline():
    p = Plate(724, PAPER)
    p.text(42, 36, "EVIDENCE CITATIONS IN A RAG PIPELINE", 17, "mono", GREEN)
    p.text(40, 96, "Check the answer before it is shown", 44, "serif")
    p.text(43, 146, "The engine reads the model's citation records and the passages the retriever authorized.", 20, color=SOFT)
    left, right, label_x, note_x, arrow_x = 40, 700, 64, 292, 150
    steps = (
        ("Documents", "PDF pages and text passages"),
        ("Retriever", "selects the passages an answer may cite"),
        ("LLM", "writes the answer and its citation records"),
        ("Evidence Citations", "checks each claim with deterministic rules"),
        ("Verified answer", "claim verdicts, cited words and an audit"),
    )
    tops = [190 + 94 * i for i in range(len(steps))]
    for i, ((label, note), top) in enumerate(zip(steps, tops)):
        engine = label == "Evidence Citations"
        p.box(left, top, right, top + 64, "#e1efd5" if engine else "#ffffff",
              GREEN if engine else HAIR, 2 if engine else 1, radius=10)
        p.text(label_x, top + 32, label, 23, "bold", GREEN if engine else INK)
        p.text(note_x, top + 32, note, 19, color=INK if engine else SOFT)
        if i:
            p.line(arrow_x, tops[i - 1] + 64, arrow_x, top - 2, "#7d9185", 2)
            p.d.polygon(p.xy(arrow_x - 7, top - 11, arrow_x + 7, top - 11, arrow_x, top - 1), fill="#7d9185")
    # Dashed link: the retriever's authorized passages go straight to the verifier.
    side, y0, y1 = 744, tops[1] + 32, tops[3] + 32
    p.line(right, y0, side, y0, GREEN, 2)
    y = y0
    while y < y1:
        p.line(side, y, side, min(y + 10, y1), GREEN, 2)
        y += 18
    p.line(side, y1, right + 12, y1, GREEN, 2)
    p.d.polygon(p.xy(right + 13, y1 - 7, right + 13, y1 + 7, right + 2, y1), fill=GREEN)
    for k, words in enumerate(("authorized passages", "and PDF pages", "from the retriever")):
        p.text(side + 20, tops[2] + 6 + 26 * k, words, 19, "body", GREEN)
    p.line(44, 664, 991, 664)
    p.text(44, 692, "Only PDF table attribution has been evaluated on the blind panels.", 18, color=SOFT)
    p.save("rag-pipeline")


if __name__ == "__main__":
    indonesia()
    architecture()
    gutter()
    wrong_row()
    results()
    rag_pipeline()
