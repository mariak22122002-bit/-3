"""Recalculate route axes at ACTUAL panorama Data.Point.
No network calls. Does not replace visual QA. Default writes geometry/camera_heading_recommendations.json.
Optional --write-plans writes root plans.json; use it only when no other process edits that file.
"""
from pathlib import Path
from datetime import datetime,timezone
import json,math,os,argparse,urllib.parse
os.environ.setdefault('PROJ_DATA','/Applications/QGIS.app/Contents/Resources/qgis/proj')
from shapely.geometry import shape,Point,LineString
from shapely.ops import transform
from pyproj import Transformer,Geod
HERE=Path(__file__).resolve().parent;WORK=HERE.parent;BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
TO=Transformer.from_crs(4326,32636,always_xy=True).transform;BACK=Transformer.from_crs(32636,4326,always_xy=True).transform;GEOD=Geod(ellps='WGS84')
plan=json.loads((HERE/'point_plan.json').read_text());byid={r['point_id']:r for r in plan['points']}
sites={f['properties']['site_id']:transform(TO,shape(f['geometry'])) for f in json.loads((HERE/'user_boundaries_kozhevennaya.geojson').read_text())['features']}
roads=[];buildings=[]
for f in json.loads((BASE/'vasileostrovsky_roads.geojson').read_text())['features']:
 g=shape(f['geometry']);a=f['properties'];h=a.get('highway','')
 if a.get('foot')=='no' or h in {'motorway','motorway_link','trunk','trunk_link'}:continue
 if not g.intersects(shape({'type':'Polygon','coordinates':[[[30.236,59.919],[30.266,59.919],[30.266,59.939],[30.236,59.939],[30.236,59.919]]]})):continue
 gm=transform(TO,g)
 for line in ([gm] if gm.geom_type=='LineString' else list(gm.geoms) if gm.geom_type=='MultiLineString' else []):roads.append((line,a))
for f in json.loads((BASE/'vasileostrovsky_buildings.geojson').read_text())['features']:
 g=shape(f['geometry'])
 if 30.235<g.centroid.x<30.267 and 59.918<g.centroid.y<59.940:buildings.append((transform(TO,g),f['properties']))
def getmeta(match):
 path=Path(match['metadata_file']);path=path if path.is_absolute() else WORK/path
 raw=json.loads(path.read_text());outer=raw.get('data',raw);d=outer.get('Data',outer);ann=outer.get('Annotation',{})
 assert d['panoramaId']==match['panorama_id'],(path,d.get('panoramaId'),match['panorama_id'])
 return d,ann,path

