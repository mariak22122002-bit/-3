"""Read-only initial geometric guidance for Kozhevennaya panorama candidates.
Run using QGIS.app/Contents/MacOS/python with PROJ_DATA set.
Source user GPKGs are never edited. Bearings are NOT final visual choices.
"""
from pathlib import Path
from collections import Counter
from datetime import datetime, timezone
import sqlite3,json,hashlib,math,os
os.environ.setdefault('PROJ_DATA','/Applications/QGIS.app/Contents/Resources/qgis/proj')
from shapely import from_wkb
from shapely.geometry import shape,Point,LineString,mapping,box
from shapely.ops import transform
from pyproj import Transformer,Geod
BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис '); OUT=Path(__file__).resolve().parent
TO=Transformer.from_crs(4326,32636,always_xy=True).transform; BACK=Transformer.from_crs(32636,4326,always_xy=True).transform; GEOD=Geod(ellps='WGS84')
SPACE={15:'Транзитный узел у станции «Горный институт»',16:'Сад «Василеостровец»',17:'Набережная и общественные пространства Кожевенной',18:'Жилой двор Кожевенная линия, 25 / Косая линия, 24'}
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def gm(blob):return from_wkb(blob[8+{0:0,1:32,2:48,3:48,4:64}[(blob[3]>>1)&7]:])
def rows(p,t):
 with sqlite3.connect('file:'+str(p)+'?mode=ro',uri=True) as c:
  c.row_factory=sqlite3.Row;return [dict(r) for r in c.execute('select * from "'+t+'" order by fid')]
sites={r['fid']:{'geom4326':gm(r['geom']),'geom':transform(TO,gm(r['geom'])),'function':r['Функция']} for r in rows(BASE/'Территории для апробации.gpkg','_')}
points=[]
for r in rows(BASE/'Точки съемки_Кожевенная.gpkg','__'):
 g=gm(r['geom']); p=transform(TO,g); covered=[sid for sid,d in sites.items() if d['geom'].covers(p)]; sid=covered[0] if len(covered)==1 else None
 points.append({'point_id':f"K{r['fid']:02d}",'source_fid':r['fid'],'site_id':sid,'function':sites[sid]['function'] if sid else None,'space':SPACE.get(sid),'original_longitude':g.x,'original_latitude':g.y,'inside_source_boundary':len(covered)==1,'source':'user_point_layer','_geom':p,'source_boundary_distance_m':round(p.distance(sites[sid]['geom'].boundary),3) if sid else None})
# User added site18 but no source points inside it. Keep source FIDs intact and add a distinct origin flag.
if not any(p['site_id']==18 for p in points):
 targets=[
  ('Западный вход и поворот внутреннего прохода',30.2529625,59.9224904,None,None),
  ('Северный проход у хозяйственного корпуса',30.2536134,59.92258626,'1254211656_626534239_23_1692967689',[99.67,279.67]),
  ('Пешеходная дорожка у детской площадки',30.25396492,59.92231526,'1254213753_626537459_23_1692965770',[24.4,204.4]),
  ('Восточный конец жилого фасада, подход к площадке',30.25475,59.921965,None,None),
 ]
 n=max(p['source_fid'] for p in points)
 for i,(label,lon,lat,pid,heads) in enumerate(targets,n+1):
  p=Point(*TO(lon,lat));inside=sites[18]['geom'].covers(p)
  points.append({'point_id':f'K{i:02d}','source_fid':None,'site_id':18,'function':'Двор','space':SPACE[18],'position_name':label,'original_longitude':lon,'original_latitude':lat,'inside_source_boundary':inside,'source':'assistant_added_courtyard_candidate','_geom':p,'source_boundary_distance_m':round(p.distance(sites[18]['geom'].boundary),3),'known_panorama_id':pid,'known_panorama_date':'2023-08' if pid else None,'visual_heading_seed':heads,'requires_source_camera_matching':not bool(pid)})
roads=[];buildings=[];green=[]
roi=box(min(p['_geom'].x for p in points)-130,min(p['_geom'].y for p in points)-130,max(p['_geom'].x for p in points)+130,max(p['_geom'].y for p in points)+130); geo_roi=transform(BACK,roi).envelope
for name,target in [('roads',roads),('buildings',buildings),('green',green)]:
 for i,f in enumerate(json.loads((BASE/f'vasileostrovsky_{name}.geojson').read_text())['features']):
  g=shape(f['geometry'])
  if g.intersects(geo_roi):
   m=transform(TO,g)
   if m.intersects(roi):target.append({'geometry':m,'geometry4326':g,'properties':f['properties'],'source_index':i})
