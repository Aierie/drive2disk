/**
 * Model test: a machine with no token pairs, and connects by itself once the person approves (test/tear/pair_host.py
 * runs the real connect.py as real processes, its waiter included, against a stand-in service at the HTTP boundary).
 * Runs by an agent's tool (no terminal, two at once), runs at a terminal (a real pty) and Ctrl-C there, the person
 * approving an ID they were shown, ten minutes passing, the machine restarting, and time for the waiter to ask.
 *
 * The question: is what a run tells the person true, and does the machine do what it said? Each rule is an implication
 * from what a run said (or its exit code) to facts the stand-in service and the machine's processes hold:
 *   one-waiter          never more than one waiter process on the machine
 *   said-waits-true     a run that ends saying the machine "connects by itself" (code 3) leaves a waiter running whose
 *                       pairing is the one it showed, still waiting at the service
 *   promise-kept        after time passes, every ID a run promised (and no restart since) is either no longer waiting
 *                       at the service or still being asked about by the machine
 *   approved-collected  after time passes, no ID a run promised is approved and not yet collected, once the service
 *                       has answered the machine about it (the service's trouble may delay the collecting)
 *   exit-true           a run (agent or terminal) that exits 0 leaves the machine connected
 *   watch-ends          after time passes, no terminal run still watches when no waiter runs
 *   waiter-has-reason   after time passes, a waiter that still runs is asking about a pairing still to collect
 *   one-pairing         never more than one of the machine's pairings waiting at the service
 *   no-unasked-renewal  no renewal by key that no run asked for (a second waiter mounting again what was just mounted)
 *   no-failure          nothing here should fail: no run, and no waiter, ends with exit 1 (the service's trouble is
 *                       outlasted; expiry ends with 3 and says to run the command again)
 *
 * Root only.
 *   TEAR_CALL_TIMEOUT_MS=60000 npx tear test test/tear/pair.tear.ts --runs 200
 *   TEAR_BUG=no-lock npx tear test test/tear/pair.tear.ts --runs 100     (a planted bug: must fail)
 */
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { createInterface } from "node:readline";
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";

type Op = "agent" | "agent2" | "term" | "term2" | "trouble" | "ctrlc" | "approve" | "expire" | "reboot" | "wait";
type Act = { op: Op; which?: "newest" | "oldest" };
interface Run { code: number; out: string[]; waiters: number; pairing_file: string | null; connected: boolean; pending: string[] }
interface Term { i: number; running: boolean; code: number | null; stopped: boolean; tail: string[] }
interface Snap {
  waiters: number; procs: number; terms: Term[]; connected: boolean; pairs: Record<string, string>;
  asked: string[]; answered: string[]; shown: string[]; pairing_file: string | null; waiter_exit: number | null; waiter_log: string[]; key_connects: number; runs_connected: number; error?: string;
}

