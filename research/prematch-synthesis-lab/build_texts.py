#!/usr/bin/env python3
import json, os, subprocess, sys, time
WIDGETS=os.path.expanduser('~/.config/omalauncher/widgets')
SCRIPT=os.path.join(WIDGETS,'prematch-synthesis.py')
OUT=os.path.expanduser('~/.cache/prematch-synthesis.json')
IDS=[
 'fra.1:401876405','fra.1:401876407','fra.1:401876406',
 'eng.1:401878758','eng.1:401878760','eng.1:401878757',
 'ger.1:401884740','ger.1:401884745','ita.1:401874810','esp.1:401882808',
]
def load():
    try: return json.load(open(OUT))
    except Exception: return {}
def ensure(mid):
    for attempt in range(4):
        subprocess.run([sys.executable, SCRIPT, 'ensure', mid, '--draft', '--force', '--no-lock'], capture_output=True)
        for _ in range(60):
            time.sleep(0.5)
            e=load().get(mid)
            if e and e.get('status')=='ok' and (e.get('text') or ''):
                return e
        time.sleep(1)
    return None
texts={}
for i,mid in enumerate(IDS,1):
    cur=load().get(mid)
    if cur and cur.get('status')=='ok' and (cur.get('text') or ''):
        print('cached',i,mid,flush=True); e=cur
    else:
        print('generating',i,mid,flush=True); e=ensure(mid)
    if e:
        texts[mid]={'id':mid,'teams':e.get('teams'),'text':e.get('text'),'words':e.get('words'),'source':e.get('source'),'model':e.get('model'),'final':e.get('final'),'confidence':e.get('confidence'),'volatility':e.get('volatility'),'storylines':e.get('storylines'),'tensions':e.get('tensions'),'drivers':e.get('drivers'),'shapes':e.get('shapes')}
        print('  ok',e.get('words'),'words',flush=True)
    else:
        print('  FAILED',flush=True)
json.dump(texts,open(os.path.join(os.path.dirname(__file__),'texts','initial.json'),'w'),ensure_ascii=False,indent=1)
print('saved',len(texts))
