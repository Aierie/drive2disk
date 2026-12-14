import json, subprocess, sys, time, re
# pack_query.py STORE TERM : the shipped search (drive2disk.py search) as a subprocess; time and hit count
store, term = sys.argv[1], sys.argv[2]
t = time.perf_counter()
p = subprocess.run(["python3", "-I", f"{store}/drive2disk.py", "--root", store, "search", term], capture_output=True, text=True)
s = time.perf_counter() - t
m = re.search(r"(\d+) files? match", p.stdout) or re.search(r"^(\d+) file", p.stdout, re.M)
print(json.dumps({"term": term, "rc": p.returncode, "hits": int(m.group(1)) if m else None, "total_s": round(s, 4), "head": p.stdout[:160]}))
