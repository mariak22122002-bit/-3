"""Verify the Kozhevennaya offline gallery without applying actual user decisions.

The JS harness exercises real handlers in a minimal DOM, not a browser renderer.
An optional fixture copies real photographs to a temporary test-only project.
"""
from __future__ import annotations
import argparse
import base64
import copy
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import unquote
from PIL import Image
import build_gallery as gallery
from apply_kozhevennaya_review import validated_update
import photo_selection

JS = r'''
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict');
const html=fs.readFileSync(process.argv[2],'utf8'),payload=html.match(/<script id="review-data" type="application\/json">([\s\S]*?)<\/script>/)[1],source=html.match(/<\/script><script>([\s\S]*?)<\/script>/)[1];
let cards=[],frameStatus=[],frameComment=[],pairConfirm=[],els=new Map(),download,blobText;
class Element{
 constructor(id='',value=''){this.id=id;this.value=value;this.hidden=false;this.disabled=false;this.listeners={};this.dataset={};this.children={};this._html='';this.textContent='';this.classes=new Set();this.classList={toggle:(s,on)=>on?this.classes.add(s):this.classes.delete(s)}}
 addEventListener(n,f){this.listeners[n]=f} async fire(n){return this.listeners[n]?.({target:this,key:'Enter',preventDefault(){}})}
 querySelector(s){return this.children[s]} scrollIntoView(){} click(){this.clicked=true}
 set innerHTML(v){
  this._html=v;
  if(this.id!=='cards')return;
  cards=[];frameStatus=[];frameComment=[];pairConfirm=[];
  for(const m of v.matchAll(/<article class="point ([^"]*)" id="([^"]*)" data-id="([^"]*)" data-site="([^"]*)">([\s\S]*?)<\/article>/g)){
   const e=new Element(m[2]),s=m[5];e.dataset={id:m[3],site:m[4]};e.classes.add(m[1]);
   const status=s.match(/<select class="status"[^>]*>([\s\S]*?)<\/select>/)?.[1]||'';
   e.children['.status']=new Element('',status.match(/<option value="([^"]*)" selected>/)?.[1]||'pending');
   e.children['.comment']=new Element('',s.match(/<textarea class="comment"[^>]*>([\s\S]*?)<\/textarea>/)?.[1]||'');
   cards.push(e);els.set(e.id,e);
   for(const q of s.matchAll(/<select class="frame-status" data-frame="([^"]*)"[^>]*>([\s\S]*?)<\/select>/g)){
    const d=new Element('',q[2].match(/<option value="([^"]*)" selected>/)?.[1]||'pending');d.dataset.frame=q[1];frameStatus.push(d)
   }
   for(const q of s.matchAll(/<textarea class="frame-comment" data-frame="([^"]*)"[^>]*>([\s\S]*?)<\/textarea>/g)){
    const d=new Element('',q[2]);d.dataset.frame=q[1];frameComment.push(d)
   }
   for(const q of s.matchAll(/<button class="pair-confirm secondary" data-point="([^"]*)"/g)){
    const d=new Element();d.dataset.point=q[1];pairConfirm.push(d)
   }
  }
 }
 get innerHTML(){return this._html}
}
for(const id of ['site','status-filter','search','show-all','confirm-visible','export','import','import-file','progress','message','cards','empty','plan','review-data'])els.set(id,new Element(id));
els.get('review-data').textContent=payload;
const stored=new Map(),document={getElementById:id=>els.get(id),querySelectorAll:s=>s==='.point'?cards:s==='.frame-status'?frameStatus:s==='.frame-comment'?frameComment:s==='.pair-confirm'?pairConfirm:[],createElement:()=>download=new Element()};
const ctx=vm.createContext({document,localStorage:{getItem:k=>stored.get(k)||null,setItem:(k,v)=>stored.set(k,v)},URL:{createObjectURL:()=>'',revokeObjectURL(){}},Blob:class{constructor(chunks){blobText=chunks.join('')}},setTimeout:()=>0});
vm.runInContext(source,ctx);const run=s=>vm.runInContext(s,ctx),snapshot=()=>JSON.parse(JSON.stringify(run('makeExport()'))),original=snapshot(),data=JSON.parse(payload);
const point=(out,pid)=>out.points.find(p=>p.point_id===pid),photo=(out,fid)=>out.frames.find(f=>f.frame_id===fid);
const changePoint=async(pid,status)=>{const el=els.get('card-'+pid).children['.status'];el.value=status;await el.fire('change')};
const changeFrame=async(fid,status)=>{const el=frameStatus.find(el=>el.dataset.frame===fid);el.value=status;await el.fire('change')};
(async()=>{
 assert.equal(cards.length,data.points.length);assert.equal(frameStatus.length,data.frames.length);assert.equal(frameComment.length,data.frames.length);
 assert.equal(original.review_mode,'per_photo');assert.equal(original.review_scope,'photos_only');
 assert.equal(run('storageKey').includes(data.dataset_id),true);assert.equal(run('storageKey').includes(data.manifest_fingerprint),true);
 for(const f of data.frames){assert.equal(photo(original,f.frame_id).review_status,f.review_status);assert.equal(photo(original,f.frame_id).user_comment,f.user_comment);assert.equal(photo(original,f.frame_id).selected_for_analysis,f.selected_for_analysis)}
 ctx.testImport=original;assert.equal(Object.keys(run('validateImport(testImport).points')).length,data.points.length);
 const active=data.points.find(p=>!p.no_active_pair&&p.photo_count===2);assert.ok(active,'Need one actual pair for event checks');
 const pid=active.point_id,ids=data.frames.filter(f=>f.point_id===pid).map(f=>f.frame_id);assert.equal(ids.length,2);
 await changePoint(pid,'pending');assert.ok(snapshot().frames.filter(f=>f.point_id===pid).every(f=>f.review_status==='pending'&&!f.selected_for_analysis));
 await changeFrame(ids[0],'confirmed');let out=snapshot();assert.equal(point(out,pid).status,'pending');assert.equal(photo(out,ids[0]).review_status,'confirmed');assert.equal(photo(out,ids[1]).review_status,'pending');assert.ok(out.frames.filter(f=>f.point_id===pid).every(f=>!f.selected_for_analysis));
 const fc=frameComment.find(el=>el.dataset.frame===ids[0]);fc.value='Комментарий только к фото1 & <текст>';await fc.fire('input');assert.equal(photo(snapshot(),ids[0]).user_comment,fc.value);assert.equal(photo(snapshot(),ids[1]).user_comment,photo(original,ids[1]).user_comment);
 await changeFrame(ids[1],'confirmed');out=snapshot();assert.equal(point(out,pid).status,'confirmed');assert.ok(out.frames.filter(f=>f.point_id===pid).every(f=>f.selected_for_analysis));
 await changeFrame(ids[1],'rejected');out=snapshot();assert.equal(point(out,pid).status,'change_direction');assert.equal(photo(out,ids[0]).review_status,'confirmed');assert.equal(photo(out,ids[1]).review_status,'rejected');assert.ok(out.frames.filter(f=>f.point_id===pid).every(f=>!f.selected_for_analysis));
 const pc=els.get('card-'+pid).children['.comment'];pc.value='Общий комментарий к точке';await pc.fire('input');assert.equal(point(snapshot(),pid).comment,pc.value);assert.equal(photo(snapshot(),ids[0]).user_comment,'Комментарий только к фото1 & <текст>');
 await pairConfirm.find(el=>el.dataset.point===pid).fire('click');out=snapshot();assert.equal(point(out,pid).status,'confirmed');assert.ok(out.frames.filter(f=>f.point_id===pid).every(f=>f.selected_for_analysis));assert.equal(photo(out,ids[0]).user_comment,'Комментарий только к фото1 & <текст>');
 await changePoint(pid,'excluded');out=snapshot();assert.ok(out.frames.filter(f=>f.point_id===pid).every(f=>f.review_status==='rejected'&&!f.selected_for_analysis));
 const noPair=data.points.find(p=>p.no_active_pair);if(noPair){const before=point(snapshot(),noPair.point_id);await changePoint(noPair.point_id,'confirmed');assert.deepEqual(point(snapshot(),noPair.point_id),before)}
 const edits=[x=>x.review_mode='pair',x=>x.review_scope='analysis',x=>x.dataset_id='wrong',x=>x.manifest_fingerprint='wrong',x=>x.points.pop(),x=>x.frames.pop(),x=>x.points[0].comment=1,x=>x.frames[0].sha256='0'.repeat(64),x=>x.frames[0].latitude+=.001,x=>x.frames[0].panorama_id='wrong',x=>x.frames[0].user_comment=1,x=>x.frames[0].selected_for_analysis=!x.frames[0].selected_for_analysis];
 if(original.points.length>1)edits.push(x=>x.points[1]=x.points[0]);
 for(const edit of edits){const bad=structuredClone(original);edit(bad);ctx.testImport=bad;assert.throws(()=>run('validateImport(testImport)'))}
 els.get('import-file').files=[{text:async()=>JSON.stringify(original)}];await els.get('import-file').fire('change');assert.deepEqual(snapshot().points,original.points);assert.deepEqual(snapshot().frames,original.frames);assert.ok(els.get('message').textContent.includes('загружены'));
 await changePoint(pid,'pending');await els.get('show-all').fire('click');els.get('search').value=pid;await els.get('search').fire('input');const before=snapshot(),visible=JSON.parse(JSON.stringify(run('visibleUnconfirmed().map(p=>p.point_id)')));assert.ok(visible.includes(pid));
 await els.get('confirm-visible').fire('click');out=snapshot();for(const p of before.points){if(visible.includes(p.point_id)){assert.equal(point(out,p.point_id).status,'confirmed')}else{assert.deepEqual(point(out,p.point_id),p);for(const f of before.frames.filter(f=>f.point_id===p.point_id))assert.deepEqual(photo(out,f.frame_id),f)}}
 const local=JSON.parse([...stored.values()][0]);ctx.testImport=local;assert.equal(Object.keys(run('validateImport(testImport).frames')).length,data.frames.length);
 els.get('import-file').files=[{text:async()=>JSON.stringify(original)}];await els.get('import-file').fire('change');assert.deepEqual(snapshot().points,original.points);assert.deepEqual(snapshot().frames,original.frames);
 await els.get('export').fire('click');assert.equal(download.download,'Решения_Кожевенная.json');assert.deepEqual(JSON.parse(blobText).frames,original.frames);
 fs.writeFileSync(process.argv[3],JSON.stringify(original));
 console.log(JSON.stringify({points:data.points.length,frames:data.frames.length,per_frame_events_passed:true,partial_pair_not_selected:true,pair_button_passed:true,individual_comments_preserved:true,point_comments_separate:true,bulk_only_visible:true,strict_import_validation:true,local_state_dataset_bound:true,original_state_restored:true,export_filename:download.download}));
})().catch(e=>{console.error(e);process.exitCode=1});
'''


