/**
 * Model test: what the reader tells a person (test/tear/reader_host.py runs the real connect.py and drive2disk-cli.py
 * on one machine, against a stand-in service at the HTTP boundary and stand-in mounts). The admin Ends the machine,
 * deletes the space or revokes the token; Archil catches up later (reconcile); the guard checks; the person pastes
 * the command again or runs `sudo drive2disk reconnect`. After every step, `drive2disk status` and ~/drive are read.
 *
 * The question: is every statement shown to the person true at that moment? Each rule is an implication from a
 * statement to facts the stand-in service and the filesystem hold (never the expected wording):
 *   status-ended-true        "ACCESS ENDED" only when the token is revoked or the machine's session is over
 *   status-usable-true       a folder listed as working is granted, held by this session, mounted and readable
 *   status-removed-true      "removed by the admin" only for a folder the token no longer has
 *   status-folder-ended-true "this machine's access to it was ended" only when this session does not hold it
 *   status-exit-true         exit 0 only when some folder works; "No folder is available" only when none does
 *   notice-not-stale         no ACCESS-ENDED.txt on a machine whose every folder works (finding 3)
 *   cut-is-lasting           a space replaced by a notice is one this machine may no longer write
 *   guard-cuts               after a guard check, no writable space is still mounted that this session may not write
 *
 * Root only (the reader writes in a home owned by nobody, as the person).
 *   npx tear test test/tear/reader.tear.ts --runs 300
 *   TEAR_BUG=keep-notice npx tear test test/tear/reader.tear.ts --runs 300     (a planted bug: must fail)
 */
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { createInterface } from "node:readline";
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";

type Op = "paste" | "reconnect" | "end" | "rmspace" | "revoke" | "reconcile" | "guard";
type Act = { op: Op };
interface Run { code: number; out: string[] }
interface Truth {
  revoked: boolean; granted: string[]; session: string | null; holds: string[]; usable: string[];
  state_folders: string[]; cut: string[]; writable_unjustified: string[];
}
interface Snap { status: Run; drive: Record<string, string>; truth: Truth; error?: string }

class Machine {
  private p: ChildProcessWithoutNullStreams;
  private waiting: ((v: any) => void)[] = [];
  constructor() {
    this.p = spawn("python3", [new URL("./reader_host.py", import.meta.url).pathname], { env: process.env });
    createInterface({ input: this.p.stdout }).on("line", (l) => this.waiting.shift()?.(JSON.parse(l)));
    this.p.stderr.on("data", (d) => process.stderr.write(d));
  }
  send(a: { op: string }): Promise<any> {
    return new Promise((res) => { this.waiting.push(res); this.p.stdin.write(JSON.stringify(a) + "\n"); });
  }
  close(): Promise<void> {          // the host removes its temporary home and store as it exits
    if (this.p.exitCode !== null) return Promise.resolve();
    return new Promise((res) => { this.p.once("exit", () => res()); this.p.stdin.end(); });
  }
}

const machine = host<Machine, Act, unknown, Snap>({
  open: () => new Machine(),
  act: (m, a) => m.send(a),
  observe: (m) => m.send({ op: "observe" }),
  close: (m) => m.close(),
});

const has = (lines: string[], s: string) => lines.some((l) => l.includes(s));

export default test<Act, { pasted: boolean; lastGuard: boolean }, { machine: typeof machine }>({
  id: "reader-says-true",
  maxSteps: 10,
  hosts: { machine },
  state: () => ({ pasted: false, lastGuard: false }),
  choices(w): Choice<Act>[] {
    if (!w.state.pasted) return [choice<Act>({ op: "paste" })];
    return [
      choice<Act>({ op: "paste" }),
      choice<Act>({ op: "reconnect" }),
      choice<Act>({ op: "end" }, 2),
      choice<Act>({ op: "rmspace" }),
      choice<Act>({ op: "revoke" }),
      choice<Act>({ op: "reconcile" }, 2),
      choice<Act>({ op: "guard" }, 2),
    ];
  },
  act(w, a) {
    if (a.op === "paste") w.state.pasted = true;
    w.state.lastGuard = a.op === "guard";
    w.hosts.machine.send(a);
  },
  reply(_w, _sent, reply) {
    const r = reply as { error?: string };
    assert(!r?.error, "host-error", String(r?.error));
  },
  check(w) {
    const s = w.snapshots.machine;
    assert(!s.error, "host-error", String(s.error));
    const { status, drive, truth: t } = s;
    const lines = status.out;
    const say = (rule: string, ok: boolean, why: string) => assert(ok, rule, `${why}\n  status (exit ${status.code}): ${lines.join(" | ")}\n  ~/drive: ${JSON.stringify(drive)}\n  truth: ${JSON.stringify(t)}`);
    const over = t.revoked || (t.session ?? "").startsWith("ended");

    say("status-ended-true", !lines.some((l) => l.startsWith("ACCESS ENDED")) || over, "status says ACCESS ENDED, but the token works and the session is live");
    for (const title of t.state_folders) {
      if (lines.some((l) => l.startsWith(`${title}  (`)))
        say("status-usable-true", t.usable.includes(title), `status lists ${title} as working, but it is not usable`);
      if (has(lines, `${title}: removed by the admin`))
        say("status-removed-true", !t.granted.includes(title), `status says ${title} was removed by the admin, but the token still has it`);
      if (has(lines, `${title}: this machine's access to it was ended`))
        say("status-folder-ended-true", !t.holds.includes(title), `status says access to ${title} was ended, but this session holds it`);
    }
    if (status.code === 0) say("status-exit-true", t.usable.length > 0, "status exits 0 with no folder usable");
    if (has(lines, "No folder is available on this machine now")) say("status-exit-true", t.usable.length === 0, "status says no folder is available, but one is");
    const links = Object.entries(drive).filter(([, k]) => k.startsWith("link:"));
    if (links.length && t.state_folders.length && t.usable.length === t.state_folders.length)
      say("notice-not-stale", !("ACCESS-ENDED.txt" in drive), "every folder works, but ~/drive/ACCESS-ENDED.txt says access ended");
    for (const [name, kind] of Object.entries(drive))
      if (kind === "notice" && t.state_folders.includes(name))
        say("cut-is-lasting", !t.holds.includes(name), `${name} was taken away, but this session may still write it`);
    if (w.state.lastGuard)
      say("guard-cuts", t.writable_unjustified.length === 0, `after a guard check, ${t.writable_unjustified.join(", ")} is still mounted writable`);
  },
});