class Machine {
  private p: ChildProcessWithoutNullStreams;
  private waiting: ((v: any) => void)[] = [];
  constructor() {
    this.p = spawn("python3", [new URL("./pair_host.py", import.meta.url).pathname], { env: process.env });
    createInterface({ input: this.p.stdout }).on("line", (l) => this.waiting.shift()?.(JSON.parse(l)));
    this.p.stderr.on("data", (d) => process.stderr.write(d));
  }
  send(a: { op: string }): Promise<any> {
    return new Promise((res) => { this.waiting.push(res); this.p.stdin.write(JSON.stringify(a) + "\n"); });
  }
  close(): Promise<void> {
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

interface S { ran: boolean; promised: string[]; last: Op | null }

/** The IDs a run promised: shown, and said to connect by itself (not the fallback that asks to run it again). */
function promised(out: string[]): string[] {
  const text = out.join("\n");
  if (!/connects by itself/.test(text) || /could not wait by itself/.test(text)) return [];
  return [...text.matchAll(/Pairing ID: (P\d+)|waiting for pairing (P\d+)/g)].map((m) => m[1] ?? m[2]);
}

export default test<Act, S, { machine: typeof machine }>({
  id: "pair-connects-by-itself",
  maxSteps: 10,
  hosts: { machine },
  state: () => ({ ran: false, promised: [], last: null }),
  choices(w): Choice<Act>[] {
    // TEAR_ONE_AT_A_TIME: no two runs at once (to look past what agent2 finds).
    const runs = [choice<Act>({ op: "agent" }, 3), choice<Act>({ op: "term" }, 2),
      ...(process.env.TEAR_ONE_AT_A_TIME ? [] : [choice<Act>({ op: "agent2" }, 1), choice<Act>({ op: "term2" }, 1)])];
    if (!w.state.ran) return runs;
    return [
      ...runs,
      choice<Act>({ op: "approve", which: "newest" }, 3),
      choice<Act>({ op: "approve", which: "oldest" }, 1),
      choice<Act>({ op: "wait" }, 3),
      choice<Act>({ op: "ctrlc" }, 1),
      choice<Act>({ op: "expire" }, 1),
      choice<Act>({ op: "trouble" }, 1),
      choice<Act>({ op: "reboot" }, 1),
    ];
  },
  act(w, a) {
    if (["agent", "term", "agent2", "term2"].includes(a.op)) w.state.ran = true;
    if (a.op === "reboot") w.state.promised = [];      // a restart ends the waiter: the person is told to run it again
    w.state.last = a.op;
    w.hosts.machine.send(a);
  },
  reply(w, sent, reply) {
    const r = reply as any;
    assert(!r?.error, "host-error", String(r?.error));
    const runs: Run[] = sent.op === "agent" ? [r] : sent.op === "agent2" ? r.runs : [];
    for (const run of runs) {
      const why = `\n  run (exit ${run.code}): ${run.out.join(" | ")}\n  then: waiters ${run.waiters}, pairing file ${run.pairing_file}, waiting at the service ${run.pending.join(",") || "none"}, connected ${run.connected}`;
      if (run.code === 0) assert(run.connected, "exit-true", "a run exited 0, but the machine is not connected" + why);
      assert(run.code !== 1, "no-failure", "a run failed (exit 1)" + why);
      for (const id of promised(run.out)) {
        if (run.code === 3 && !run.connected)
          assert(run.waiters >= 1 && run.pairing_file === id && run.pending.includes(id), "said-waits-true",
            `a run said the machine connects by itself once ${id} is approved, but no waiter waits on ${id}` + why);
        if (!w.state.promised.includes(id)) w.state.promised.push(id);
      }
    }
    const outs: string[][] = sent.op === "term" ? [r.out ?? []] : sent.op === "term2" ? r.terms.map((t: any) => t.out) : [];
    for (const out of outs) for (const id of promised(out)) if (!w.state.promised.includes(id)) w.state.promised.push(id);
  },
  check(w) {
    const s = w.snapshots.machine;
    assert(!s.error, "host-error", String(s.error));
    const facts = `\n  waiters ${s.waiters}, pairings ${JSON.stringify(s.pairs)}, asked about ${s.asked.join(",") || "none"}, pairing file ${s.pairing_file}, connected ${s.connected}, waiter exit ${s.waiter_exit}, waiter log ${JSON.stringify(s.waiter_log)}, promised ${w.state.promised.join(",") || "none"}\n  terminals: ${s.terms.map((t) => `#${t.i} ${t.running ? "running" : "exit " + t.code}${t.stopped ? " (stopped)" : ""}: ${t.tail.join(" | ")}`).join(" ;; ") || "none"}`;
    assert(s.waiters <= 1, "one-waiter", `${s.waiters} waiter processes run on the machine` + facts);
    const waiting = Object.keys(s.pairs).filter((id) => s.pairs[id] === "pending");
    assert(waiting.length <= 1, "one-pairing", `${waiting.length} of the machine's pairings wait at the service (${waiting.join(", ")})` + facts);
    assert(s.key_connects <= s.runs_connected, "no-unasked-renewal", `${s.key_connects} renewals by key, but only ${s.runs_connected} runs were started on the connected machine` + facts);
    assert(s.waiter_exit !== 1, "no-failure", "the waiter failed (exit 1)" + facts);
    for (const t of s.terms) assert(t.code !== 1, "no-failure", `terminal run #${t.i} failed (exit 1)` + facts);
    for (const t of s.terms)      // nothing ends the machine's access in this model: a run that exited 0 stays true
      if (t.code === 0) assert(s.connected, "exit-true", `terminal run #${t.i} exited 0, but the machine is not connected` + facts);
    if (w.state.last !== "wait") return;
    for (const id of w.state.promised) {
      const st = s.pairs[id];
      if (st === "pending") assert(s.asked.includes(id), "promise-kept", `${id} was promised to connect by itself and still waits at the service, but the machine no longer asks about it` + facts);
      assert(st !== "approved" || !s.answered.includes(id), "approved-collected", `${id} was promised and approved, but the machine has not collected it` + facts);
    }
    assert(!(s.waiters === 0 && s.terms.some((t) => t.running && !t.stopped)), "watch-ends", "a terminal run still watches, but no waiter runs" + facts);
    if (s.waiters === 1)
      assert(s.asked.some((id) => s.pairs[id] === "pending" || s.pairs[id] === "approved"), "waiter-has-reason", "a waiter runs, but asks about no pairing still to collect" + facts);
  },
});
