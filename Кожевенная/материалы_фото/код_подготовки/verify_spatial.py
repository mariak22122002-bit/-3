#!/usr/bin/env python3
"""Read back the Kozhevennaya-territory QGIS/PNG/SVG bundle after its build.

Run with QGIS Python and --project-dir /.../Кожевенная. The initial review
defaults require zero confirmed pairs and zero selected frames. For a later
explicitly approved version, pass --expected-confirmed-pairs N and
--expected-selected-frames M. No project, layer, manifest or photo is changed.
The only written file is материалы_фото/QGIS/actual_spatial_qa.json.
"""
from __future__ import annotations
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import traceback
import xml.etree.ElementTree as ET
import zipfile

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
os.environ.setdefault('GDAL_PAM_ENABLED','NO')
os.environ.setdefault('PROJ_DATA','/Applications/QGIS.app/Contents/Resources/qgis/proj')

from PIL import Image
from pyproj import Geod
from qgis.core import (QgsApplication,QgsProject,QgsVectorLayer,QgsGeometry,
                       QgsCoordinateTransform,QgsCoordinateReferenceSystem,QgsPointXY)

GEOD=Geod(ellps='WGS84')
EXPECTED_SOURCE_IDS={f'K{i:02}' for i in range(1,23)}
EXPECTED_SITES={15,16,17,18}
FEATURE_TABLES={'original_points','proposed_cameras','camera_shifts',
                'photo_directions','photo_frames','visibility_100m',
                'territories','buildings','roads','water','green','coastlines'}

def read_json(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

class QAError(RuntimeError):pass

def require(condition,message,details=None):
    if not condition:
        raise QAError(message+(': '+json.dumps(details,ensure_ascii=False,default=str) if details is not None else ''))

def source_layer(path,name):
    with sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True) as con:
        tables=con.execute('SELECT table_name FROM gpkg_geometry_columns').fetchall()
    require(len(tables)==1,'Исходный GPKG должен содержать один геометрический слой',str(path))
    layer=QgsVectorLayer(str(path)+'|layername='+tables[0][0],name,'ogr')
    require(layer.isValid(),'Исходный слой не открылся',str(path))
    return layer

def check_number(value,expected,message,tolerance=1e-8):
    require(value is not None and math.isfinite(float(value)) and abs(float(value)-float(expected))<=tolerance,
            message,{'actual':value,'expected':expected,'tolerance':tolerance})

def photo_number_contract(manifest,contexts):
    exceptions=manifest.get('point_exceptions',{})
    require(isinstance(exceptions,dict),'point_exceptions должен быть объектом')
    allowed={}
    for pid,spec in exceptions.items():
        require(pid in contexts and isinstance(spec,dict),'Неизвестное или неверное исключение',pid)
        numbers=spec.get('allowed_photo_numbers')
        require(isinstance(numbers,list) and numbers==[1] and all(type(n) is int for n in numbers),
                'Разрешено только явное одиночное исключение [1]',pid)
        require(isinstance(spec.get('reason'),str) and bool(spec['reason'].strip()),'Нет причины одиночного кадра',pid)
        auth=spec.get('authorization')
        require(isinstance(auth,dict) and isinstance(auth.get('origin'),str) and bool(auth['origin'].strip()),
                'Нет источника явного разрешения одиночного кадра',pid)
        allowed[pid]=numbers
    return allowed

def null_value(value):
    return value is None or (hasattr(value,'isNull') and value.isNull()) or str(value)=='NULL'

