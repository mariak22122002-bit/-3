"""Read-only candidate replacement for K07 external street panorama.
No network requests; all candidates must be fetched as Data.Point by root.
"""
from pathlib import Path
import json,os
os.environ.setdefault('PROJ_DATA','/Applications/QGIS.app/Contents/Resources/qgis/proj')
from shapely.geometry import shape,Point
from shapely.ops import transform
from pyproj import Transformer,Geod
HERE=Path(__file__).resolve().parent;WORK=HERE.parent;BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
T=Transformer.from_crs(4326,32636,always_xy=True).transform;B=Transformer.from_crs(32636,4326,always_xy=True).transform;G=Geod(ellps='WGS84')
plan=json.load((HERE/'point_plan.json').open());source=next(p for p in plan['points'] if p['point_id']=='K07');src=Point(*T(source['original_longitude'],source['original_latitude']))
site=transform(T,shape(next(f['geometry'] for f in json.load((HERE/'user_boundaries_kozhevennaya.geojson').open())['features'] if f['properties']['site_id']==16)))
k08=next(p for p in json.load((WORK/'matches_selected.json').open()) if p['point_id']=='K08');q8=Point(*T(k08['longitude'],k08['latitude']))
roads=[]
for f in json.load((BASE/'vasileostrovsky_roads.geojson').open())['features']:
 g=shape(f['geometry']);a=f['properties']
 if a.get('highway') not in ('path','footway','pedestrian','steps') or not (30.254<g.centroid.x<30.261 and 59.931<g.centroid.y<59.937):continue
 gm=transform(T,g)
 for line in [gm] if gm.geom_type=='LineString' else list(gm.geoms) if gm.geom_type=='MultiLineString' else []:roads.append((line,a))
def metric(c):
 p=Point(*T(*c['candidate_coordinates']));near=[]
 for line,a in roads:
  dis=line.distance(p)
  if dis>50:continue
  at=line.project(p);u=line.interpolate(max(0,at-8));v=line.interpolate(min(line.length,at+8));az=G.inv(*B(u.x,u.y),*B(v.x,v.y))[0]%360
  near.append({'osm_id':a.get('osm_id'),'highway':a.get('highway'),'distance_m':round(dis,2),'headings':[round(az,2),round((az+180)%360,2)]})
 near.sort(key=lambda a:a['distance_m']);c.update(inside_source_boundary=site.covers(p),shift_m_approx=round(G.inv(source['original_longitude'],source['original_latitude'],*c['candidate_coordinates'])[2],2),distance_to_selected_K08_m=round(p.distance(q8),2),duplicate_selected_K08_camera=bool(c.get('panorama_id')==k08['panorama_id']),nearest_routes=near[:5],coordinate_status='candidate only; not independently fetched Data.Point')
 return c
# K07 histories are all located along the same external frontage, so use an internal neighbour from K08 history.
h8=json.load((WORK/'network/K08.json').open())['data']['Annotation'].get('HistoricalPanoramas',[])
h=next(h for h in h8 if h['Connection'].get('name')=='2023')['Connection']
first=metric({'point_id':'K07','priority':1,'panorama_id':h['oid'],'candidate_coordinates':h['Point']['coordinates'][:2],'date':'2023-08','source':'K08.Annotation.HistoricalPanoramas.Point','reason':'Внутренний пешеходный проход сада, отдельная позиция к юго-востоку от принятой K08; минимальный известный внутренний кандидат из кэшированных метаданных. Требует загрузки метаданных и визуального подтверждения.'})
# Query on the nearest internal mapped route, deliberately away from the frontage perimeter path64545132.
line=next(line for line,a in roads if a.get('osm_id')==64545157);q=line.interpolate(line.project(src));lon,lat=B(q.x,q.y)
second=metric({'point_id':'K07','priority':2,'query_key':'K07_internal_route_projection','candidate_coordinates':[lon,lat],'source':'OSMfootway64545157_projection','reason':'Пробный запрос по ближайшему внутреннему footway, около проекции исходной K07. Если вернётся уже выбранная K08 или внешний тротуар K07, не считать новой точкой; использовать приоритетный oid либо продолжить по его внутренней сети.'})
h7=json.load((WORK/'network/K07.json').open())['data']['Annotation'].get('HistoricalPanoramas',[])
history=[]
for h in h7:
 c=h['Connection'];r=metric({'panorama_id':c['oid'],'candidate_coordinates':c['Point']['coordinates'][:2],'date_label':c.get('name'),'source':'K07.Annotation.HistoricalPanoramas.Point'});history.append(r)
result={'point_id':'K07','source_coordinates':[source['original_longitude'],source['original_latitude']],'selected_K08':{'panorama_id':k08['panorama_id'],'coordinates':[k08['longitude'],k08['latitude']]},'current_K07_photo_review':'Оба кадра показывают внешний тротуар вдоль улицы; сад отделён металлическим ограждением. Формальное попадание в пользовательский site16 не обеспечивает внутреннюю позицию сада.','current_OSM_warning':'SourceK07 находится на длинном perimeter-path64545132; семантика path здесь не доказывает, что камера внутри ограждения.','targets':[first,second],'K07_history_candidates':history,'network_requests_performed':False}
(HERE/'K07_targets.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(result['targets'],ensure_ascii=False,indent=2))
