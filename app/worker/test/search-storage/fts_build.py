import os, sqlite3, sys, time
# fts_build.py STORE OUT.db : contentless trigram FTS5 over STORE/text/**.txt, plus a path table
store, out = sys.argv[1], sys.argv[2]
t = time.time()
if os.path.exists(out): os.remove(out)
db = sqlite3.connect(out)
db.execute("PRAGMA page_size=4096"); db.execute("PRAGMA journal_mode=OFF"); db.execute("PRAGMA synchronous=OFF")
db.execute("CREATE TABLE files(id INTEGER PRIMARY KEY, path TEXT)")
db.execute("CREATE VIRTUAL TABLE t USING fts5(body, tokenize='trigram', content='', detail='none')")
base = os.path.join(store, "text"); i = 0
with db:
    for d, _, fs in os.walk(base):
        for f in sorted(fs):
            if not f.endswith(".txt"): continue
            i += 1; p = os.path.relpath(os.path.join(d, f), base)
            db.execute("INSERT INTO files VALUES(?,?)", (i, p))
            db.execute("INSERT INTO t(rowid, body) VALUES(?,?)", (i, open(os.path.join(d, f), encoding="utf-8", errors="replace").read()))
db.execute("INSERT INTO t(t) VALUES('optimize')"); db.commit(); db.execute("VACUUM"); db.close()
print(f"fts rows {i} bytes {os.path.getsize(out)} secs {time.time() - t:.1f} sqlite {sqlite3.sqlite_version}")
