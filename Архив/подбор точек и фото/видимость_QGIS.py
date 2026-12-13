# Видимость из точек съёмки: плагин Visibility Analysis (Z. Čučković) в QGIS
#
# Как запустить:
#   1. В QGIS должен быть установлен плагин Visibility Analysis (Модули → Управление модулями).
#   2. В проекте должен быть слой точек съёмки. Его имя в панели слоёв впиши ниже в POINTS_LAYER.
#      Подойдёт любой точечный слой: и твои точки без полей, и точки_съёмки.geojson из ноутбука.
#   3. Модули → Консоль Python → кнопка «Показать редактор» → «Открыть сценарий» (этот файл) → ▶ «Выполнить».
#
# Что делает:
#   - строит модель поверхности: здания OSM с высотой (высота из OSM, иначе этажи × 3 м + 1 м, иначе 15 м), земля 0;
#   - если у точек есть поле направления («Направление, °»), считает видимость сектора кадра (направление ± FOV/2);
#     если нет — круговую видимость (360°) из каждой точки;
#   - добавляет в проект слой «Видимость: сколько точек видят клетку» (общий для всех точек);
#   - для каждой точки отдельно: зона видимости (полигон), её площадь, эквивалентный радиус и самое дальнее,
#     что видно. Слой «Зоны видимости точек» и таблица площади_видимости.csv.

import os
import math
import processing
from qgis.core import (QgsProject, QgsVectorLayer, QgsRasterLayer, QgsFeature, QgsField, QgsGeometry,
                       QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsApplication,
                       QgsColorRampShader, QgsRasterShader, QgsSingleBandPseudoColorRenderer, QgsFillSymbol)
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor

# ── Настройки ────────────────────────────────────────────────────────────────
POINTS_LAYER = "Точки съемки"   # имя слоя точек в панели слоёв
BASE = "/Users/mariak/Desktop/Для НИР-3/НИР3_тест"
BUILDINGS = os.path.join(BASE, "osm_layers", "vasileostrovsky_buildings.geojson")
OUT_DIR = os.path.join(BASE, "подбор_точек", "видимость_QGIS")
RADIUS = 100          # м, предельная дальность видимости (как в ноутбуке подбора точек)
FOV = 90              # градусов, угол обзора кадра (нужен, только если у точек есть направление)
OBS_HEIGHT = 1.6      # м, высота глаз над землёй
DEFAULT_HEIGHT = 15   # м, если у здания в OSM нет ни высоты, ни этажности
PIXEL = 1             # м, размер клетки модели поверхности
PER_POINT = True      # True — зона видимости и площадь для каждой точки отдельно (около 1–2 минут на 30 точек)
UTM = QgsCoordinateReferenceSystem("EPSG:32636")   # метры (UTM, зона 36N)

ALG_POINTS, ALG_VIEWSHED = "visibility:createviewpoints", "visibility:viewshed"


def norm(s):
    return str(s).strip().lower().replace("ё", "е")


def find_field(layer, *prefixes):
    for f in layer.fields():
        if any(norm(f.name()).startswith(norm(p)) for p in prefixes):
            return f.name()
    return None


# ── 1. Проверки ──────────────────────────────────────────────────────────────
reg = QgsApplication.processingRegistry()
if reg.algorithmById(ALG_POINTS) is None or reg.algorithmById(ALG_VIEWSHED) is None:
    found = [a.id() for a in reg.algorithms() if a.provider() is not None and a.provider().id() == "visibility"]
    raise Exception("Не нашёл алгоритмы плагина Visibility Analysis. Установи и включи плагин "
                    "(Модули → Управление модулями). Найдено у плагина: " + str(found))

project = QgsProject.instance()
layers = [l for l in project.mapLayers().values() if norm(l.name()) == norm(POINTS_LAYER)]
if not layers:
    layers = [l for l in project.mapLayers().values()
              if isinstance(l, QgsVectorLayer) and "точк" in norm(l.name()) and "съ" in norm(l.name())]
if not layers:
    raise Exception(f"Нет слоя «{POINTS_LAYER}» в проекте: впиши в POINTS_LAYER имя слоя точек, как в панели слоёв.")
points = layers[0]
f_name = find_field(points, "Файл", "name", "назв", "точк")
f_dir = find_field(points, "Направлен", "azimuth", "азимут")
f_area = find_field(points, "Площадь сектора")
SECTOR = f_dir is not None
os.makedirs(OUT_DIR, exist_ok=True)
print(f"Слой точек: {points.name()}, точек: {points.featureCount()}. "
      + (f"Видимость сектора кадра: направление из поля «{f_dir}» ± {FOV // 2}°." if SECTOR
         else "Поля направления нет: считаю круговую видимость (360°) из каждой точки."))

# ── 2. Наблюдатели в метрах ──────────────────────────────────────────────────
tr = QgsCoordinateTransform(points.crs(), UTM, project)
obs = QgsVectorLayer("Point?crs=EPSG:32636", "наблюдатели", "memory")
pr = obs.dataProvider()
fields = [QgsField("id", QVariant.Int), QgsField("name", QVariant.String)]
if SECTOR:
    fields += [QgsField("azim_1", QVariant.Double), QgsField("azim_2", QVariant.Double)]
