"""Apply a gallery export while keeping photos/ limited to approved JPGs."""
from pathlib import Path
import argparse,json,shutil,hashlib,datetime,sys
from photo_selection import read_manifest,verify_photos,validate_manifest,export_points_csv
from review_core import apply_decisions

def apply(project,decisions_path,dry_run=False):
    project=Path(project).resolve();materials=project/'материалы_фото'
    registry_path=materials/'review_registry.json'
    registry=read_manifest(registry_path);decision=json.loads(Path(decisions_path).read_text(encoding='utf-8-sig'))
    updated,report=apply_decisions(registry,decision,project)
    # Verify both approved and pending originals before changing any membership.
    verify_photos(registry['frames'],project)
    rows=[];promotions=[]
    for f in updated['frames']:
        if not f['selected_for_analysis']:continue
        filename=f"Приморская_{f['point_id']}_{f['photo_number']}.jpg"
        rows.append({**f,'file':filename})
        if f['file']!='photos/'+filename:promotions.append((f['file'],'photos/'+filename))
    validate_manifest(dict(schema_version=2,dataset_id='planned',frames=rows))
    report.update(dry_run=dry_run,approved_photo_count=len(rows),promotions=promotions)
    if dry_run:return report
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    archive=project/'архив фотос'/('после_решений_'+stamp);archive.mkdir(parents=True)
    for p in [registry_path,materials/'photo_manifest.json',materials/'points_primorskaya.csv']:
        if p.exists():shutil.copy2(p,archive/p.name)
    chosen={f['file'] for f in rows}
    for p in (project/'photos').iterdir():
        if p.name not in chosen:shutil.move(str(p),str(archive/p.name))
    for src,dest in promotions:
        target=project/dest;target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists():shutil.move(str(target),str(archive/target.name))
        shutil.copy2(project/src,target)
    for f in updated['frames']:
        if f['selected_for_analysis']:
            old=project/f['file'];new=f"photos/Приморская_{f['point_id']}_{f['photo_number']}.jpg"
            if f['file']!=new:
                archived=archive/old.name;shutil.move(str(old),str(archived));f['file']=new
        elif f['review_status']=='rejected' and f['file'].startswith('материалы_фото/на_подтверждение/'):
            old=project/f['file'];archived=archive/old.name
            if old.exists():shutil.move(str(old),str(archived))
            f['file']=str(archived.relative_to(project))
    identity=[{k:f[k] for k in ['frame_id','pair_id','point_id','file','sha256','latitude','longitude','azimuth']} for f in rows]
    dataset=hashlib.sha256(json.dumps(identity,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:16]
    active=dict(schema_version=2,dataset_id=dataset,frames=rows,point_decisions=updated.get('point_decisions',[]),review_exported_at_utc=decision.get('exported_at_utc'))
    verify_photos(rows,project/'photos');validate_manifest(active)
    (materials/'photo_manifest.json').write_text(json.dumps(active,ensure_ascii=False,indent=2))
    registry_path.write_text(json.dumps(updated,ensure_ascii=False,indent=2))
    export_points_csv(active,materials/'points_primorskaya.csv')
    shutil.copy2(decisions_path,archive/'Решения_применены.json')
    report.update(active_dataset_id=dataset,archive=str(archive))
    return report

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--decisions',required=True);p.add_argument('--project-dir',type=Path,default=Path(__file__).resolve().parent);p.add_argument('--dry-run',action='store_true');a=p.parse_args()
    print(json.dumps(apply(a.project_dir,a.decisions,a.dry_run),ensure_ascii=False,indent=2))
