import json,sys,statistics as st
from collections import defaultdict
rows=defaultdict(list)
for f in sys.argv[1:]:
    for l in open(f):
        r=json.loads(l); rows[r['arm']].append(r)
eq=lambda r:r['input']+1.25*r['cache_write']+0.1*r['cache_read']+5*r['output']
print("| Arm | n | Correct | Median s | p90 s | Max s | Median resp | Mean cache write | Mean cache read | Mean output | Median largest ctx | Mean equiv | Median equiv |")
print("|"+"---|"*13)
for a in ['archil','ds','fs','drive']:
    R=rows[a]; n=len(R)
    c=sum(r['outcome'].startswith('correct') for r in R)
    s=sorted(r['seconds_to_commit'] for r in R)
    p90=s[int(round(0.9*(n-1)))]
    m=lambda k:st.mean(r[k] for r in R)
    print(f"| {a} | {n} | {c} | {st.median(s):g} | {p90} | {s[-1]} | {st.median(r['responses'] for r in R):g} | {m('cache_write')/1e3:.0f}k | {m('cache_read')/1e3:.0f}k | {m('output')/1e3:.1f}k | {st.median(r['largest_context'] for r in R)/1e3:.0f}k | {st.mean(map(eq,R))/1e3:.0f}k | {st.median(map(eq,R))/1e3:.0f}k |")
# per-task paired vs ds
ds={r['task_id']:r for r in rows['ds']}; ar={r['task_id']:r for r in rows['archil']}
common=sorted(set(ds)&set(ar))
d=[ar[t]['seconds_to_commit']-ds[t]['seconds_to_commit'] for t in common]
e=[eq(ar[t])-eq(ds[t]) for t in common]
print(f"\npaired archil-ds over {len(common)}: median dt {st.median(d):+g}s, archil faster on {sum(x<0 for x in d)}, median d_equiv {st.median(e)/1e3:+.1f}k, archil cheaper on {sum(x<0 for x in e)}")
by=defaultdict(list)
for r in rows['archil']: by[r['trap']].append(r)
print("archil by trap:", {k:(len(v),sum(x['outcome'].startswith('correct') for x in v)) for k,v in by.items()})
for a in rows: print(a, 'outcomes', sorted(set(r['outcome'] for r in rows[a])))
late=[r for r in rows['archil'] if r['fired_at']>'2026-12-11T11:55']
print('delayed 7 median s', st.median(r['seconds_to_commit'] for r in late), [r['seconds_to_commit'] for r in late])
