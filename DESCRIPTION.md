Colours words in your notes **automatically, by group**. Put "Paris" and "Kyoto" in a *Places* group (blue) and "Ada Lovelace" in *People* (pink, bold): every occurrence is coloured as you edit, and changing a group's colour recolours all its words, in every note, without touching them.

<img src="https://raw.githubusercontent.com/pointtonull/anki-colorcoding-groups/main/docs/screenshots/editor.png" width="800" alt="Anki editor with words coloured by group: people in bold pink, places in blue, dates in yellow">

*Every word you have put in a group is coloured in every field of the note. The **C** button in the toolbar re-colours; **G** opens the group picker.*

## Features

- **Groups with a colour and a bold flag.** Words belong to a group; the group decides how they look.
- **Smart-case matching, as in vim.** A word in lowercase (`from`) is coloured in any case (`From`, `FROM`); a word with an uppercase letter (`FROM`, `Paris`) only in exactly that case. So `from` and `FROM` can be separate entries, even in different groups. A word you assign from the editor is stored as you selected it; to make a capitalised entry ignore case, store it in lowercase.
- **Groups tab** (*Tools → 🎨 Color Coding 🌈*, it opens there): create, recolour, rename and delete groups, and see the words inside each one with *Edit*. The picker's *Manage groups…* opens the same table as a dialog.
- **Assign from the editor:** select text, then right-click → *🎨 Set color group*, or press `Meta+Shift+G` for a keyboard-first group picker (Meta is the Control key on macOS and the Windows key on Windows/Linux).
- **Colours every field** of the note, not just the focused one, and again whenever a note is loaded. The **C** button (`Meta+Shift+H`) forces a re-colour.
- **One stylesheet for all the colours.** A coloured word stores its group, not a colour; the colours come from a stylesheet in your collection's media folder. Change a group's colour once and every note follows (on the next card you review; on AnkiDroid and AnkiMobile after a sync).
- **Colour a whole deck at once.** Deck list → gear → *🎨 Color Coding: color this deck's notes* (subdecks included), or select notes in the Browser → *Notes → 🎨 Color Coding: color the words in selected notes*. One undo step (*Edit → Undo*) takes it back.
- **Choose which decks colour automatically** (*Tools → 🎨 Color Coding 🌈 → Font Settings*).
- **Suggested colours:** groups with a similar meaning get similar colours (see below).
- **Reorganize groups:** recommends words to move to a better group, words with no group to place, groups to join and groups to split (see below).
- Same markup as the original (`<span class="ColorCoding" …>`), so existing notes keep working. Old config formats are upgraded automatically.

Requires an Anki build with PyQt6 (23.10 or newer). Developed and used on Anki 26.05.

## Suggested colours

