# Make a Drive test folder

A Google Apps Script that builds a Drive folder with the cases a sync must handle, and a second script that changes
it after the first sync. Run both at <https://script.google.com>, signed in to the Google account connected to the
service. The permissions they ask for are for the script only, not for the Worker.

What `makeFixture` builds:

- a Google Doc, a Sheet and a Slides deck;
- two files with the same name in one folder;
- a shortcut;
- an empty folder;
- a zero-byte file;
- awkward names;
- 300 small files in a subfolder.

## 1. Build the folder

1. **New project**, paste the code below, then run `makeFixture`.
2. Approve the permissions it asks for.
3. It logs the folder's name, `archil-sync-test`. Add that folder on the admin page.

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

Apps Script cannot create a file over 50 MB. By hand, if you want those cases too:

- upload one file larger than 100 MB, any video or zip;
- have another Google account share a file with you, then use "Add shortcut to Drive" into this folder. This covers
  the "shared, not owned" case.

## 2. Change it after the first sync

Once the folder is **Ready**, run `changeFixture`. It edits a Doc, renames, moves, trashes, deletes, and adds a file.
The next sync should show each change.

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

If `Drive.Files.remove` fails because the Drive advanced service is not enabled (**Services** + Drive API in the
script editor), skip that line.

For files of every type with markers a search must find, the deployed end-to-end check
`app/worker/test/e2e/filetypes.py` makes its own synthetic files ([`results/filetypes.md`](../../results/filetypes.md)).
