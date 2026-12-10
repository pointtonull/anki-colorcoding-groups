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

## ADR 2: the settings window opens on the groups, which it saves at once; the picker's manager keeps Save/Cancel

- **Date:** 2026-12-10
- **Status:** accepted

**Context.** The settings window (Tools menu, Add-ons → Config) opened on the table of every word, and the groups
(colour, bold, Suggest Colors, Reorganize) were one button away in a dialog. Visits are mostly about the groups, and a
group's dialog (*Edit*) showed its name, colour and bold flag but not what was in it. The two windows also saved
differently: the settings window writes after every change and has only *Close*, the group manager dialog works on copies
and keeps them only on *Save*, which the README and the AnkiWeb description promise.

**Decision.**

- `GroupsView` (a widget) holds the groups table and its actions; it works on copies and emits `changed` after each edit.
- The settings window shows it as the first tab, *Groups* (the default), with the word list as the second, *Words*
  (that is where the words with no group stay reachable). It saves on every `changed`, like the rest of that window, and
  shows the "notes keep their old groups" reminder after a reorganization.
- `GroupManagerDialog` is the same view with *Save* and *Cancel*; the picker's "Manage groups…" still opens it, and
  nothing is kept unless it is saved. Its attributes (`groups`, `entries`, `table`, `needs_recolor`, `suggest_colors`,
  `reorganize`, `get_data`) read through to the view, so callers and the checks did not change.
- A group's *Edit* (`GroupPropertiesDialog(words=...)`) lists the words inside it, alphabetical and as written, in a list
  that cannot be edited or selected. Creating a group passes no `words`, so it shows no list.

**Consequences.**

- (+) One implementation of the groups table for both hosts; the settings window opens on what most visits are for.
- (−) The two hosts keep two save behaviours, so the docs say which applies where. In the settings window, Apply in
  *Suggest Colors* or *Reorganize* is final (their dialogs are the preview), with no later Cancel.
- (−) The list is for reading: moving or removing a word is done in the Words tab (or the editor).

**Revisit when** a group's words are wanted editable in place (add, remove, move to another group from the *Edit*
dialog), or the picker's manager is no longer worth keeping as a separate dialog (then the settings window could be
opened on the Groups tab from the picker and the dialog dropped, one save behaviour).

**Evidence.** `tools/integration_driver.py`: *config: the settings window opens on the Groups tab*, *a group's Edit opens
its dialog, takes input over the Add-ons window and shows the group*, *lists the words inside it*, *a group added in the
Groups tab is saved at once*, and the `manager:` / `group dialog:` steps (words listed as written, nothing stored until
Save). The screenshots `settings.png` (Groups) and `settings-words.png`; `group-manager.png` came out the same size and
layout as before the refactor. Rejected: a *Manage Groups…* button that opens the dialog first (the default would still
be the word table), and word editing inside *Edit* now (the request was to show the words; the Words tab edits them).
