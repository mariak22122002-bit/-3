"""Carry explicit Kozhevennaya v1 decisions into a new, mixed review dataset.

The 24 confirmed pairs are copied verbatim from the validated review state.
K22 remains excluded in context, without active images. K26 gets a new pending
pair; new K27+ pairs are pending. The CLI creates a NEW project, never edits v1.
No network, model execution, photograph editing, or automatic new approval.
"""
from __future__ import annotations
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

import build_gallery as gallery
from apply_kozhevennaya_review import validated_update
import photo_selection

OLD_IDS={f'K{i:02}' for i in range(1,27)}
CONFIRMED_IDS=OLD_IDS-{'K22','K26'}


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def digest_json(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _pair_point(item):
    if not isinstance(item,dict) or not isinstance(item.get('point'),dict) or not isinstance(item.get('frames'),list):
        raise ValueError('Каждый pairs[] должен содержать point{} и frames[]')
    point=copy.deepcopy(item['point']);frames=copy.deepcopy(item['frames']);pid=point.get('point_id')
    if not isinstance(pid,str) or not re.fullmatch(r'K[0-9]{2,}',pid):
        raise ValueError(f'Неверный идентификатор новой точки: {pid}')
    if len(frames)!=2 or sorted(f.get('photo_number') for f in frames)!=[1,2]:
        raise ValueError(f'{pid}: нужны ровно кадры1 и2')
    if any(f.get('point_id')!=pid for f in frames):raise ValueError(f'{pid}: кадры другой точки')
    pairs={f.get('pair_id') for f in frames}
    if len(pairs)!=1 or not isinstance(next(iter(pairs)),str) or not next(iter(pairs)):
        raise ValueError(f'{pid}: нужен один непустой pair_id')
    for f in frames:
        # These photographs have not been approved, regardless of input defaults.
        f.update(review_status='pending',selected_for_analysis=False,user_comment='')
    return pid,point,frames,next(iter(pairs))


def merge_data(base_manifest,base_context,review,old_photos,new_pairs,*,review_file=None,dataset_id=None):
    """Pure-data merge. Reads old photo hashes for strict v1 export validation.

    Return (manifest,context,report,archive_metadata). New image files are checked
    by prepare_project(), or by gallery.validate_inputs() after caller assembly.
    """
    if not isinstance(new_pairs,dict) or not isinstance(new_pairs.get('pairs'),list):
        raise ValueError('new_pairs JSON должен быть объектом с pairs[]')
    applied,applied_report=validated_update(base_manifest,base_context,review,old_photos)
    old_points={p['point_id']:p for p in base_context['points']}
    decisions={p['point_id']:p for p in review['points']}
    if set(old_points)!=OLD_IDS or set(decisions)!=OLD_IDS:
        raise ValueError('Ожидается исходная подборкаK01–K26, без пропущенных или чужих точек')
    expected={pid:'confirmed' for pid in CONFIRMED_IDS}|{'K22':'excluded','K26':'change_direction'}
    if any(decisions[p]['status']!=s for p,s in expected.items()):
        raise ValueError('Этот перенос рассчитан на24 подтверждённые пары, K22 excluded и K26 change_direction')
    if decisions['K26']['comment']!='нужно развернуть камеру больше на двор':
        raise ValueError('КомментарийK26 отличается от ожидаемого; сначала уточнить новую редакцию решений')
    confirmed_frames=[copy.deepcopy(f) for f in applied['frames'] if f['point_id'] in CONFIRMED_IDS]
    if len(confirmed_frames)!=48 or any(not f['selected_for_analysis'] or f['review_status']!='confirmed' for f in confirmed_frames):
        raise ValueError('Подтверждённое состояние должно содержать ровно48 выбранных кадров')
    additions={}
    for item in new_pairs['pairs']:
        pid,point,frames,pair_id=_pair_point(item)
        if pid in additions:raise ValueError(f'{pid}: новая пара повторяется')
        if pid in OLD_IDS and pid!='K26':raise ValueError(f'{pid}: подтверждённую или исключённую точку заменять нельзя')
        if pid not in OLD_IDS and int(pid[1:])<27:raise ValueError(f'{pid}: дополнительные точки начинаются сK27')
        if pid=='K26':
            if pair_id in {f['pair_id'] for f in base_manifest['frames'] if f['point_id']=='K26'}:
                raise ValueError('K26: изменённая пара должна иметь новый pair_id, напримерK26_R2')
            # Keep the original proposed target and its provenance unmodified.
            for key in ('source_fid','point_origin','original_latitude','original_longitude','site_id','function','space'):
                if key in point and point[key]!=old_points[pid].get(key):
                    raise ValueError(f'K26: нельзя молча изменить исходное поле{key}')
            point={**copy.deepcopy(old_points[pid]),**point}
        else:
            if point.get('source_fid') is not None:
                raise ValueError(f'{pid}: у добавленной точки должен быть source_fid=null')
            point.setdefault('point_origin','assistant_added_waterfront_candidate')
            if not point['point_origin'].startswith('assistant_added'):
                raise ValueError(f'{pid}: нужно явно указать происхождение добавленной точки')
            for key in ('original_latitude','original_longitude','site_id','space','function'):
                if point.get(key) is None:raise ValueError(f'{pid}: отсутствует поле{key}')
        for f in frames:
            for key in ('source_fid','point_origin'):
                if key in f and f[key]!=point.get(key):raise ValueError(f'{pid}: происхождение кадра и контекста различается ({key})')
            for key in ('original_latitude','original_longitude'):
                if key in f and f[key]!=point.get(key):raise ValueError(f'{pid}: исходная позиция кадра и контекста различается ({key})')
            for key in ('site_id','space','function'):
                if f.get(key)!=point.get(key):raise ValueError(f'{pid}: {key} кадра и контекста различается')
        point.update(default_status='pending',available_pair_ids=[pair_id],default_pair_id=pair_id,camera_unavailable=False)
        point['latitude']=frames[0]['latitude'];point['longitude']=frames[0]['longitude']
        point['shift_m']=frames[0].get('shift_m',point.get('shift_m'))
        if pid=='K26':
            history=copy.deepcopy(point.get('review_history',[]))
            history.append({'status':decisions[pid]['status'],'comment':decisions[pid]['comment'],'dataset_id':base_manifest['dataset_id'],'review_sha256':digest_json(review)})
            point.update(previous_status='change_direction',previous_comment=decisions[pid]['comment'],review_history=history)
        else:point.update(previous_status='',previous_comment='')
        additions[pid]=(point,frames,pair_id)
    if 'K26' not in additions:raise ValueError('Нужна новая параK26')
    all_frames=confirmed_frames+sum((v[1] for v in additions.values()),[])
    if len({f['frame_id'] for f in all_frames})!=len(all_frames) or len({f['file'] for f in all_frames})!=len(all_frames):
        raise ValueError('Повторный frame_id или basename файла в обновлённой подборке')
    if len({f['pair_id'] for f in confirmed_frames})!=24:raise ValueError('Неверное число подтверждённых пар')
    points=[];point_decisions=[]
    for pid in sorted(OLD_IDS|set(additions),key=gallery.point_order):
        if pid in CONFIRMED_IDS:
            point=copy.deepcopy(old_points[pid]);point['default_status']='confirmed'
            points.append(point);point_decisions.append(copy.deepcopy(decisions[pid]))
        elif pid=='K22':
            point=copy.deepcopy(old_points[pid]);point.update(default_status='excluded',available_pair_ids=[],default_pair_id=None,camera_unavailable=False,
                   previous_status='excluded',previous_comment=decisions[pid]['comment'],
                   reason='Точка исключена по решению пользователя. Её прежние фото и комментарии сохранены в архиве; активной пары нет.')
            point['review_history']=copy.deepcopy(point.get('review_history',[]))+[copy.deepcopy(decisions[pid])]
            points.append(point);point_decisions.append({'point_id':pid,'selected_pair_id':None,'status':'excluded','comment':decisions[pid]['comment']})
        else:
            point,frames,pair_id=additions[pid];points.append(point)
            point_decisions.append({'point_id':pid,'selected_pair_id':pair_id,'status':'pending','comment':''})
    context=copy.deepcopy(base_context);context['points']=points
    manifest=copy.deepcopy(applied);manifest['frames']=sorted(all_frames,key=lambda f:(gallery.point_order(f['point_id']),f['photo_number']))
    manifest['point_decisions']=point_decisions
    manifest.update(review_mode='per_photo',review_scope='photos_only',prepared_at_utc=datetime.now(timezone.utc).isoformat())
    manifest['point_exceptions']={pid:value for pid,value in manifest.get('point_exceptions',{}).items() if pid in CONFIRMED_IDS}
    manifest['review_history']=copy.deepcopy(manifest.get('review_history',[]))+[{'dataset_id':base_manifest['dataset_id'],'manifest_fingerprint':review['manifest_fingerprint'],
       'review_sha256':digest_json(review),'review_file':str(review_file) if review_file else None,'exported_at_utc':review.get('exported_at_utc'),
       'point_decisions':copy.deepcopy(review['points']),'confirmed_pairs_preserved':24,'excluded_points':['K22'],'replaced_pairs':['K26']}]
    if dataset_id is None:
        dataset_id='kozhevennaya_v2_'+digest_json({'frames':manifest['frames'],'points':points,'decisions':point_decisions,'source_review':digest_json(review)})[:16]
    if not isinstance(dataset_id,str) or not dataset_id or dataset_id==base_manifest['dataset_id']:
        raise ValueError('Обновлённая подборка требует новый непустойdataset_id')
    manifest['dataset_id']=dataset_id;context['dataset_id']=dataset_id
    # This is deliberately stronger than a hash check: approved metadata and reviews stay verbatim.
    new_confirmed={f['frame_id']:f for f in manifest['frames'] if f['point_id'] in CONFIRMED_IDS}
    assert new_confirmed=={f['frame_id']:f for f in confirmed_frames}
    photo_selection.validate_manifest(manifest)
    removed=[copy.deepcopy(f) for f in applied['frames'] if f['point_id'] in {'K22','K26'}]
    archive={'base_manifest':copy.deepcopy(base_manifest),'base_context':copy.deepcopy(base_context),'validated_review':copy.deepcopy(review),
             'applied_v1_manifest':applied,'removed_frames':removed,'applied_v1_report':applied_report}
    report={'dataset_id':dataset_id,'base_dataset_id':base_manifest['dataset_id'],'source_review_sha256':digest_json(review),
      'confirmed_pairs_preserved':24,'confirmed_frames_preserved':48,'confirmed_metadata_preserved_verbatim':True,
      'confirmed_photo_sha256':{f['frame_id']:f['sha256'] for f in confirmed_frames},'points':len(points),'active_frames':len(all_frames),
      'excluded_points_without_active_pair':['K22'],'replaced_pending_points':['K26'],
      'new_pending_points':sorted(set(additions)-{'K26'},key=gallery.point_order),'pending_points':sorted(additions,key=gallery.point_order),
      'removed_frame_ids':[f['frame_id'] for f in removed],'source_review_validated':True,'new_photos_automatically_approved':False,'analysis_started':False}
    return manifest,context,report,archive


def _json(path,value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n')


def _basename(name):
    if not isinstance(name,str) or Path(name).name!=name or '/' in name or '\\' in name:
        raise ValueError('Нужно плоское имя фотографии внутри photos')
    return name


def prepare_project(old_project,review_path,new_pairs_path,candidate_photos,output_project,*,dataset_id=None,copy_source_materials=False):
    old_project=Path(old_project).resolve();review_path=Path(review_path).resolve();output=Path(output_project).resolve()
    candidates=Path(candidate_photos).resolve();old_materials=old_project/'материалы_фото'
    if output.exists():raise ValueError('Папка результата уже существует; укажи новый путь, чтобы не затереть материалы')
    manifest0=gallery.read_json(old_materials/'photo_manifest.json');context0=gallery.read_json(old_materials/'review_context.json')
    review=gallery.read_json(review_path);bundle=gallery.read_json(new_pairs_path)
    manifest,context,report,archive=merge_data(manifest0,context0,review,old_project/'photos',bundle,review_file=review_path,dataset_id=dataset_id)
    # Verify every referenced input before creating final output.
    sources={}
    for f in manifest['frames']:
        name=_basename(f['file']);base=old_project/'photos' if f['point_id'] in CONFIRMED_IDS else candidates
        source=(base/name).resolve()
        if not source.is_relative_to(base.resolve()) or not source.is_file():raise ValueError(f'Нет исходногоJPG: {name}')
        if gallery.sha256(source)!=f['sha256']:raise ValueError(f'{f["frame_id"]}: входнойSHA-256 не совпадает')
        sources[name]=source
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.prepare_kozhevennaya_',dir=output.parent) as temporary:
        stage=Path(temporary)/'project';photos=stage/'photos';materials=stage/'материалы_фото';photos.mkdir(parents=True);materials.mkdir()
        for f in manifest['frames']:shutil.copy2(sources[f['file']],photos/f['file'])
        _json(materials/'photo_manifest.json',manifest);_json(materials/'review_context.json',context)
        if copy_source_materials and (old_materials/'источники').is_dir():shutil.copytree(old_materials/'источники',materials/'источники')
        for pair_item in bundle['pairs']:
            if not pair_item.get('metadata_path'):continue
            metadata_path=Path(pair_item['metadata_path'])
            if not metadata_path.is_absolute():
                alternatives=[Path(new_pairs_path).resolve().parent/metadata_path,Path.cwd()/metadata_path,candidates.parent/metadata_path]
                metadata_path=next((x for x in alternatives if x.is_file()),alternatives[0])
            if not metadata_path.is_file():raise ValueError(f'Нет метаданных новой пары: {metadata_path}')
            raw=gallery.read_json(metadata_path);data=raw.get('data',{}).get('Data')
            if not data:raise ValueError('metadata_path не содержит Data реальной панорамы')
            for frame in pair_item['frames']:
                coords=data['Point']['coordinates']
                if frame.get('panorama_id')!=data['panoramaId'] or abs(frame['longitude']-coords[0])>1e-8 or abs(frame['latitude']-coords[1])>1e-8:
                    raise ValueError(f"{frame['frame_id']}: камера не совпадает с метаданными Data.Point")
                if frame.get('source_image_id') and frame['source_image_id']!=data['Images']['imageId']:
                    raise ValueError(f"{frame['frame_id']}: source_image_id не совпадает с метаданными")
            destinations={frame.get('source_metadata_file') for frame in pair_item['frames']}
            if len(destinations)!=1 or not next(iter(destinations)):
                raise ValueError('Новым кадрам нужно одинаковое относительное source_metadata_file')
            rel=Path(next(iter(destinations)))
            if rel.is_absolute() or '..' in rel.parts:raise ValueError('Недопустимый source_metadata_file')
            destination=materials/rel;destination.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(metadata_path,destination)
        for item in bundle.get('source_files',[]):
            rel=Path(item['relative_path'])
            if rel.is_absolute() or '..' in rel.parts:raise ValueError('Недопустимый relative_path вsource_files')
            destination=materials/rel;destination.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(item['source'],destination)
        for name in ['build_gallery.py','apply_kozhevennaya_review.py','photo_selection.py','smoke_review.py','transfer_review.py']:
            shutil.copy2(Path(__file__).parent/name,materials/name)
        archive_dir=stage/'архив фотос'/'до_замечаний_v1';archive_photos=archive_dir/'photos';archive_photos.mkdir(parents=True)
        for key in ['base_manifest','base_context','validated_review','applied_v1_manifest','removed_frames','applied_v1_report']:_json(archive_dir/(key+'.json'),archive[key])
        shutil.copy2(review_path,archive_dir/'Решения_Кожевенная_пользователь.json')
        for f in archive['removed_frames']:shutil.copy2(old_project/'photos'/f['file'],archive_photos/f['file'])
        gallery.validate_inputs(manifest,context,photos);photo_selection.verify_photos(manifest['frames'],photos)
        report.update(all_input_jpg_hashes_verified=True,excluded_and_replaced_photos_archived=4,
                      manifest_fingerprint=gallery.manifest_fingerprint(manifest,context),output_project=str(output))
        _json(materials/'review_transfer_audit.json',report)
        gallery_audit=gallery.build(stage)
        gallery_audit['output']=str(output/'материалы_фото'/gallery.OUTPUT_NAME)
        _json(materials/'gallery_build_audit.json',gallery_audit)
        os.replace(stage,output)
    return report


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for flag in ['old-project','review','new-pairs','candidate-photos','output-project']:ap.add_argument('--'+flag,required=True,type=Path)
    ap.add_argument('--dataset-id');ap.add_argument('--copy-source-materials',action='store_true');args=ap.parse_args()
    result=prepare_project(args.old_project,args.review,args.new_pairs,args.candidate_photos,args.output_project,dataset_id=args.dataset_id,copy_source_materials=args.copy_source_materials)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
