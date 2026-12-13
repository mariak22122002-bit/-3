"""Audit cached candidate coordinates against the mapped park and internal paths.

No network access. HistoricalPanoramas.Point is a query target; fetched Data.Point
and the actual photograph remain authoritative for the final selection.
"""
from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
import json, hashlib, math
from shapely.geometry import shape, Point, mapping, LineString
from shapely.ops import transform, unary_union
from pyproj import Transformer, Geod

WORK=Path(__file__).resolve().parent.parent
OUT=WORK/'geometry'
BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
TO=Transformer.from_crs(4326,32636,always_xy=True).transform
BACK=Transformer.from_crs(32636,4326,always_xy=True).transform
GEOD=Geod(ellps='WGS84')
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
plan=json.loads((OUT/'point_plan.json').read_text())
orig={p['point_id']:p for p in plan['points'] if p['site_id']==9}
matches={p['point_id']:p for p in json.loads((WORK/'matches_initial.json').read_text()) if p['point_id'] in orig}
greens=json.loads((BASE/'vasileostrovsky_green.geojson').read_text())['features']
park_feature=next(f for f in greens if f['properties'].get('osm_id')==3277181)
park=transform(TO,shape(park_feature['geometry']))
assert park.is_valid
roads=json.loads((BASE/'vasileostrovsky_roads.geojson').read_text())['features']
barrier_features=[f for f in roads if f['properties'].get('barrier')]
internal_paths=[]
for f in roads:
    prop=f['properties']
    if prop.get('highway') not in ('footway','pedestrian','path','steps'):continue
    gm=transform(TO,shape(f['geometry']))
    if not gm.intersects(park):continue
    inside=gm.intersection(park.buffer(-.5))
    if not inside.is_empty and inside.length>.5:
        internal_paths.append({'osm_id':prop.get('osm_id'),'geometry':inside,'original_geometry':gm,'properties':prop})
path_union=unary_union([p['geometry'] for p in internal_paths])
candidates={}
for pid,match in matches.items():
    source=WORK/match['metadata_file'];raw=json.loads(source.read_text());data=raw.get('data',raw)
    actual=data['Data'];coords=actual['Point']['coordinates']
    records=[{'oid':actual['panoramaId'],'coordinates':coords,'timestamp':actual.get('timestamp'),'origin':'fetched_Data.Point'}]
    for item in data.get('Annotation',{}).get('HistoricalPanoramas',[]):
        conn=item.get('Connection',{});coord=conn.get('Point',{}).get('coordinates')
        if conn.get('oid') and coord:records.append({'oid':conn['oid'],'coordinates':coord,'timestamp':item.get('timestamp'),'origin':'Annotation.HistoricalPanoramas.Point','query_url':conn.get('href')})
    for record in records:
        oid=record['oid'];lon,lat=record['coordinates'][:2]
        if oid in candidates:
            assert abs(candidates[oid]['longitude']-lon)<1e-8 and abs(candidates[oid]['latitude']-lat)<1e-8
            candidates[oid]['referenced_by_points'].append(pid)
            if record['origin']=='fetched_Data.Point':candidates[oid]['coordinate_origin']='fetched_Data.Point'
            continue
        pt=Point(*TO(lon,lat));inside=park.covers(pt);boundary_distance=pt.distance(park.boundary)
        when=datetime.fromtimestamp(record['timestamp'],timezone.utc) if record.get('timestamp') else None
        date_month=when.strftime('%Y-%m') if when else None
        known=WORK/'network/metadata'/f'{oid}.json'
        shifts={pid2:round(GEOD.inv(p['original_longitude'],p['original_latitude'],lon,lat)[2],3) for pid2,p in orig.items()}
        nearest_path=min(internal_paths,key=lambda p:p['geometry'].distance(pt))
        candidates[oid]={'panorama_id':oid,'longitude':lon,'latitude':lat,'timestamp':record['timestamp'],
            'source_date_month':date_month,'source_year':when.year if when else None,'month':when.month if when else None,
            'summer_month_candidate':bool(when and when.month in (5,6,7,8,9)),
            'vegetation_observed':False,'coordinate_origin':record['origin'],
            'cached_full_metadata':known.exists(),'metadata_file':str(known.relative_to(WORK)) if known.exists() else None,
            'referenced_by_points':[pid],'source_metadata_file':str(source.relative_to(WORK)),
            'source_metadata_sha256':sha(source),'query_url':record.get('query_url',f'https://api-maps.yandex.ru/services/panoramas/1.x?oid={oid}&provider=streetview&l=stv&lang=ru_RU'),
            'inside_osm_park':inside,'signed_park_edge_distance_m':round(boundary_distance if inside else -boundary_distance,3),
            'osm_edge_uncertainty_1m':boundary_distance<=1,'outside_osm_park_distance_m':0 if inside else round(pt.distance(park),3),
            'internal_footway_distance_m':round(pt.distance(path_union),3),
            'nearest_internal_footway_osm_id':nearest_path['osm_id'],
            'shift_from_original_points_m':shifts}

