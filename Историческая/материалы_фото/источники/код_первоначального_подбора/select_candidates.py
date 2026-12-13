"""Keep original nearest-camera evidence, and separately record compatible replacements."""
from pathlib import Path
from datetime import datetime,timezone
import json,shutil
ROOT=Path(__file__).resolve().parent
read=lambda p:json.loads(p.read_text())
initial=read(ROOT/'matches_initial.json');index=read(ROOT/'candidate_metadata_index.json')
assignment={'H12':'1254373575_626332786_23_1783155094'}
park=read(ROOT/'park_targets_to_fetch.json')
assignment.update(park['recommended_unique_assignment_new_targets'])
if (ROOT/'selected_H30_candidate.json').exists():assignment['H30']=read(ROOT/'selected_H30_candidate.json')['panorama_id']
rows=[];changes=[]
for old in initial:
    pid=old['point_id'];chosen=assignment.get(pid)
    if not chosen or chosen not in index:rows.append(old);continue
    candidate=index[chosen];raw=read(ROOT/candidate['metadata_file']);d=raw['data']['Data']
    row=dict(old,panorama_id=d['panoramaId'],longitude=d['Point']['coordinates'][0],latitude=d['Point']['coordinates'][1],
        metadata_file=candidate['metadata_file'],pano_date_month=datetime.fromtimestamp(d['timestamp'],timezone.utc).strftime('%Y-%m'))
    if pid=='H12':reason='Предложена соседняя летняя панорама2026 вместо ближайшей апрельской2019: исходная точка и фактический сдвиг сохранены.'
    elif pid=='H30':reason='Предложена ближайшая проверенная камера на береговом пешеходном проходе вместо исходного парковочного/подъездного узла; положение и сдвиг показаны отдельно.'
    else:reason='Предложена отдельная летняя камера на внутренней дорожке сада вместо внешнего тротуара или апрельской съёмки2019. Это явная предлагаемая замена исходной позиции; фактический сдвиг указан в карточке.'
    row['selection_note']=reason;row['initial_nearest_panorama_id']=old['panorama_id']
    rows.append(row);changes.append({'point_id':pid,'initial_nearest_panorama_id':old['panorama_id'],'proposed_panorama_id':chosen,'reason':reason})
    # Preserve every superseded full-resolution candidate outside the active photo folder.
    rendered=read(ROOT/'rendered.json') if (ROOT/'rendered.json').exists() else []
    previous=next((r for r in rendered if r['point_id']==pid),None)
    if previous and previous['panorama_id']!=chosen:
        dest=ROOT/'staging/Историческая/архив фотос/до_замены_камер'/pid/previous['panorama_id'];dest.mkdir(parents=True,exist_ok=True)
        for f in previous['photos']:shutil.copy2(ROOT/'staging/Историческая/photos'/f['file'],dest/f['file'])
(ROOT/'matches_selected.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
(ROOT/'camera_selection_changes.json').write_text(json.dumps(changes,ensure_ascii=False,indent=2)+'\n')
print('Selected replacements',len(changes),'of',len(rows),'original points')
