# Set up sign-in (Access, `/me` and the MCP server)

Optional.

A **grant** is a set of folders given to an **email address**. Nobody holds a token for it. The person proves who they
are by signing in through Cloudflare Access, and then:

- approves a machine's **pairing ID** at `/me` in their own browser (an agent with the drive2disk MCP server can only
  hand them the link; it cannot approve), and ends their own machines there;
- gets a **one-time command** for their own computer at `/me`;
- makes **environment tokens** for unattended machines at `/me`.

How each of these looks on the machine is in [Connect a machine](connect-a-machine.md).

Without sign-in, `/me` and the MCP server are off and everything else works.

## 1. Set up Access

1. In Cloudflare Zero Trust, create an **Access for SaaS** application of type **OIDC**.
2. Give it two redirect URIs, exactly:
   - `https://drive2disk.example.workers.dev/access/callback` (MCP clients);
   - `https://drive2disk.example.workers.dev/me/callback` (the `/me` page).
3. Allow the scopes `openid`, `email` and `profile`, and choose how people sign in (the live test used a one-time PIN
   sent to the email, `results/enrol-codes.md`).
4. Its policy decides who may sign in at all. What each email may reach is decided by your grants, so the live test
   allowed everyone.
5. Create the KV namespace for `OAUTH_KV` and bind it in `wrangler.jsonc`.
6. Store the three values:

   ```bash
   npx wrangler secret put ACCESS_TEAM_DOMAIN
   ```

   ```bash
   npx wrangler secret put ACCESS_CLIENT_ID
   ```

   ```bash
   npx wrangler secret put ACCESS_CLIENT_SECRET
   ```

7. Deploy. `https://drive2disk.example.workers.dev/me` now sends you to the Access sign-in.

## 2. Let people sign in with Google

Access offers a one-time code sent by email until you add Google as a login method. With Google added, people (and
admins) click **Sign in with Google** and use their Gmail or Google Workspace account. You do this once, in two
consoles; no secret passes through drive2disk.

1. **Google Cloud console**, in a project of your own (a separate one from the Drive connection is simplest):
   1. *APIs & Services → OAuth consent screen*: user type **External**, an app name such as "drive2disk sign-in",
      your support email. Scopes: none beyond the defaults (`openid`, `email`, `profile`). Then **Publish app**: with
      only these scopes Google asks for no review, and while it stays in *Testing* only the test users you list can
      sign in.
   2. *APIs & Services → Credentials → Create credentials → OAuth client ID*, type **Web application**:
      - Authorized JavaScript origins: `https://<your-team>.cloudflareaccess.com`
      - Authorized redirect URIs: `https://<your-team>.cloudflareaccess.com/cdn-cgi/access/callback`

      Keep the page with the client ID and client secret open.
2. **Cloudflare Zero Trust**: *Settings → Authentication → Login methods → Add new → Google*. Paste the client ID
   and the client secret there (never into a chat or a file), save, and press **Test**.
3. *Access → Applications → drive2disk → Authentication* (or *Login methods*): tick **Google** next to the one-time
   PIN. With both ticked, the sign-in page shows a choice; with only Google ticked, it goes straight to Google.

`<your-team>` is your Zero Trust team name (*Settings → Custom Pages*, or the address of any Access sign-in page).

## 3. Add admins who sign in with Google

The admin token opens the admin page; so can people on the **admin list**, who sign in with Google instead.

- Add one under **People & access → Admins** (type their email, **Add admin**). They open
  `https://drive2disk.example.workers.dev/admin`, press **Sign in with Google**, and get the same page you have:
  they add folders, share them, and add or remove admins. `/me` shows them an **Admin page** link.
- **Remove** takes effect on their next click. Folders shared with them stay shared: revoke their grant for that.
- The list is checked on every call to the admin API, against the email Access signed in. A change (a POST) must come
  from the admin page itself (its `Origin`); the sign-in cookie is also `SameSite=Strict`. A sign-in made by the
  test-only QA route is never an admin.
- Keep the admin token as the way back in: the list can be emptied, the token cannot.

## 4. The MCP server

People add the MCP server to their agent as a remote MCP server at `https://drive2disk.example.workers.dev/mcp`. The
client shows a consent page ("Allow … to use drive2disk for you?"), then the Access sign-in. Its two tools are in the
[MCP tools reference](../reference/mcp-tools.md).

Next: [create a grant](give-access.md#create-a-grant).