def check_actual(html_path, write_audit=True):
    html_path=Path(html_path).resolve()
    text=html_path.read_text()
    data=json.loads(re.search(r'<script id="review-data" type="application/json">(.*?)</script>',text,re.S).group(1))
    source=re.search(r'</script><script>(.*?)</script>',text,re.S).group(1)
    materials=html_path.parent;project=materials.parent
    manifest=gallery.read_json(materials/'photo_manifest.json');context=gallery.read_json(materials/'review_context.json')
    frames,points=gallery.validate_inputs(manifest,context,project/'photos')
    assert data['manifest_fingerprint']==gallery.manifest_fingerprint(manifest,context)
    assert data['dataset_id']==manifest['dataset_id']
    assert data['review_mode']=='per_photo'
    assert 'Историческая' not in text and 'nir3-historic' not in text
    for f in data['frames']:
        href=f['fullres_href'];assert href.startswith('../photos/')
        linked=(materials/unquote(href)).resolve();assert linked.parent==(project/'photos').resolve()
        assert gallery.sha256(linked)==f['sha256']
        assert unquote(href[len('../photos/'):])==f['file']
        with Image.open(io.BytesIO(base64.b64decode(f['preview'].split(',',1)[1]))) as im:assert im.size==(640,360)
    with tempfile.TemporaryDirectory(prefix='kozhevennaya-gallery-smoke-') as tmp:
        tmp=Path(tmp);(tmp/'script.js').write_text(source);(tmp/'harness.cjs').write_text(JS)
        subprocess.run(['node','--check',str(tmp/'script.js')],check=True,capture_output=True,text=True)
        result=subprocess.run(['node',str(tmp/'harness.cjs'),str(html_path),str(tmp/'review.json')],check=True,capture_output=True,text=True)
        review=gallery.read_json(tmp/'review.json');before=copy.deepcopy(manifest)
        updated,report=validated_update(manifest,context,review,project/'photos')
        assert manifest==before
        assert all(f['review_status']==next(x['review_status'] for x in review['frames'] if x['frame_id']==f['frame_id']) for f in updated['frames'])
        photo_selection.validate_manifest(updated)
        active=next(p for p in points if p['photo_count']==2);pid=active['point_id']
        partial=copy.deepcopy(review)
        for p in partial['points']:
            if p['point_id']==pid:p['status']='pending'
        pf=[f for f in partial['frames'] if f['point_id']==pid]
        for i,f in enumerate(pf):
            f['review_status']='confirmed' if i==0 else 'pending';f['selected_for_analysis']=False;f['user_comment']='Только кадр1' if i==0 else 'Только кадр2'
        partial_manifest,partial_report=validated_update(manifest,context,partial,project/'photos')
        photo_selection.validate_manifest(partial_manifest)
        assert all(not f['selected_for_analysis'] for f in partial_manifest['frames'] if f['point_id']==pid)
        assert len({f['user_comment'] for f in partial_manifest['frames'] if f['point_id']==pid})==2
        gallery.validate_inputs(partial_manifest,context,project/'photos')
        for p in partial['points']:
            if p['point_id']==pid:p['status']='confirmed'
        for f in partial['frames']:
            if f['point_id']==pid:f['review_status']='confirmed';f['selected_for_analysis']=True
        approved,_=validated_update(manifest,context,partial,project/'photos')
        gallery.validate_inputs(approved,context,project/'photos');photo_selection.validate_manifest(approved)
        assert sum(f['selected_for_analysis'] for f in approved['frames'] if f['point_id']==pid)==2
        for edit in ('hash','dataset','fingerprint','mode','scope','partial_confirm','selection'):
            bad=copy.deepcopy(review)
            if edit=='hash':bad['frames'][0]['sha256']='0'*64
            elif edit=='dataset':bad['dataset_id']='wrong'
            elif edit=='fingerprint':bad['manifest_fingerprint']='wrong'
            elif edit=='mode':bad['review_mode']='pair'
            elif edit=='scope':bad['review_scope']='analysis'
            elif edit=='selection':bad['frames'][0]['selected_for_analysis']=not bad['frames'][0]['selected_for_analysis']
            else:
                for p in bad['points']:
                    if p['point_id']==pid:p['status']='confirmed'
                for i,f in enumerate(f for f in bad['frames'] if f['point_id']==pid):f['review_status']='pending' if i==0 else 'confirmed';f['selected_for_analysis']=True
            try:validated_update(manifest,context,bad,project/'photos')
            except ValueError:pass
            else:raise AssertionError('Application accepted tampering: '+edit)
    audit={'dataset_id':data['dataset_id'],'manifest_fingerprint':data['manifest_fingerprint'],'html_sha256':gallery.sha256(html_path),
           'points':len(points),'photo_frames':len(frames),'all_photo_hashes_verified':True,'all_previews_640x360':True,
           'all_fullres_relative_links_verified':True,'node_check_passed':True,'dom_event_checks_passed':True,
           'application_validation_passed':True,'partial_pair_preserved_but_not_selected':True,'pair_selection_compatibility_passed':True,
           'actual_decisions_applied':False,'browser_rendering_checked':False,'js_checks':json.loads(result.stdout)}
    if write_audit:(materials/'gallery_smoke_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n')
    return audit


