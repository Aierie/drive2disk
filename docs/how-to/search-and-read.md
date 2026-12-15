# Search and read the folders

For people and agents working on a machine that is already connected (see [Connect a machine](connect-a-machine.md)).
What every line of output means, and the exit codes, are in the
[status and search output reference](../reference/status-and-search-output.md).

The examples use the demo's synthetic `Reports` folder and a space called `team-notes`.

## Find the folders

Each folder is a link under `~/drive`:

```text
~/drive/Reports       a Drive folder: read-only
~/drive/team-notes    a shared space: writable if your token may write it
~/drive/README.md     notes on all of this, written at each connect
```

`drive2disk folders` lists each folder's title and where its link is. Everything here is plain files: `ls`, `cat`
and `grep -r` work as on any folder. Two things differ: `find` does not follow the links (use `find -L ~/drive` or
`find ~/drive/Reports/`), and `rg` is not on a fresh Ubuntu machine (install ripgrep, or use `grep -r`).

## Check what you have: `drive2disk status`

```text
drive2disk status
```

It says which folders this machine has, how fresh each is (`in sync with Drive as of …`), and whether anything is
incomplete. Exit code 0 means every folder still granted is mounted, readable and complete.
[Line by line](../reference/status-and-search-output.md#drive2disk-status-output).

## Search every folder: `drive2disk search`

```text
drive2disk search <words> [options]
```

It searches **every** folder on the machine. Every word must be in the same file; quote a phrase. For each Drive
folder it runs that folder's own `drive2disk.py search`, so every option of the folder tool works (full list in the
[folder tool reference](../reference/folder-tool.md)). For example:

```text
drive2disk search evacuation drills
drive2disk search "evacuation drills" --path '2024/*'
drive2disk search methodology --type pdf --after 2024-01-01
drive2disk search A-201 --json
```

Each hit names the folder, the strength of the match, the file's path inside the folder and the matching lines of
its extracted text. Open the original under `corpus/` to confirm a hit, above all one read by OCR (`text=ocr`).
[Reading the output](../reference/status-and-search-output.md#drive2disk-search-output).

**Check the exit code.** 3 means **ABSENCE NOT ESTABLISHED**: no match proves nothing, and the matches shown are real
but may not be all (a folder was not completely synced, or is not mounted). Wait, run `drive2disk status` until the
folder says `state: ready` and `INDEXING: up to date`, and search again.
[Every exit code](../reference/status-and-search-output.md#exit-codes).

Shared spaces have no folder tool: search there is a plain text search, and options are not understood
([details](../reference/status-and-search-output.md#drive2disk-search-output)).

## Work inside one Drive folder

What a Drive folder contains (`corpus/`, `text/`, `manifest.jsonl`, `AGENT.md` and the rest) is in the
[files and folders reference](../reference/files-and-folders.md#inside-a-drive-folder).

Run the folder tool inside the folder:

```text
cd ~/drive/Reports
python3 drive2disk.py status                       # the full report
python3 drive2disk.py ls --method ocr,mixed,none   # files a search can only partly see
python3 drive2disk.py show "2024/High-rise evacuation survey 2024.pdf"   # one file's record and text
```

`show` also takes a Drive ID, a live link, or a unique part of the path. Reference: [folder tool](../reference/folder-tool.md).

Plain tools work too, on the text: `grep -ril methodology ~/drive/Reports/text/` (or `rg -il`, where it is installed).

Things to know:

- **Read-only.** A write fails with "Read-only file system".
- **The whole folder as the connected Google account sees it.** Drive's per-file sharing is not copied.
- **Changes in Drive arrive by themselves.** Measured: an edit was searchable 26–56 s after it was made, with
  auto-sync alone (`results/drivesearch-e2e.md`, section 1).
- `AGENT.md` mentions `../INDEX.md`. That file exists only on the service's working disk, not on a machine's mount.

## Write in a shared space

A space is a plain folder that lives only on the service's disk. Nothing in Drive is behind it.

- `drive2disk status` says whether you may write it: `you can write here` or `read-only for this token`.
- **Several people can work in it at once.** If two save the same file, the last save wins (Archil's documented
  behaviour; `[untested]` here). A note written on one machine was read on another 10.1 s later in the demo
  ([`demo/README.md`](../../demo/README.md)). A file someone else added can take a little while to appear in a listing.
- **Deleting a file deletes it for everyone. There is no backup and no undo.**
- Files show as yours on this machine (with rclone). With Archil's own client only root could save; the connect run
  tells you if that happened.

### When your write access ends

If the admin ends this machine, revokes your token, removes the space from it, or your session is about to run out,
the guard (every 15 s):

1. unmounts the space;
2. copies files whose upload was not confirmed to `~/drive-unsaved/<space>-<time>/`;
3. puts a file in place of `~/drive/team-notes` that starts `Your access to the shared space "team-notes" on this
   machine ended:` and says why, and appends the same to `~/drive/ACCESS-ENDED.txt`.

Measured: a space was replaced by the notice 9.5–10.5 s after End on production (`results/tear.md`, P12), 14.3 s in the
demo; [`SPEC.md`](../../SPEC.md) 4.5 gives 13.9 s for the guard to notice.

Files in `~/drive-unsaved` may have reached the space after all: compare before copying any back. Saves made in the
seconds just before the cut may or may not have reached the space (two revoke runs gave opposite results, gc3 and gc4 in
[`RUNBOOKS.md`](../../app/worker/RUNBOOKS.md)).

## Work from an agent

An agent on a connected machine needs nothing more than a shell. `drive2disk skill` prints a one-page guide for it:
what works under `~/drive`, what does not, and the rules below. To make it a Claude Code skill, the person runs
`drive2disk skill --install` once; it writes `~/.claude/skills/drive2disk/SKILL.md` in their home, and nothing is
installed unless they run it. For other agents, put the printed guide where the agent reads its instructions (for
example `drive2disk skill >> AGENTS.md`).


1. `drive2disk status` first: which folders, how fresh, and whether anything is incomplete.
2. `drive2disk search <words>`, then open the originals under `corpus/` to confirm.
3. Check the exit code: 3 means "not found so far", never "not there".
4. For one folder in depth, read its `AGENT.md` and use `python3 drive2disk.py` in it.
5. Cite files by their path under `corpus/`, and for Google files by their live link, which every hit prints.

What an agent can and cannot see is in the [security model](../explanation/security-model.md#what-an-agents-transcript-can-and-cannot-see).
In short: nothing on the folders or in `drive2disk`'s output is a secret, so a transcript holds folder contents and the
session's 8 characters, never a token or key, unless someone pastes a reader-token command into the chat.

### With the MCP server

An agent with the drive2disk MCP server (`https://drive2disk.example.workers.dev/mcp`) has two tools:

- `status`: the folders shared with the signed-in person, which machines hold them, and their environment tokens.
- `connect_this_machine`: the pairing steps, or, with `pairing`, the `/me?pair=…` link for the person to approve the
  machine in their browser. It never approves.

Details: [MCP tools reference](../reference/mcp-tools.md) and [Connect a machine](connect-a-machine.md#with-no-token-pairing).
The MCP server does not search or read files: the agent does that on the machine.
