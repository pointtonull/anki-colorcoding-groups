# Decision log

Design decisions of the add-on, newest last. Each says what was decided and why, what it costs, when to look at it
again and what backs it. Not shipped (`docs/` is `export-ignore`d).

## ADR 1: embeddings are cached in a stdlib SQLite file

- **Date:** 2026-11-24
- **Status:** accepted

**Context.** *Suggest Colors* and *Reorganize Groups* send text to an embedding service (possibly a paid, possibly a
remote one) on every press, although most of the texts did not change since the last run. A real vocabulary has
thousands of distinct words, so a repeat run was slow, cost money and sent the same words out again. The later tasks
(idempotent colours and group assignments) also need run 2 to see exactly the numbers run 1 saw.

**Decision.**

- One file, `user_files/embedding_cache.db`, opened with the standard library's `sqlite3` (Anki ships no numpy and the
  add-on has no dependencies to install). Table `vectors(scope, text, vector, used)`, primary key `(scope, text)`.
- `scope` is the normalised endpoint plus the model name. A different model or address never reuses a vector. The API
  key is not part of it and is never stored.
- Vectors are stored as float32 blobs (`array('f')`), and the vectors fresh from the service are rounded to float32 as
  well, so a first and a second run give identical numbers.
- Every batch is committed as it arrives (a failed run keeps what it got). One short-lived connection per call, opened
  in the calling thread (Anki runs the request in a `QueryOp` thread). A corrupt file is replaced once; a locked or
  unwritable one degrades to "no cache", never to an error.
- Least-recently-used texts are pruned when the file passes 128 MB (down to 90%).
- If the same model name suddenly answers with another vector size (the model behind it was replaced), the scope is
  forgotten and everything is asked again.
- A per-run checkbox, *Ask the service again for everything*, ignores the saved vectors and refreshes them. It resets
  after a successful run only.
- The privacy confirmation lists only the texts that would really be sent, and is skipped when none would be.

**Consequences.**

- (+) A repeat run is instant, free and, when everything is saved, sends nothing.
- (+) No dependency, no new failure mode that blocks the dialogs.
- (−) The file holds the user's words in clear text next to their vectors: it is git-ignored, refused by the release
  script's package inspection and documented in the README as sensitive as `settings.json` (minus the key).
- (−) A service that changes its answers for the same model name without changing the size is not noticed: the
  checkbox is the escape hatch.
- (−) Another Anki process writing the same file at once can make a write fail; that run just saves less.

**Revisit when** the file is routinely near the size cap, a second feature needs another kind of cache (then share the
connection code), or the texts get long enough that hashing the key would save space.

**Evidence.** `tests/test_embeddings.py::CacheTests` (second run sends nothing, only new texts are sent, scoping, key
never stored, float32 consistency, failure keeps earlier batches, LRU, corrupt file, threads) and the in-Anki checks
in `tools/integration_driver.py` (*what was already embedded is not asked for again*, *the confirmation lists only what
would really be sent*), which also tick the refresh box before every step that needs a real request (401, unreachable
service). Rejected: `shelve`/`pickle` (not safe to share between processes, loads everything), a JSON file (rewrites
everything per batch, slow at thousands of words), a third-party vector store (a dependency for a lookup by key).
