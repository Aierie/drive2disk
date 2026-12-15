# Add folders and spaces

On the admin page (`https://drive2disk.example.workers.dev/admin`): connect Google, add Drive folders, create shared
spaces. What each badge and line on a folder card means is in the [admin page reference](../reference/admin-page.md).

## Connect Google

1. On the admin page, under **Drive folders**, press **Connect Google**.
2. Google shows its consent screen. Sign in with the account whose Drive you want to share, and allow it.
3. Google sends you back to the admin page. The badge next to "Google" says **Connected**.

You can also skip step 1: paste a folder link first (next section). If Google is not connected, the page takes you
through the consent and then adds the folder.

What the service keeps: Google's refresh token, in the Durable Object's storage only. It never goes to a machine.

## Add a Drive folder

1. In Google Drive, open the folder, press **Share**, then **Copy link**.
2. On the admin page, paste the link into the field under **Drive folders** and press **Add folder**.
3. A card appears. Its badge goes from **Starting** to **Syncing**, then **Ready**.

The card shows each step while it syncs; **Ready** means the first copy is published and machines can read it
([what each state means](../reference/admin-page.md#folder-cards)).

Measured:

| What | Figure | Source |
|---|---|---|
| A folder of 8 files, from the click to Ready | 11 s | [`demo/README.md`](../../demo/README.md) |
| A folder of 2,041 files, from the click to Ready | 437.8 s, almost all of it copying from Drive | `results/drivesearch-e2e.md`, section 1 |
| A Drive edit becoming searchable, with auto-sync alone | 26–56 s | `results/drivesearch-e2e.md`, section 1 |

What a folder copy contains: the whole folder as the connected Google account sees it. **Drive's per-file sharing is
not copied.** Anyone you give the folder to sees every file in it.

## Create a shared space

A space is a writable folder that lives only on an Archil disk. Nothing in Drive is behind it, and nothing syncs it.

1. Under **Shared spaces**, type a name (for example `team-notes`) and press **Create space**.
2. The card shows **Ready** at once.
3. Give it to people with a token or grant ([Give access](give-access.md)). Tick **can write** for those who may change it.

Several machines may write a space at once. If two people save the same file, the last save wins (Archil's documented
behaviour; not measured here). A note written on one machine was read on another 10.1 s later in the demo
([`demo/README.md`](../../demo/README.md)).

**There is no backup and no undo.** The space's disk is the only copy of its files. To delete a space, open its menu,
choose **Delete space…** and type its exact name. The service refuses a deletion without the name.

## Next

[Give a person or an agent access](give-access.md). To take a folder or space away again, see
[End access](end-access.md#remove-a-folder).
