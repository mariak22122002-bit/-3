from pathlib import Path
import json,subprocess
from pyproj import Geod
ROOT=Path(__file__).resolve().parent
read=lambda p:json.loads(p.read_text())
subprocess.run([__import__('sys').executable,str(ROOT/'geometry/camera_heading_recommendations.py')],check=True,capture_output=True,text=True)
geo={r['point_id']:r for r in read(ROOT/'geometry/point_plan.json')['points']}
recs={r['point_id']:r for r in read(ROOT/'geometry/camera_heading_recommendations.json')['recommendations']}
old={r['point_id']:r for r in read(ROOT/'plans.json')} if (ROOT/'plans.json').exists() else {}
done={r['point_id']:r for r in read(ROOT/'rendered.json')} if (ROOT/'rendered.json').exists() else {}
out=[];g=Geod(ellps='WGS84')
for m in read(ROOT/'matches_selected.json' if (ROOT/'matches_selected.json').exists() else ROOT/'matches_initial.json'):
    if not m.get('panorama_id'):continue
    if m['point_id'] not in recs:continue  # Acquisition can add a row while this read-only geometry pass runs.
    p=geo[m['point_id']];r=recs[m['point_id']]
    headings=done[m['point_id']]['headings'] if m['point_id'] in done and done[m['point_id']]['panorama_id']==m['panorama_id'] else r['recommended_headings_at_camera']
    bearing_osm_id=r['preferred_road_at_camera']['osm_id']
    if m['point_id']=='H02':headings=[59.7125,239.7125];bearing_osm_id=244760092
    shift=g.inv(m['original_longitude'],m['original_latitude'],m['longitude'],m['latitude'])[2]
    out.append(dict(m,source_fid=p['source_fid'],site_id=p['site_id'],function=p['function'],space=p['space'],
        headings=headings,shift_m=round(shift,2),source_spatial_warnings=p['spatial_warnings'],spatial_warnings=r['warnings'],
        inside_source_boundary=r['inside_source_boundary'],outside_boundary_distance_m=r['outside_boundary_distance_m'],
        bearing_osm_id=bearing_osm_id,reason=m.get('selection_note',old.get(m['point_id'],{}).get('reason','Ближайшая доступная панорама к исходной точке. Направления выбраны вдоль прохода в фактических координатах камеры и проверяются по фотографиям.'))))
(ROOT/'plans.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
print('PLANS',len(out),'max_shift',max(r['shift_m'] for r in out))
