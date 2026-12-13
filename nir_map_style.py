"""Единый стиль карт НИР (по образцу «Голодай · точки съёмки и зоны видимости»).

Белая основа OSM: здания #D6D8D8, озеленение #F0F4EC, вода #E6F0F4, улицы — светло-серые линии с белой серединой.
Пространства — тёмный пунктир без заливки. Точки — цветные кружки с белой обводкой, подписи — белые плашки
с жирным цветным номером и серой второй строкой, к точке ведёт тонкая выноска цвета точки.
Шрифт Liberation Sans (аналог Arial). Заголовок, подзаголовок и пояснение сверху, примечания и источник снизу.
Север вверх, масштабная линейка слева внизу, проекция UTM 36N (EPSG:32636).

Использование: exec(open("nir_map_style.py").read()) или import, затем setup(), load_layers(root), basemap(...).
"""
import json
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
from matplotlib.collections import PolyCollection, LineCollection
from matplotlib.offsetbox import AnnotationBbox, TextArea, VPacker
from matplotlib.transforms import Bbox, offset_copy
import pyproj

INK = "#26383E"        # заголовок, линейка, рамки врезок
TEXT = "#33444A"       # подзаголовок, примечания
NOTE = "#72848A"       # пояснение под подзаголовком, источник
SUB = "#4A5A60"        # вторая строка подписи, названия пространств, пунктир
FRAME = "#9AA3A6"      # рамка карты
BUILDING, BUILDING_EDGE = "#D6D8D8", "#C4CCCC"
GREEN, WATER = "#F0F4EC", "#E6F0F4"
ROAD, ROAD_MINOR = "#C9D1CF", "#D6DCDA"
OTHER_POINT = "#A7B0B2"
# цвета точек (как в образце): синий, фиолетовый, оливковый, зелёный, коричневый, индиго, бирюзовый
POINT_COLORS = ["#447CA0", "#8C58A8", "#748440", "#408C68", "#A8732E", "#6868B4", "#2E8C82"]
FONT = "Liberation Sans"
SIZES = dict(title=17, subtitle=11.5, note=9, panel=11, label=9, label_sub=7.5, space=8, footer=9, source=7.5)
HALO = [pe.withStroke(linewidth=2.4, foreground="white")]
TR = pyproj.Transformer.from_crs(4326, 32636, always_xy=True)


def setup():
    plt.rcParams.update({"font.family": FONT, "font.size": SIZES["label"], "axes.linewidth": 0.8,
                         "savefig.facecolor": "white", "figure.facecolor": "white"})


def xy(coords):
    a = np.asarray(coords, float)[:, :2]
    x, y = TR.transform(a[:, 0], a[:, 1])
    return np.column_stack([x, y])


def _polys(feats):
    out = []
    for f in feats:
        g = f["geometry"]
        if g["type"] == "Polygon":
            out.append(xy(g["coordinates"][0]))
        elif g["type"] == "MultiPolygon":
            out += [xy(p[0]) for p in g["coordinates"]]
    return out


def _lines(feats):
    out = []
    for f in feats:
        g = f["geometry"]
        if g["type"] == "LineString":
            out.append(xy(g["coordinates"]))
        elif g["type"] == "MultiLineString":
            out += [xy(c) for c in g["coordinates"]]
    return out


def load_layers(root, prefix="vasileostrovsky"):
    """Слои OSM из папки osm_layers проекта → координаты UTM 36N."""
    L = {k: json.load(open(f"{root}/osm_layers/{prefix}_{k}.geojson"))["features"]
         for k in ["buildings", "green", "water", "roads", "metro"]}
    major = {"primary", "secondary", "tertiary", "trunk", "primary_link", "secondary_link", "tertiary_link"}
    return dict(bld=_polys(L["buildings"]), grn=_polys(L["green"]), wat=_polys(L["water"]), watl=_lines(L["water"]),
                rd_maj=_lines([f for f in L["roads"] if f["properties"].get("highway") in major]),
                rd_min=_lines([f for f in L["roads"] if f["properties"].get("highway") not in major]),
                metro=_metro_entrances(L["metro"]))


