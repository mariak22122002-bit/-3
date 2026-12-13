from pathlib import Path
import hashlib, json, math, sqlite3, zipfile, xml.etree.ElementTree as ET
from qgis.core import QgsApplication, QgsProject, QgsVectorLayer, QgsGeometry, QgsCoordinateReferenceSystem, QgsCoordinateTransform

app = QgsApplication([], False)
app.initQgis()
work = Path(__file__).resolve().parent
stage = work / 'staging/Намыв'
mat = stage / 'материалы_фото'
qdir = mat / 'QGIS'
gpkg = qdir / 'Намыв_точки_для_проверки.gpkg'
manifest_path = mat / 'photo_manifest.json'
context_path = mat / 'review_context.json'
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
before = [sha(manifest_path), sha(context_path)]
m = json.loads(manifest_path.read_text())
project = QgsProject.instance()
assert project.read(str(qdir / 'Намыв_точки_для_проверки.qgz'))
layers = list(project.mapLayers().values())
assert len(layers) == 12 and all(l.isValid() for l in layers)
by = {l.source().split('layername=')[-1]: l for l in layers}
counts = {name: layer.featureCount() for name, layer in by.items()}
assert counts['proposed_cameras'] == 24
assert counts['photo_frames'] == counts['photo_directions'] == counts['visibility_100m'] == 48
assert counts['original_points'] == 14
with sqlite3.connect('file:' + str(gpkg) + '?mode=ro', uri=True) as db:
    assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert not db.execute('PRAGMA foreign_key_check').fetchall()
    camera_status = dict(db.execute('select status,count(*) from proposed_cameras group by status'))
    frame_status = db.execute('select status,selected,count(*) from photo_frames group by status,selected').fetchall()
    cams = {r[0]: r[1:] for r in db.execute('select point_id,longitude,latitude,has_source_point,inside_site,azimuth_1,azimuth_2 from proposed_cameras')}
    photos = [r[0] for r in db.execute('select photo from photo_frames')]
    assert all((qdir / photo).resolve().is_file() for photo in photos)
    assert db.execute('select count(*) from visibility_100m where model_valid=1 and cap_m=100 and hfov=90').fetchone()[0] == 48
    assert db.execute('select sum(selected) from photo_frames').fetchone()[0] == 12
for f in m['frames']:
    lon, lat, has_source, inside, a1, a2 = cams[f['point_id']]
    assert abs(lon-f['longitude']) < 1e-11 and abs(lat-f['latitude']) < 1e-11
    assert abs((a1 if f['photo_number']==1 else a2) - f['azimuth']) < 1e-8
for pid in [f'N{i}' for i in range(24,32)]:
    assert cams[pid][2] == 0 and cams[pid][3] == 1
assert all(f.geometry().isGeosValid() and f.geometry().area() > 0 for f in by['visibility_100m'].getFeatures())
boundary_file = work/'selected_boundary14_REFERENCEWEST.geojson'
boundary_layer = QgsVectorLayer(str(boundary_file), 'reference', 'ogr')
assert boundary_layer.isValid()
expected = next(boundary_layer.getFeatures()).geometry()
expected.transform(QgsCoordinateTransform(boundary_layer.crs(), by['territories'].crs(), project))
actual = next(f.geometry() for f in by['territories'].getFeatures() if f['site_id'] == 14)
diff_area = actual.symDifference(expected).area()
assert diff_area < .001, diff_area
with zipfile.ZipFile(qdir/'Намыв_точки_для_проверки.qgz') as z:
    xml = ET.fromstring(z.read(next(n for n in z.namelist() if n.endswith('.qgs'))))
    data_sources = [n.text for n in xml.findall('.//projectlayers/maplayer/datasource')]
    assert all(s.startswith('./Намыв_точки_для_проверки.gpkg|layername=') for s in data_sources)
hidden = all(not project.layerTreeRoot().findLayer(by[n].id()).itemVisibilityChecked() for n in ('original_points', 'camera_shifts'))
assert hidden
audit = json.loads((qdir/'spatial_audit.json').read_text())
assert audit['dataset_id'] == m['dataset_id']
svg_info={}
for p in (mat/'карты').glob('*.svg'):
    tree=ET.fromstring(p.read_text())
    texts=[''.join(e.itertext()) for e in tree.iter() if e.tag.endswith('}text')]
    labels={s for s in texts if s.startswith('N') and s[1:].isdigit()}
    svg_info[p.name]={'text_nodes':len(texts),'camera_labels':sorted(labels)}
detail_labels=set()
for name, info in svg_info.items():
    if name != 'Карта_Намыва.svg': detail_labels.update(info['camera_labels'])
assert set(cams) <= detail_labels, sorted(set(cams)-detail_labels)
assert before == [sha(manifest_path), sha(context_path)]
result={
 'dataset_id':m['dataset_id'], 'passed':True,
 'qgis_project_reopened':True,'spatial_layer_count':len(layers),
 'layer_feature_counts':counts,'sqlite_integrity_check':'ok','foreign_key_check':[],
 'camera_status_counts':camera_status,'frame_status_selected_counts':frame_status,
 'all_manifest_camera_coordinates_and_azimuths_preserved':True,
 'all_48_sectors_valid':True, 'model_hfov_degrees':90,'model_cap_m':100,
 'model_limitation':'2D building footprints only; no measured photograph depth, tree occlusion, heights or terrain model.',
 'boundary14_referencewest_symmetric_difference_m2':diff_area,
 'boundary14_area_m2':actual.area(),
 'all_8_new_cameras_inside_selected_boundary':True,
 'all_8_new_cameras_without_fictitious_original_positions':True,
 'all_24_camera_ids_on_readable_detail_maps':True,
 'relative_project_data_sources':True,'relative_photos_exist':True,
 'original_and_shift_layers_hidden':hidden,'svg_info':svg_info,
 'manifest_context_unchanged':True,'manifest_sha256':before[0],'context_sha256':before[1],
 'visual_maps_reviewed':False
}
(qdir/'actual_spatial_qa.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(result,ensure_ascii=False,indent=2))
# Avoid interpreter shutdown issues in the QGIS macOS bundle; the OS closes readers.
import os
os._exit(0)
