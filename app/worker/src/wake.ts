/**
 * The one owner of this object's alarm.
 *
 * "Work is left" is a property of rows, so the alarm is derived from rows: each part (Access, Folders, the spike's
 * own scheduler) says when its rows next need this object awake, and sync() makes the alarm agree. Nothing else
 * sets or deletes the alarm. Before, the alarm was set by whichever code path remembered to; a path that wrote a
 * work-implying row and then awaited, threw or was evicted left the work with no wake-up (Tear pass 2), and a
 * second owner (the spike's schedule) could delete an alarm a removal still needed.
 *
 * The rule kept: alarm set <=> some source is due, and the alarm is never later than the earliest due time.
 * An earlier alarm is kept (it costs one pass that finds less to do), so retry times computed as "now + 30 s"
 * do not rewrite the alarm on every call.
 *
 * sync() is synchronous. In a Durable Object the storage write it starts holds back every outgoing network
 * message (the output gate) until it is durable, so calling sync() before an external create is enough for the
 * alarm to exist before the create leaves.
 */
export type Source = (now: number) => number | null;
export interface AlarmStore { setAlarm(at: number): unknown; deleteAlarm(): unknown }

export const RETRY_MS = 30_000;
/** A create whose answer was lost is looked up by name until it is this old: Archil lists a new user 67-347 ms late
 *  (measured), and archilApi gives up on a call after ARCHIL_TIMEOUT_MS, so no create can land later than this. */
export const PENDING_MS = 2 * 60_000;
export const ARCHIL_TIMEOUT_MS = 30_000;   // work that failed or is waiting on Archil is looked at again after this

export class Wake {
  private at: number | null | undefined;   // what was last written; undefined: unknown (a fresh object)
  constructor(private readonly sources: Source[], private readonly store: AlarmStore, private readonly clock: () => number = Date.now) {}

  due(now = this.clock()): number | null {
    let t: number | null = null;
    for (const s of this.sources) { const x = s(now); if (x !== null && Number.isFinite(x) && (t === null || x < t)) t = x; }
    return t === null ? null : Math.max(t, now + 1_000);
  }

  sync(now = this.clock()): number | null {
    const t = this.due(now);
    if (t === null) {
      if (this.at !== null) { this.at = null; void Promise.resolve(this.store.deleteAlarm()).catch(() => { this.at = undefined; }); }
      return null;
    }
    if (this.at != null && this.at <= t && this.at > now) return this.at;   // an earlier alarm still to come is kept
    this.at = t;
    void Promise.resolve(this.store.setAlarm(t)).catch(() => { this.at = undefined; });
    return t;
  }

  /** The alarm handler runs: the alarm that woke it is spent. */
  fired() { this.at = null; }
  current() { return this.at ?? null; }
}