def _metro_entrances(feats):
    """Метро на карте — по выходам (railway=subway_entrance), а не по точке станции: точка station в OSM стоит
    над подземным залом и может быть в 200 м от вестибюля. Выходы одной станции сводятся в один знак."""
    groups = {}
    for f in feats:
        p, g = f["properties"], f["geometry"]
        if g["type"] == "Point" and p.get("railway") == "subway_entrance" and p.get("name"):
            groups.setdefault(p["name"], []).append(g["coordinates"])
    return [(name, xy(pts).mean(axis=0)) for name, pts in groups.items()]


def basemap(ax, ext, L, metro=True):
    """Основа: вода, озеленение, улицы (серые с белой серединой), здания; рамка и север вверх."""
    x0, x1, y0, y1 = ext
    keep = lambda P: [p for p in P if p[:, 0].max() > x0 and p[:, 0].min() < x1 and p[:, 1].max() > y0 and p[:, 1].min() < y1]
    ax.add_collection(PolyCollection(keep(L["wat"]), facecolor=WATER, edgecolor="none", zorder=0))
    ax.add_collection(LineCollection(keep(L["watl"]), colors=WATER, linewidths=2.0, zorder=0))
    ax.add_collection(PolyCollection(keep(L["grn"]), facecolor=GREEN, edgecolor="none", zorder=1))
    ax.add_collection(LineCollection(keep(L["rd_min"]), colors=ROAD_MINOR, linewidths=0.45, zorder=2))
    ax.add_collection(LineCollection(keep(L["rd_maj"]), colors=ROAD, linewidths=2.6, zorder=2, capstyle="round"))
    ax.add_collection(LineCollection(keep(L["rd_maj"]), colors="white", linewidths=1.7, zorder=2.1, capstyle="round"))
    ax.add_collection(PolyCollection(keep(L["bld"]), facecolor=BUILDING, edgecolor=BUILDING_EDGE, linewidths=0.25, zorder=3))
    if metro:
        for name, (mx, my) in L["metro"]:
            if x0 < mx < x1 and y0 < my < y1:
                ax.scatter(mx, my, s=95, marker="o", facecolor="white", edgecolor=SUB, linewidths=0.9, zorder=6)
                ax.text(mx, my, "М", ha="center", va="center", fontsize=SIZES["label_sub"], color=SUB, fontweight="bold", zorder=7)
    ax.set_xlim(x0, x1); ax.set_ylim(y0, y1); ax.set_aspect("equal")
    ax.set_xticks([]); ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(True); sp.set_color(FRAME); sp.set_linewidth(0.8)


def spaces(ax, polys):
    """Границы пространств: тёмный пунктир без заливки."""
    for p in polys:
        ax.plot(p[:, 0], p[:, 1], color=SUB, lw=1.1, ls=(0, (3.5, 2.5)), zorder=4)


def scale_bar(ax, ext, length, label=None, pos=(0.04, 0.05)):
    """Масштабная линейка (по умолчанию слева внизу); pos — доли рамки. Возвращает свои элементы."""
    x0, x1, y0, y1 = ext
    bx, by = x0 + (x1 - x0) * pos[0], y0 + (y1 - y0) * pos[1]
    tick = (y1 - y0) * 0.008
    arts = ax.plot([bx, bx + length], [by, by], color=INK, lw=1.6, solid_capstyle="butt", zorder=12)
    for xx in (bx, bx + length):
        arts += ax.plot([xx, xx], [by - tick, by + tick], color=INK, lw=1.2, zorder=12)
    t = ax.text(bx, by + (y1 - y0) * 0.022, label or f"{length} м", ha="left", va="bottom", fontsize=SIZES["label"], color=INK, zorder=12)
    t.set_bbox(dict(boxstyle="square,pad=0.35", fc="white", ec="none", alpha=0.85))
    return arts + [t]


def obstacles_of(artists, renderer, grow=1.15):
    """Рамки элементов (линейка, север, врезки) — чтобы подписи их не закрывали."""
    out = []
    for a in artists:
        bb = a.get_window_extent(renderer)
        out.append(bb.expanded(grow, grow))
    return out


