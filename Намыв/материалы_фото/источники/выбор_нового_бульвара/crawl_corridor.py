from pathlib import Path
from collections import deque
import json,csv,math,urllib.parse,datetime
from shapely.geometry import shape,Point
from shapely.ops import transform,unary_union
from pyproj import Transformer
from fetch_network import fetch,data,decode,read

ROOT=Path(__file__).resolve().parent;GEO=ROOT/'geolocation';NET=ROOT/'network'
FWD=Transformer.from_crs(4326,32636,always_xy=True).transform
INV=Transformer.from_crs(32636,4326,always_xy=True).transform
def geom(name):return unary_union([transform(FWD,shape(f['geometry'])) for f in read(GEO/name)['features']])
area=geom('boundary_proposal_full_corridor_EPSG4326.geojson')
roads=geom('source_carriageways_reference_EPSG4326.geojson')
bad={read(NET/'probe.json')['data']['Data']['panoramaId']}
ways=[]
for side in ['west','east']:
    path=GEO/f'external_sidewalk_{side}_EPSG4326.geojson'
    for f in read(path)['features']:ways.append((side,transform(FWD,shape(f['geometry'])),f['properties']))
def metrics(lon,lat):
    p=Point(*FWD(lon,lat));return area.distance(p),roads.distance(p),min(g.distance(p) for _,g,_ in ways)
def eligible(lon,lat,pid=None):
    a,car,foot=metrics(lon,lat)
    return pid not in bad and a<=.2 and car>=5.0
def main():
    state={'status':'running','accepted':{},'rejected':{},'unresolved':{},'connections':[],'seed_probes':[]}
    queue=deque();seen=set()
    def checkpoint():
        state['pending_ids']=[pid for pid in queue];(NET/'catalog.json').write_text(json.dumps(state,ensure_ascii=False,indent=2))
    def add(pid,raw=None):
        if pid in seen:return
        lon,lat=decode(pid)
        if not eligible(lon,lat,pid):
            state['rejected'][pid]={'reason':'outside_working_corridor_or_vehicle_centerline','estimated_lonlat':[lon,lat],'metric_distances':metrics(lon,lat)};return
        seen.add(pid);queue.append(pid)
        if raw is not None:(NET/'metadata'/(pid+'.json')).write_text(json.dumps(raw,ensure_ascii=False,indent=2))
    def walk():
        while queue:
            pid=queue.popleft();path=NET/'metadata'/(pid+'.json')
            raw=read(path) if path.exists() else fetch('walk_'+pid,*decode(pid));d=data(raw)
            if not d or d['panoramaId']!=pid:
                state['unresolved'][pid]={'returned_id':d.get('panoramaId') if d else None};checkpoint();continue
            lon,lat=d['Point']['coordinates'][:2]
            if not eligible(lon,lat,pid):state['rejected'][pid]={'reason':'actual_camera_outside_corridor_or_vehicle_centerline','actual_lonlat':[lon,lat],'metric_distances':metrics(lon,lat)};checkpoint();continue
            state['accepted'][pid]={'panorama_id':pid,'longitude':lon,'latitude':lat,'metadata_file':'network/metadata/'+pid+'.json',
                'pano_date_month':datetime.datetime.fromtimestamp(d['timestamp'],datetime.timezone.utc).strftime('%Y-%m'),
                'metric_distances':metrics(lon,lat),'validation_status':'geometry_candidate_pending_visual_QA'}
            for edge in raw['data']['Annotation'].get('Thoroughfares',[]):
                href=edge.get('Connection',{}).get('href','');nextid=urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get('oid',[None])[0]
                if nextid:state['connections'].append([pid,nextid]);add(nextid)
            checkpoint();print('CAMERAS',len(state['accepted']),'queue',len(queue),flush=True)
    try:
        for n in ['west1','west2','west3','west4']:
            raw=read(NET/(n+'.json'));d=data(raw)
            if d:add(d['panoramaId'],raw)
        walk()
        # Dense coordinate probes find disconnected walking sequences; every
        # available returned camera is retained, rather than taking a photo step.
        probes=[]
        for side,line,props in ways:
            clipped=line.intersection(area.buffer(.1));parts=[clipped] if clipped.geom_type=='LineString' else [g for g in getattr(clipped,'geoms',[]) if g.geom_type=='LineString']
            for part in parts:
                n=max(1,math.ceil(part.length/8))
                for i in range(n+1):probes.append((side,part.interpolate(part.length*i/n)))
        for i,(side,p) in enumerate(probes):
            # A cached camera within 3m is exactly this location for this purpose.
            if any(p.distance(Point(*FWD(r['longitude'],r['latitude'])))<3 for r in state['accepted'].values()):continue
            lon,lat=INV(p.x,p.y);raw=fetch(f'dense_{i:03d}_{side}',lon,lat);d=data(raw)
            state['seed_probes'].append({'seed_id':i,'side':side,'query_lonlat':[lon,lat],'returned_id':d['panoramaId'] if d else None})
            if d and eligible(*d['Point']['coordinates'][:2],d['panoramaId']):add(d['panoramaId'],raw)
            walk();checkpoint()
        state['status']='complete_discovered_graph_and_8m_sidewalk_probes'
    except Exception as e:state['status']='stopped';state['error']=str(e)
    checkpoint();print('DONE',state['status'],'cameras',len(state['accepted']),'probes',len(state['seed_probes']),flush=True)
if __name__=='__main__':main()
