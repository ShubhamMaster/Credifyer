import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

W, H = 4.92, 2.50   # inches = 12.5 cm wide
fig = plt.figure(figsize=(W, H), dpi=300)
ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, W); ax.set_ylim(-0.03, H-0.03); ax.axis("off")
FS = 8.2
BLUE, ORG, GRN, GRY = "#e3e6ff", "#ffe9d6", "#dff5e1", "#eeeeee"

def box(x, y, w, h, text, fc, bold=False, fs=FS, rot=0):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.0,rounding_size=0.05", fc=fc, ec="#333", lw=0.8))
    ax.text(x + w/2, y + h/2, text, ha="center", va="center", fontsize=fs, rotation=rot,
            fontweight="bold" if bold else "normal", color="#111", linespacing=1.1)

def arrow(p, q, ls="-"):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=8, lw=0.9, color="#222", linestyle=ls, shrinkA=0, shrinkB=0))

def line(xs, ys):
    ax.plot(xs, ys, color="#222", lw=0.9, solid_capstyle="butt")

# left column
lx, lw, bh = 0.02, 1.20, 0.44
ys = [1.95, 1.30, 0.65, 0.0]
box(lx, ys[0], lw, bh, "Upload\nimage / PDF", BLUE)
box(lx, ys[1], lw, bh, "Ingest\nSHA-256, raster", BLUE)
box(lx, ys[2], lw, bh, "OCR + repair\n(RapidOCR)", BLUE)
box(lx, ys[3], lw, bh, "Field extraction\n(rules)", BLUE)
for a_, b_ in zip(ys[:3], ys[1:]):
    arrow((lx + lw/2, a_), (lx + lw/2, b_ + bh))
mx, mw, mh = 1.58, 1.36, 0.40
my = [1.98, 1.49, 1.0, 0.51, 0.02]
labels = ["Issuer existence", "Role plausibility", "Internal consistency", "Integrity signals", "Image forensics"]
bus = 1.40
line([lx + lw, bus], [ys[3] + bh/2]*2)
line([bus, bus], [min(ys[3] + bh/2, my[-1] + mh/2), my[0] + mh/2])
for y, t in zip(my, labels):
    box(mx, y, mw, mh, t, ORG)
    arrow((bus, y + mh/2), (mx, y + mh/2))
ex, ew = 3.20, 0.42
ey0, ey1 = my[-1], my[0] + mh
box(ex, ey0, ew, ey1 - ey0, "Evidence record", GRN, bold=True, rot=90, fs=8.6)
for y in my:
    arrow((mx + mw, y + mh/2), (ex, y + mh/2))
rx, rw = 3.90, 1.00
box(rx, 1.85, rw, 0.55, "Scoring\nrules", GRN, bold=True)
box(rx, 0.88, rw, 0.70, "Narrator\ntemplate / LLM\n(after verdict)", GRY, fs=7.8)
box(rx, 0.0, rw, 0.44, "Report", BLUE, bold=True)
arrow((ex + ew, 2.125), (rx, 2.125))
arrow((rx + rw/2, 1.85), (rx + rw/2, 1.58))
ax.text(rx + rw/2 + 0.06, 1.715, "verdict", fontsize=7.2, ha="left", va="center", style="italic", color="#333")
arrow((rx + rw/2, 0.88), (rx + rw/2, 0.44))
ax.add_patch(FancyArrowPatch((ex + ew, 1.23), (rx, 1.23), arrowstyle="-|>", mutation_scale=8, lw=0.9, color="#222", linestyle=(0, (3, 2)), shrinkA=0, shrinkB=0))
fig.savefig(r"E:/Reaserch_Paper_work/Credifyer_Certificate_Verification/FINAL_PAPER/6_Project_Poster/assets/architecture.png", facecolor="white", bbox_inches="tight", pad_inches=0.03)
