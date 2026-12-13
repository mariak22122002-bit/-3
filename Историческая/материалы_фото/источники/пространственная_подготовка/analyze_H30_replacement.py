"""Find cached source-linked alternatives for H30's waterfront walkway only."""
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qs
import json,math,hashlib
from shapely.geometry import shape,Point,LineString,mapping,box
from shapely.ops import transform,unary_union
from pyproj import Transformer,Geod

WORK=Path(__file__).resolve().parent.parent
BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
TO=Transformer.from_crs(4326,32636,always_xy=True).transform
BACK=Transformer.from_crs(32636,4326,always_xy=True).transform
DECODE=Transformer.from_crs(3395,4326,always_xy=True).transform
GEOD=Geod(ellps='WGS84');C=2*math.pi*6378137
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
matches={r['point_id']:r for r in json.loads((WORK/'matches_initial.json').read_text())}
plan=json.loads((WORK/'geometry/point_plan.json').read_text())
original=next(p for p in plan['points'] if p['point_id']=='H30')
origin=Point(*TO(original['original_longitude'],original['original_latitude']))
local_geo=box(30.2770,59.9333,30.2804,59.9350)
roads=[]
for f in json.loads((BASE/'vasileostrovsky_roads.geojson').read_text())['features']:
    g=shape(f['geometry'])
    if not g.intersects(local_geo):continue
    gm=transform(TO,g)
    parts=[gm] if gm.geom_type=='LineString' else list(gm.geoms) if gm.geom_type=='MultiLineString' else []
    for line in parts:roads.append({'line':line,'properties':f['properties']})
waters=[]
for f in json.loads((BASE/'vasileostrovsky_water.geojson').read_text())['features']:
    g=shape(f['geometry'])
    if not g.intersects(local_geo):continue
    if g.geom_type in ('Polygon','MultiPolygon'):waters.append(transform(TO,g))
water=unary_union(waters)
assert not water.is_empty
candidates={}
def decode(oid):
    a,b=map(int,oid.split('_')[:2]);return DECODE((a/2**31-.5)*C,(.5-b/2**31)*C)
def add(oid,coords,month,origin_kind,sid,url,source_file):
    lon,lat=coords[:2];p=Point(*TO(lon,lat));shift=GEOD.inv(original['original_longitude'],original['original_latitude'],lon,lat)[2]
    if shift>65:return # Do not expand the waterfront sampling reach.
    if oid in candidates:
        candidates[oid]['source_oids'].append(sid)
        return
    rd=[]
    for road in roads:
        prop=road['properties'];line=road['line'];d=line.distance(p)
        if d>35:continue
        along=line.project(p);a=line.interpolate(max(0,along-6));b=line.interpolate(min(line.length,along+6));lona,lata=BACK(a.x,a.y);lonb,latb=BACK(b.x,b.y);az=GEOD.inv(lona,lata,lonb,latb)[0]%360
        heads=[az,(az+180)%360]
        if abs((heads[0]-58+180)%360-180)>90:heads.reverse()
        rd.append({'osm_id':prop.get('osm_id'),'name':prop.get('name',''),'highway':prop.get('highway',''),'foot':prop.get('foot',''),'distance_m':round(d,3),'length_m':round(line.length,3),'headings':[round(h,4) for h in heads]})
    rd.sort(key=lambda r:r['distance_m'])
    foot=next((r for r in rd if r['highway'] in ('footway','pedestrian','path')),None)
    long_foot=next((r for r in rd if r['highway'] in ('footway','pedestrian','path') and r['length_m']>=20 and abs((r['headings'][0]-58+90)%180-90)<35),None)
    candidates[oid]={'panorama_id':oid,'point_ids':['H30'],'estimatedcoords':[lon,lat],'source_date_month':month,'coordinate_origin':origin_kind,'source_oids':[sid],'source_metadata_file':source_file,'query_url':url,'shift_from_original_m':round(shift,3),'distance_to_mapped_river_water_m':round(p.distance(water),3),'inside_mapped_water':water.covers(p),'nearest_roads':rd[:8],'nearest_footway':foot,'nearest_longitudinal_footway':long_foot,'already_cached':(WORK/'network/metadata'/f'{oid}.json').exists()}
