/**
 * The one place that deletes things at Archil (users, disks), revokes the Google grant, and removes the rows that
 * record them.
 *
 * The rule the whole access layer follows (results/tear.md, "Refactor"):
 * - SQLite says what should exist. Every external resource gets its row before it is created, with a name chosen
 *   in advance (src/names.ts), so nothing at Archil can exist without a row that says how to find it.
 * - A mutation (revoke, admin token replaced, folder removed, disconnect, token ended) only changes rows,
 *   synchronously, and then asks for a reconcile. It never deletes at Archil itself.
 * - The reconcile passes delete whatever the rows no longer justify, retrying until it is gone. The alarm is
 *   derived from the rows (src/wake.ts), so while anything is left an alarm is set.
 *
 * One Reconciler per lifecycle (credentials; folders and the Google grant), so a revoke never waits behind a
 * folder removal's store deletion. Each is single-flight: a request made while a pass runs gets another pass that
 * starts after its own mutation, and awaiting run() means "everything I changed has been acted on, or is left
 * to the alarm".
 */
export type Pass = () => Promise<boolean>;   // resolves true when work is left (a delete failed, a resource pending)

export class Reconciler {
  private running: Promise<void> | null = null;
  private again = false;
  constructor(private readonly passes: Pass[], private readonly after: () => void, private readonly maxLoops = 5) {}

  /** A pass is under way (its closing sync is still to come). */
  get busy(): boolean { return this.running !== null; }

  run(): Promise<void> {
    // A mutation calls run() right after changing rows, before any await: the alarm is made to agree with the new
    // rows in the same synchronous block, which the Durable Object commits together with the rows.
    this.after();
    this.again = true;
    if (!this.running) this.running = this.loop();
    return this.running;
  }

  private async loop(): Promise<void> {
    await Promise.resolve();                     // never finishes synchronously (run() must see `running` set)
    try {
      for (let i = 0; ; i++) {
        this.again = false;
        for (const p of this.passes) {
          try { await p(); } catch (e) { console.log(`reconcile: ${e instanceof Error ? e.message : String(e)}`.slice(0, 300)); }
        }
        // No await between this check and clearing `running`: a run() after it starts a fresh loop.
        if (!this.again || i + 1 >= this.maxLoops) { this.running = null; break; }
      }
    } finally {
      this.running = null;
      this.after();                              // the alarm follows the rows as they are now
    }
  }
}
