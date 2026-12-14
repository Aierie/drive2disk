"""Source adapters (HANDLERS.md, section 4): one module per provider. An adapter lists items, says what each is
(identity, store path, live link, revision), names a recipe of renditions, and fetches bytes through a fetcher.
It never parses a file format: that is the handlers' job."""
