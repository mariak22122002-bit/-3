"""Read-only candidate search for K04 camera replacement; no API and no plans mutation."""
from pathlib import Path
import json,os,urllib.parse
from datetime import datetime,timezone
os.environ.setdefault('PROJ_DATA','/Applications/QGIS.app/Contents/Resources/qgis/proj')
from shapely.geometry import shape,Point
from shapely.ops import transform
from pyproj import Transformer,Geod
HERE=Path(__file__).resolve().parent;WORK=HERE.parent;BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
T=Transformer.from_crs(4326,32636,always_xy=True).transform;B=Transformer.from_crs(32636,4326,always_xy=True).transform;G=Geod(ellps='WGS84')
plan=json.load((HERE/'point_plan.json').open());src=next(p for p in plan['points'] if p['point_id']=='K04');source=Point(*T(src['original_longitude'],src['original_latitude']));line=transform(T,shape(src['preferred_road_segment']['local_line4326']))
site=transform(T,shape(next(f['geometry'] for f in json.load((HERE/'user_boundaries_kozhevennaya.geojson').open())['features'] if f['properties']['site_id']==16)))
raw=json.load((WORK/'network/K04.json').open())['data'];current=raw['Data'];curcoord=current['Point']['coordinates'][:2]
selected=json.load((WORK/'matches_selected.json').open());selected_ids={p['panorama_id']:p['point_id'] for p in selected}
def metric(c):
 coords=c.get('candidate_coordinates')
 if coords:
  p=Point(*T(*coords));at=line.project(p);u=line.interpolate(max(0,at-6));v=line.interpolate(min(line.length,at+6));az=G.inv(*B(u.x,u.y),*B(v.x,v.y))[0]%360
  c.update(shift_from_source_m=round(G.inv(src['original_longitude'],src['original_latitude'],*coords)[2],2),distance_to_original_source_footway_m=round(p.distance(line),2),inside_source_boundary=site.covers(p),headings_along_original_source_footway=[round(az,2),round((az+180)%360,2)])
 c['duplicate_selected_camera_point']=selected_ids.get(c.get('panorama_id'));return c
# Compare all nearby summer2023 and actual internal candidate coordinates available from cached metadata.
history=[]
for f in (WORK/'network').glob('K*.json'):
 try:o=json.load(f.open())['data'];a=o.get('Annotation',{})
 except:continue
 for h in a.get('HistoricalPanoramas',[]):
  co=h.get('Connection',{});coords=co.get('Point',{}).get('coordinates',[])[:2]
  if len(coords)<2:continue
  dis=G.inv(src['original_longitude'],src['original_latitude'],*coords)[2]
  if dis>100:continue
  history.append(metric({'panorama_id':co['oid'],'candidate_coordinates':coords,'date':datetime.fromtimestamp(h['timestamp'],timezone.utc).strftime('%Y-%m'),'source':f'{f.name}.Annotation.HistoricalPanoramas.Point','coordinate_status':'Annotation candidate; not independently fetched Data.Point'}))
# Deduplicate shared candidates.
history=list({c['panorama_id']:c for c in history}.values());history.sort(key=lambda c:(c['distance_to_original_source_footway_m'],c['shift_from_source_m']))
# Westward path neighbour is the only outgoing arrow that can approach the original diagonal route.
west=next(t for t in raw['Annotation']['Thoroughfares'] if 285<t['Direction'][0]%360<310)
def candidate_from_arrow(t,priority,reason):
 con=t['Connection'];oid=urllib.parse.parse_qs(urllib.parse.urlsplit(con['href']).query)['oid'][0]
 return {'point_id':'K04','priority':priority,'panorama_id':oid,'source':'K04.Annotation.Thoroughfares.Connection.href','departure_bearing_from_current_camera':round(t['Direction'][0]%360,4),'coordinate_status':'No candidate coordinates in cached link; actual Data.Point and distance must be fetched','shift_from_source_m':None,'inside_source_boundary':None,'reason':reason}
first=candidate_from_arrow(west,1,'Запросить соседнюю камеру по западному внутреннему проходу295.5°. В текущем фото это реальная дорожка за пределом игровой площадки. Предполагается более подходящая позиция на проходе, но координаты и соответствие исходной аллее пока неизвестны. Не заменять положение по одному azimuth.')
# 2023 K04 history is not a closer-to-source-path alternative.
summer=next(c for c in history if c['panorama_id']=='1254228558_626388135_23_1691736737')
second=dict(summer,point_id='K04',priority=2,reason='Летний2023кандидат из history K04. До исходной точки и исходного footway дальше, чем текущая2026камера; не считать доказанной заменой на исходной аллее. Проверять только как резерв либо источник последующих соседей.')
# Query targets along same original source footway to NW and SE; no guarantee there are cameras there.
at=line.project(source);queries=[]
for delta,label in [(-20,'на20м к северо-западу вдоль исходного footway'),(20,'на20м к юго-востоку вдоль исходного footway')]:
 q=line.interpolate(max(0,min(line.length,at+delta)));coords=list(B(q.x,q.y));queries.append(metric({'query_key':'K04_source_route_'+('NW' if delta<0 else 'SE'),'candidate_coordinates':coords,'source':'OSM64545144_query_target_only','reason':label+'. По ближайшему ll может снова вернуться площадка; принимать только после actual-photo QA.','coordinate_status':'query target only; no camera asserted'}))
result={'point_id':'K04','source_coordinates':[src['original_longitude'],src['original_latitude']],'current_camera':metric({'panorama_id':current['panoramaId'],'candidate_coordinates':curcoord,'date':datetime.fromtimestamp(current['timestamp'],timezone.utc).strftime('%Y-%m'),'source':'K04.Data.Point','coordinate_status':'fetched actual Data.Point'}),'photo_review':'Текущая камера на/у игровой площадки; одна сторона82° показывает оборудование вместо прохода,295.5° — подходящую дорожку под углом. Поворот камеры недостаточен для восстановления исходной позиции на аллее.','targets':[first,second],'same_source_route_query_targets':queries,'nearby_history_candidates_ranked_by_distance_to_source_route':history,'other_outgoing_candidates':[candidate_from_arrow(t,3,'Восточный/северо-восточный сосед менее перспективен по направлению от исходной позиции; использовать только при отсутствии западной проходной позиции.') for t in raw['Annotation']['Thoroughfares'] if t!=west],'limitations':'OSM source route may differ from actual2026arrangement; no available cached candidate proved on that exact source route. All Annotation or linked candidates require actual metadata and photograph verification. No coordinates decoded from panorama IDs.','network_requests_performed':False}
(HERE/'K04_targets.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'current':result['current_camera'],'recommended':result['targets'],'queries':queries,'nearby2023':[c for c in history if c['date']=='2023-08']},ensure_ascii=False,indent=2))
