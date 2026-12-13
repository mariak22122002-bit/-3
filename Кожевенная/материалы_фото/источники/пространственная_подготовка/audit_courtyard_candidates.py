from pathlib import Path
import json,os
from datetime import datetime,timezone
os.environ.setdefault('PROJ_DATA','/Applications/QGIS.app/Contents/Resources/qgis/proj')
from shapely.geometry import shape,Point
from shapely.ops import transform
from pyproj import Transformer,Geod
HERE=Path(__file__).resolve().parent;W=HERE.parent;B=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
T=Transformer.from_crs(4326,32636,always_xy=True).transform;G=Geod(ellps='WGS84')
pts={x['point_id']:x for x in json.load((HERE/'point_plan.json').open())['points']};site=transform(T,shape(next(f['geometry'] for f in json.load((HERE/'user_boundaries_kozhevennaya.geojson').open())['features'] if f['properties']['site_id']==18)))
build=[]
for f in json.load((B/'vasileostrovsky_buildings.geojson').open())['features']:
 g=shape(f['geometry'])
 if 30.251<g.centroid.x<30.257 and 59.920<g.centroid.y<59.924:build.append((transform(T,g),f['properties']))
result={}
for key in ('K23','K26'):
 raw=json.load((W/'network'/f'{key}.json').open())['data'];d=raw['Data'];cur=d['Point']['coordinates'][:2];src=pts[key]
 def audit(c):
  xy=c['candidate_coordinates'];p=Point(*T(*xy));c.update(inside_site18=site.covers(p),shift_from_target_m=round(G.inv(src['original_longitude'],src['original_latitude'],*xy)[2],2),shift_from_selected_camera_m=round(G.inv(*cur,*xy)[2],2),nearest_building_distance_m=round(min(p.distance(g) for g,a in build),2),within_building_footprint=[a.get('osm_id') for g,a in build if g.covers(p)])
  return c
 histories=[]
 for h in raw['Annotation'].get('HistoricalPanoramas',[]):
  con=h['Connection'];xy=con.get('Point',{}).get('coordinates',[])[:2]
  if len(xy)==2:histories.append(audit({'panorama_id':con['oid'],'candidate_coordinates':xy,'date':datetime.fromtimestamp(h['timestamp'],timezone.utc).strftime('%Y-%m'),'coordinate_status':'Annotation history candidate, not independently fetched Data.Point'}))
 result[key]={'selected':audit({'panorama_id':d['panoramaId'],'candidate_coordinates':cur,'date':datetime.fromtimestamp(d['timestamp'],timezone.utc).strftime('%Y-%m'),'coordinate_status':'actual fetched Data.Point'}),'history_candidates':histories,'photo_review_status':'awaiting actual rendered photos; do not infer transport/foot capture mode or suitability from dates, arrows, dimensions or geometry alone'}
(HERE/'courtyard_candidate_spatial_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(result,ensure_ascii=False,indent=2))
