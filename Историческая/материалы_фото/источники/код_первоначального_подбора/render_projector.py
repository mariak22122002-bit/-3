"""Fetch photographic panorama tiles and project two road-aligned views.
No generated pixels, retouching, inpainting or semantic modification.
"""
from pathlib import Path
import json, math, subprocess, time, sys
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
from PIL import Image

ROOT=Path(__file__).resolve().parent.parent
CACHE=ROOT/'tile_cache'; CACHE.mkdir(exist_ok=True)
WOUT,HOUT=1280,720
HFOV=90.0

def valid(path):
    try:
        with Image.open(path) as im:im.verify()
        return True
    except Exception:return False

def maps(heading,pw,ph,origin):
    xx=(2*(np.arange(WOUT,dtype=np.float64)+.5)/WOUT-1)*math.tan(math.radians(HFOV/2))
    yy=(1-2*(np.arange(HOUT,dtype=np.float64)+.5)/HOUT)*(HOUT/WOUT)*math.tan(math.radians(HFOV/2))
    x,y=np.meshgrid(xx,yy)
    bearing=heading+np.degrees(np.arctan2(x,1))
    elevation=np.degrees(np.arctan2(y,np.sqrt(1+x*x)))
    u=((bearing-origin)/360*pw)%pw-.5
    # Source image starts at the zenith; some car panoramas are cropped below.
    v=(90-elevation)/360*pw-.5
    if v.min()<0 or v.max()>=ph-1:
        raise ValueError(f'Request exceeds source coverage: {v.min()}..{v.max()}, height={ph}')
    return u,v

def required(uv,pw,ph):
    needed=set()
    for u,v in uv:
        x0=np.floor(u).astype(np.int32)%pw; y0=np.floor(v).astype(np.int32)
        xs=np.unique(np.concatenate([x0.ravel()//256,((x0+1)%pw).ravel()//256]))
        ys=np.unique(np.concatenate([y0.ravel()//256,(y0+1).ravel()//256]))
        needed.update((int(x),int(y)) for x in xs for y in ys)
    return sorted(needed)

def download(imageid,zoom,tiles):
    folder=CACHE/imageid;folder.mkdir(exist_ok=True)
    missing=[(x,y) for x,y in tiles if not valid(folder/f'{zoom}.{x}.{y}.jpg')]
    if not missing:return folder
    config=folder/'fetch.curl'
    blocks=[]
    for x,y in missing:
        url=f'https://pano.maps.yandex.net/{imageid}/{zoom}.{x}.{y}'
        target=folder/f'{zoom}.{x}.{y}.jpg'
        blocks.append('\n'.join([f'url = {json.dumps(url)}',f'output = {json.dumps(str(target),ensure_ascii=False)}','fail','silent','show-error','retry = 2','retry-delay = 3','max-time = 35']))
    config.write_text('\nnext\n'.join(blocks),encoding='utf-8')
    p=subprocess.run(['/usr/bin/curl','--parallel','--parallel-max','2','--config',str(config)],capture_output=True,text=True)
    bad=[(x,y) for x,y in missing if not valid(folder/f'{zoom}.{x}.{y}.jpg')]
    if bad:
        print(f'Retrying {len(bad)} tiles sequentially after CDN error',flush=True)
        for x,y in bad:
            time.sleep(3)
            url=f'https://pano.maps.yandex.net/{imageid}/{zoom}.{x}.{y}'
            target=folder/f'{zoom}.{x}.{y}.jpg'
            subprocess.run(['/usr/bin/curl','--fail','--silent','--show-error','--max-time','35','--retry','2','--retry-delay','5','--output',str(target),url],check=True)
    bad=[(x,y) for x,y in tiles if not valid(folder/f'{zoom}.{x}.{y}.jpg')]
    if bad:raise RuntimeError(f'Missing/invalid tiles: {bad}; {p.stderr[-800:]}')
    return folder

def sample(uv,pw,ph,folder,zoom,tiles):
    canvas=np.zeros((ph,pw,3),dtype=np.uint8)
    # Only required regions are read; all sampling coordinates were validated.
    for x,y in tiles:
        with Image.open(folder/f'{zoom}.{x}.{y}.jpg') as im:a=np.asarray(im.convert('RGB'))
        h=min(a.shape[0],ph-y*256);w=min(a.shape[1],pw-x*256)
        canvas[y*256:y*256+h,x*256:x*256+w]=a[:h,:w]
    frames=[]
    for u,v in uv:
        xf=np.floor(u);yf=np.floor(v)
        x0=xf.astype(np.int32)%pw;y0=yf.astype(np.int32)
        x1=(x0+1)%pw;y1=y0+1
        wx=(u-xf)[...,None].astype(np.float32);wy=(v-yf)[...,None].astype(np.float32)
        a=canvas[y0,x0].astype(np.float32)*(1-wx)+canvas[y0,x1].astype(np.float32)*wx
        b=canvas[y1,x0].astype(np.float32)*(1-wx)+canvas[y1,x1].astype(np.float32)*wx
        arr=np.clip(a*(1-wy)+b*wy,0,255).astype(np.uint8)
        frames.append(Image.fromarray(arr,'RGB'))
    return frames