pr.addAttributes(fields)
obs.updateFields()
info = {}
for f in points.getFeatures():
    fid = int(f.id())
    name = str(f[f_name]) if f_name and f[f_name] not in (None, "") else f"Точка {fid}"
    geom = QgsGeometry(f.geometry())
    geom.transform(tr)
    nf = QgsFeature(obs.fields())
    nf.setGeometry(geom)
    attrs = [fid, name]
    if SECTOR:
        az = float(f[f_dir])
        attrs += [(az - FOV / 2) % 360, (az + FOV / 2) % 360]
    nf.setAttributes(attrs)
    pr.addFeature(nf)
    xy = geom.asPoint()
    info[fid] = {"name": name, "x": xy.x(), "y": xy.y(), "area_nb": f[f_area] if f_area else None}
obs.updateExtents()

# ── 3. Модель поверхности: здания с высотой, земля 0 ─────────────────────────
print("Строю модель поверхности…")
bld = processing.run("native:reprojectlayer", {"INPUT": BUILDINGS, "TARGET_CRS": UTM,
                                               "OUTPUT": "memory:"})["OUTPUT"]
formula = ('coalesce(to_real(regexp_substr("height", \'[0-9.]+\')), '
           'to_real(regexp_substr("building:levels", \'[0-9.]+\')) * 3 + 1, ' + str(DEFAULT_HEIGHT) + ')')
bld = processing.run("native:fieldcalculator", {"INPUT": bld, "FIELD_NAME": "h", "FIELD_TYPE": 0,
                                                "FIELD_LENGTH": 10, "FIELD_PRECISION": 1,
                                                "FORMULA": formula, "OUTPUT": "memory:"})["OUTPUT"]
e = obs.extent()
m = RADIUS + 20
extent = f"{e.xMinimum() - m},{e.xMaximum() + m},{e.yMinimum() - m},{e.yMaximum() + m} [EPSG:32636]"
dsm = os.path.join(OUT_DIR, "модель_поверхности.tif")
processing.run("gdal:rasterize", {"INPUT": bld, "FIELD": "h", "UNITS": 1, "WIDTH": PIXEL, "HEIGHT": PIXEL,
                                  "EXTENT": extent, "NODATA": -9999, "DATA_TYPE": 5, "INIT": 0, "OUTPUT": dsm})

# ── 4. Точки наблюдения для плагина ──────────────────────────────────────────
viewpoints = os.path.join(OUT_DIR, "точки_наблюдения.gpkg")
vp_params = {"OBSERVER_POINTS": obs, "DEM": dsm, "OBSERVER_ID": "id", "RADIUS": RADIUS,
             "OBS_HEIGHT": OBS_HEIGHT, "TARGET_HEIGHT": 0, "OUTPUT": viewpoints}
if SECTOR:
    vp_params.update({"AZIM_1_FIELD": "azim_1", "AZIM_2_FIELD": "azim_2"})
processing.run(ALG_POINTS, vp_params)
vp_layer = QgsVectorLayer(viewpoints, "точки наблюдения", "ogr")

# ── 5. Видимость по всем точкам вместе ───────────────────────────────────────
print("Считаю видимость по всем точкам…")
all_points = os.path.join(OUT_DIR, "видимость_все_точки.tif")
processing.run(ALG_VIEWSHED, {"ANALYSIS_TYPE": 0, "OBSERVER_POINTS": vp_layer, "DEM": dsm,
                              "USE_CURVATURE": False, "REFRACTION": 0.13, "OPERATOR": 0, "OUTPUT": all_points})


def style_counts(layer):
    """0 — прозрачно, 1 точка — светло-синий, 2 — синий, 3 и больше — тёмно-синий."""
    sh = QgsColorRampShader()
    discrete = getattr(QgsColorRampShader, "Discrete", None)
    if discrete is not None:
        sh.setColorRampType(discrete)
    sh.setColorRampItemList([
        QgsColorRampShader.ColorRampItem(0.5, QColor(0, 0, 0, 0), "не видно"),
        QgsColorRampShader.ColorRampItem(1.5, QColor("#9ecae1"), "1 точка"),
        QgsColorRampShader.ColorRampItem(2.5, QColor("#4292c6"), "2 точки"),
        QgsColorRampShader.ColorRampItem(float("inf"), QColor("#08519c"), "3 и больше")])
    rs = QgsRasterShader()
    rs.setRasterShaderFunction(sh)
    layer.setRenderer(QgsSingleBandPseudoColorRenderer(layer.dataProvider(), 1, rs))
    layer.triggerRepaint()


vis_layer = QgsRasterLayer(all_points, "Видимость: сколько точек видят клетку")
style_counts(vis_layer)
project.addMapLayer(QgsRasterLayer(dsm, "Модель поверхности (здания)"))
project.addMapLayer(vis_layer)
print("Готово: слой «Видимость: сколько точек видят клетку» добавлен в проект.")