def rank(c,pid):
    # A current photograph on the outer sidewalk is not an internal-garden substitute.
    spatial=0 if c['inside_osm_park'] and c['signed_park_edge_distance_m']>1 else 40 if c['inside_osm_park'] else 500
    season=0 if c['summer_month_candidate'] else 120
    age=0 if (c['source_year'] or 0)>=2023 else 35 if (c['source_year'] or 0)>=2019 else 75
    return spatial+season+age+c['shift_from_original_points_m'][pid]+min(c['internal_footway_distance_m'],30)

per_point={}
for pid,match in matches.items():
    cur=candidates[match['panorama_id']]
    ranked=sorted(candidates.values(),key=lambda c:(rank(c,pid),c['shift_from_original_points_m'][pid]))
    current_summary={k:cur[k] for k in ('panorama_id','source_date_month','longitude','latitude','inside_osm_park','signed_park_edge_distance_m','outside_osm_park_distance_m','internal_footway_distance_m','nearest_internal_footway_osm_id')}
    current_summary['original_shift_m']=cur['shift_from_original_points_m'][pid]
    named=[c for c in candidates.values() if pid in c['referenced_by_points']]
    per_point[pid]={'original_longitude':orig[pid]['original_longitude'],'original_latitude':orig[pid]['original_latitude'],
        'original_inside_osm_park':park.covers(Point(*TO(orig[pid]['original_longitude'],orig[pid]['original_latitude']))),
        'current':current_summary,
        'same_historical_group_candidates':[{**{k:v for k,v in c.items() if k!='shift_from_original_points_m'},'original_shift_m':c['shift_from_original_points_m'][pid]} for c in sorted(named,key=lambda c:rank(c,pid))],
        'best_cached_or_historical_inside_summer':[{k:c[k] for k in ('panorama_id','source_date_month','longitude','latitude','inside_osm_park','signed_park_edge_distance_m','internal_footway_distance_m','cached_full_metadata')}|{'original_shift_m':c['shift_from_original_points_m'][pid]} for c in ranked if c['inside_osm_park'] and c['summer_month_candidate']][:6]}

