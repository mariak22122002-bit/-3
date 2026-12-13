from pathlib import Path
import json,os
os.environ.setdefault('PROJ_DATA','/Applications/QGIS.app/Contents/Resources/qgis/proj')
from shapely.geometry import shape,Point,LineString
from shapely.ops import transform
from pyproj import Transformer,Geod
HERE=Path(__file__).resolve().parent;WORK=HERE.parent;BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
T=Transformer.from_crs(4326,32636,always_xy=True).transform;B=Transformer.from_crs(32636,4326,always_xy=True).transform;G=Geod(ellps='WGS84')
plan=json.load((HERE/'point_plan.json').open());byid={r['point_id']:r for r in plan['points']};site=transform(T,shape(next(f['geometry'] for f in json.load((HERE/'user_boundaries_kozhevennaya.geojson').open())['features'] if f['properties']['site_id']==16)))
roads=[]
for f in json.load((BASE/'vasileostrovsky_roads.geojson').open())['features']:
 a=f['properties'];g=shape(f['geometry'])
 if a.get('highway') not in ('footway','pedestrian','path','steps','service','living_street'):continue
 if not (30.254<g.centroid.x<30.261 and 59.931<g.centroid.y<59.937):continue
 gm=transform(T,g)
 for line in ([gm] if gm.geom_type=='LineString' else list(gm.geoms) if gm.geom_type=='MultiLineString' else []):roads.append((line,a))
out=[]
for c in json.load((WORK/'candidate_targets_early.json').open()):
 p=Point(*T(*c['candidate_coordinates']));source=byid[c['point_id']];r=[]
 for line,a in roads:
  dist=line.distance(p)
  if dist>50:continue
  pos=line.project(p);u=line.interpolate(max(0,pos-10));v=line.interpolate(min(line.length,pos+10));loc=LineString([u,v]);az=G.inv(*B(u.x,u.y),*B(v.x,v.y))[0]%360
  r.append({'osm_id':a.get('osm_id'),'highway':a.get('highway'),'footway':a.get('footway'),'name':a.get('name'),'distance_m':round(dist,2),'same_route_as_source':a.get('osm_id')==source['preferred_road_segment']['osm_id'],'headings':[round(az,2),round((az+180)%360,2)],'local_route_inside_site':site.covers(loc.interpolate(.5,normalized=True))})
 r.sort(key=lambda r:r['distance_m']+(0 if r['highway'] in ('footway','pedestrian','path','steps') else 8))
 out.append(dict(c,inside_source_boundary=site.covers(p),nearest_routes=r[:5],source_preferred_osm_id=source['preferred_road_segment']['osm_id'],status='Geometry ranking only; candidate coordinates from Annotation, must fetch actual Data.Point and inspect image'))
for c in out:
 c['rank_within_point']=1+sum(1 for q in out if q['point_id']==c['point_id'] and (q['nearest_routes'][0]['distance_m'],q['shift_m_approx'])<(c['nearest_routes'][0]['distance_m'],c['shift_m_approx']))
(HERE/'early_candidate_spatial_audit.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n');print(json.dumps(out,ensure_ascii=False,indent=2))
