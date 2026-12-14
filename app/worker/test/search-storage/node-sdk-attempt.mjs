import * as archil from "disk";
import { getDatabase } from "@archildata/sqlite";
const [diskId, ...paths] = process.argv.slice(2);
const disk = await archil.getDisk(diskId);
const terms = ["quasarbloom", "quillfeather", "INV-77", "zzabsent"];
const out = [];
for (let rep = 0; rep < 3; rep++) for (const p of paths) {
  const db = await getDatabase(disk, p, { timeoutMs: 20000 });
  for (const term of terms) {
    const tg = [...new Set([...Array(term.length - 2).keys()].map((i) => term.slice(i, i + 3)))].sort();
    const q = tg.map((g) => '"' + g.replaceAll('"', '""') + '"').join(" AND ");
    const t = performance.now();
    let rows, err;
    try { rows = await db.read`SELECT count(*) AS n FROM t WHERE t MATCH ${q}`.get(); } catch (e) { err = String(e).slice(0, 200); }
    out.push({ rep, db: p, term, wall_s: +((performance.now() - t) / 1000).toFixed(4), candidates: rows?.n, err });
    console.log(JSON.stringify(out.at(-1)));
  }
}
