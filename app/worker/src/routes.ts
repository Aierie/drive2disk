/**
 * Every HTTP route the production Worker serves, with who may call it and one line on what it does. Data only: nothing
 * imports this at run time. `npm run docs` (scripts/gen-docs.mjs) writes docs/reference/http-routes.md from it, and
 * `npm run docs -- --check` fails when a path compared in src/service.ts or src/mcp.ts is missing here (or a row here
 * names a path the code no longer has), so a new route cannot go undocumented. The test build's extra routes are in
 * src/dev/routes.ts.
 *
 * path: as the code matches it, with each variable part written :name.
 * source: where the path is matched. "library" (@cloudflare/workers-oauth-provider) rows are not looked for in the code.
 */
export type RouteAuth =
  | "none"
  | "admin token"
  | "machine"            // a reader token, environment token, one-time code, approved pairing secret, or the machine's key
  | "pairing"            // anyone; nothing is granted until a signed-in person approves
  | "OAuth bearer"       // an MCP access token, issued after an Access sign-in
  | "OAuth state"        // a redirect back from a sign-in or consent this service started
  | "/me sign-in";       // the signed /me cookie, and a request from the service's own origin

export interface Route {
  method: string;
  path: string;
  auth: RouteAuth;
  area: "Machines" | "Admin" | "Sign-in, /me and MCP" | "Public";
  summary: string;
  source: "service.ts" | "mcp.ts" | "library";
}

