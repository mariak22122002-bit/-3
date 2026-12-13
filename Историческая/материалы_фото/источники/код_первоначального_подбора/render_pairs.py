"""Two real photographic perspective views per matched historic camera."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import json,hashlib,sys,importlib.util
from PIL import Image,ImageDraw
ROOT=Path(__file__).resolve().parent
PROJECT=ROOT/'staging/Историческая'
PHOTOS=PROJECT/'photos';PHOTOS.mkdir(parents=True,exist_ok=True)
spec=importlib.util.spec_from_file_location('projector',ROOT/'tools/render_projector.py')
projector=importlib.util.module_from_spec(spec);spec.loader.exec_module(projector)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def process(row):
    raw=json.loads((ROOT/row['metadata_file']).read_text());d=raw['data']['Data']
    assert d['panoramaId']==row['panorama_id']
    candidates=[z for z in d['Images']['Zooms'] if z['width']>=5120]
    level=min(candidates,key=lambda z:z['width']) if candidates else max(d['Images']['Zooms'],key=lambda z:z['width'])
    w,h,z=level['width'],level['height'],level['level']
    uv=[projector.maps(a,w,h,d['EquirectangularProjection']['Origin'][0]) for a in row['headings']]
    needed=projector.required(uv,w,h)
    print(row['point_id'],'fetch',len(needed),'tiles',row['headings'],flush=True)
    folder=projector.download(d['Images']['imageId'],z,needed)
    views=projector.sample(uv,w,h,folder,z,needed)
    photos=[]
    for n,(view,heading) in enumerate(zip(views,row['headings']),1):
        name=f'Историческая_{row["point_id"]}_{n}.jpg';p=PHOTOS/name
        view.save(p,quality=95,subsampling=0)
        photos.append(dict(photo_number=n,file=name,azimuth=heading,sha256=sha(p),
            source_image_id=d['Images']['imageId'],source_zoom=z,source_width=w,source_height=h,
            width=1280,height=720,hfov=90,pitch=0,vfov=58.71550708558255))
    contact=Image.new('RGB',(1280,400),'white');draw=ImageDraw.Draw(contact)
    for i,view in enumerate(views):
        contact.paste(view.resize((640,360),Image.Resampling.LANCZOS),(640*i,40))
        draw.text((640*i+10,10),f'{row["point_id"]} / {i+1} / {row["headings"][i]:.1f} deg / shift {row["shift_m"]:.1f} m',fill='black')
    qa=ROOT/'qa';qa.mkdir(exist_ok=True);contact.save(qa/(row['point_id']+'.jpg'),quality=90)
    print(row['point_id'],'saved',flush=True)
    return dict(row,photos=photos)
def main():
    plans=json.loads((ROOT/'plans.json').read_text());only=set(sys.argv[1:]);plans=[r for r in plans if not only or r['point_id'] in only]
    out=ROOT/'rendered.json';done={r['point_id']:r for r in json.loads(out.read_text())} if out.exists() else {}
    todo=[r for r in plans if r['point_id'] not in done or done[r['point_id']]['headings']!=r['headings'] or done[r['point_id']]['panorama_id']!=r['panorama_id']]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in as_completed([pool.submit(process,r) for r in todo]):
            row=future.result();done[row['point_id']]=row
            out.write_text(json.dumps(sorted(done.values(),key=lambda r:r['point_id']),ensure_ascii=False,indent=2)+'\n')
    print('DONE',len(done),'pairs',flush=True)
if __name__=='__main__':main()
