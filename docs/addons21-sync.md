# Sharing Anki's add-ons between the Macs

Runbook for the TODO task "addons21: sync it between the Macs through Resilio". It is written for a Claude Code session
on the **master Mac** (the one that holds the live `267803161/` add-on and the real vocabulary), with Carlos at the
keyboard. The receiving Mac's steps are at the end. Nothing here is part of the AnkiWeb package (`docs/` is
`export-ignore`d).

## Decision

Share the whole `~/Library/Application Support/Anki2/addons21/` folder (add-on code, each add-on's `meta.json`, which
also holds its configuration, and `user_files/`), so both Macs have the same add-ons and settings.

- **Never** share the rest of `Anki2/`: the collection is SQLite and AnkiWeb already syncs it, and `prefs21.db` holds the
  AnkiWeb sync key and per-machine window state.
- **Per machine, never synced**: `*/user_files/embedding_cache.db*` (SQLite cache, up to 128 MB, rebuilt on demand) and
  `*/user_files/settings.json` (embedding endpoint and API key, which can differ per Mac). Never print or copy their
  contents.
- Method: Resilio already syncs `~/Documents` with the other Mac (`~/Documents/.sync/IgnoreList`), so no new share and no
  link to exchange: the real folder lives in `~/Documents/settings/anki/addons21/` and `addons21` in Anki's folder
  becomes a symlink to it. Fallback if macOS refuses Anki access to `~/Documents`: a separate Resilio share of the
  folder in its place, added in the Resilio app (the share link is a secret: hand it over in chat, never write it in a
  file).
- chezmoi is not the sync (it is Carlos's per-host backup, `~/programacion/chezmoi/hosts/<host>`, see ADR-049 in
  `~/Documents/Projects/Automate/docs/decisions.md`). Optionally add `addons21` to that backup for history.

## On the master Mac

1. **Anki must be quit.** `pgrep -fil anki` should print nothing (ask Carlos to quit it; don't kill it).
2. **Audit, read-only, names only** (never open `settings.json` or the cache):
   `uname -m`; `du -sh addons21`; `find addons21 -name __pycache__ -prune -o -type f \( -name "*.so" -o -name "*.dylib" -o
   -name "*.db*" -o -name "*.sqlite*" -o -size +2M \) -print`; `ls -A addons21/*/user_files`. Report what the folder
   carries. Anything that is a database, a native library (the two Macs must share an architecture), or looks like a
   token goes into the ignore list below, or stops the run until Carlos decides.
3. **Full local backup**, next to the folder and outside every Resilio folder:
   `cp -Rp addons21 addons21-backup-YYYY-MM-DD` (inside `Anki2/`).
4. **Ignore list first.** Read `~/Documents/.sync/IgnoreList`, and append only the missing patterns, in its own style
   (it takes `*` and `?`): `__pycache__`, `*.pyc`, `embedding_cache.db*`, and the `settings.json` of add-ons that keep
   keys or endpoints in it (`267803161` for sure; a bare `settings.json` would also hit unrelated files under
   `~/Documents`, so scope it by path if the file's syntax allows it, else ask Carlos). Show the diff and apply it only
   after he agrees. Check that it reached the other Mac before step 5.
5. **Move and link:** `mkdir -p ~/Documents/settings/anki`, `mv addons21 ~/Documents/settings/anki/addons21`,
   `ln -s ~/Documents/settings/anki/addons21 addons21`. Do it with Anki still quit.
6. **Verify:** the symlink resolves; Carlos starts Anki (macOS may ask once to let Anki read `~/Documents`: Allow);
   Tools > Add-ons lists the same add-ons, enabled or disabled as before; the group manager opens with his vocabulary.
   Then Resilio finishes the first sync (look at the Resilio window, not at a timer).
7. Hand over: tell the session on the other Mac, and this project's session, that
   `~/Library/Application Support/Anki2/addons21/267803161/user_files/config.json` is the shared vocabulary (the
   keyword pass in `TODO.md` waits for it).

## On the receiving Mac

1. Anki quit; full local backup as in step 3. Wait until `~/Documents/settings/anki/addons21` has fully arrived (same
   file count and `du -sh` as on the master; Resilio idle).
2. `mv addons21 addons21-replaced-YYYY-MM-DD`, then `ln -s ~/Documents/settings/anki/addons21 addons21`.
3. List the add-on ids that exist only in `addons21-replaced-*` and show them with their `meta.json` `name`. Carlos
   decides which to bring over (copy that folder into the shared one; the master then gets it too). Copy this Mac's own
   `settings.json` and `embedding_cache.db*` back into the matching `user_files/` (they are ignored, so they stay local).
4. Start Anki, check the add-on list, as in step 6.

## Hazards

- **Resilio can replace a newer local file with the peer's older copy** (order-token bug, see
  `~/Documents/Projects/Automate/docs/resilio.md`, "Hazards"). After the setup, edit one setting on one Mac, wait for the
  sync, and check the change on the other. Replaced files go to `.sync/Archive`.
- Run Anki on one Mac at a time. A change to add-ons or settings on one Mac needs an Anki restart on the other.
- Both Macs should run the same Anki version; an add-on update chosen for one can break the other.
- Before this, `config.json` and `settings.json` were backed up by hand in `~/Documents/settings/`; keep a dated copy of
  `config.json` there after the move, since the live file is now in a synced folder.

## After it works

Update the "installed copy" line in this project's `CLAUDE.md` (the path is now a symlink into
`~/Documents/settings/anki/addons21`, on both Macs), and mark the TODO task done only after the check in step 6 and the
round trip in Hazards pass on both Macs.
