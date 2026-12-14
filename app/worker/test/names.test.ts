/** Every name src/names.ts makes is recognised by its own parser (the audit and the routes rely on it).
 *  bun test test/names.test.ts */
import { expect, test } from "bun:test";
import { diskName, folderKey, instanceTag, nick, sessionId, tokenId, TOKEN_ID_RE } from "../src/names";

const titles = ["Clients", "  2024 / Q3 — Board pack  ", "ÄÖÜ façade", "!!!", "", "a".repeat(200), "x-".repeat(40), "Ünïcödé 日本語 folder"];

test("reader and admin nicknames parse back to their token and session", () => {
  for (let i = 0; i < 2000; i++) {
    const t = i % 7 ? tokenId() : "admin", s = sessionId();
    expect(t === "admin" || TOKEN_ID_RE.test(t)).toBe(true);
    expect(nick.parse(nick.make(t, s))).toEqual({ tokenId: t, session: s });
  }
  for (const bad of ["admin", "r--x", "r-abc-12345678", "someone-else-12345678", "admin-1234567", "admin-123456789"]) expect(nick.parse(bad)).toBeNull();
});

test("folder keys are valid, and disk names made from them parse and are 60 characters or fewer", () => {
  for (const title of titles) for (const as of ["", "ref", "abcdefghijkl"]) {
    const k = folderKey.make(title, "a1b2c3", as);
    expect(folderKey.valid(k)).toBe(true);
    for (let i = 0; i < 50; i++) {
      const tag = instanceTag(), d = diskName.make(k, tag);
      expect(d.length).toBeLessThanOrEqual(60);
      expect(diskName.parse(d)?.instance).toBe(tag);
    }
  }
});

test("the older disk names, and other disks in the account, are never taken for ours", () => {
  for (const name of ["ds-clients-a1b2c3", "ds-x", "vouchbench-1", "ac-test-1", "dsk-0123", "dsf-", "dsf-clients-a1b2c", "dsf-clients-a1b2c3x", "dsf-clients-a1b2c3", "dsf-abcdeg-clients-a1b2c3"]) expect(diskName.parse(name)).toBeNull();
});
