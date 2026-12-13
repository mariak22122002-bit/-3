"""Resume only after the recorded service cooldown; acquire original and explicit extra targets."""
from pathlib import Path
import json, sys, runpy
import fetch_metadata
ROOT = Path(__file__).resolve().parent
cooldown = json.loads((ROOT/'rate_limit_cooldown.json').read_text())
sys.argv = ['fetch_metadata.py', '--resume-after-utc', cooldown['resume_after_utc']]
fetch_metadata.main()
sys.argv = ['fetch_candidates.py', str(ROOT/'additional_targets.json')]
runpy.run_path(str(ROOT/'fetch_candidates.py'), run_name='__main__')