def recommend(match):
 p=byid[match['point_id']];d,ann,path=getmeta(match);lon,lat=d['Point']['coordinates'][:2];pos=Point(*TO(lon,lat));site=sites[p['site_id']]
 sourcepos=Point(*TO(p['original_longitude'],p['original_latitude']));shift=GEOD.inv(p['original_longitude'],p['original_latitude'],lon,lat)[2]
 warnings=[];candidates=[]
 for line,a in roads:
  distance=line.distance(pos)
  if distance>70:continue
  h=a.get('highway','');at=line.project(pos);q=line.interpolate(at);u=line.interpolate(max(0,at-6));v=line.interpolate(min(line.length,at+6));az=GEOD.inv(*BACK(u.x,u.y),*BACK(v.x,v.y))[0]%360
  penalty=0 if h in {'footway','pedestrian','path','steps'} else 4 if h=='living_street' else 8 if h=='service' else 20 if h=='residential' else 35
  if a.get('tunnel') in ('yes','building_passage') and a.get('layer') in ('-1',-1):penalty+=30
  # Evaluate only local route segment against the source space, not a very long road intersecting it far away.
  ulocal=line.interpolate(max(0,at-12));vlocal=line.interpolate(min(line.length,at+12));local=LineString([ulocal,vlocal]);in_site_length=local.intersection(site).length
  internal=in_site_length>=max(1,local.length*.5)
  if p['site_id'] in (16,18) and not internal:penalty+=35
  if p['site_id']==18 and h not in {'footway','pedestrian','path','steps','service','living_street'}:penalty+=50
  connector=LineString([pos,q]);blocking=[b.distance(pos) for b,a2 in buildings if b.intersects(connector) and not b.covers(pos)]
  if blocking:penalty+=60
  heads=[az,(az+180)%360]
  if p['site_id']==17:
   group=[q2 for q2 in plan['points'] if q2['site_id']==17];desired=GEOD.inv(group[0]['original_longitude'],group[0]['original_latitude'],group[-1]['original_longitude'],group[-1]['original_latitude'])[0]%360
   if abs((heads[0]-desired+180)%360-180)>90:heads.reverse()
  ray_dist=[]
  for head in heads:
   ex,ey=TO(*GEOD.fwd(lon,lat,head,100)[:2]);ray=LineString([pos,(ex,ey)]);hits=[]
   for b,a2 in buildings:
    inter=ray.intersection(b)
    if not inter.is_empty:hits.append(pos.distance(inter))
   ray_dist.append(round(min(hits),2) if hits else 100.)
  candidates.append({'osm_id':a.get('osm_id'),'highway':h,'name':a.get('name'),'distance_m':round(distance,3),'score':round(distance+penalty,3),'headings':[round(hh,4) for hh in heads],'same_osm_route_as_source_point':a.get('osm_id')==(p.get('preferred_road_segment') or {}).get('osm_id'),'local_route_within_source_space':internal,'connector_crosses_building':bool(blocking),'initial_axis_building_distance_m':ray_dist,'access':a.get('access')})
 candidates.sort(key=lambda c:(c['score'],c['distance_m']))
 if not candidates:return dict(match,spatial_warnings=['No candidate route within70m'],heading_status='unavailable')
 rec=candidates[0]
 same=next((c for c in candidates if c['same_osm_route_as_source_point'] and c['distance_m']<15 and not c['connector_crosses_building'] and c['local_route_within_source_space']),None)
 if same and same['score']<rec['score']+8:rec=same
 inside=site.covers(pos)
 if not inside:warnings.append(f'Реальная камера вне исходной границы пространства на {pos.distance(site):.2f} м. Границу не менять молча.')
 if shift>15:warnings.append(f'Сдвиг от исходной точки {shift:.1f} м: проверить сохранение того же прохода и вида.')
 if rec['distance_m']>10:warnings.append(f"OSM-ось на {rec['distance_m']:.1f} м от камеры; начальный азимут требует проверки по фото.")
 if rec['highway'] not in {'footway','pedestrian','path','steps'}:warnings.append('Направление взято по служебному/уличному проезду; подтвердить пешеходную позицию по фото.')
 if rec['connector_crosses_building']:warnings.append('Геометрическое соединение камеры с выбранной дорожкой пересекает здание; требуется ручная коррекция.')
 if any(h<8 for h in rec['initial_axis_building_distance_m']):warnings.append('Одно из начальных направлений пересекает здание ближе8м; визуально проверить ось прохода.')
 if match['point_id'] in {'K09','K10','K11','K12','K13'}:warnings.append('Транзитный узел: проверить связь ракурсов с входами метро и проходами, не фиксировать азимут только по ближайшей линии.')
 arrows=[]
 for item in ann.get('Thoroughfares',[]):
  h=item.get('Direction');con=item.get('Connection',{});
  if h:arrows.append({'azimuth':round(h[0]%360,4),'connection_url':con.get('href','')})
 reason='Реальная камера сопоставлена с исходной точкой. Начальная пара направлений вдоль нанесённого прохода; требуется визуальная проверка кадров.'
 if p['source']!='user_point_layer':reason='Добавленная позиция внутри пользовательского контура двора18. Начальная ось прохода требует визуальной проверки.'
 return dict(match,source_fid=p['source_fid'],site_id=p['site_id'],function=p['function'],space=p['space'],position_name=p.get('position_name'),point_origin=match.get('point_origin',p['source']),original_longitude=p['original_longitude'],original_latitude=p['original_latitude'],longitude=lon,latitude=lat,panorama_id=d['panoramaId'],pano_date_month=datetime.fromtimestamp(d['timestamp'],timezone.utc).strftime('%Y-%m'),headings=rec['headings'],shift_m=round(shift,3),shift_m_approx=round(shift,3),source_spatial_warnings=p.get('spatial_warnings',[]),spatial_warnings=warnings,inside_source_boundary=inside,outside_boundary_distance_m=0 if inside else round(pos.distance(site),3),bearing_osm_id=rec['osm_id'],preferred_road_at_camera=rec,nearby_road_alternatives=candidates[:8],source_panorama_travel_arrows=arrows,reason=reason,heading_status='geometry_seed_requires_panorama_visual_QA')

if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('--write-plans',action='store_true');ap.add_argument('--matches');args=ap.parse_args()
 mf=Path(args.matches) if args.matches else WORK/('matches_selected.json' if (WORK/'matches_selected.json').exists() else 'matches_initial.json');data=json.loads(mf.read_text());data=data['points'] if isinstance(data,dict) and 'points' in data else data
 out=[recommend(m) for m in data if m.get('panorama_id') and m['point_id'] in byid]
 (HERE/'camera_heading_recommendations.json').write_text(json.dumps({'camera_count':len(out),'source_matches_file':str(mf),'recommendations':out},ensure_ascii=False,indent=2)+'\n')
 if args.write_plans:(WORK/'plans.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
 print(json.dumps([{'point_id':p['point_id'],'headings':p.get('headings'),'inside':p.get('inside_source_boundary'),'warnings':p.get('spatial_warnings')} for p in out],ensure_ascii=False,indent=2))
