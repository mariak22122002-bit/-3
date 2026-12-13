"""Read-only gallery/import/application smoke, with an optional synthetic fixture.

python3 smoke_review.py --html /project/материалы_фото/Подтверждение_Намыв_новый_бульвар.html
python3 smoke_review.py --synthetic
No review is applied to a project; only an audit report is written beside HTML.
"""
from __future__ import annotations
import argparse
import base64
import copy
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import unquote

from PIL import Image
import build_gallery as gallery
from apply_namyv_review import validated_update

JS = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const html=fs.readFileSync(process.argv[2],'utf8'),payload=html.match(/<script id="review-data" type="application\/json">([\s\S]*?)<\/script>/)[1],source=html.match(/<\/script><script>([\s\S]*?)<\/script>/)[1];
class Element{
 constructor(id='',value=''){this.id=id;this.value=value;this.hidden=false;this.disabled=false;this.listeners={};this.dataset={};this.children={};this._html='';this.textContent='';this.classes=new Set();this.classList={toggle:(s,on)=>on?this.classes.add(s):this.classes.delete(s)}}
 addEventListener(n,f){this.listeners[n]=f}
 async fire(n){return this.listeners[n]?.({target:this,key:'Enter',preventDefault(){}})}
 querySelector(s){return this.children[s]}
 scrollIntoView(){}
 click(){this.clicked=true}
 set innerHTML(v){this._html=v;if(this.id==='cards'){cards=[];for(const m of v.matchAll(/<article class="point ([^"]*)" id="([^"]*)" data-id="([^"]*)" data-site="([^"]*)">([\s\S]*?)<\/article>/g)){const e=new Element(m[2]);e.dataset={id:m[3],site:m[4]};e.classes.add(m[1]);e.children['.status']=new Element('',m[5].match(/<option value="([^"]*)" selected>/)?.[1]||'');e.children['.comment']=new Element('',m[5].match(/<textarea[^>]*>([\s\S]*?)<\/textarea>/)?.[1]||'');cards.push(e);els.set(e.id,e)}}}
 get innerHTML(){return this._html}
}
let cards=[],els=new Map(),download;
for(const id of ['site','status-filter','search','show-all','confirm-visible','export','import','import-file','progress','message','cards','empty','plan','review-data'])els.set(id,new Element(id));
els.get('status-filter').value='needs';els.get('review-data').textContent=payload;
const stored=new Map(),document={getElementById:id=>els.get(id),querySelectorAll:s=>s==='.point'?cards:[],createElement:()=>download=new Element()};
const ctx=vm.createContext({document,localStorage:{getItem:k=>stored.get(k)||null,setItem:(k,v)=>stored.set(k,v)},URL:{createObjectURL:()=>'',revokeObjectURL(){}},Blob:class{},setTimeout:()=>0});
vm.runInContext(source,ctx);const run=s=>vm.runInContext(s,ctx),snapshot=()=>JSON.parse(JSON.stringify(run('makeExport()'))),original=snapshot(),data=JSON.parse(payload);
(async()=>{
 assert.equal(cards.length,data.points.length);
 for(const p of data.points){const d=original.points.find(d=>d.point_id===p.point_id);assert.equal(d.status,p.default_status);assert.equal(typeof d.comment,'string');assert.equal(d.selected_pair_id,p.initial_selected_pair_id);const card=run(`cardHtml(pointById.get(${JSON.stringify(p.point_id)}))`);if(p.no_active_pair){assert.ok(!card.includes('<img'));assert.ok(card.includes('value="confirmed" disabled'))}if(p.previous_comment)assert.ok(card.includes('Прежний комментарий:'));}
 const confirmedCount=data.points.filter(p=>p.default_status==='confirmed').length,selectedCount=data.frames.filter(f=>{const p=data.points.find(p=>p.point_id===f.point_id);return p.default_status==='confirmed'&&p.initial_selected_pair_id===f.pair_id}).length;
 assert.equal(original.points.filter(p=>p.status==='confirmed').length,confirmedCount);
 assert.equal(original.frames.filter(f=>f.selected_for_analysis).length,selectedCount);
 const initialSite=els.get('site').value,initialFilter=els.get('status-filter').value;
 assert.equal(cards.filter(c=>!c.hidden).length,data.points.filter(p=>(!initialSite||String(p.site_id)===initialSite)&&(initialFilter==='all'||(initialFilter==='needs'?!['confirmed','excluded'].includes(p.default_status):p.default_status===initialFilter))).length);
 ctx.testImport=original;assert.equal(Object.keys(run('validateImport(testImport,true)')).length,data.points.length);
 const noPair=data.points.find(p=>p.no_active_pair),pending=data.points.find(p=>p.default_status==='pending'&&!p.no_active_pair);
 const edits=[x=>x.dataset_id='other',x=>x.manifest_fingerprint='bad',x=>x.points.pop(),x=>x.points[1]=x.points[0],x=>x.points[0].selected_pair_id='alien',x=>x.points[0].comment=2,x=>x.points[0].status='auto',x=>x.frames[0].sha256='0'.repeat(64),x=>x.frames[0].latitude+=.001,x=>delete x.frames];
 if(noPair)edits.push(x=>x.points.find(p=>p.point_id===noPair.point_id).status='confirmed');
 for(const edit of edits){const bad=structuredClone(original);edit(bad);ctx.testImport=bad;assert.throws(()=>run('validateImport(testImport,true)'))}
 if(noPair){const status=els.get('card-'+noPair.point_id).children['.status'];status.value='confirmed';await status.fire('change');assert.equal(snapshot().points.find(p=>p.point_id===noPair.point_id).status,noPair.default_status)}
 const active=data.points.filter(p=>!p.no_active_pair&&p.available_pair_ids.length===1&&p.default_status!=='excluded');
 assert.ok(active.length,'Need at least one active pair');
 const bulkTarget=pending||active[0];
 // Exercise the same event handlers for a fully confirmed dataset, in this VM only.
 if(!pending){
  assert.equal(run('visibleUnconfirmed().length'),0);assert.equal(els.get('confirm-visible').disabled,true);
  for(const p of active.slice(0,2)){const status=els.get('card-'+p.point_id).children['.status'];status.value='pending';await status.fire('change');assert.equal(snapshot().points.find(d=>d.point_id===p.point_id).status,'pending');assert.ok(snapshot().frames.filter(f=>f.point_id===p.point_id).every(f=>!f.selected_for_analysis&&f.review_status==='pending'));}
 }
 await els.get('show-all').fire('click');els.get('search').value=bulkTarget.point_id;await els.get('search').fire('input');
 const visible=JSON.parse(JSON.stringify(run('visibleUnconfirmed().map(p=>p.point_id)'))),beforeBulk=snapshot();assert.ok(visible.includes(bulkTarget.point_id));
 await els.get('confirm-visible').fire('click');let out=snapshot();
 for(const d of beforeBulk.points){const actual=out.points.find(p=>p.point_id===d.point_id);if(visible.includes(d.point_id)){assert.equal(actual.status,'confirmed');assert.equal(actual.selected_pair_id,data.points.find(p=>p.point_id===d.point_id).default_pair_id);assert.equal(actual.comment,d.comment)}else assert.deepEqual(actual,d);}
 const comment=els.get('card-'+bulkTarget.point_id).children['.comment'];comment.value='Новый комментарий';await comment.fire('input');assert.equal(snapshot().points.find(p=>p.point_id===bulkTarget.point_id).comment,'Новый комментарий');
 const local=JSON.parse([...stored.values()][0]);ctx.testImport=local;assert.equal(Object.keys(run('validateImport(testImport)')).length,data.points.length);
 els.get('import-file').files=[{text:async()=>JSON.stringify(original)}];await els.get('import-file').fire('change');assert.deepEqual(snapshot().points,original.points);assert.deepEqual(snapshot().frames,original.frames);assert.ok(els.get('message').textContent.includes('загружены'));
 await els.get('export').fire('click');assert.equal(download.download,'Решения_Намыв_финальные.json');
 fs.writeFileSync(process.argv[3],JSON.stringify(original));
 console.log(JSON.stringify({points:data.points.length,frames:original.frames.length,preserved_confirmed:confirmedCount,initial_selected_frames:selectedCount,all_confirmed_scenario_exercised:!pending,bulk_only_visible:true,history_and_new_comments_separate:true,import_metadata_validation:true,original_state_restored_after_vm_edits:true,export_filename:download.download}));
})().catch(e=>{console.error(e);process.exitCode=1});
'''


def check_actual(html_path):
    html_path = Path(html_path).resolve()
    text = html_path.read_text()
    data = json.loads(re.search(r'<script id="review-data" type="application/json">(.*?)</script>', text, re.S).group(1))
    source = re.search(r'</script><script>(.*?)</script>', text, re.S).group(1)
    project = html_path.parent.parent
    manifest = gallery.read_json(html_path.parent/'photo_manifest.json')
    context = gallery.read_json(html_path.parent/'review_context.json')
    frames, points = gallery.validate_inputs(manifest, context, project/'photos')
    assert data['manifest_fingerprint'] == gallery.manifest_fingerprint(manifest, context)
    assert data['dataset_id'] == manifest['dataset_id']
    assert {p['point_id']:p['default_status'] for p in data['points']} == {p['point_id']:p['default_status'] for p in points}
    expected_confirmed={p['point_id'] for p in points if p['default_status']=='confirmed'}
    expected_selected={f['frame_id'] for f in frames if f['point_id'] in expected_confirmed and f['pair_id']==next(p['initial_selected_pair_id'] for p in points if p['point_id']==f['point_id'])}
    assert all(not p['available_pair_ids'] for p in points if p['no_active_pair'])
    for f in data['frames']:
        href=f['fullres_href'];assert href.startswith('../photos/')
        assert unquote(href[len('../photos/'):]) == f['file']
        linked=(html_path.parent/unquote(href)).resolve();assert linked.parent == (project/'photos').resolve()
        assert gallery.sha256(linked)==f['sha256']
        with Image.open(io.BytesIO(base64.b64decode(f['preview'].split(',',1)[1]))) as preview:
            assert preview.size==(640,360)
    with tempfile.TemporaryDirectory(prefix='namyv-review-smoke-') as tmp:
        tmp=Path(tmp);(tmp/'script.js').write_text(source);(tmp/'harness.cjs').write_text(JS)
        subprocess.run(['node','--check',str(tmp/'script.js')],check=True,capture_output=True,text=True)
        result=subprocess.run(['node',str(tmp/'harness.cjs'),str(html_path),str(tmp/'review.json')],check=True,capture_output=True,text=True)
        review=gallery.read_json(tmp/'review.json')
        before=copy.deepcopy(manifest)
        updated, report=validated_update(manifest,context,review,project/'photos')
        assert manifest==before and report['selected_frames']==len(expected_selected) and report['confirmed_pairs']==len(expected_confirmed)
        assert all(f['selected_for_analysis']==(f['frame_id'] in expected_selected) for f in updated['frames'])
        # A new export must preserve every current decision and its comment.
        if manifest.get('point_decisions'):
            assert {d['point_id']:d for d in review['points']} == {d['point_id']:d for d in manifest['point_decisions']}
        # A rebuild must use newly applied decisions even when context defaults are older.
        proposed=next((p for p in points if p['default_status']=='pending' and p['available_pair_ids']),None)
        target=proposed or next(p for p in points if p['default_status']=='confirmed' and p['available_pair_ids'])
        later_status='confirmed' if proposed else 'pending'
        later_review=copy.deepcopy(review)
        for d in later_review['points']:
            if d['point_id']==target['point_id']:
                d['status']=later_status;d['selected_pair_id']=target['default_pair_id']
        for f in later_review['frames']:
            if f['point_id']==target['point_id']:
                f['review_status']=later_status;f['selected_for_analysis']=later_status=='confirmed'
        later_manifest,_=validated_update(manifest,context,later_review,project/'photos')
        _,later_points=gallery.validate_inputs(later_manifest,context,project/'photos')
        assert next(p for p in later_points if p['point_id']==target['point_id'])['default_status']==later_status
        assert sum(p['default_status']=='confirmed' for p in later_points)==len(expected_confirmed)+(1 if proposed else -1)
        for edit in ('hash','pair','dataset','fingerprint'):
            bad=copy.deepcopy(review)
            if edit=='hash':bad['frames'][0]['sha256']='0'*64
            elif edit=='pair':bad['points'][0]['selected_pair_id']='unknown'
            elif edit=='dataset':bad['dataset_id']='wrong'
            else:bad['manifest_fingerprint']='wrong'
            try:validated_update(manifest,context,bad,project/'photos')
            except ValueError:pass
            else:raise AssertionError('Application accepted tampering: '+edit)
    audit={'dataset_id':data['dataset_id'],'manifest_fingerprint':data['manifest_fingerprint'],
           'html_sha256':gallery.sha256(html_path),'points':len(points),'photo_frames':len(frames),'pairs':len(frames)//2,
           'preserved_confirmed_points':sorted(expected_confirmed,key=gallery.point_order),
           'default_status_counts':{s:sum(p['default_status']==s for p in points) for s in sorted(gallery.POINT_STATUSES)},
           'all_fullres_relative_links_verified':True,'all_photo_hashes_verified':True,
           'all_embedded_previews_640x360':True,'node_check_passed':True,'dom_state_event_smoke_passed':True,
           'application_validation_passed':True,'rebuild_preserves_applied_decisions':True,'browser_rendering_checked':False,'actual_decisions_applied':False,
           'js_checks':json.loads(result.stdout)}
    (html_path.parent/'gallery_smoke_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(audit,ensure_ascii=False,indent=2))
    return audit


def synthetic():
    with tempfile.TemporaryDirectory(prefix='namyv-dynamic-fixture-') as tmp:
        project=Path(tmp);photos=project/'photos';materials=project/'материалы_фото'
        photos.mkdir();materials.mkdir()
        frames=[];points=[]
        for i in range(1,22):
            pid=f'N{i:02}';excluded=i in {5,6,7,8};missing=excluded or i==20
            confirmed=i in {1,2,3,4,9,11};pair=None if missing else f'{pid}_R{2 if i in {10,12,13,14} else 1}'
            p={'point_id':pid,'site_id':12,'space':'Пешеходная набережная','function':'Набережная','original_latitude':59.9+i*.0001,'original_longitude':30.2,'camera_unavailable':missing,'available_pair_ids':[] if missing else [pair],'default_pair_id':pair,'default_status':'confirmed' if confirmed else 'excluded' if excluded else 'pending','previous_status':'confirmed' if confirmed else 'excluded' if excluded else 'replace_point' if i<15 else '', 'previous_comment':'Прежний комментарий <script>' if excluded else '', 'reason':'Проверка отсутствия камеры' if missing else 'Пешеходная камера'}
            points.append(p)
            if missing:continue
            for n in (1,2):
                name=f'Намыв_{pid}_R2_{n}.jpg';Image.new('RGB',(1280,720),(i*7%255,60,n*70)).save(photos/name)
                frames.append({'frame_id':f'{pair}_{n}','point_id':pid,'pair_id':pair,'photo_number':n,'file':name,'sha256':gallery.sha256(photos/name),'latitude':p['original_latitude'],'longitude':30.2,'azimuth':n*90,'hfov':90,'space':p['space'],'function':p['function'],'territory':'Намыв','site_id':12,'panorama_id':f'pano_{pid}','pano_date_month':'2026-07','source_url':'https://yandex.ru/maps/?panorama[id]=fixture','review_status':'pending','selected_for_analysis':False,'user_comment':''})
        manifest={'schema_version':2,'dataset_id':'synthetic_dynamic_review','frames':frames}
        context={'dataset_id':manifest['dataset_id'],'points':points}
        (materials/'photo_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False))
        (materials/'review_context.json').write_text(json.dumps(context,ensure_ascii=False))
        gallery.build(project);check_actual(materials/gallery.OUTPUT_NAME)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--html',type=Path);group.add_argument('--synthetic',action='store_true')
    args=parser.parse_args()
    if args.synthetic:synthetic()
    else:check_actual(args.html)
