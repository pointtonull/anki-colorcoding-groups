# Color Coding Groups for Anki

An Anki add-on that **colours words automatically, by group**. Put "Paris" and "Kyoto" in a *Places* group
(blue), "Ada Lovelace" in *People* (pink, bold), and every occurrence in your notes is coloured as you edit.
Change a group's colour once and all its words follow.

It builds on [**ColorCoding** by Marc Schubert](https://ankiweb.net/shared/info/2113325087)
([source](https://github.com/schubertmc/ColorCoding)) — see [Credits](#credits-and-licence).

<img src="docs/screenshots/editor.png" width="800" alt="Anki's editor with the words Ada Lovelace, Charles Babbage and Alan Turing in pink bold, London and Cambridge in blue and 1843 in yellow">

*Every word you have put in a group is coloured in every field of the note. The **C** button in the toolbar
re-colours; **G** opens the group picker.*

## Screenshots

**Right-click a selected word → *🎨 Set color group*** to put it in a group (or create one):

<img src="docs/screenshots/context-menu.png" width="800" alt="The editor's right-click menu with a Set color group submenu listing Code, Dates, People, Places and Create new group">

**The group picker** (`Meta+Shift+G`, the physical Control key on macOS) is keyboard-only: type to filter, ↑/↓, Enter.
**The group manager** (the picker's *Manage groups…*) sets each group's colour and bold flag, and renames or deletes it;
a group's *Edit* also lists the words inside it:

<img src="docs/screenshots/group-picker.png" width="320" alt="The group picker dialog listing the groups, with Create new group and Manage groups at the bottom">
<img src="docs/screenshots/group-manager.png" width="480" alt="The group manager: a table of groups with colour swatches, a bold flag and Edit and Delete buttons">

**The settings window** (*Tools → 🎨 Color Coding 🌈*, or *Tools → Add-ons → Color Coding Groups → Config*) opens on the
**Groups** tab: the same table as the group manager, with *Edit* showing the words inside each group. Every change there
is saved at once.

<img src="docs/screenshots/settings.png" width="760" alt="The settings window's Groups tab: a table of groups with colour swatches, a bold flag and Edit and Delete buttons">

Its **Words** tab lists every word with its group and colour, including the words that have no group:

<img src="docs/screenshots/settings-words.png" width="760" alt="The settings window's Words tab: a table of words, their groups and colours">

*The screenshots are made from the add-on's real windows, in a throwaway Anki profile with invented words:
`python3 tools/make_screenshots.py` regenerates them.*

## What it adds

- **Groups with a colour and a bold flag.** Words belong to a group; the group decides how they look.
- **Smart-case matching, as in vim.** A word in lowercase (`from`) is coloured in any case (`From`, `FROM`); a word with
  an uppercase letter (`FROM`, `Paris`) only in exactly that case. So `from` and `FROM` can be separate entries, even in
  different groups. A word you assign from the editor is stored as you selected it; to make a capitalised entry ignore
  case, store it in lowercase.
- **Groups tab** (Tools → 🎨 Color Coding 🌈, it opens there): create, recolour, rename, delete groups, and see the
  words inside each one (*Edit*). The picker's *Manage groups…* opens the same table as a dialog.
- **Assign from the editor.** Select text and either right-click → *🎨 Set color group*, or press
  `Meta+Shift+G` (the physical **Control** key on macOS) for a keyboard-first group picker.
- **Colours every field** of the note, not just the one with the cursor, and re-colours when a note is loaded.
  The **C** button (`Meta+Shift+H`) forces a re-colour.
- **Change a group's colour once and every note follows**, with nothing to re-open or re-colour: the colours live
  in one stylesheet, not in the notes ([how](#how-the-colours-are-stored)).
- **Colour a whole deck at once.** Deck list → gear → *🎨 Color Coding: color this deck's notes* (subdecks included), or
  select notes in the Browser → *Notes → 🎨 Color Coding: color the words in selected notes*. One undo step
  (*Edit → Undo*) takes it back, and the matching *remove colors* entries strip the colouring again.
- **Choose which decks colour automatically.** *Tools → 🎨 Color Coding 🌈 → Font Settings* turns on automatic colouring
  when a note opens in the editor and lets you limit it to some decks (and their subdecks).
- **Suggested colours.** *Groups tab → Suggest Colors…* gives groups with a similar meaning similar colours, using
  an embedding model from OpenAI, Ollama or any compatible service ([how](#suggested-colours)).
- **Reorganize groups.** *Groups tab → Reorganize…* looks for words that sit better in another group, words with no
  group yet, groups that could be joined and groups that hold two different things ([how](#reorganizing-groups)).
- **Config migration:** the flat `[{"word", "group", "color"}]` list of the original and groups stored as bare
  colour strings are upgraded automatically.

<img src="docs/screenshots/deck-menu.png" width="361" alt="The deck list's gear menu with two Color Coding entries">
<img src="docs/screenshots/settings-decks.png" width="440" alt="Settings: automatic colouring, limited to the highlighted decks">

## Suggested colours

Choosing a colour per group by hand gets harder the more groups you have, and unrelated colours say nothing about how
the groups relate. *Groups tab → Suggest Colors…* picks them for you so that **groups with a similar meaning get
similar colours**: Cities, Countries and Rivers land in neighbouring blues, Drugs and Diseases in neighbouring greens.

<img src="docs/screenshots/suggest-colors.png" width="560" alt="The Suggest Colors dialog: the service settings, and a table of groups in colour-wheel order with their current and suggested colours">

You see the result before anything changes: untick a group to keep its colour, press *Apply*, and the colours are
saved at once in the settings window's Groups tab. In the group manager dialog (the picker's *Manage groups…*) they
wait for its *Save* (Cancel there throws them away).

**How it works.** Each group's name and a few of its words (`Cities: London, Lisbon`) are turned into an embedding, a
list of numbers that places the text by meaning. The add-on then finds the shortest closed tour through the groups
(a travelling-salesman route, exact up to 12 groups), so that groups that are close in meaning are neighbours, and
walks it around the colour wheel with a hue step **proportional to the distance to the next group**, the step from the
last group back to the first included. Steps never go below 16°, so two near-duplicate groups stay distinguishable. With
more groups than that fits (about 22), neighbours alternate between a lighter and a darker shade as well. Colours are
picked in OKLCH at a fixed lightness for your current theme (so they read equally well on a dark or a light
background); re-run it after switching theme.

**Which service.** Anything that speaks the OpenAI `/v1/embeddings` API:

| Service | Setup |
|---|---|
| **OpenAI** | Paste an API key (or leave the field empty and start Anki with `OPENAI_API_KEY` set). Model `text-embedding-3-small`. A few hundred tokens per run. |
| **Ollama** (local) | `ollama pull nomic-embed-text`, keep Ollama running, pick *Ollama (local)*. Nothing leaves your computer. |
| **Other** | LM Studio, llama.cpp, vLLM, a gateway...: its `/v1` address, a model name and, if it wants one, a key. |

**What is sent, and when.** Only when you press *Suggest*, and only to the address shown in the dialog: the group names
and up to 8 of each group's words. For a service that is not on your own computer the add-on first shows what it is
about to send and asks. Tick *Don't ask again for …* in that question (it counts only when you answer *Yes*) to stop
being asked about that address; other addresses still ask, and the dialog's *Ask before sending to …* box turns the
question back on. Your notes are never sent. The service, the key and the addresses you stopped being asked about are
remembered in `user_files/settings.json` (plain text, readable by your user only, never committed); an API key is never
sent over plain `http` to a remote host.

**Saved embeddings.** What the service answers is kept in `user_files/embedding_cache.db` (readable by your user only,
never committed, never in the AnkiWeb package; it holds your words and group names, so treat it like `settings.json`,
minus the key, which is never stored in it). Pressing *Suggest* or *Analyse* again asks the service only for the texts
it has not embedded before with the same model and address, so a repeat run is instant, free and, if everything is
saved, sends nothing (the confirmation lists only what would really be sent). Tick *Ask the service again for
everything* to ignore the saved ones for one run, e.g. after the model behind the same name changed. The file stops
growing at 128 MB (the least recently used are dropped); deleting it forgets everything.

## Reorganizing groups

After some use it is hard to tell whether you have followed one grouping criterion. *Groups tab → Reorganize…*
compares your words by meaning and recommends four kinds of change:

- **Move** a word to the group it reads like better ("migraine" is filed under Cities but resembles the Medicine words).
- **Put** a word that has no group yet into the group it fits.
- **Join** two groups that are closer together than your groups usually are.
- **Split** a group that holds two different things into two: the smaller part moves to a new group, whose name you can
  edit in the table.

<img src="docs/screenshots/reorganize-groups.png" width="800" alt="The Reorganize Groups dialog: the service settings and a table with a join, a split, a move and a placement, each with the reason and a confidence">

Every recommendation says why (“Reads like “flu”, “fever”, “cough” in Medicine more than like “London”, “Lima” in
Cities”) and how sure it is. *Show* picks how much you see: *Clear cases only*, *Likely (recommended)* or *Include
borderline*; changing it never asks the service again and keeps your ticks and renames. Untick what you disagree
with and press *Apply*: the changes are saved at once in the settings window's Groups tab, and in the group manager
dialog they wait for its *Save* (Cancel there throws them away). Any subset of the recommendations can be applied: a word whose recommendation you untick stays put.

**How it works.** Every distinct word is turned into an embedding (see above). Then, with measures that do not depend on
the model or the vocabulary:

- A word is **moved** when it sits closer to another group's words than to its own, judged by how much closer (a
  silhouette score); a word with no group is **placed** the same way. Groups of fewer than 3 words are not judged.
- Two groups are **joined** when their centres are much closer than the usual distance between neighbouring groups in
  *your* vocabulary (the median of the nearest-neighbour distances), so it needs at least 5 groups of 2+ words to know
  what "usual" is.
- A group of 6 to 300 words is **split** when 2-means clustering finds two parts of at least 3 words that are far apart
  and barely overlap.

The levels are nested: whatever you see at *Clear cases only* is also there at *Likely*, with the same wording. Joins
and splits are judged on the groups as they would be once the words recommended to leave them had left, so a group is
not asked to split because of a word that is already being moved out.

**What is sent, and when.** Only when you press *Analyse*, and only to the address shown in the dialog: **the words
themselves** (all of them, once each, in batches of 32), with no group names and no notes. For a service that is not on
your own computer the add-on first says how many words it is about to send, and asks. The same service settings as
*Suggest Colors* are used and remembered.

**After applying.** Notes that are already coloured keep their old groups until you colour them again (the add-on
reminds you after *Save*): in the Browser, select the notes and use *Notes → Color Coding: color the words in selected
notes*, or colour a whole deck from its gear menu. *Edit → Undo* reverts such a run.

## How the colours are stored

A coloured word is stored as `<span class="ColorCoding" data-name="Paris" data-group="Places">Paris</span>`: the
group, not a colour. The colours come from one stylesheet, `_colorcoding_groups.css`, kept in your collection's media
folder (so it syncs with it) and rewritten whenever you save a group. Each note type pulls it in with a single
`@import url("_colorcoding_groups.css");` line at the top of its *Styling*, which the add-on adds the first time
it colours a note of that type. Only the styling changes, so Anki does not ask for a full sync.

- A colour change shows on the next card you review (the desktop caches a stylesheet for ten seconds); on AnkiDroid
  and AnkiMobile after the next sync.
- Notes coloured by an earlier version (or by the original ColorCoding) carry `style="color:…"` inside each span. That
  keeps winning over the stylesheet until the note is coloured again: run *color this deck's notes* once per deck, or
  open the note with automatic colouring on. Both replace the old spans.
- Uninstalling leaves the `@import` line behind. It is harmless (a missing stylesheet is ignored); delete the first
  line of a note type's *Styling* to tidy up. Spans left in notes show as plain text.
- The add-on also puts the same rules into the editor itself, so coloured words show there too.

The same markup (`class="ColorCoding"`, `data-group`) is what the original add-on wrote, so notes coloured by either
version keep working.

## Install

Anki 23.10 or newer (the add-on imports PyQt6 directly).

1. Install from [AnkiWeb](https://ankiweb.net/shared/info/267803161) (*Tools → Add-ons → Get Add-ons…*, code `267803161`), or from a package
   built from this repo: `git archive --format=zip -o colorcoding-groups.ankiaddon HEAD`, then double-click the file.
   Or copy this folder into Anki's add-ons folder (*Tools → Add-ons → View Files*) as `colorcoding_groups/`.
2. Restart Anki. A **🎨 Color Coding 🌈** entry appears under *Tools*.

The original ColorCoding add-on adds the same menu entry and hooks, so only one can run: installing this one
**disables the original automatically** (its `manifest.json` lists it under `conflicts`). Your words and groups live in
each add-on's own `user_files/config.json`, so to carry them over copy the original's file into this add-on's
`user_files/` (*Tools → Add-ons → select → View Files*). The old flat format is upgraded on first load.

## Your data

Words and groups live in `user_files/config.json` inside the add-on folder (created on first save, ignored by git).
`user_files/config.example.json` shows the format:

```json
{
  "groups":  {"Places": {"color": "#798aff", "bold": false}},
  "entries": [{"word": "Paris", "group": "Places"}]
}
```

*Tools → Color Coding → Modify Manually* edits this JSON in a text box. Entries without a group, or whose group no
longer exists, are not coloured.

## Development

- Unit tests (no Anki needed): `python3 -m unittest discover -s tests`. The word matching, stylesheet and `@import`
  handling live in `colorize.py`; the colour suggestion maths (travelling-salesman tour, proportional hues, OKLCH) in
  `palette.py`; the OpenAI-compatible client in `embeddings.py` (tested against a real HTTP server on localhost); the
  move/join/split recommendations in `regroup.py`. None of them imports anything from Anki.
- Checks in a real Anki: `python3 tools/check_in_anki.py` runs the add-on in a throwaway profile (editor, bulk colouring
  and undo, deck scope, what the reviewer renders, the colour suggestion and reorganize dialogs against a fake
  embeddings server).
  `--addon-folder 267803161` repeats it the way AnkiWeb installs it. `COLORCODING_CHECK_TLS=1` also checks that Anki's
  own Python can reach `api.openai.com` over https (it sends nothing but a dummy word, without a key).
- Releasing (maintainer): `DESCRIPTION.md` is the AnkiWeb listing's text; `python3 tools/release_ankiweb.py` checks, packages
  and publishes the committed tree plus that text, then verifies what AnkiWeb serves (`--dry-run`, `--check`; needs Firefox with
  the FoxMCP extension).
- Screenshots: `python3 tools/make_screenshots.py`. `python3 tools/check_harness.py` proves the two above fail fast
  and clean (with a message and snapshots, no leftover processes) instead of hanging when Anki misbehaves.

## Credits and licence

This add-on started from **ColorCoding** by **Marc Schubert** (© 2022–2024), published on
[AnkiWeb](https://ankiweb.net/shared/info/2113325087) and [GitHub](https://github.com/schubertmc/ColorCoding),
and still contains parts of his code (notably in `changer_static.js` and the settings window). The original
project does **not publish a licence**, so those parts remain his; his copyright lines are kept in the source
files. Everything added here (groups, group manager and picker, context menu, all-fields colouring, config migration,
the shared stylesheet, deck-wise colouring, colour suggestions) is under the [MIT licence](LICENSE).

If you are the original author and would like something changed or removed, please open an issue.