def verify(args,audit):
    project_dir=args.project_dir.resolve();mat=project_dir/'материалы_фото';qdir=mat/'QGIS'
    qgz=qdir/'Кожевенная_точки_для_проверки.qgz';gpkg=qdir/'Кожевенная_точки_для_проверки.gpkg'
    source=args.source_dir.resolve() if args.source_dir else mat/'источники/исходные_слои'
    manifest_path=mat/'photo_manifest.json';context_path=mat/'review_context.json'
    manifest=read_json(manifest_path);context=read_json(context_path)
    immutable_before={'manifest':sha(manifest_path),'context':sha(context_path),'gpkg':sha(gpkg),'qgz':sha(qgz)}
    require(manifest.get('schema_version')==2,'Некорректная схема реестра')
    require(manifest.get('dataset_id')==context.get('dataset_id'),'dataset_id контекста и реестра различаются')
    contexts={p['point_id']:p for p in context['points']}
    require(len(contexts)==len(context['points']) and EXPECTED_SOURCE_IDS<=set(contexts),
            'Контекст должен содержать все 22 исходных K-точки без повторов',sorted(contexts))
    added_ids=set(contexts)-EXPECTED_SOURCE_IDS
    require(all(int(contexts[pid]['site_id']) in {17,18} for pid in added_ids),'Добавленные позиции должны относиться к набережной17 или двору18',sorted(added_ids))
    require(all(contexts[pid].get('source_fid') is None for pid in added_ids),'Добавленной камере присвоен фиктивный исходный FID',sorted(added_ids))
    require({int(p['site_id']) for p in contexts.values()}==EXPECTED_SITES,'Неверный набор пространств Кожевенной')
    for sid in EXPECTED_SITES:
        members=[p for p in contexts.values() if int(p['site_id'])==sid]
        require(len({p['space'] for p in members})==1 and len({p['function'] for p in members})==1,
                'Один site_id разделён на противоречивые названия или типы',sid)
    decisions={d['point_id']:d for d in manifest.get('point_decisions',[])}
    require(not decisions or set(decisions)==set(contexts),'Решения не покрывают все точки контекста')
    excluded_context_ids={pid for pid,ctx in contexts.items() if decisions.get(pid,{}).get('status',ctx.get('default_status','pending'))=='excluded'}
    expected_active_source_ids=EXPECTED_SOURCE_IDS-excluded_context_ids
    allowed_numbers=photo_number_contract(manifest,contexts)
    frames={};pairs={};all_frame_ids=set();expected_photo_files={}
    for frame in manifest['frames']:
        fid=frame['frame_id'];pid=frame['point_id'];ctx=contexts[pid];decision=decisions.get(pid)
        require(fid not in all_frame_ids,'Повторный frame_id',fid);all_frame_ids.add(fid)
        status=decision['status'] if decision else ctx.get('default_status','pending')
        selected_pair=decision.get('selected_pair_id') if decision else ctx.get('default_pair_id')
        active=frame.get('active') is not False and frame.get('role') not in {'rejected','archive','archived'}
        per_photo=manifest.get('review_mode')=='per_photo'
        expected_status=frame.get('review_status','pending') if per_photo else ('confirmed' if selected_pair==frame['pair_id'] else 'rejected') if status=='confirmed' else 'rejected' if status=='excluded' else 'pending'
        require(expected_status in {'confirmed','pending','rejected'},'Неверный индивидуальный статус кадра',fid)
        active=active and (per_photo or (frame.get('review_status')!='rejected' and expected_status!='rejected'))
        if not active:continue
        selected=bool(frame.get('selected_for_analysis')) if per_photo else expected_status=='confirmed'
        require(not selected or expected_status=='confirmed','Выбран неподтверждённый кадр',fid)
        require(frame.get('hfov')==90 and 0<=frame['azimuth']<360,'Неверный угол/азимут кадра',fid)
        require(-180<=frame['longitude']<=180 and -90<=frame['latitude']<=90,'Координаты вне диапазона',fid)
        require(frame.get('review_status')==expected_status and frame.get('selected_for_analysis') is selected,
                'Статус кадра расходится с текущим решением точки',fid)
        require(frame.get('site_id')==ctx['site_id'],'site_id кадра расходится с контекстом',fid)
        require(frame.get('space')==ctx['space'] and frame.get('function')==ctx['function'],
                'Название или тип пространства кадра расходится с контекстом',fid)
        require(frame['file']==Path(frame['file']).name,'Неверный путь к JPG',fid)
        photo=project_dir/'photos'/frame['file']
        require(photo.is_file() and sha(photo)==frame['sha256'],'JPEG отсутствует или изменён',fid)
        with Image.open(photo) as image:require(image.size==(1280,720),'Неверное разрешение кадра',fid)
        require(frame['file'] not in expected_photo_files,'Повторное имя JPEG',fid)
        expected_photo_files[frame['file']]=frame['sha256']
        frames[fid]={**frame,'_expected_status':expected_status,'_expected_selected':int(selected)}
        pairs.setdefault(frame['pair_id'],[]).append(frames[fid])
    require(frames,'Нет активных кадров')
    require(set(p.name for p in (project_dir/'photos').iterdir())==set(expected_photo_files),
            'В photos есть лишние или отсутствующие файлы')
    point_pairs={}
    for pair_id,fs in pairs.items():
        fs.sort(key=lambda f:f['photo_number'])
        pid=fs[0]['point_id'];expected_numbers=allowed_numbers.get(pid,[1,2])
        require([f['photo_number'] for f in fs]==expected_numbers,'Неполный набор без соответствующего явного исключения',pair_id)
        require(pid not in point_pairs,'У точки больше одного активного набора',pid)
        require(all(f['point_id']==pid for f in fs),'Пара объединяет разные точки',pair_id)
        if manifest.get('review_mode')=='per_photo':
            selected_flags={bool(f['_expected_selected']) for f in fs}
            require(len(selected_flags)==1,'В паре расходится selected_for_analysis',pair_id)
            require(not next(iter(selected_flags)) or all(f['_expected_status']=='confirmed' for f in fs),'В анализ выбрана неполностью подтверждённая пара',pair_id)
        point_pairs[pid]=pair_id
    for pid,ctx in contexts.items():
        ids=[point_pairs[pid]] if pid in point_pairs else []
        require(ctx.get('available_pair_ids')==ids and ctx.get('default_pair_id')==(ids[0] if ids else None),
                'Доступные пары контекста расходятся с реестром',pid)
        decision=decisions.get(pid,{});status=decision.get('status',ctx.get('default_status','pending'))
        require(status in {'confirmed','pending','excluded','replace_point','change_direction'},'Неверный статус точки',pid)
        require(ids or status not in {'confirmed','change_direction'},'Подтверждение без фотопары',pid)
    confirmed=sum(len(fs)==2 and all(f['_expected_status']=='confirmed' for f in fs) for fs in pairs.values())
    confirmed_single=sum(len(fs)==1 and all(f['_expected_status']=='confirmed' for f in fs) for fs in pairs.values())
    confirmed_points=confirmed+confirmed_single
    pending_pairs=sum(len(fs)==2 and not all(f['_expected_status']=='confirmed' for f in fs) and not all(f['_expected_status']=='rejected' for f in fs) for fs in pairs.values())
    rejected_pairs=sum(len(fs)==2 and all(f['_expected_status']=='rejected' for f in fs) for fs in pairs.values())
    pending_single=sum(len(fs)==1 and not all(f['_expected_status']=='confirmed' for f in fs) and not all(f['_expected_status']=='rejected' for f in fs) for fs in pairs.values())
    selected=sum(f['_expected_selected'] for f in frames.values())
    require(confirmed==args.expected_confirmed_pairs,'Неожиданное число подтверждённых пар',confirmed)
    require(confirmed_single==args.expected_confirmed_single_frames,'Неожиданное число подтверждённых одиночных кадров',confirmed_single)
    if args.expected_confirmed_points is not None:require(confirmed_points==args.expected_confirmed_points,'Неожиданное число подтверждённых точек',confirmed_points)
    if args.expected_pending_pairs is not None:require(pending_pairs==args.expected_pending_pairs,'Неожиданное число предложенных пар',pending_pairs)
    require(selected==args.expected_selected_frames,'Неожиданное число выбранных кадров',selected)
    audit.update(dataset_id=manifest['dataset_id'],source_point_count=len(EXPECTED_SOURCE_IDS),active_cameras=len(pairs),
                 active_frames=len(frames),active_pairs=sum(len(fs)==2 for fs in pairs.values()),active_single_frames=sum(len(fs)==1 for fs in pairs.values()),
                 confirmed_pairs=confirmed,pending_pairs=pending_pairs,rejected_pairs=rejected_pairs,confirmed_single_frames=confirmed_single,pending_single_frames=pending_single,
                 confirmed_points=confirmed_points,pending_points=pending_pairs+pending_single,
                 selected_frames=selected,excluded_point_ids=sorted(excluded_context_ids),unavailable_point_ids=sorted(set(contexts)-set(point_pairs)-excluded_context_ids),
                 all_photo_sha256_verified=True)

    with sqlite3.connect('file:'+str(gpkg)+'?mode=ro',uri=True) as con:
        require(con.execute('PRAGMA integrity_check').fetchone()[0]=='ok','GPKG integrity_check не пройден')
        require(not con.execute('PRAGMA foreign_key_check').fetchall(),'Нарушены внешние ключи GPKG')
        actual_tables={r[0] for r in con.execute("SELECT table_name FROM gpkg_contents WHERE data_type='features'")}
    require(actual_tables==FEATURE_TABLES,'Неверный набор геометрических слоёв GPKG',sorted(actual_tables))
    project=QgsProject.instance()
    require(project.read(str(qgz)),'Проект QGIS не открылся')
    layers={layer.source().split('layername=')[-1]:layer for layer in project.mapLayers().values()}
    require(set(layers)==FEATURE_TABLES and all(layer.isValid() for layer in layers.values()),
            'Проект QGIS содержит отсутствующий или неверный слой')
    require(all(layer.crs().authid()=='EPSG:32636' for layer in layers.values()),'Неверная CRS одного из слоёв')
    counts={name:layer.featureCount() for name,layer in layers.items()}
    for name,count in {'original_points':len(EXPECTED_SOURCE_IDS),'proposed_cameras':len(pairs),'photo_frames':len(frames),
                       'photo_directions':len(frames),'visibility_100m':len(frames),'territories':len(EXPECTED_SITES)}.items():
        require(counts[name]==count,'Неверное число объектов '+name,{'actual':counts[name],'expected':count})
    with zipfile.ZipFile(qgz) as archive:
        qgs=next(n for n in archive.namelist() if n.endswith('.qgs'))
        xml=ET.fromstring(archive.read(qgs))
    data_sources=[element.text for element in xml.findall('.//projectlayers/maplayer/datasource')]
    require(len(data_sources)==12 and all(s.startswith('./Кожевенная_точки_для_проверки.gpkg|layername=') for s in data_sources),
            'Источники данных проекта не относительные',data_sources)
    for name in ('original_points','camera_shifts','photo_frames'):
        require(not project.layerTreeRoot().findLayer(layers[name].id()).itemVisibilityChecked(),
                'Справочный слой должен быть скрыт по умолчанию',name)
    arrow=layers['photo_directions'].renderer().symbol().symbolLayer(0)
    require(arrow.layerType()=='ArrowLine','QGIS-направления не имеют стрелок')

    metric=QgsCoordinateReferenceSystem('EPSG:32636');wgs=QgsCoordinateReferenceSystem('EPSG:4326')
    to_metric=QgsCoordinateTransform(wgs,metric,project);to_wgs=QgsCoordinateTransform(metric,wgs,project)
    def metric_point(lon,lat):return to_metric.transform(QgsPointXY(lon,lat))
    def require_point(geometry,expected,message):
        require(not geometry.isEmpty() and geometry.type()==0,message+' — отсутствует Point')
        require(geometry.asPoint().distance(expected)<=.0001,message,{'distance_m':geometry.asPoint().distance(expected)})
    source_points=source_layer(source/'Точки съемки_Кожевенная.gpkg','source_points')
    require(source_points.featureCount()==len(EXPECTED_SOURCE_IDS),'В исходном слое не 22 точки')
    originals={f'K{int(f["fid"]):02}':f for f in source_points.getFeatures()}
    require(set(originals)==EXPECTED_SOURCE_IDS,'Неверные исходные FID')
    require({f['point_id'] for f in layers['original_points'].getFeatures()}==EXPECTED_SOURCE_IDS,
            'В справочном слое потеряны или повторены исходные K-точки')
    for feature in layers['original_points'].getFeatures():
        pid=feature['point_id'];original=originals[pid].geometry().asPoint();ctx=contexts[pid]
        check_number(feature['longitude'],original.x(),pid+' исходная долгота')
        check_number(feature['latitude'],original.y(),pid+' исходная широта')
        require_point(feature.geometry(),metric_point(original.x(),original.y()),pid+' исходная геометрия')
        require(int(feature['source_fid'])==int(pid[1:]) and int(feature['site_id'])==int(ctx['site_id']),
                'Неверная привязка исходной точки',pid)
        check_number(ctx.get('original_longitude'),original.x(),pid+' исходная долгота контекста')
        check_number(ctx.get('original_latitude'),original.y(),pid+' исходная широта контекста')
        require(feature['status']==decisions.get(pid,{}).get('status',ctx.get('default_status','reference')),
                'Статус исходной точки расходится с решением',pid)
    cameras={f['point_id']:f for f in layers['proposed_cameras'].getFeatures()}
    require(set(cameras)==set(point_pairs),'Неверные ID камер в QGIS')
    expected_shifts={}
    for pid,feature in cameras.items():
        fs=pairs[point_pairs[pid]];frame=fs[0]
        require_point(feature.geometry(),metric_point(frame['longitude'],frame['latitude']),pid+' геометрия камеры')
        check_number(feature['longitude'],frame['longitude'],pid+' долгота камеры')
        check_number(feature['latitude'],frame['latitude'],pid+' широта камеры')
        require(feature['pair_id']==frame['pair_id'] and int(feature['site_id'])==int(frame['site_id']),
                'Неверная пара/территория камеры',pid)
        require(feature['status']==('confirmed' if all(f['_expected_status']=='confirmed' for f in fs) else 'rejected' if all(f['_expected_status']=='rejected' for f in fs) else 'pending') and int(feature['selected_frames'])==sum(f['_expected_selected'] for f in fs),
                'Статус камеры расходится с реестром',pid)
        has_source=pid in originals
        require(int(feature['has_source_point'])==int(has_source),'Неверный признак исходной пользовательской позиции',pid)
        if has_source:
            original=originals[pid].geometry().asPoint()
            shift=GEOD.inv(original.x(),original.y(),frame['longitude'],frame['latitude'])[2]
            check_number(feature['shift_m'],shift,pid+' расстояние смещения',.006)
            require(int(feature['warn_shift'])==int(shift>20),'Неверный индикатор большого смещения',pid)
            if shift>.001:expected_shifts[pid]=shift
        else:
            require(null_value(feature['shift_m']) and int(feature['warn_shift'])==0,'Добавленная камера получила фиктивное смещение',pid)
        for f in fs:
            if has_source:
                check_number(f.get('original_longitude'),original.x(),f['frame_id']+' исходная долгота кадра')
                check_number(f.get('original_latitude'),original.y(),f['frame_id']+' исходная широта кадра')
            number=f['photo_number'];check_number(feature[f'azimuth_{number}'],f['azimuth'],pid+' азимут')
            require(feature[f'photo_{number}']=='../../photos/'+f['file'],'Неверная относительная ссылка камеры',pid)
            require(feature[f'panorama_{number}']==f['source_url'],'Неверная ссылка на панораму',pid)
        if len(fs)==1:
            require(all(null_value(feature[field]) for field in ('azimuth_2','photo_2','panorama_2')),
                    'Одиночная точка получила фиктивные поля второго кадра',pid)
    shift_features={f['point_id']:f for f in layers['camera_shifts'].getFeatures()}
    require(set(shift_features)==set(expected_shifts) and counts['camera_shifts']==len(expected_shifts),
            'Неверный набор линий смещения')
    for pid,feature in shift_features.items():
        f=pairs[point_pairs[pid]][0];original=originals[pid].geometry().asPoint()
        vertices=list(feature.geometry().vertices())
        require(len(vertices)==2,'Неверная геометрия смещения',pid)
        require(QgsPointXY(vertices[0]).distance(metric_point(original.x(),original.y()))<=.0001 and
                QgsPointXY(vertices[1]).distance(metric_point(f['longitude'],f['latitude']))<=.0001,
                'Линия смещения не соединяет исходную точку с реальной камерой',pid)
        check_number(feature['shift_m'],expected_shifts[pid],pid+' расстояние линии смещения',.006)
        require(feature['status']==cameras[pid]['status'] and feature['pair_id']==f['pair_id'],
                'Неверный статус линии смещения',pid)

    all_record_sets={}
    for layer_name in ('photo_frames','photo_directions','visibility_100m'):
        features={f['frame_id']:f for f in layers[layer_name].getFeatures()}
        require(set(features)==set(frames),'Неверные ID кадров слоя '+layer_name)
        all_record_sets[layer_name]=features
        for fid,feature in features.items():
            f=frames[fid]
            for field,key in [('point_id','point_id'),('pair_id','pair_id'),('panorama','source_url'),('date','pano_date_month')]:
                require(feature[field]==f.get(key,''),'Неверное поле '+layer_name+'/'+field,fid)
            for field,key in [('site_id','site_id'),('photo_no','photo_number'),('azimuth','azimuth'),('hfov','hfov')]:
                check_number(feature[field],f[key],layer_name+'/'+fid+'/'+field)
            require(feature['status']==f['_expected_status'] and int(feature['selected'])==f['_expected_selected'],
                    'Статус или selected расходится с реестром',layer_name+'/'+fid)
            require(feature['photo']=='../../photos/'+f['file'] and (qdir/feature['photo']).resolve().is_file(),
                    'Ссылка на фото не разрешается после переноса',layer_name+'/'+fid)
            cp=metric_point(f['longitude'],f['latitude'])
            if layer_name=='photo_frames':require_point(feature.geometry(),cp,fid+' геометрия кадра')
            elif layer_name=='photo_directions':
                vertices=list(feature.geometry().vertices())
                require(len(vertices)==2,'У стрелки должно быть два конца',fid)
                lon,lat,_=GEOD.fwd(f['longitude'],f['latitude'],f['azimuth'],24)
                endpoint=metric_point(lon,lat)
                require(QgsPointXY(vertices[0]).distance(cp)<=.0001 and QgsPointXY(vertices[1]).distance(endpoint)<=.0001,
                        'Геометрия стрелки расходится с реальным азимутом',fid)

    source_sites=source_layer(source/'Территории для апробации.gpkg','source_sites')
    expected_sites={int(f['fid']):f for f in source_sites.getFeatures() if int(f['fid']) in EXPECTED_SITES}
    actual_sites={int(f['site_id']):f for f in layers['territories'].getFeatures()}
    require(set(expected_sites)==set(actual_sites)==EXPECTED_SITES,'Неверный набор границ пространств')
    boundary_comparison={}
    for sid,feature in actual_sites.items():
        expected=QgsGeometry(expected_sites[sid].geometry());expected.transform(QgsCoordinateTransform(source_sites.crs(),metric,project))
        actual=feature.geometry();require(actual.isGeosValid() and not actual.isEmpty(),'Невалидная граница',sid)
        difference=actual.symDifference(expected).area()
        require(difference<=.001,'Исходная граница неожиданно изменилась',{'site_id':sid,'symmetric_difference_m2':difference})
        require(feature['function']==expected_sites[sid]['Функция'],'Тип пространства расходится с исходником',sid)
        require({p['function'] for p in contexts.values() if int(p['site_id'])==sid}=={feature['function']},
                'Тип пространства контекста расходится с исходником',sid)
        boundary_comparison[sid]={'area_m2':actual.area(),'symmetric_difference_m2':difference,'unchanged':True}
    boundary_warnings=[]
    for pid,feature in cameras.items():
        sid=int(feature['site_id']);inside=actual_sites[sid].geometry().intersects(feature.geometry())
        require(int(feature['inside_site'])==int(inside),'Неверный inside_site',pid)
        if not inside:boundary_warnings.append({'point_id':pid,'site_id':sid,'outside_distance_m':actual_sites[sid].geometry().distance(feature.geometry())})

    invalid=[];max_radius=0.;max_building_overlap=0.
    building_union=QgsGeometry.unaryUnion([f.geometry() for f in layers['buildings'].getFeatures()])
    for fid,feature in all_record_sets['visibility_100m'].items():
        f=frames[fid];geometry=feature.geometry();valid=int(feature['model_valid'])
        check_number(feature['cap_m'],100.,fid+' предел модели')
        if not valid:
            require(geometry.isNull() or geometry.isEmpty(),'Невалидный сектор имеет фиктивную геометрию',fid)
            require(bool(feature['invalid_reason']),'У нерассчитанного сектора нет причины',fid)
            invalid.append({'frame_id':fid,'point_id':f['point_id'],'reason':feature['invalid_reason']})
            continue
        require(valid==1 and not geometry.isNull() and not geometry.isEmpty() and geometry.isGeosValid() and geometry.area()>0,
                'Сектор с model_valid=1 имеет неверную геометрию',fid)
        require(not feature['invalid_reason'],'Валидный сектор имеет invalid_reason',fid)
        cp=QgsGeometry.fromPointXY(metric_point(f['longitude'],f['latitude']))
        require(geometry.distance(cp)<=.001,'Сектор не начинается в координатах камеры',fid)
        for vertex in geometry.vertices():
            point=to_wgs.transform(QgsPointXY(vertex));distance=GEOD.inv(f['longitude'],f['latitude'],point.x(),point.y())[2]
            max_radius=max(max_radius,distance)
            require(distance<=100.1,'Сектор превышает предел 100 м',{'frame_id':fid,'radius_m':distance})
        if not building_union.isEmpty():
            overlap=geometry.intersection(building_union).area();max_building_overlap=max(max_building_overlap,overlap)
            require(overlap<=max(.05,geometry.area()*.0001),'Сектор существенно пересекает препятствие-здание',
                    {'frame_id':fid,'overlap_m2':overlap,'sector_area_m2':geometry.area()})
        for key in ('axis_m','max_ray_m','min_ray_m'):
            require(0<=float(feature[key])<=100.001,'Дальность модели вне допустимого диапазона',{'frame_id':fid,'field':key,'value':feature[key]})

    spatial_audit=read_json(qdir/'spatial_audit.json')
    require(spatial_audit['dataset_id']==manifest['dataset_id'],'spatial_audit относится к другому набору')
    require(spatial_audit['manifest_sha256']==immutable_before['manifest'] and spatial_audit['context_sha256']==immutable_before['context'],
            'Карта построена по предыдущему состоянию реестра')
    require(spatial_audit['active_camera_count']==len(pairs) and spatial_audit['active_frame_count']==len(frames),
            'spatial_audit содержит неверное число камер/кадров')
    require(spatial_audit['valid_sector_count']==len(frames)-len(invalid),'Число валидных секторов в аудите неверно')
    audit_invalid={row['frame_id'] for row in spatial_audit['invalid_sectors']}
    require(audit_invalid=={row['frame_id'] for row in invalid},'Предупреждения нерассчитанных секторов потеряны')
    map_info={};detail_labels=set()
    for item in spatial_audit['maps']:
        png=mat/'карты'/item['file'];svg=png.with_suffix('.svg')
        require(png.is_file() and svg.is_file(),'Не найден PNG/SVG карты',item['file'])
        with Image.open(png) as image:require(image.width>=2000 and image.height>=1400,'Слишком маленькое разрешение карты',item['file'])
        tree=ET.fromstring(svg.read_text())
        texts=[''.join(element.itertext()) for element in tree.iter() if element.tag.endswith('}text')]
        ids={text for text in texts if re.fullmatch(r'K\d{2}',text)}
        if item.get('map_kind')=='territories':
            require(not ids,'На карте только границ появились точки/ID',item['file'])
            require({int(row['site_id']) for row in item.get('site_labels',[])}==EXPECTED_SITES,'Не все территории подписаны на карте без точек',item['file'])
            require(item['camera_count']==0 and item['direction_arrow_count']==0,'Карта границ содержит камеры или стрелки',item['file'])
            for sid in EXPECTED_SITES:
                expected_type=next(p['function'] for p in contexts.values() if int(p['site_id'])==sid)
                require(any(expected_type in value and str(sid) in value for value in texts),'Тип пространства не подписан на карте без точек',sid)
            map_info[item['file']]={'map_kind':'territories','site_labels':item['site_labels'],'editable_text_nodes':len(texts),'camera_labels':[]}
            continue
        expected_pairs={row['pair_id'] for row in item['labels']}
        expected_ids={fs[0]['point_id'] for pair_id,fs in pairs.items() if pair_id in expected_pairs}
        expected_frame_ids={f['frame_id'] for pair_id,fs in pairs.items() if pair_id in expected_pairs for f in fs}
        direction_ids=[element.attrib['id'][len('direction_'):] for element in tree.iter()
                       if element.attrib.get('id','').startswith('direction_')]
        require(ids==expected_ids,'Подписи камер SVG расходятся с фактическим набором карты',{'map':item['file'],'actual':sorted(ids),'expected':sorted(expected_ids)})
        require(set(direction_ids)==expected_frame_ids,'Не для каждого кадра показано направление в SVG',item['file'])
        require(item['direction_arrow_count']==len(expected_frame_ids),'Неверное число стрелок в аудите карты',item['file'])
        require(item['label_collision_count']==0 and all(row['label_overlap_count']==0 for row in item['labels']),
                'Есть пересечения подписей: карту нужно просмотреть и исправить',item['file'])
        if item['detail']:detail_labels.update(ids)
        else:require(ids==set(point_pairs),'Обзорная карта не подписывает все активные камеры')
        map_info[item['file']]={'detail':item['detail'],'camera_labels':sorted(ids),'editable_text_nodes':len(texts),
                               'distinct_frame_direction_symbols':len(set(direction_ids)),
                               'direction_group_elements':len(direction_ids),'label_collision_count':item['label_collision_count']}
    require(set(point_pairs)<=detail_labels,'Не все активные камеры подписаны на крупных планах',sorted(set(point_pairs)-detail_labels))
    require(any(not item['detail'] for item in spatial_audit['maps']),'Нет обзорной карты')
    require(immutable_before=={'manifest':sha(manifest_path),'context':sha(context_path),'gpkg':sha(gpkg),'qgz':sha(qgz)},
            'Readback изменил исходные файлы')
    require(all(sha(project_dir/'photos'/name)==digest for name,digest in expected_photo_files.items()),'Readback изменил JPEG')
    audit.update(passed=True,structural_checks_passed=True,all_source_coordinates_preserved=True,
                 all_actual_camera_coordinates_and_azimuths_preserved=True,
                 layer_feature_counts=counts,spatial_layer_count=12,qgis_project_reopened=True,
                 sqlite_integrity_check='ok',foreign_key_check=[],relative_project_data_sources=True,
                 relative_photo_links_resolve=True,source_and_shift_layers_hidden=True,
                 boundary_comparison=boundary_comparison,boundaries_unchanged=True,
                 camera_boundary_warnings=boundary_warnings,valid_sector_count=len(frames)-len(invalid),
                 invalid_sector_count=len(invalid),invalid_sectors=invalid,
                 all_source_positions_have_photo_sets=expected_active_source_ids<=set(point_pairs),
                 all_source_positions_have_photo_pairs=expected_active_source_ids<=set(point_pairs) and all(len(fs)==2 for fs in pairs.values()),
                 explicit_single_frame_points=sorted(pid for pid in point_pairs if len(pairs[point_pairs[pid]])==1),
                 all_model_sectors_available=not invalid,
                 complete_visibility_model_without_warnings=not invalid and not boundary_warnings and expected_active_source_ids<=set(point_pairs),
                 maximum_vertex_geodesic_radius_m=max_radius,
                 maximum_building_overlap_m2=max_building_overlap,
                 model_hfov_degrees=90,model_cap_m=100,
                 model_limitation='Условная 2D-модель по контурам зданий; реальная глубина фотографий, деревья и высоты не измерены.',
                 maps=map_info,all_active_camera_ids_on_overview_and_details=True,
                 all_frame_direction_symbols_present=True,svg_text_editable=True,
                 inputs_and_photos_unchanged=True,manifest_sha256=immutable_before['manifest'],
                 context_sha256=immutable_before['context'],visual_maps_reviewed=False)
    if invalid or boundary_warnings or not expected_active_source_ids<=set(point_pairs):
        audit['summary']='Структура файлов проверена. Есть пространственные предупреждения: карта видимости не должна считаться полной без их рассмотрения.'
    else:
        audit['summary']='Структура, координаты, статусы, границы, направления и условные сектора проверены. Требуется отдельный визуальный просмотр итоговых PNG.'
    return audit

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-dir',type=Path,required=True)
    parser.add_argument('--source-dir',type=Path)
    parser.add_argument('--expected-confirmed-pairs',type=int,default=0)
    parser.add_argument('--expected-confirmed-single-frames',type=int,default=0)
    parser.add_argument('--expected-confirmed-points',type=int)
    parser.add_argument('--expected-pending-pairs',type=int)
    parser.add_argument('--expected-selected-frames',type=int,default=0)
    args=parser.parse_args();qdir=args.project_dir.resolve()/'материалы_фото/QGIS'
    require(qdir.is_dir(),'Не найдена папка QGIS: сначала выполните build_spatial.py')
    audit={'passed':False,'checked_at_utc':datetime.now(timezone.utc).isoformat(),
           'project_dir':str(args.project_dir.resolve()),'visual_maps_reviewed':False}
    application=QgsApplication([],False);application.initQgis()
    status=0
    try:verify(args,audit)
    except Exception as error:
        status=2;audit.update(passed=False,structural_checks_passed=False,error=str(error),traceback=traceback.format_exc())
    finally:
        (qdir/'actual_spatial_qa.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
        print(json.dumps(audit,ensure_ascii=False,indent=2,allow_nan=False),flush=True)
        QgsProject.instance().clear()
    # QGIS macOS bundle can crash during Python/Qt interpreter finalization.
    os._exit(status)

if __name__=='__main__':main()