for pid in ('H29','H30','H31'):
    match=matches[pid];source=WORK/match['metadata_file'];raw=json.loads(source.read_text());data=raw.get('data',raw);cur=data['Data'];ann=data.get('Annotation',{})
    add(cur['panoramaId'],cur['Point']['coordinates'],match['pano_date_month'],'fetched_Data.Point',cur['panoramaId'],'https://api-maps.yandex.ru/services/panoramas/1.x?oid='+cur['panoramaId']+'&provider=streetview&l=stv&lang=ru_RU',str(source.relative_to(WORK)))
    for row in ann.get('HistoricalPanoramas',[]):
        conn=row.get('Connection',{});coords=conn.get('Point',{}).get('coordinates')
        if conn.get('oid') and coords:
            month=datetime.fromtimestamp(row['timestamp'],timezone.utc).strftime('%Y-%m')
            add(conn['oid'],coords,month,'Annotation.HistoricalPanoramas.Point',cur['panoramaId'],conn.get('href',''),str(source.relative_to(WORK)))
    for row in ann.get('Thoroughfares',[]):
        href=row.get('Connection',{}).get('href','');oid=parse_qs(urlparse(href).query).get('oid',[None])[0]
        if oid:
            month=datetime.fromtimestamp(int(oid.split('_')[-1]),timezone.utc).strftime('%Y-%m')
            add(oid,decode(oid),month,'panorama_id_decode_for_query_priority_only',cur['panoramaId'],href,str(source.relative_to(WORK)))
current=candidates[matches['H30']['panorama_id']]
preferred_id='1254360410_626397516_23_1564220921'
preferred=candidates[preferred_id]
preferred['reason']='Летняя2019-07 серия ближайшей точкиH30, из HistoricalPanoramas текущейH30. Проверить как береговую пешеходную серию, совместимую с уже просмотреннымиH27–H29(2019-07), вместо нынешней парковки/подъезда2026. Точное положение и сторону гранитного ограждения установить по новой фотографии.'
preferred['requires_exact_Data_Point_and_photo_QA']=True
others=[r for oid,r in candidates.items() if oid!=preferred_id and oid!=matches['H30']['panorama_id'] and r['source_date_month'][5:7] in ('05','06','07','08','09')]
others.sort(key=lambda r:(r['nearest_longitudinal_footway']['distance_m'] if r['nearest_longitudinal_footway'] else 100)+r['shift_from_original_m'])
targets=[preferred]
# A second current-series neighbour is useful only as a fallback; do not mistake
# a more distant street-camera historical record for the waterfront route.
if others:
    alt=others[0];alt['reason']='Резервный соседH30 из кешированной связи. Геометрический кандидат у продольного пешеходного прохода; требуется фото-QA, поскольку старая/новая серия может идти по разным уровням набережной или парковке.';alt['requires_exact_Data_Point_and_photo_QA']=True
    targets.append(alt)
report={'targets':targets,'target_count':len(targets),'scope':'Only replace H30; original point and the selected waterfront extent remain unchanged.','network_calls_made':0,
    'original_point':{k:original[k] for k in ('point_id','original_longitude','original_latitude','site_id','space')},'current_rejected_camera':current,
    'candidates':sorted(candidates.values(),key=lambda c:c['shift_from_original_m']),
    'limitations':'OSM-water distance is planimetric distance to mapped water, not height or exact shoreline access. Footway geometry may represent the upper or lower promenade; only actual photos establish the correct route. The current2026 photograph is verified to show a parking/access area.'}
(WORK/'H30_targets_to_fetch.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'targets':targets,'all_candidates':[{k:c[k] for k in ('panorama_id','source_date_month','estimatedcoords','shift_from_original_m','distance_to_mapped_river_water_m')} for c in report['candidates']]},ensure_ascii=False,indent=2))
