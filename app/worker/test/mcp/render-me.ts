// Renders the person's pages (src/me-page.ts) with made-up data, to look at without signing in: bun test/mcp/render-me.ts <outdir>
import { page, mePage } from "../../src/me-page.ts";
const base = "https://drive2disk.example.workers.dev";
const g = (id: string, name: string) => ({ id, name, ends_at: null, folders: [
  { key: "reports", title: "Reports", kind: "drive", write: false },
  { key: "team-notes", title: "Team notes", kind: "space", write: true }],
  machines: [{ session: "a1b2c3d4", label: "maya-laptop", folders: ["reports", "team-notes"], renews: true, expires_at: null, seen_at: "2026-12-14T18:02:11Z" },
             { session: "e5f6a7b8", label: "build-box", folders: ["reports"], renews: false, expires_at: "2026-12-15T09:40:00Z", seen_at: null }] });
const gs = [g("gr_1", "Acme studio")];
const envs = [{ id: "et_1", name: "claude-cloud", grant: "gr_1", created_at: "2026-12-13T10:00:00Z", last_used_at: "2026-12-14T17:55:00Z", status: "active",
  machines: [{ session: "c9d0e1f2", label: "cloud-sandbox", folders: ["reports"], renews: true, expires_at: null, seen_at: "2026-12-14T17:55:00Z" }] },
  { id: "et_2", name: "old-orb", grant: "gr_1", created_at: "2026-12-01T10:00:00Z", last_used_at: null, status: "revoked", machines: [] }];
const info = { pairing: "K7QX-2M4P", machine: "maya-desktop", asked_s_ago: 12, expires_in_s: 588, country: "DE", network: "Example Telecom" };
const out = process.argv[2];
const wrap = async (name: string, r: Response) => Bun.write(`${out}/${name}.html`, await r.text());
const right = `<span class="mut small who">Signed in as <strong>&lt;email&gt;</strong></span><form method="post" action="/me/logout"><button class="sm">Sign out</button></form>`;
await wrap("me", page("drive2disk: your access", mePage(base, "<email>", gs as any, envs as any, false), 200, new Headers(), { wide: true, right }));
await wrap("me-pair", page("drive2disk: your access", mePage(base, "<email>", gs as any, envs as any, true, { info, f: [] } as any), 200, new Headers(), { wide: true, right }));
await wrap("me-empty", page("drive2disk: your access", mePage(base, "<email>", [], [], false), 200, new Headers(), { wide: true, right }));
await wrap("signed-out", page("drive2disk: signed out", `<h1>Signed out</h1><p>You are signed out of this page on every browser.</p><p><a class="btn" href="/me">Sign in again</a></p>`));