# ── 6. Каждая точка отдельно: зона видимости, площадь, радиус ────────────────
if PER_POINT:
    from osgeo import gdal, ogr
    import numpy as np
    print("Считаю зону видимости каждой точки…")
    zones = QgsVectorLayer("Polygon?crs=EPSG:32636", "Зоны видимости точек", "memory")
    zp = zones.dataProvider()
    zp.addAttributes([QgsField("id", QVariant.Int), QgsField("name", QVariant.String),
                      QgsField("area_m2", QVariant.Double), QgsField("r_equiv_m", QVariant.Double),
                      QgsField("max_dist_m", QVariant.Double), QgsField("circle_pct", QVariant.Double)])
    zones.updateFields()
    vector_mem = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
    rows = []
    for fid, d in info.items():
        one = processing.run("native:extractbyattribute", {"INPUT": obs, "FIELD": "id", "OPERATOR": 0,
                                                           "VALUE": fid, "OUTPUT": "memory:"})["OUTPUT"]
        one_vp = processing.run(ALG_POINTS, {**vp_params, "OBSERVER_POINTS": one,
                                             "OUTPUT": "TEMPORARY_OUTPUT"})["OUTPUT"]
        out = processing.run(ALG_VIEWSHED, {"ANALYSIS_TYPE": 0, "OBSERVER_POINTS": one_vp, "DEM": dsm,
                                            "USE_CURVATURE": False, "REFRACTION": 0.13, "OPERATOR": 0,
                                            "OUTPUT": "TEMPORARY_OUTPUT"})["OUTPUT"]
        ds = gdal.Open(out)
        a = ds.GetRasterBand(1).ReadAsArray()
        gt = ds.GetGeoTransform()
        vis = (a > 0) & (a <= 1)
        rr, cc = np.nonzero(vis)
        xs = gt[0] + (cc + 0.5) * gt[1]
        ys = gt[3] + (rr + 0.5) * gt[5]
        dist = np.hypot(xs - d["x"], ys - d["y"])
        area = float(vis.sum()) * abs(gt[1] * gt[5])
        r_eq = math.sqrt(area / math.pi)
        max_d = float(dist.max()) if len(dist) else 0.0
        circle = 100 * area / (math.pi * RADIUS ** 2 * (FOV / 360 if SECTOR else 1))
        # полигон зоны видимости
        mem = gdal.GetDriverByName("MEM").Create("", a.shape[1], a.shape[0], 1, gdal.GDT_Byte)
        mem.SetGeoTransform(gt)
        mem.SetProjection(ds.GetProjection())
        band = mem.GetRasterBand(1)
        band.WriteArray(vis.astype(np.uint8))
        vds = vector_mem.CreateDataSource("zone")
        vlyr = vds.CreateLayer("zone")
        vlyr.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))
        gdal.Polygonize(band, band, vlyr, 0)
        parts = [QgsGeometry.fromWkt(ft.GetGeometryRef().ExportToWkt()) for ft in vlyr]
        ds = mem = vds = None
        zone = QgsGeometry.unaryUnion(parts) if parts else QgsGeometry()
        nf = QgsFeature(zones.fields())
        nf.setGeometry(zone)
        nf.setAttributes([fid, d["name"], round(area), round(r_eq, 1), round(max_d, 1), round(circle, 1)])
        zp.addFeature(nf)
        area_nb = d["area_nb"]
        try:
            area_nb = float(area_nb)
        except (TypeError, ValueError):
            area_nb = None
        diff = round(100 * (area - area_nb) / area_nb) if area_nb else None
        rows.append((d["name"], area, r_eq, max_d, circle, area_nb, diff))
        print(f"  {d['name']}: видно {area:.0f} м² ({circle:.0f} % круга {RADIUS} м), "
              f"эквивалентный радиус {r_eq:.0f} м, дальше всего {max_d:.0f} м"
              + (f"; в ноутбуке {area_nb:.0f} м², разница {diff} %" if area_nb else ""))
    zones.updateExtents()
    sym = QgsFillSymbol.createSimple({"color": "66,146,198,60", "outline_color": "8,81,156,200",
                                      "outline_width": "0.3"})
    zones.renderer().setSymbol(sym)
    project.addMapLayer(zones)
    csv_path = os.path.join(OUT_DIR, "площади_видимости.csv")
    with open(csv_path, "w", encoding="utf-8-sig") as fh:
        fh.write("Точка;Площадь видимости, м²;Эквивалентный радиус, м;Дальше всего видно, м;"
                 f"Доля круга {RADIUS} м, %;Площадь по ноутбуку, м²;Разница, %\n")
        for name, area, r_eq, max_d, circle, a_nb, d_ in rows:
            fh.write(f"{name};{round(area)};{round(r_eq)};{round(max_d)};{round(circle)};"
                     f"{'' if a_nb is None else round(a_nb)};{'' if d_ is None else d_}\n")
    print(f"Слой «Зоны видимости точек» добавлен в проект. Таблица: {csv_path}")
