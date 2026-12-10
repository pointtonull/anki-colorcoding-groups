---
project: anki-colorcoding-groups
---

# Current

- [-] Suggest/Reorganize: send confirmation: add a "Don't ask again" checkbox, remembered per service host
- [ ] Suggest colours: make it idempotent, so repeated runs don't produce different colours for the same group
- [ ] is the extension installed in this mac's anki?
- [ ] I created other anki extensions, let's create tasks to explore/update all of them
- [ ] Reorganize: make it idempotent, so repeated runs on the same vocabulary produce stable group assignments
- [ ] Reorganize: propose a new group for clusters of ungrouped words that fit no existing group
- [ ] Reorganize: run it on the real vocabulary against local Ollama (output outside the repo) and re-check the thresholds beyond qwen3-embedding-8b
- [ ] Reorganize: name new groups from a chat model instead of 'Mixed 2'
- [ ] Reorganize: after applying a reorganization, offer to apply new schema on all decks
- [ ] Reorganize: show a dry-run preview of proposed moves before applying
- [x] Create project Anki Extensions, move this project as a subproject there

# Backlog

- [ ] Review the Reorganize groups feature (already auto-committed locally, 9 commits not pushed), push it, then release; reorganize-groups.png must be on main before the release script runs
- [ ] HTML editor: typed key never reached CodeMirror in a sandbox run with the add-on, cause unknown (Learning tools/wbr-editor-check)
- [ ] Fix the pop-up screenshot captures (deck-menu.png black or clock overlay, context-menu.png black pop-up rectangles under macOS 27.2 / Anki 26.09.4) and make the not-blank check catch solid black regions
- [ ] palette.unused_color: two groups with the same colour make it return the opposite hue (a 0 gap counts as 360)
- [ ] Harness: investigate two one-off flakes seen once each, not reproduced on rerun: check_in_anki 'Discard current input?' modal from AddCards in the editor step, and check_harness no-seed case opening the profile instead of the language picker
- [ ] Automate: proj: support nested subprojects; proj list/open and ,mtt label routing only see direct children of Projects (AnkiExtensions/anki-colorcoding-groups)
- [ ] CLAUDE.md: installed copy: kali's 267803161 is now repo HEAD 3e5f3e3 with AnkiWeb updates off, not the AnkiWeb build
- [ ] release: after the next AnkiWeb release, set update_enabled back to true in kali's addons21/267803161/meta.json

# Sun 06 Dec 2026

- [x] Reorganize: Embedding cache so re-running it, or re-running Suggest Colours does not re-embed unchanged words
