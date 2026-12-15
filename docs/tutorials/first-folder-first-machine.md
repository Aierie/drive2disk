# Tutorial: your first folder on your first machine

In this tutorial you put a Google Drive folder on a Linux machine, search it, share a note through a writable space,
and then take the machine's access back. It follows the same path as the [demo video](../../demo/README.md) and the
production check ([`results/production-check.md`](../../results/production-check.md)).

## What you need

- **A deployed drive2disk with Google connected.** If you do not have one yet, follow [Deploy](../how-to/deploy.md)
  and [Set up the Google OAuth client](../how-to/set-up-google-oauth.md) first. A fresh deployment to new accounts is
  **[not verified]**: this path was run on the project's own deployment.
- **The admin token**, and the admin page open at `https://drive2disk.example.workers.dev/admin` (your address instead).
- **The Drive test folder** `archil-sync-test` in the connected Google account, built by the first script in
  [Make a Drive test folder](../how-to/make-a-drive-test-folder.md). Its Google Doc "Project notes" contains the word
  `quokka`, and the second script adds the word `wombat`; the steps below search for both. `[untested]` The demo and the production check ran these steps on other folders,
  not on this one; the search lines below are taken from the scripts' text.
- **A Linux machine** where you can use `sudo`, with FUSE (`/dev/fuse`) and outbound HTTPS. The path was run on
  Ubuntu 24.04, the only system tested. A fresh cloud VM or sandbox is fine.

## 1. Add the Drive folder

1. In Google Drive, open the folder, press **Share**, then **Copy link**.
2. On the admin page, paste the link into the field under **Drive folders** and press **Add folder**.

A card appears. Its badge goes from **Starting** to **Syncing** (the card names each step: "Listing files", "Copying
from Drive", "Reading file text") and then to **Ready**. A folder of 8 files was Ready 11 s after the click in the
demo.

**Ready** means the text of every file has been read and published to the folder's own disk. The card also says how
many files were skipped, and why.

## 2. Create a shared space

Under **Shared spaces**, type `team-notes` and press **Create space**. Its card shows **Ready** at once. A space is a
writable folder that lives only on the Archil disk; nothing in Drive is behind it.

## 3. Give yourself a reader token

1. Under **People & access**, type the name `Tutorial`.
2. Under **Can use**, tick your Drive folder, and tick `team-notes` with **can write**.
3. Press **Give access**. The page shows a command, **once**:

   ```text
   curl -fsSL https://drive2disk.example.workers.dev/get | DRIVE2DISK_TOKEN='dsr_…' sh
   ```

4. Press **Copy command**, then **Done**.

The command holds the token. Keep it out of chats and tickets: whoever has it can connect machines.

## 4. Connect the machine

Paste the command into a terminal on the Linux machine, as yourself. It asks for your `sudo` password, installs what
it needs, and mounts the folders. It ends with lines like these (this example is from the demo, where the Drive folder was called `Reports`; yours
names the test folder):

```text
Access: reader token "Tutorial". Folders: Reports, team-notes.
Mounted 2 folders under /home/you/drive (rclone over S3):
  /home/you/drive/Reports  (read-only)
  /home/you/drive/team-notes  (shared space: you can write here)
Search: drive2disk search <words>    Status: drive2disk status    Notes: /home/you/drive/README.md
```

In the demo this took about 10 s. The folders are plain directories:

```text
ls ~/drive/archil-sync-test
```

(If the link has another name, `drive2disk folders` lists each folder's title and where its link is.)

You see `corpus/` (the original files), `text/` (their extracted text), `AGENT.md` and the folder's own tool.

## 5. Check what you have

```text
drive2disk status
```

Look for three lines:

- `Access: reader token "Tutorial", active.`
- `This machine's session: …`: eight characters. The admin page shows the same ones on this machine's line.
- under your folder, `in sync with Drive as of … ; state: ready`: every change made in Drive before that time is in
  this copy.

## 6. Search

Search for the word in the test folder's Google Doc:

```text
drive2disk search quokka
```

One hit: the folder, the strength of the match, the file's path (`docs/Project notes.gdoc`) and the matching line,
`Archil sync test. The magic word is quokka.` A Google Doc is not a file: its hit also prints its Drive ID and live
link, which is the evidence to cite. (For a scan or photo, a hit is marked `text=ocr`: open the original under
`corpus/` to confirm it.)

Then check the exit code:

```text
echo $?
```

`0` means every folder was searched and complete, so "no match" would also have been a real answer. `3` means
**ABSENCE NOT ESTABLISHED**: a folder was still syncing or not mounted, so a missing match proves nothing yet.

## 7. Change something in Drive

Run the second script, `changeFixture`, from [Make a Drive test folder](../how-to/make-a-drive-test-folder.md#2-change-it-after-the-first-sync).
It adds `Edited after the first sync: the second word is wombat.` to the Doc, among other changes. Wait a minute,
then:

```text
drive2disk search wombat
```

The service reads Drive's change feed about once a minute; in the measured runs an
edit was searchable 26–56 s after it was made.

## 8. Write a note into the space

```text
echo "first note" > ~/drive/team-notes/hello.txt
```

```text
drive2disk search first note
```

The note is found in `team-notes`. A second machine connected with the same command would see it within about
10 s (10.1 s in the demo).

## 9. End the machine

On the admin page, under **People & access**, find the line `Machine <session> (<host name>) …` under `Tutorial`.
Press **End** and confirm.

Within about 15 seconds, on the machine:

```text
ls ~/drive
```

`team-notes` is now a file, not a folder. It starts `Your access to the shared space "team-notes" on this machine
ended:` and says why. `drive2disk status` says:

```text
ACCESS ENDED: the admin ended this machine's access (the token itself may still work). If you should still have access, run the one command from the admin page again.
```

Within about half a minute, reads of the Drive folder fail too ("Permission denied" or "Input/output error"). Only this machine was ended: the token still works, and
any other machine connected with it keeps its access.

## 10. Clean up

On the admin page, press **Revoke** on `Tutorial` so the token in your shell history can never connect again. Delete
the space (its menu, **Delete space…**, type its name) and remove the folder (**Remove folder…**) if you do not want
to keep them. Drive itself is not touched.

## What you did

You made a Drive folder into a searchable folder on a disk, mounted it with one command, shared a writable space,
and took one machine's access back while the token kept working. Next:

- [Why drive2disk exists](../explanation/why-drive2disk.md) and [How it works](../explanation/how-it-works.md).
- [Give access](../how-to/give-access.md) without handing out tokens: grants, pairing and environment tokens.
- [Search and read the folders](../how-to/search-and-read.md), and how to use them from an agent.
- The [security model](../explanation/security-model.md): who holds what, and its known limits.
