# Google Drive setup for Spike D (for a local agent, run on the owner's machine)

Goal: an OAuth client that lets the Worker `archil-spike-d` read one Drive folder, the client's ID and
secret stored as Worker secrets, and a test folder in Drive that exercises the sync's edge cases.

Rules for whoever runs this:
- Never print, log, paste or commit the client secret or any token. Secrets go only into
  `wrangler secret put`, which reads them from stdin.
- Report back to the Spike D session only: the GCP project ID, the test folder's name, and which steps
  passed. Nothing else is needed.
- Use the owner's **personal** Google account (not a Workspace account) unless they say otherwise.

## 1. Project and API (scriptable)

```sh
gcloud auth login                                  # the owner's Google account
PROJECT=archil-spike-d-$(date +%m%d)               # any unused ID
gcloud projects create "$PROJECT" --name="archil spike d"
gcloud config set project "$PROJECT"
gcloud services enable drive.googleapis.com
gcloud services list --enabled | grep drive         # expect drive.googleapis.com
```

A project with no billing account is fine; the Drive API does not need billing.

## 2a. Preferred: Personal mode (try this first; the owner's choice)

Google now offers an OAuth "Personal" user type. From https://support.google.com/cloud/answer/15549945 (read 9 Dec 2026):
- It limits authorization "exclusively to the single Google Account that created the application".
- Personal mode apps "do not require OAuth app verification, are not subject to the OAuth user cap or 7-day test user token expiration".
- It is "a one-time selection": a Personal project cannot later become External or Internal.

So use a **fresh** project for it. If you already ran step 1, you can create a second project just for this.

1. Open https://console.cloud.google.com/auth/overview/personal, the Personal mode onboarding page. It
   creates the project and an OAuth client in one step. Use the owner's personal Google account.
2. If it asks for the client type, choose **Web application**, with the redirect URI
   `https://archil-spike-d.example.workers.dev/oauth/google/callback`.
3. If it creates a different client type (for example Desktop), go to **Clients → Create client** in the
   same project and make a **Web application** client with that redirect URI.
4. Enable the Drive API in that project: `gcloud services enable drive.googleapis.com --project <its id>`.
5. Under **Data access**, add `drive.readonly`, and also `drive.file`.
6. Continue at step 3 below with this client's ID and secret.

Record and report, for the Spike D gap log:
- (a) how many steps and minutes this took;
- (b) whether a Web application client with our redirect URI was possible;
- (c) anything the page said about scopes.

Spike D will itself observe whether `drive.readonly` is granted without a warning screen, and whether the
refresh token outlives 7 days.

If (b) is impossible, fall back to 2b and say why.

## 2b. Fallback: External + Testing (console only)

The OAuth consent screen and a "Web application" OAuth client cannot be created with `gcloud` for an
external app. `gcloud iap oauth-brands` makes internal-only brands, and Google says the IAP OAuth Admin APIs
are being turned down in 2026 (`gcloud iap oauth-clients create --help`). Do these in the browser, in the
project from step 1:

1. https://console.cloud.google.com/auth/overview?project=$PROJECT → **Get started**.
   - App name: `archil spike d`. User support email: the owner's.
   - Audience: **External**.
   - Contact email: the owner's. Agree, **Create**.
2. **Audience** page: publishing status stays **Testing**. Under **Test users**, add the owner's Google account.
3. **Data access** page → **Add or remove scopes** → add both, then **Save**:
   - `https://www.googleapis.com/auth/drive.readonly`
   - `https://www.googleapis.com/auth/drive.file`
4. **Clients** page → **Create client**:
   - Application type: **Web application**. Name: `archil-spike-d`.
   - Authorized redirect URIs, exactly: `https://archil-spike-d.example.workers.dev/oauth/google/callback`
   - **Create**. Keep the dialog open for step 3 below; do not download the JSON into a synced folder.

## 3. Store the client on the Worker

wrangler prompts for each value; paste the client ID, then the secret. Nothing is echoed.

```sh
npx wrangler secret put GOOGLE_CLIENT_ID --name archil-spike-d
npx wrangler secret put GOOGLE_CLIENT_SECRET --name archil-spike-d
npx wrangler secret list --name archil-spike-d     # expect both names (values are never shown)
```

