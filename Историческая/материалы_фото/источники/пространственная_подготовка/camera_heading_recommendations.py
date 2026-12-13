"""Refresh initial route-axis bearings at actual Yandex camera coordinates.

Read-only source and cached panorama metadata; no network calls or photo edits.
"""
from pathlib import Path
import json, math, re
from shapely.geometry import shape, Point
from shapely.ops import transform
from pyproj import Transformer, Geod

HERE=Path(__file__).resolve().parent
WORK=HERE.parent
BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
TO=Transformer.from_crs(4326,32636,always_xy=True).transform
BACK=Transformer.from_crs(32636,4326,always_xy=True).transform
GEOD=Geod(ellps='WGS84')
plan=json.loads((HERE/'point_plan.json').read_text())
by_id={p['point_id']:p for p in plan['points']}
matches_path=WORK/'matches_selected.json' if (WORK/'matches_selected.json').exists() else WORK/'matches_initial.json'
matches=json.loads(matches_path.read_text())
roads=[]
for f in json.loads((BASE/'vasileostrovsky_roads.geojson').read_text())['features']:
    g=shape(f['geometry']);prop=f['properties']
    if prop.get('foot')=='no':continue
    if not (30.265 < g.centroid.x < 30.301 and 59.925 < g.centroid.y < 59.949):continue
    gm=transform(TO,g)
    parts=[gm] if gm.geom_type=='LineString' else list(gm.geoms) if gm.geom_type=='MultiLineString' else []
    for line in parts:roads.append((line,prop))
out=[]
for match in matches:
    if not match.get('panorama_id'):continue
    p=by_id[match['point_id']];pos=Point(*TO(match['longitude'],match['latitude']))
    candidates=[]
    for line,prop in roads:
        d=line.distance(pos)
        if d>65:continue
        h=prop.get('highway','')
        penalty=0 if h in {'footway','pedestrian','path','steps'} else 4 if h=='living_street' else 8 if h=='service' else 20 if h=='residential' else 35
        at=line.project(pos);a=line.interpolate(max(0,at-6));b=line.interpolate(min(line.length,at+6))
        lon1,lat1=BACK(a.x,a.y);lon2,lat2=BACK(b.x,b.y)
        az=GEOD.inv(lon1,lat1,lon2,lat2)[0]%360
        headings=[az,(az+180)%360]
        if p['site_id'] in (7,10):
            group=[q for q in plan['points'] if q['site_id']==p['site_id']]
            desired=GEOD.inv(group[0]['original_longitude'],group[0]['original_latitude'],group[-1]['original_longitude'],group[-1]['original_latitude'])[0]%360
            if abs((headings[0]-desired+180)%360-180)>90:headings.reverse()
        score=d+penalty
        candidates.append({'osm_id':prop.get('osm_id'),'name':prop.get('name',''),'highway':h,
            'distance_m':round(d,3),'length_m':round(line.length,3),'score':round(score,3),
            'headings':[round(x,4) for x in headings],
            'same_osm_route_as_source_point':prop.get('osm_id')==p['preferred_road_segment']['osm_id']})
    candidates.sort(key=lambda c:(c['score'],c['distance_m']))
    preferred_same=next((c for c in candidates if c['same_osm_route_as_source_point']),None)
    rec=preferred_same if preferred_same and preferred_same['distance_m']<20 else candidates[0]
    if p['site_id']==9:rec=candidates[0]  # For relocated garden cameras, use their own nearest path, not the former exterior route.
    notes=[]
    if p['point_id']=='H02':
        notes.append('Исходник у лестниц; ближайшая OSM-ось не определяет автоматически нужные ракурсы транзитного узла. Проверить на фото подход и вход.')
    if p['point_id']=='H30':
        parallel=next((c for c in candidates if c['osm_id']==148176753),None)
        if parallel and parallel['distance_m']<20:
            rec=parallel
            notes.append('Выбрано продольное направление набережной, а не ближайший короткий поперечный footway1173492994. Уточнить по фото.')
    if p['site_id']==8 and match.get('shift_m_approx',0)>15:notes.append('Сдвиг дворовой позиции больше 15 м: проверить, что камера осталась в том же дворе/проходе, а не на внешней улице.')
    source_poly=next(f for f in json.loads((HERE/'user_boundaries_historic.geojson').read_text())['features'] if f['properties']['site_id']==p['site_id'])
    gm=transform(TO,shape(source_poly['geometry']))
    inside=gm.covers(pos)
    if not inside:notes.append(f"Реальная камера вне исходного контура пространства на {pos.distance(gm):.2f} м. Координаты и границу не подправлять молча.")
    path=WORK/match['metadata_file'];raw=json.loads(path.read_text());data=raw.get('data',raw);ann=data.get('Annotation',{})
    arrows=[]
    for con in ann.get('Thoroughfares',[]):
        direct=con.get('Direction');href=con.get('Connection',{}).get('href','')
        if direct:arrows.append({'azimuth':round(float(direct[0])%360,4),'connection_url':href})
    out.append({'point_id':p['point_id'],'site_id':p['site_id'],'space':p['space'],
        'panorama_id':match['panorama_id'],'longitude':match['longitude'],'latitude':match['latitude'],
        'shift_m':match.get('shift_m_approx'),'inside_source_boundary':inside,
        'outside_boundary_distance_m':0 if inside else round(pos.distance(gm),3),
        'source_point_headings':p['headings'],'recommended_headings_at_camera':rec['headings'],
        'preferred_road_at_camera':rec,'nearby_road_alternatives':candidates[:8],
        'source_panorama_travel_arrows':arrows,'warnings':notes,
        'status':'geometry_guidance_requires_actual_photo_QA'})
target=HERE/'camera_heading_recommendations.json'
target.write_text(json.dumps({'camera_count':len(out),'recommendations':out},ensure_ascii=False,indent=2)+'\n')
print(json.dumps([{'point_id':p['point_id'],'headings':p['recommended_headings_at_camera'],'inside':p['inside_source_boundary'],'warning':p['warnings']} for p in out],ensure_ascii=False,indent=2))