# Minimal new fetch set: close, currently uncached interior summer alternatives.
# Existing interior 2023 cameras serve as graph seeds; they need no redundant fetch.
targets=[]
target_ids=set()
for pid in orig:
    cur=candidates[matches[pid]['panorama_id']]
    if cur['inside_osm_park'] and cur['summer_month_candidate']:continue
    ranked=sorted((c for c in candidates.values() if c['inside_osm_park'] and c['summer_month_candidate']),key=lambda c:rank(c,pid))
    if not ranked:continue
    best=ranked[0]
    if not best['cached_full_metadata'] and best['panorama_id'] not in target_ids:
        why=f"Для{pid}: текущая камера {cur['source_date_month']} " + ('снаружи OSM-полигона сада' if not cur['inside_osm_park'] else 'в безлистный/переходный сезон')
        why+=f"; кандидат {best['source_date_month']} внутри relation3277181 на{best['signed_park_edge_distance_m']:.2f}м, до внутренней дорожки{best['internal_footway_distance_m']:.2f}м, от исходника{best['shift_from_original_points_m'][pid]:.2f}м."
        targets.append({'for_point_ids':[pid],'panorama_id':best['panorama_id'],'longitude':best['longitude'],'latitude':best['latitude'],
            'source_year':best['source_year'],'source_date_month':best['source_date_month'],'source_panorama_id':matches[pid]['panorama_id'],
            'source_metadata_file':best['source_metadata_file'],'coordinate_origin':best['coordinate_origin'],'query_url':best['query_url'],
            'inside_osm_park':True,'park_osm_relation_id':3277181,'signed_park_edge_distance_m':best['signed_park_edge_distance_m'],
            'internal_footway_distance_m':best['internal_footway_distance_m'],'nearest_internal_footway_osm_id':best['nearest_internal_footway_osm_id'],
            'original_shift_m':best['shift_from_original_points_m'][pid],'reason':why,'requires_Data_Point_verification':True,'requires_actual_photo_QA':True})
        target_ids.add(best['panorama_id'])
    elif not best['cached_full_metadata']:
        next(t for t in targets if t['panorama_id']==best['panorama_id'])['for_point_ids'].append(pid)

seeds=[c for c in candidates.values() if c['cached_full_metadata'] and c['inside_osm_park'] and c['summer_month_candidate'] and (c['source_year'] or 0)>=2023]
report={'park_source_file':str(BASE/'vasileostrovsky_green.geojson'),'park_source_sha256':sha(BASE/'vasileostrovsky_green.geojson'),
    'park_osm_type':'relation','park_osm_id':3277181,'park_name':'Румянцевский сад','park_area_m2':park.area,
    'internal_footway_count':len(internal_paths),'barrier_features_in_roads_layer':len(barrier_features),
    'fence_limitation':'В предоставленном roads-слое отдельного обследованного контура ограды нет. inside_osm_park — принадлежность OSM-полигону, а не доказательство нахождения по нужную сторону реальной ограды; пограничные позиции проверяются по фото. Для текущейH14 внешний тротуар уже установлен фото-QA.',
    'historical_coordinate_limitation':'HistoricalPanoramas.Point взят из кешированных источников. Перед финальным назначением запрашивается точный Data.Point этой oid и проверяется фактический ракурс; месяц не доказывает наличие листвы.',
    'current_camera_checks':per_point,'unique_candidate_count':len(candidates),'candidates':list(candidates.values()),
    'query_targets':targets,
    'already_cached_internal_summer_graph_seeds':[{k:c[k] for k in ('panorama_id','source_date_month','longitude','latitude','metadata_file','signed_park_edge_distance_m','internal_footway_distance_m')} for c in seeds]}
(WORK/'park_alternative_query_targets.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
(OUT/'osm_rumyantsev_park.geojson').write_text(json.dumps({'type':'FeatureCollection','features':[park_feature]},ensure_ascii=False,indent=2)+'\n')
path_features=[{'type':'Feature','properties':{'osm_id':p['osm_id'],'highway':p['properties'].get('highway'),'note':'Only portions more than0.5m inside mapped park; not measured fence clearance.'},'geometry':mapping(transform(BACK,p['geometry']))} for p in internal_paths]
(OUT/'internal_park_footways.geojson').write_text(json.dumps({'type':'FeatureCollection','features':path_features},ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'current':{pid:p['current'] for pid,p in per_point.items()},'new_query_targets':targets,'cached_seeds':report['already_cached_internal_summer_graph_seeds']},ensure_ascii=False,indent=2))
