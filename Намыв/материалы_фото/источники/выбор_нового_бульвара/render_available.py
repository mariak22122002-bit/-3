from pathlib import Path
import json,importlib.util,math
from concurrent.futures import ThreadPoolExecutor,as_completed
from shapely.geometry import shape,Point
from shapely.ops import transform
from pyproj import Transformer,Geod
ROOT=Path(__file__).resolve().parent
def read(p):return json.loads(Path(p).read_text())
spec=importlib.util.spec_from_file_location('renderer',ROOT.parent/'namyv/render_pairs.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
m.ROOT=ROOT;m.PROJECT=ROOT/'candidate_render';m.PHOTOS=m.PROJECT/'photos';m.PHOTOS.mkdir(parents=True,exist_ok=True);m.projector.CACHE=ROOT.parent/'namyv/tile_cache'
FWD=Transformer.from_crs(4326,32636,always_xy=True).transform;INV=Transformer.from_crs(32636,4326,always_xy=True).transform;G=Geod(ellps='WGS84')
lines=[]
for side in ['west','east']:
 for f in read(ROOT/f'geolocation/external_sidewalk_{side}_EPSG4326.geojson')['features']:lines.append((transform(FWD,shape(f['geometry'])),side))
def make_plan(row,key):
 p=Point(*FWD(row['longitude'],row['latitude']));line,side=min(lines,key=lambda t:t[0].distance(p));s=line.project(p)
 a=line.interpolate(max(0,s-10));b=line.interpolate(min(line.length,s+10));axis=G.inv(*INV(a.x,a.y),*INV(b.x,b.y))[0]%180
 return dict(row,point_id=key,shift_m=0,headings=[round(axis,2),round(axis+180,2)],side=side)
def main():
 catalog=read(ROOT/'network/catalog.json')['accepted'];path=ROOT/'rendered_candidates.json';done=read(path) if path.exists() else {}
 pilots=read(ROOT/'pilot_rendered.json')
 for pid,row in pilots.items():
  if pid in catalog and pid not in done:done[pid]=row
 keys=read(ROOT/'render_keys.json') if (ROOT/'render_keys.json').exists() else {}
 plans=[]
 for pid,row in catalog.items():
  if pid in done:continue
  if pid not in keys:keys[pid]=f'T{len(keys)+1:03d}'
  plans.append(make_plan(row,keys[pid]))
 (ROOT/'render_keys.json').write_text(json.dumps(keys,indent=2))
 with ThreadPoolExecutor(max_workers=2) as pool:
  for future in as_completed([pool.submit(m.process,p) for p in plans]):
   row=future.result();done[row['panorama_id']]=row;path.write_text(json.dumps(done,ensure_ascii=False,indent=2))
 path.write_text(json.dumps(done,ensure_ascii=False,indent=2));print('TOTAL RENDERED',len(done),flush=True)
if __name__=='__main__':main()
