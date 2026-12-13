"""Fetch explicitly listed additional cameras at the same conservative rate."""
from pathlib import Path
import json,time,sys
import fetch_metadata as fetcher
ROOT=Path(__file__).resolve().parent
targets=json.loads(Path(sys.argv[1]).read_text())
if isinstance(targets,dict):targets=targets.get('targets',targets.get('candidates',[]))
fetcher.last_request=time.monotonic()  # Also respect the gap from a preceding acquisition process.
out=ROOT/'candidate_metadata_index.json'
done=json.loads(out.read_text()) if out.exists() else {}
for target in targets:
    pid=target.get('panorama_id',target.get('oid'))
    raw=fetcher.fetch('candidate_'+pid,pid=pid)
    d=raw.get('data',{}).get('Data')
    assert d and d['panoramaId']==pid
    done[pid]={**target,'panorama_id':pid,'longitude':d['Point']['coordinates'][0],'latitude':d['Point']['coordinates'][1],
        'metadata_file':'network/metadata/'+pid+'.json'}
    out.write_text(json.dumps(done,ensure_ascii=False,indent=2)+'\n')
    print('CANDIDATE',pid,'for',target.get('point_ids',target.get('point_id')),d['Point']['coordinates'][:2],flush=True)
