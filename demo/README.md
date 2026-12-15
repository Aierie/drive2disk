# drive2disk: the demo video

Demo video (2 min 23 s): [`drive2disk-demo.mp4`](drive2disk-demo.mp4).

Everything in the video ran live on 13 Dec 2026, against the deployed service, a real Google Drive account and two
fresh Archil sandboxes. Nothing in it was staged or mocked. The terminal scenes replay the recorded sessions, and each
command shows how long it really took. Tokens are blurred, Drive and disk IDs are scrubbed, and the service's address is shown as
`drive2disk.example.workers.dev`.

What drive2disk is for, and what it is not, is in
[`docs/explanation/why-drive2disk.md`](../docs/explanation/why-drive2disk.md); how the parts fit together is in
[`docs/explanation/how-it-works.md`](../docs/explanation/how-it-works.md). Every figure below, with how it was
checked, is also in [`EVIDENCE.md`](../EVIDENCE.md).

---

## What the video shows

| Time | Scene | What happened (measured in this take) |
|---|---|---|
| 0:00 | Title | |
| 0:15 | The admin pastes a Drive folder link | Copied, text read, **ready 11 s after the click** (8 files). The 2,041-file `corpus` folder is shown in sync |
| 0:40 | A reader token for Maya, with `corpus` read-only and the `team-notes` space writable | The command is shown once (blurred) |
| 0:54 | The one command on Maya's laptop (an Archil sandbox, Ubuntu 24.04, her own user) | Both folders mounted in **9.8 s**. `drive2disk status` shows "in sync with Drive as of 10 s ago". `drive2disk search 897074` finds the invoice, which exists only as a phone photo (read by OCR), and the bank statement line that paid it: **2,041 files in 554 ms** |
| 1:11 | Her workstation runs the same command; the laptop writes a note into the shared space | Workstation mounted in **9.5 s**; it reads the note **10.1 s** after the laptop wrote it |
| 1:28 | The admin page lists both machines; End the laptop | |
| 1:38 | The laptop's space is cut **14.3 s** after the click and replaced by a notice saying the admin ended this machine; a write fails. The workstation, on the same token, keeps writing | |
| 1:57 | The numbers, how it works, close | |

## Reproduce the video

From the repository root, with the service deployed and the admin token in `app/worker/.secrets/ds-admin-token`:

```bash
python3 demo/make/record-machines.py /tmp/demo-footage
```

```bash
node demo/make/render.mjs /tmp/demo-footage demo/drive2disk-demo.mp4
```

`record-machines.py` drives the real admin page (`record-page.mjs`, Playwright) and two fresh Archil sandboxes,
logging every command with its real timing. It cleans up after itself: the token is revoked, the space deleted and
the sandboxes deleted. `render.mjs` replays the transcript (`scenes.html`), trims the page clips and joins everything
with ffmpeg. The wording of every card and caption is in `render.mjs`.
