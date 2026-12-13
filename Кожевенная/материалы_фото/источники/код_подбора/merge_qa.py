"""Use only visual reviews whose exact photographed files still match the current rendering."""
from pathlib import Path
import hashlib, json
ROOT=Path(__file__).resolve().parent
read=lambda p:json.loads(p.read_text())
rendered={r['point_id']:r for r in read(ROOT/'rendered.json')}
accepted={}
stale=[]
for name in ['qa_review_metro.json','qa_review_waterfront.json','qa_review_courtyard.json','qa_review_root.json']:
    path=ROOT/name
    if not path.exists():continue
    records=read(path)['point_reviews']
    if isinstance(records,dict):records=[dict(v,point_id=k) for k,v in records.items()]
    for item in records:
        pid=item['point_id']
        if pid not in rendered:continue
        actual={str(f['photo_number']):f['sha256'] for f in rendered[pid]['photos']}
        if actual!=item.get('reviewed_photo_sha256'):
            stale.append({'point_id':pid,'source':name});continue
        item=dict(item)
        item.setdefault('needs_technical_replacement',False)
        item.setdefault('point_review_warning',item.get('quality_warning',''))
        item['review_source']=name
        item['confirmed_by_user']=False
        accepted[pid]=item
unresolved=[pid for pid,v in accepted.items() if any(v.get(k) for k in ['needs_rerender','needs_position_replacement','needs_new_camera','needs_technical_replacement'])]
missing=sorted(set(rendered)-set(accepted))
out={'scope':'visual_preparation_QA_not_user_approval','point_reviews':accepted,'missing_reviews':missing,'unresolved_reviews':unresolved,'stale_reviews_not_used':stale}
(ROOT/'qa_review.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
print('VISUAL_QA',len(accepted),'MISSING',missing,'UNRESOLVED',unresolved)