def fixture(source):
    source=Path(source);source_materials=source/'материалы_фото'
    src=gallery.read_json(source_materials/'photo_manifest.json');ctx=gallery.read_json(source_materials/'review_context.json')
    ids=[]
    for f in src['frames']:
        if f['point_id'] not in ids and sum(x['point_id']==f['point_id'] for x in src['frames'])==2:ids.append(f['point_id'])
        if len(ids)==2:break
    assert len(ids)==2
    with tempfile.TemporaryDirectory(prefix='kozhevennaya-gallery-realphoto-fixture-') as temp:
        project=Path(temp);materials=project/'материалы_фото';photos=project/'photos';materials.mkdir();photos.mkdir()
        frames=[];points=[]
        for i,oldpid in enumerate(ids,1):
            pid,pair=f'K{i:02}',f'K{i:02}_R1'
            oldpoint=next(p for p in ctx['points'] if p['point_id']==oldpid)
            point={**oldpoint,'point_id':pid,'site_id':900+i,'space':f'Тестовое пространство {i}','function':'Двор',
                   'available_pair_ids':[pair],'default_pair_id':pair,'default_status':'pending','previous_status':'','previous_comment':'','reason':'Временная программная проверка на копиях реальных фото. Это не кандидаты Кожевенной.'}
            points.append(point)
            for f in src['frames']:
                if f['point_id']!=oldpid:continue
                frame={**f,'point_id':pid,'pair_id':pair,'frame_id':pair+'_'+str(f['photo_number']),'file':pid+'_'+str(f['photo_number'])+'.jpg',
                       'territory':'Кожевенная','space':point['space'],'site_id':point['site_id'],'function':'Двор','review_status':'pending','selected_for_analysis':False,'user_comment':''}
                shutil.copy2(source/'photos'/f['file'],photos/frame['file']);frames.append(frame)
        points.append({'point_id':'K03','site_id':903,'space':'Тест без камеры','function':'Двор','original_latitude':59.93,'original_longitude':30.25,'camera_unavailable':True,'available_pair_ids':[],'default_pair_id':None,'default_status':'pending','reason':'Тест отсутствия камеры.','previous_status':'','previous_comment':''})
        manifest={'schema_version':2,'dataset_id':'kozhevennaya_test_only','review_mode':'per_photo','review_scope':'photos_only','frames':frames}
        context={'dataset_id':manifest['dataset_id'],'points':points}
        for name,obj in [('photo_manifest.json',manifest),('review_context.json',context)]: (materials/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n')
        gallery.build(project)
        return check_actual(materials/gallery.OUTPUT_NAME,write_audit=False)


def main():
    ap=argparse.ArgumentParser(description=__doc__);group=ap.add_mutually_exclusive_group(required=True)
    group.add_argument('--html',type=Path);group.add_argument('--fixture-source',type=Path);args=ap.parse_args()
    report=check_actual(args.html) if args.html else fixture(args.fixture_source)
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