*Groups tab → Suggest Colors…* picks colours so that **groups with a similar meaning get similar colours**: Cities, Countries and Rivers in neighbouring blues, Drugs and Diseases in neighbouring greens. You see the result first and untick any group to keep its colour. The colours are saved at once in the Groups tab; in the group manager dialog (the picker's *Manage groups…*) they wait for its *Save*.

<img src="https://raw.githubusercontent.com/pointtonull/anki-colorcoding-groups/main/docs/screenshots/suggest-colors.png" width="560" alt="The Suggest Colors dialog: service settings and a table of groups in colour-wheel order, with current and suggested colours">

How it works: each group's name and a few of its words are turned into an embedding (a list of numbers that places the text by meaning). The add-on finds the shortest closed tour through the groups and walks it around the colour wheel, with a hue step proportional to how far apart neighbouring groups are. Colours are chosen for your current theme (dark or light).

It needs an embedding service that speaks the OpenAI `/v1/embeddings` API:

- **OpenAI:** paste an API key (or start Anki with `OPENAI_API_KEY` set). A run is a few hundred tokens.
- **Ollama (local):** `ollama pull nomic-embed-text`, keep Ollama running, choose *Ollama (local)*. Nothing leaves your computer.
- **Other:** LM Studio, llama.cpp, vLLM... any compatible address, model name and key.

Privacy: only when you press *Suggest*, and only to the address shown in the dialog, the add-on sends the group names and up to 8 words of each group, except the ones it embedded before (the answers are saved in `user_files/embedding_cache.db`, readable by your user only; tick *Ask the service again for everything* to ignore them, delete the file to forget them). For a service that is not on your own computer it first shows exactly what it will send and asks (tick *Don't ask again* when you answer *Yes* to stop being asked about that address; the *Ask before sending* box in the dialog brings the question back). Your notes are never sent. The key is kept in plain text in the add-on's `user_files/settings.json`, readable by your user only.

## Reorganizing groups

After some use it is hard to tell whether you have followed one grouping criterion. *Groups tab → Reorganize…* compares your words by meaning and recommends: a **move** of a word to the group it reads like better, a **placement** of a word that has no group yet, a **join** of two groups that are closer together than yours usually are, and a **split** of a group that holds two different things (you name the new group). Each recommendation says why and how sure it is, and *Show* switches between clear cases, likely ones (the default) and borderline ones without asking the service again.

<img src="https://raw.githubusercontent.com/pointtonull/anki-colorcoding-groups/main/docs/screenshots/reorganize-groups.png" width="800" alt="The Reorganize Groups dialog: service settings and a table with a join, a split, a move and a placement, each with the reason and a confidence">

Untick what you disagree with and press *Apply*: the changes are saved at once in the Groups tab (in the group manager dialog they wait for its *Save*). Notes that are already coloured keep their old groups until you colour them again (the add-on reminds you; the Browser and the deck gear menu do it in one step, and *Edit → Undo* reverts it). It uses the same embedding service as *Suggest Colors…*.

Privacy: only when you press *Analyse*, and only to the address shown in the dialog, the add-on sends **your words** (each distinct word once, and not the ones it embedded before: they are saved in `user_files/embedding_cache.db`), with no group names and no notes. For a service that is not on your own computer it first says how many words it will send and asks (same *Don't ask again* choice, per address).

## Screenshots

**Select a word, right-click, *Set color group*:**

<img src="https://raw.githubusercontent.com/pointtonull/anki-colorcoding-groups/main/docs/screenshots/context-menu.png" width="800" alt="Right-click menu with a Set color group submenu listing the groups">

**The group picker** (keyboard only) and **the group manager** (colour and bold per group, and *Suggest Colors…* and *Reorganize…*):

<img src="https://raw.githubusercontent.com/pointtonull/anki-colorcoding-groups/main/docs/screenshots/group-picker.png" width="320" alt="Group picker dialog"> <img src="https://raw.githubusercontent.com/pointtonull/anki-colorcoding-groups/main/docs/screenshots/group-manager.png" width="480" alt="Group manager dialog">

**The settings window** (*Tools → 🎨 Color Coding 🌈*) opens on the Groups tab, with *Edit* showing the words inside each group; its Words tab lists every word with its group:

<img src="https://raw.githubusercontent.com/pointtonull/anki-colorcoding-groups/main/docs/screenshots/settings.png" width="760" alt="Settings window, Groups tab: the groups with their colours and bold flags">

**Colour a deck's notes from the deck list, and choose which decks colour automatically:**

<img src="https://raw.githubusercontent.com/pointtonull/anki-colorcoding-groups/main/docs/screenshots/deck-menu.png" width="361" alt="The deck list's gear menu with two Color Coding entries"> <img src="https://raw.githubusercontent.com/pointtonull/anki-colorcoding-groups/main/docs/screenshots/settings-decks.png" width="440" alt="Settings: automatic colouring limited to the highlighted decks">

## Updating from an earlier version

Notes coloured by an earlier version (or by the original ColorCoding) keep their old fixed colours until they are coloured again: run *color this deck's notes* once per deck (it is one undo step; a backup first never hurts). The first time the add-on colours a note of a given type it adds one `@import` line to that note type's *Styling*; only the styling changes, so Anki does not ask for a full sync.

## Coming from ColorCoding?

Installing this add-on **disables the original ColorCoding** (the two can't run together). Your words live in each add-on's own `user_files/config.json`: copy the original's file into this add-on's `user_files/` folder (*Tools → Add-ons → select → View Files*) to keep them.

## Credits and source

Based on **ColorCoding** by Marc Schubert ([AnkiWeb](https://ankiweb.net/shared/info/2113325087), [GitHub](https://github.com/schubertmc/ColorCoding)). Thank you! Source code, issues and licence details: https://github.com/pointtonull/anki-colorcoding-groups