WALK={'footway','pedestrian','path','steps'}
def lines(g):return [g] if g.geom_type=='LineString' else list(g.geoms) if g.geom_type=='MultiLineString' else []
for p in points:
 candidates=[]
 for r in roads:
  a=r['properties'];h=a.get('highway','')
  if a.get('foot')=='no' or h in {'motorway','motorway_link','trunk','trunk_link'}:continue
  for line in lines(r['geometry']):
   dist=line.distance(p['_geom'])
   if dist>65:continue
   at=line.project(p['_geom']);q=line.interpolate(at);u=line.interpolate(max(0,at-6));v=line.interpolate(min(line.length,at+6));u=BACK(u.x,u.y);v=BACK(v.x,v.y);az=GEOD.inv(*u,*v)[0]%360
   penalty=0 if h in WALK else 4 if h=='living_street' else 8 if h=='service' else 20 if h=='residential' else 35
   if a.get('tunnel') in ('yes','building_passage') and a.get('layer') in ('-1',-1):penalty+=30
   # Courtyard cameras must not use the exterior street just because it has sidewalk tags.
   if p['site_id']==18 and not sites[18]['geom'].buffer(-.5).intersects(line):penalty+=60
   candidates.append({'osm_id':a.get('osm_id'),'highway':h,'name':a.get('name'),'distance_m':round(dist,3),'score':round(dist+penalty,3),'headings':[round(az,4),round((az+180)%360,4)],'projected_longitude':BACK(q.x,q.y)[0],'projected_latitude':BACK(q.x,q.y)[1],'access':a.get('access'),'foot':a.get('foot'),'local_line4326':mapping(r['geometry4326']),'_geom':line})
 candidates.sort(key=lambda c:(c['score'],c['distance_m']));best=candidates[0] if candidates else None
 notes=[]
 if best:
  heads=best['headings'][:]
  if p['site_id']==17:
   group=[q for q in points if q['site_id']==17];az=GEOD.inv(group[0]['original_longitude'],group[0]['original_latitude'],group[-1]['original_longitude'],group[-1]['original_latitude'])[0]%360
   if abs((heads[0]-az+180)%360-180)>90:heads.reverse()
  if best['distance_m']>8:notes.append(f"Ближайшая подходящая нанесённая ось на {best['distance_m']:.1f} м: подобрать реальную камеру и пересчитать направление у неё.")
  if best['highway'] not in WALK:notes.append('OSM-ось служебного/уличного проезда; пешеходную позицию и направление подтвердить по фото.')
  if any(c['distance_m']<8 and abs((c['headings'][0]-heads[0]+90)%180-90)>25 for c in candidates[1:]):notes.append('Рядом пересечение проходов: выбрать соответствующий вид по фактической панораме.')
 else:heads=[];notes.append('Подходящая нанесённая дорожка не найдена в65м; требуется визуальный выбор.')
 containing=[b['properties'].get('osm_id') for b in buildings if b['geometry'].covers(p['_geom'])]
 if containing:notes.append('Исходная позиция пересекает OSM-контур здания.')
 p.update(headings=heads,preferred_road_segment={k:v for k,v in best.items() if not k.startswith('_')} if best else None,candidate_road_segments=[{k:v for k,v in c.items() if not k.startswith('_')} for c in candidates[:8]],spatial_warnings=notes,building_footprint_contains_source_point=containing,heading_status='geometry_seed_requires_panorama_visual_QA')
original=[{k:v for k,v in p.items() if not k.startswith('_')} for p in points if p['source']=='user_point_layer'];added=[{k:v for k,v in p.items() if not k.startswith('_')} for p in points if p['source']!='user_point_layer']
(OUT/'original_points.json').write_text(json.dumps(original,ensure_ascii=False,indent=2)+'\n');(OUT/'courtyard_targets.json').write_text(json.dumps(added,ensure_ascii=False,indent=2)+'\n');(OUT/'query_targets.json').write_text(json.dumps(original+added,ensure_ascii=False,indent=2)+'\n')
audit={'read_only_source':True,'source_point_file':str(BASE/'Точки съемки_Кожевенная.gpkg'),'source_point_file_sha256':sha(BASE/'Точки съемки_Кожевенная.gpkg'),'source_territory_file':str(BASE/'Территории для апробации.gpkg'),'source_territory_file_sha256':sha(BASE/'Территории для апробации.gpkg'),'source_count':len(original),'added_courtyard_count':len(added),'site_counts':dict(Counter(p['site_id'] for p in points)),'spaces':SPACE,'model_assumptions':'Metric distances EPSG:32636; headings WGS84 geodesic; OSM routes only. All headings require visual review of panorama and recalculation after camera matching. User boundaries unchanged.','points':original+added}
(OUT/'point_plan.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n')
(OUT/'user_boundaries_kozhevennaya.geojson').write_text(json.dumps({'type':'FeatureCollection','features':[{'type':'Feature','properties':{'site_id':i,'function':sites[i]['function'],'space':SPACE[i]},'geometry':mapping(sites[i]['geom4326'])} for i in (15,16,17,18)]},ensure_ascii=False,indent=2)+'\n')
features=[]
for p in points:
 props={k:v for k,v in p.items() if not k.startswith('_') and k not in ('preferred_road_segment','candidate_road_segments')}
 features.append({'type':'Feature','properties':props,'geometry':{'type':'Point','coordinates':[p['original_longitude'],p['original_latitude']]}})
(OUT/'point_plan.geojson').write_text(json.dumps({'type':'FeatureCollection','features':features},ensure_ascii=False,indent=2)+'\n')
print(json.dumps({'source_count':len(original),'added_count':len(added),'site_counts':audit['site_counts'],'headings':[{k:p.get(k) for k in ('point_id','headings','spatial_warnings')} for p in points]},ensure_ascii=False,indent=2))