def north_arrow(ax):
    """Север: буква «С» и стрелка в правом верхнем углу рамки (отступы в пунктах, не зависят от размера карты)."""
    t = ax.annotate("С", xy=(1, 1), xycoords="axes fraction", xytext=(-14, -6), textcoords="offset points",
                    ha="center", va="top", fontsize=SIZES["label"], color=INK, zorder=12)
    tip = offset_copy(ax.transAxes, fig=ax.figure, x=-14, y=-20, units="points")
    tail = offset_copy(ax.transAxes, fig=ax.figure, x=-14, y=-42, units="points")
    a = ax.annotate("", xy=(1, 1), xycoords=tip, xytext=(1, 1), textcoords=tail, zorder=12,
                    arrowprops=dict(arrowstyle="-|>,head_width=0.22,head_length=0.45", color=INK, lw=1.0, shrinkA=0, shrinkB=0))
    return [t, a]


def header(fig, title, subtitle=None, note=None, x=0.03, y=0.965):
    fig.text(x, y, title, fontsize=SIZES["title"], fontweight="bold", color=INK, va="top")
    if subtitle:
        fig.text(x, y - 0.045, subtitle, fontsize=SIZES["subtitle"], color=TEXT, va="top")
    if note:
        fig.text(x, y - 0.078, note, fontsize=SIZES["note"], color=NOTE, va="top")


def footer(fig, lines, source=None, x=0.03, y=0.10, step=0.028):
    for i, line in enumerate(lines):
        fig.text(x, y - i * step, line, fontsize=SIZES["footer"], color=TEXT, va="top")
    if source:
        fig.text(x, 0.022, source, fontsize=SIZES["source"], color=NOTE, va="bottom")


def callout(ax, x, y, title, sub, color, placed, others_disp, renderer, dists=(16, 26, 38, 52), zorder=20):
    """Подпись-плашка с выноской: перебирает направления и расстояния, берёт первое место без наложений
    (на другие плашки, препятствия и чужие точки) внутри рамки. Возвращает AnnotationBbox."""
    children = [TextArea(title, textprops=dict(fontsize=SIZES["label"], fontweight="bold", color=color))]
    if sub:
        children.append(TextArea(sub, textprops=dict(fontsize=SIZES["label_sub"], color=SUB)))
    pack = VPacker(children=children, align="left", pad=0, sep=1.5)
    axbb = ax.get_window_extent(renderer)
    own = ax.transData.transform((x, y))
    best = None
    for d in dists:
        for ang in (45, 135, -45, -135, 90, -90, 0, 180, 20, 160, -20, -160, 70, 110, -70, -110):
            a = np.deg2rad(ang); dx, dy = d * np.cos(a), d * np.sin(a)
            ha = 0.0 if dx > 4 else (1.0 if dx < -4 else 0.5)
            va = 0.0 if dy > 4 else (1.0 if dy < -4 else 0.5)
            ab = AnnotationBbox(pack, (x, y), xybox=(dx, dy), xycoords="data", boxcoords="offset points",
                                box_alignment=(ha, va), frameon=True, pad=0.4, zorder=zorder,
                                bboxprops=dict(boxstyle="round,pad=0,rounding_size=0.25", fc="white", ec="none", alpha=0.93),
                                arrowprops=dict(arrowstyle="-", color=color, lw=0.7, shrinkA=0, shrinkB=3.5))
            ax.add_artist(ab)
            bb = ab.get_window_extent(renderer).expanded(1.05, 1.08)
            ab.remove()
            inside = axbb.contains(bb.x0, bb.y0) and axbb.contains(bb.x1, bb.y1)
            hit = sum(bb.overlaps(o) for o in placed)
            cover = sum(bb.x0 - 6 < p[0] < bb.x1 + 6 and bb.y0 - 6 < p[1] < bb.y1 + 6 for p in others_disp)
            score = hit * 10 + cover * 3 + (0 if inside else 100) + d / 100
            if inside and hit == 0 and cover == 0:
                best = (score, dx, dy, ha, va, bb); break
            if best is None or score < best[0]:
                best = (score, dx, dy, ha, va, bb)
        if best and best[0] < 1:
            break
    _, dx, dy, ha, va, bb = best
    ab = AnnotationBbox(pack, (x, y), xybox=(dx, dy), xycoords="data", boxcoords="offset points",
                        box_alignment=(ha, va), frameon=True, pad=0.4, zorder=zorder,
                        bboxprops=dict(boxstyle="round,pad=0,rounding_size=0.25", fc="white", ec="none", alpha=0.93),
                        arrowprops=dict(arrowstyle="-", color=color, lw=0.7, shrinkA=0, shrinkB=3.5))
    ax.add_artist(ab)
    placed.append(bb)
    return ab, best[0]