If `ARCHIL_API_KEY` is not in that list yet, also run, with the Archil API key in `$K`:
`printf %s "$K" | npx wrangler secret put ARCHIL_API_KEY --name archil-spike-d`.

## 4. Test folder in Drive (Apps Script)

Do this at https://script.google.com:

1. **New project**, paste the code below, then run `makeFixture`.
2. Approve the permissions it asks for. They are for this script only, not for the Worker.
3. Report the folder name it logs (`archil-sync-test`).

What `makeFixture` builds, so the first sync has something to chew on:
- A Google Doc, a Sheet and a Slides deck.
- Two files with the same name in one folder.
- A shortcut.
- An empty folder.
- A zero-byte file.
- Awkward names.
- 300 small files in a subfolder.

Apps Script cannot create a file over 50 MB, so the large file is a manual step after the script runs (below).

```js
function makeFixture() {
  const root = DriveApp.createFolder('archil-sync-test');
  const docs = root.createFolder('docs');
  const d = DocumentApp.create('Project notes');
  d.getBody().appendParagraph('Archil sync test. The magic word is quokka.');
  d.saveAndClose();
  DriveApp.getFileById(d.getId()).moveTo(docs);
  const s = SpreadsheetApp.create('Budget');
  s.getSheets()[0].getRange('A1:B3').setValues([['item', 'cost'], ['disk', 10], ['exec', 0.02]]);
  DriveApp.getFileById(s.getId()).moveTo(docs);
  const p = SlidesApp.create('Demo deck');
  p.getSlides()[0].insertTextBox('Archil + Durable Objects');
  p.saveAndClose();
  DriveApp.getFileById(p.getId()).moveTo(docs);
  const dup = root.createFolder('duplicates');
  dup.createFile('same name.txt', 'first copy\n');
  dup.createFile('same name.txt', 'second copy, different bytes\n');
  root.createFolder('empty folder');
  root.createFile('zero-byte.txt', '');
  const odd = root.createFolder('odd names');
  ['a:b.txt', 'back\\slash.txt', 'tab\there.txt', 'trailing space .txt', 'leading dash -x.txt',
   'question?.txt', 'star*.txt', 'pipe|.txt', 'quote".txt', '日本語 Ünïcödé.txt', 'very-' + 'long-'.repeat(40) + 'name.txt']
    .forEach((n) => odd.createFile(n, 'name test: ' + n + '\n'));
  root.createShortcut(d.getId());                       // shortcut to the Doc, at the root
  const many = root.createFolder('many small files');
  for (let i = 0; i < 300; i++) many.createFile('file-' + String(i).padStart(3, '0') + '.txt', 'small file ' + i + '\n');
  Logger.log('created ' + root.getName() + ' id=' + root.getId());
}
```

Manual additions to `archil-sync-test`, if time allows:
- Upload one file larger than 100 MB, any video or zip.
- Have another Google account share a file with the owner, then use "Add shortcut to Drive" into this folder. This covers the "shared, not owned" case.

## 5. Later: the changes for the second sync

Run this only when the Spike D session asks, after its first sync:

```js
function changeFixture() {
  const root = DriveApp.getFoldersByName('archil-sync-test').next();
  const docs = root.getFoldersByName('docs').next();
  const doc = DocumentApp.openById(docs.getFilesByName('Project notes').next().getId());
  doc.getBody().appendParagraph('Edited after the first sync: the second word is wombat.');
  doc.saveAndClose();                                                    // edit a Google Doc
  root.getFilesByName('zero-byte.txt').next().setName('renamed zero-byte.txt');   // rename
  const many = root.getFoldersByName('many small files').next();
  many.getFilesByName('file-000.txt').next().moveTo(docs);               // move between folders
  many.getFilesByName('file-001.txt').next().setTrashed(true);           // trash
  Drive.Files.remove(many.getFilesByName('file-002.txt').next().getId()); // permanent delete (needs the Drive advanced service: Services + Drive API)
  root.createFile('added later.txt', 'new file\n');                      // add
  Logger.log('changes made at ' + new Date().toISOString());
}
```

If `Drive.Files.remove` fails because the advanced service is not enabled, skip that line and report it.

## 6. Then

Tell the Spike D session: "Google client set, folder archil-sync-test". It will send the owner a one-time
consent link. Approving it in the browser stores the refresh token in the Durable Object, and nowhere else.
