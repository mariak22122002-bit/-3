"""Read public Yandex panorama metadata at the user's Kozhevennaya original positions.

Cached, sequential requests. HTTP 429 stops the run without further requests.
"""
from pathlib import Path
from datetime import datetime,timezone
import json,urllib.parse,subprocess,time,math

ROOT=Path(__file__).resolve().parent
NET=ROOT/'network';META=NET/'metadata'
META.mkdir(parents=True,exist_ok=True)
last_request=time.monotonic()
INTERVAL=30.0
def read(p):return json.loads(p.read_text())
def fetch(key,lon=None,lat=None,pid=None):
    global last_request
    cache=NET/(key+'.json')
    if cache.exists():return read(cache)
    query=dict(l='stv',lang='ru_RU',origin='userAction',provider='streetview')
    if pid:query['oid']=pid
    else:query['ll']=f'{lon:.12f},{lat:.12f}'
    url='https://api-maps.yandex.ru/services/panoramas/1.x/?'+urllib.parse.urlencode(query)
    response=NET/(key+'.response');headers=NET/(key+'.headers')
    for attempt in range(3):
        time.sleep(max(0,INTERVAL-(time.monotonic()-last_request)))
        r=subprocess.run(['/usr/bin/curl','--silent','--show-error','--location','--max-time','35','--dump-header',str(headers),'--output',str(response),'--write-out','%{http_code}',url],capture_output=True,text=True)
        last_request=time.monotonic();code=int(r.stdout.strip() or 0)
        if code==429:raise RuntimeError('HTTP429: stopped; no further requests')
        if code==200 and not r.returncode:break
        if r.returncode in (6,7,28,35,52,56) and attempt<2:
            print('Temporary transport failure; waiting before retry',key,'attempt',attempt+1,flush=True)
            continue
        raise RuntimeError(f'HTTP{code}: {r.stderr}')
    raw=read(response)
    raw['request_evidence']={'url':url,'checked_at_utc':datetime.now(timezone.utc).isoformat(),'http_status':code}
    cache.write_text(json.dumps(raw,ensure_ascii=False,indent=2)+'\n')
    d=raw.get('data',{}).get('Data')
    if d:(META/(d['panoramaId']+'.json')).write_text(json.dumps(raw,ensure_ascii=False,indent=2)+'\n')
    return raw

def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--resume-after-utc')
    args=parser.parse_args()
    if args.resume_after_utc:
        deadline=datetime.fromisoformat(args.resume_after_utc)
        while datetime.now(timezone.utc)<deadline:
            remaining=(deadline-datetime.now(timezone.utc)).total_seconds()
            print('Rate-limit cooldown; seconds remaining',round(remaining),flush=True)
            time.sleep(min(30,max(0,remaining)))
    points=read(ROOT/'original_points.json');rows=[]
    for p in points:
        raw=fetch(p['point_id'],p['original_longitude'],p['original_latitude'])
        d=raw.get('data',{}).get('Data');row=dict(p)
        if d:
            lon,lat=d['Point']['coordinates'][:2]
            dx=math.radians(lon-p['original_longitude'])*math.cos(math.radians(lat));dy=math.radians(lat-p['original_latitude'])
            row.update(panorama_id=d['panoramaId'],longitude=lon,latitude=lat,shift_m_approx=round(6371008.8*math.hypot(dx,dy),2),metadata_file='network/metadata/'+d['panoramaId']+'.json',pano_date_month=datetime.fromtimestamp(d['timestamp'],timezone.utc).strftime('%Y-%m'))
        else:row.update(camera_unavailable=True,service_response=raw.get('status'))
        rows.append(row)
        (ROOT/'matches_initial.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
        print(p['point_id'],row.get('panorama_id'),row.get('shift_m_approx'),flush=True)
    print('DONE',len(rows),flush=True)
if __name__=='__main__':main()
