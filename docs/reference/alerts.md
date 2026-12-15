# Alerts reference

What the service sends, when, and in what form. Setting alerts up, checking signatures on a receiver and rotating a
secret are in [Set up alerts](../how-to/set-up-alerts.md). The design and its reasons are in
[`results/alerts.md`](../../results/alerts.md).

## Alerts and when they are sent

| Alert | Sent when | Typical fix |
|---|---|---|
| Google needs connecting again | Drive folders fail because Google's access ended, for 5 min (one alert for all of them) | **Connect Google** on the admin page. An External project in Testing ends it every 7 days. |
| Sync keeps failing | a Drive folder's syncs have kept failing for 15 min since the first failure (retries in between do not restart the wait) | Read the card. "The Drive folder was deleted or is no longer shared" means fix it in Drive; an Archil error usually clears on its own. |
| Sync not finishing | a folder has been syncing for 3 h | `RUNBOOKS.md`, "a stuck sync". |
| Removal keeps failing | a removed folder or space has not been deleted for 30 min | Its disk is left behind; see `RUNBOOKS.md`. |
| Ended access not removed yet | credentials of an ended machine or revoked token are still at Archil after 30 min | **Security**: that machine may still read. Check Archil's status; the service retries by itself. |
| A webhook was turned off | a webhook failed 10 deliveries in a row | Fix the receiver, then **Turn on**. |

Each problem is sent **once** when it starts and once when it is **recovered** (a folder or space that was removed is reported as "No longer watched" instead). Nothing is sent while it stays the
same, and a problem that clears within its waiting time is never sent. Changes are sent together, at most every 5
minutes. Alerts carry the folder's title, the state, a fixed reason, the times, and a link to the admin page. They
never carry a token, key, secret, Drive ID, file name or the raw error. Machines that stop checking in are **not**
alerted on yet (laptops sleep).

## Webhook rules

A webhook is an HTTPS address that receives each alert as a signed JSON `POST`, following
[Standard Webhooks](https://www.standardwebhooks.com/). The rules:

- **HTTPS on port 443 only**, with no user name or password in the URL.
- **Public addresses only.** Refused: `localhost`, names without a domain, `.local`, `.internal`, `.lan`, `.corp`,
  `.home.arpa` and other internal names, cloud metadata names and addresses (`169.254.169.254`), private, loopback,
  link-local, CGNAT and other reserved IPv4 and IPv6 ranges, and the service's own address. The name's DNS answers
  are checked when you add it **and before every delivery**.
- **Redirects are not followed**: a 3xx counts as a failure.
- Each attempt waits at most 10 s. The answer's body is never read or stored, only its status.
- A failed delivery is tried again after 1 min, 5 min, 30 min, 2 h and 6 h (6 tries), then dropped. After 10 failed
  tries in a row the webhook is **turned off**, and you are told by email, on the other webhooks and on the page.
  When the service itself cannot check the address (its DNS lookup fails), nothing is sent; the try is repeated
  later and does not count towards turning the webhook off.
- The page shows each webhook by its host only, never its path (the path is often itself a secret).
- At most 5 webhooks.

## A delivery

What a delivery looks like:

```text
POST /your/path HTTP/1.1
content-type: application/json
user-agent: drive2disk-alerts/1
webhook-id: msg_6f1c…              the same on every retry of one message
webhook-timestamp: 1765706400
webhook-signature: v1,K5o…=        two of them, space-separated, for 24 h after a rotation
```

```json
{"type": "alerts.digest", "timestamp": "2026-12-14T10:00:00.000Z",
 "data": {"service": "https://drive2disk.example.workers.dev", "admin_url": "https://drive2disk.example.workers.dev/admin",
  "events": [{"type": "folder.sync_failing", "status": "firing", "subject": "Board packs", "folder": "Board packs",
              "state": "error", "reason": "Archil storage or VM error", "since": "2026-12-14T09:44:00.000Z",
              "at": "2026-12-14T10:00:00.000Z", "message": "\"Board packs\" keeps failing to sync: Archil storage or VM error."}]}}
```

`type` is `alerts.digest`, `alerts.test` (from **Send a test**) or `webhook.disabled`. Each event's `status` is
`firing` or `resolved`, and `message` is one line for a person (for a chat channel, post `message`).

## Who can change alerts

The same people who can use the rest of the admin page (the admin token, or an admin signed in with Google). The
secret is stored in the service's Durable Object storage, because signing needs it. It is shown only when the webhook
is made or rotated, and never appears in logs, errors or the page.
