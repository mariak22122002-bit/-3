from pathlib import Path
import json,time,subprocess,urllib.parse,datetime,math
from pyproj import Transformer
ROOT=Path(__file__).resolve().parent
NET=ROOT/'network';META=NET/'metadata';META.mkdir(parents=True,exist_ok=True)
INV=Transformer.from_crs(3395,4326,always_xy=True).transform
last_request=0
def decode(pid):
    x,y,z,*_=map(int,pid.split('_'));size=256*2**z;w=2*math.pi*6378137
    return INV((x/size-.5)*w,(.5-y/size)*w)
def data(raw):return raw.get('data',{}).get('Data')
def read(p):return json.loads(Path(p).read_text())
def fetch(key,lon,lat):
    global last_request
    cache=NET/(key+'.json')
    if cache.exists():return read(cache)
    time.sleep(max(0,8.5-(time.monotonic()-last_request)))
    url='https://api-maps.yandex.ru/services/panoramas/1.x/?'+urllib.parse.urlencode(dict(l='stv',lang='ru_RU',ll=f'{lon:.12f},{lat:.12f}',origin='userAction',provider='streetview'))
    out=NET/(key+'.response');headers=NET/(key+'.headers')
    r=subprocess.run(['/usr/bin/curl','--silent','--show-error','--location','--max-time','30','--dump-header',str(headers),'--output',str(out),'--write-out','%{http_code}',url],capture_output=True,text=True)
    code=int(r.stdout.strip() or 0);last_request=time.monotonic()
    if code==429:raise RuntimeError('HTTP429; stopped without further requests')
    if code!=200 or r.returncode:raise RuntimeError(str(code)+': '+r.stderr)
    raw=read(out);raw['request_evidence']={'url':url,'checked_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'http_status':code}
    cache.write_text(json.dumps(raw,ensure_ascii=False,indent=2))
    d=data(raw)
    if d:(META/(d['panoramaId']+'.json')).write_text(json.dumps(raw,ensure_ascii=False,indent=2))
    return raw
if __name__=='__main__':
    seeds=[('west1',30.2031755,59.9353216),('west2',30.2036396,59.9347030),('west3',30.2038585,59.9342386),('west4',30.2040312,59.9338161)]
    for k,x,y in seeds:
        raw=fetch(k,x,y);d=data(raw);print(k,d.get('panoramaId') if d else raw,d.get('Point') if d else '',flush=True)
