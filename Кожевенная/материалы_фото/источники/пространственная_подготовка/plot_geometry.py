"""Local editable-text source geometry sheets for panorama direction QA."""
import os
os.environ.setdefault('PROJ_DATA','/Applications/QGIS.app/Contents/Resources/qgis/proj');os.environ.setdefault('MPLCONFIGDIR','/tmp/kozh_mpl')
from pathlib import Path
import json,math
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MPolygon
from shapely.geometry import shape,box,Point
from shapely.ops import transform
from pyproj import Transformer,Geod
HERE=Path(__file__).resolve().parent;BASE=Path('/Users/mariak/Desktop/Для НИР-3/Кугис ')
TO=Transformer.from_crs(4326,32636,always_xy=True).transform;GEOD=Geod(ellps='WGS84')
plt.rcParams['svg.fonttype']='none';plt.rcParams['font.family']='DejaVu Sans'
plan=json.loads((HERE/'point_plan.json').read_text());points=plan['points'];sites={f['properties']['site_id']:{'geometry':transform(TO,shape(f['geometry'])),'properties':f['properties']} for f in json.loads((HERE/'user_boundaries_kozhevennaya.geojson').read_text())['features']}
local={}
for name in ('roads','buildings','green'):
 local[name]=[]
 for f in json.loads((BASE/f'vasileostrovsky_{name}.geojson').read_text())['features']:
  g=shape(f['geometry']);c=g.centroid
  if 30.235<c.x<30.268 and 59.918<c.y<59.940:local[name].append((transform(TO,g),f['properties']))
colors={15:'#8060a6',16:'#418965',17:'#388aa8',18:'#c57d36'}
def poly(ax,g,**kwargs):
 if g.geom_type=='Polygon':
  ax.add_patch(MPolygon(list(g.exterior.coords),closed=True,**kwargs))
  for r in g.interiors:ax.add_patch(MPolygon(list(r.coords),closed=True,facecolor='white',edgecolor='none',zorder=kwargs.get('zorder',1)+.1))
 elif hasattr(g,'geoms'):
  for q in g.geoms:poly(ax,q,**kwargs)
def lineparts(g):return [g] if g.geom_type=='LineString' else list(g.geoms) if g.geom_type=='MultiLineString' else []
def draw(ax,sid,pad=25):
 g=sites[sid]['geometry'];x0,y0,x1,y1=g.bounds;x0-=pad;y0-=pad;x1+=pad;y1+=pad;roi=box(x0,y0,x1,y1)
 for b,a in local['green']:
  if b.intersects(roi):poly(ax,b,facecolor='#e5eddf',edgecolor='none',zorder=0)
 for b,a in local['buildings']:
  if b.intersects(roi):poly(ax,b,facecolor='#dedede',edgecolor='#bfbfbf',linewidth=.3,zorder=1)
 for road,a in local['roads']:
  if road.intersects(roi):
   for ln in lineparts(road):
    x,y=ln.xy;ax.plot(x,y,color='#b5c8bf' if a.get('highway') in ('footway','pedestrian','path','steps') else '#c9cdd0',linewidth=.8 if a.get('highway') in ('footway','pedestrian','path','steps') else .4,zorder=2)
 poly(ax,g,facecolor=colors[sid]+'15',edgecolor=colors[sid],linewidth=1.2,zorder=3)
 for p in points:
  if p['site_id']!=sid:continue
  x,y=TO(p['original_longitude'],p['original_latitude']);ax.scatter(x,y,s=28,c=colors[sid],edgecolors='white',linewidths=.8,zorder=7)
  ax.annotate(p['point_id'],(x,y),xytext=(4,5),textcoords='offset points',fontsize=8,color='#243746',fontweight='bold',bbox={'fc':'white','ec':'none','pad':.4,'alpha':.92},zorder=8)
  for h in p['headings']:
   lon,lat,_=GEOD.fwd(p['original_longitude'],p['original_latitude'],h,14 if sid!=18 else 8);ex,ey=TO(lon,lat);ax.annotate('',(ex,ey),(x,y),arrowprops={'arrowstyle':'->','color':colors[sid],'lw':.9},zorder=6)
 ax.set_xlim(x0,x1);ax.set_ylim(y0,y1);ax.set_aspect('equal');ax.axis('off');ax.set_title(sites[sid]['properties']['space'],fontsize=13,pad=12)
 length=100 if max(x1-x0,y1-y0)>500 else 25
 sx=x0+(x1-x0)*.05;sy=y0+(y1-y0)*.04;ax.plot([sx,sx+length],[sy,sy],color='#3b4f57',linewidth=1.5);ax.text(sx+length/2,sy+(y1-y0)*.025,f'{length} м',fontsize=8,ha='center')
 ax.annotate('С',xy=(.94,.95),xytext=(.94,.85),xycoords='axes fraction',ha='center',fontsize=9,arrowprops={'arrowstyle':'->','color':'#435b64'})
fig,axs=plt.subplots(2,2,figsize=(17,13))
for ax,sid in zip(axs.ravel(),(16,15,17,18)):draw(ax,sid)
fig.suptitle('Кожевенная · исходные точки и дополнительные позиции двора',fontsize=19,x=.06,ha='left',y=.98)
fig.text(.06,.944,'K01–K22 — исходные FID; K23–K26 — добавленные кандидаты двора. Стрелки — начальные оси OSM-проходов.',fontsize=11,color='#50646b')
fig.text(.06,.015,'Границы пользователя сохранены. Это подготовительная схема, не карта фактической видимости. Азимуты и позиции уточняются по панорамам.',fontsize=10,color='#50646b')
fig.tight_layout(rect=(.02,.04,.98,.93));fig.savefig(HERE/'Кожевенная_исходные_позиции.png',dpi=170);fig.savefig(HERE/'Кожевенная_исходные_позиции.svg');plt.close(fig)
for sid in (15,16,17,18):
 fig,ax=plt.subplots(figsize=(11,8));draw(ax,sid,pad=15);fig.tight_layout();fig.savefig(HERE/f'Кожевенная_site{sid}_геометрия.png',dpi=160);plt.close(fig)
print('Saved geometry sheets')