export const ROUTES: Route[] = [
  // The one command and what it downloads.
  { method: "GET", path: "/get", auth: "none", area: "Public", source: "service.ts", summary: "The installer (reader/get.sh) with this service's address filled in. It holds no secret." },
  { method: "GET", path: "/r/connect.py", auth: "none", area: "Public", source: "service.ts", summary: "The program the installer runs as root (reader/connect.py)." },
  { method: "GET", path: "/r/drive2disk-cli.py", auth: "none", area: "Public", source: "service.ts", summary: "The `drive2disk` command (reader/drive2disk-cli.py)." },
  { method: "GET", path: "/r/build", auth: "none", area: "Public", source: "service.ts", summary: "Which version the front end and the Durable Object run, and the extraction code's hash. `npm run deploy` polls it." },
  { method: "GET", path: "/", auth: "none", area: "Public", source: "service.ts", summary: "Redirects to /admin." },

  // Machines.
  { method: "GET", path: "/r/status", auth: "machine", area: "Machines", source: "service.ts", summary: "What a token, code or key may use: its folders, and with a key that machine's session, its end and whether it renews." },
  { method: "POST", path: "/r/connect", auth: "machine", area: "Machines", source: "service.ts", summary: "Trades a token, code, approved pairing or the machine's keys for one session's Archil credentials." },
  { method: "POST", path: "/r/release", auth: "machine", area: "Machines", source: "service.ts", summary: "Gives back sessions the machine will not use. They end at once." },
  { method: "POST", path: "/r/pair", auth: "pairing", area: "Machines", source: "service.ts", summary: "A machine with no token sends the hash of its own secret and gets a pairing ID to show." },

  // The admin page and its API.
  { method: "GET", path: "/admin", auth: "none", area: "Admin", source: "service.ts", summary: "The admin page. An admin signs in with Google (the /me sign-in, for emails on the admin list), or pastes the admin token, which is then sent with every API call." },
  { method: "GET", path: "/admin/signin", auth: "none", area: "Admin", source: "mcp.ts", summary: "Sign in with Google for the admin page: the /me sign-in through Cloudflare Access, then back to /admin." },
  { method: "GET", path: "/admin/api/state", auth: "admin token", area: "Admin", source: "service.ts", summary: "Folders, spaces, tokens and grants, and the machines of each." },
  { method: "GET", path: "/admin/api/ledger", auth: "admin token", area: "Admin", source: "service.ts", summary: "The access ledger (every Archil user the service holds or is deleting), the alarm and the running build. Holds no secrets." },
  { method: "POST", path: "/admin/api/connect", auth: "admin token", area: "Admin", source: "service.ts", summary: "A Google consent link (Connect Google)." },
  { method: "POST", path: "/admin/api/folders", auth: "admin token", area: "Admin", source: "service.ts", summary: "Adds a Drive folder by its link, or answers with a consent link when Google is not connected." },
  { method: "POST", path: "/admin/api/folders/:key/remove", auth: "admin token", area: "Admin", source: "service.ts", summary: "Removes a Drive folder's copy, or deletes a shared space (its exact name in `confirm`)." },
  { method: "POST", path: "/admin/api/spaces", auth: "admin token", area: "Admin", source: "service.ts", summary: "Creates a shared space." },
  { method: "POST", path: "/admin/api/spaces/:key/writeback", auth: "admin token", area: "Admin", source: "service.ts", summary: "Write-back to Drive (beta, 404 unless DS_BETA_WRITEBACK=1): `action` on (answers a drive.file consent link if needed; the first time, makes the one Drive folder the space is ever copied to), off, now, or allow-deletes (one round may make the deletions it held back)." },
  { method: "POST", path: "/admin/api/tokens", auth: "admin token", area: "Admin", source: "service.ts", summary: "Creates a reader token (answer: the command, shown once) or, with `owner`, an identity grant (no token)." },
  { method: "POST", path: "/admin/api/tokens/:id/revoke", auth: "admin token", area: "Admin", source: "service.ts", summary: "Revokes a token or grant. Every machine of it loses access." },
  { method: "POST", path: "/admin/api/tokens/:id/sessions/:session/end", auth: "admin token", area: "Admin", source: "service.ts", summary: "Ends one machine (every session of its line). `:id` may be `admin`." },
  { method: "GET", path: "/admin/api/admins", auth: "admin token", area: "Admin", source: "service.ts", summary: "The admin list: people who sign in with Google and may use the admin page." },
  { method: "POST", path: "/admin/api/admins", auth: "admin token", area: "Admin", source: "service.ts", summary: "Adds an admin by email (body {email}). Any admin may add one." },
  { method: "POST", path: "/admin/api/admins/remove", auth: "admin token", area: "Admin", source: "service.ts", summary: "Removes an admin by email; their next call to /admin/api/* is refused." },
  { method: "POST", path: "/admin/api/disconnect", auth: "admin token", area: "Admin", source: "service.ts", summary: "Disconnects Google: revokes the grant, removes every Drive folder copy. Spaces stay." },
  { method: "GET", path: "/admin/api/alerts", auth: "admin token", area: "Admin", source: "service.ts", summary: "Alerts: the email list and whether email can be sent, each webhook by host only (never its secret or path), open and waiting problems, the last digest." },
  { method: "POST", path: "/admin/api/alerts/emails", auth: "admin token", area: "Admin", source: "service.ts", summary: "Replaces the alert email list (body {emails}, at most 10)." },
  { method: "POST", path: "/admin/api/alerts/webhooks", auth: "admin token", area: "Admin", source: "service.ts", summary: "Adds a webhook (body {url}: public https only). Answers its signing secret, shown once." },
  { method: "POST", path: "/admin/api/alerts/webhooks/:id/:action", auth: "admin token", area: "Admin", source: "service.ts", summary: "`rotate` (answers the new secret, once; the old one also signs for 24 h), `enable`, `disable` or `remove` one webhook." },
  { method: "POST", path: "/admin/api/alerts/test", auth: "admin token", area: "Admin", source: "service.ts", summary: "Sends a test alert now to every address and webhook, and answers each result." },
  { method: "GET", path: "/oauth/:provider/callback", auth: "OAuth state", area: "Admin", source: "service.ts", summary: "Google's consent comes back here and the grant is stored. Then back to /admin." },

  // Sign-in by identity (only when the Access settings are present).
  { method: "POST", path: "/mcp", auth: "OAuth bearer", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "The MCP server (JSON-RPC over HTTP): tools `status` and `connect_this_machine`, as the signed-in email." },
  { method: "GET, POST", path: "/authorize", auth: "none", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "Consent page for an MCP client, then a redirect to the Cloudflare Access sign-in." },
  { method: "GET", path: "/access/callback", auth: "OAuth state", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "Access sends the sign-in back here; the ID token is checked and the MCP client gets its token." },
  { method: "POST", path: "/oauth/token", auth: "none", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "OAuth token endpoint for MCP clients." },
  { method: "POST", path: "/oauth/register", auth: "none", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "Dynamic client registration for MCP clients." },
  { method: "GET", path: "/.well-known/oauth-authorization-server", auth: "none", area: "Sign-in, /me and MCP", source: "library", summary: "OAuth server metadata." },
  { method: "GET", path: "/.well-known/oauth-protected-resource", auth: "none", area: "Sign-in, /me and MCP", source: "library", summary: "Metadata that points MCP clients from /mcp to this server's sign-in." },
  { method: "GET", path: "/me", auth: "/me sign-in", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "The person's own page: grants, environment tokens, approve a machine, one-time command. Signs in first if needed." },
  { method: "GET", path: "/me/callback", auth: "OAuth state", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "Access sends the /me sign-in back here; sets an 8-hour cookie." },
  { method: "POST", path: "/me/logout", auth: "/me sign-in", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "Signs out of /me on every browser: cookies issued before it stop working." },
  { method: "GET", path: "/me/signed-out", auth: "none", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "The page shown after signing out." },
  { method: "POST", path: "/me/api/env", auth: "/me sign-in", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "Creates an environment token from one of the person's grants (value shown once)." },
  { method: "POST", path: "/me/api/env/:id/refresh", auth: "/me sign-in", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "Gives an environment token a new value; the old value stops at once." },
  { method: "POST", path: "/me/api/end", auth: "/me sign-in", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "Ends one of the signed-in person's machines (a session of their grant or environment token). The machine is told the person ended it." },
  { method: "POST", path: "/me/api/env/:id/revoke", auth: "/me sign-in", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "Revokes an environment token and every machine it connected." },
  { method: "POST", path: "/me/api/code", auth: "/me sign-in", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "A one-time command for the person's own computer (works once, within 15 minutes)." },
  { method: "POST", path: "/me/api/pair", auth: "/me sign-in", area: "Sign-in, /me and MCP", source: "mcp.ts", summary: "Approves a pairing ID in the browser, with a folder choice and \"keep this machine connected\"." },

];
