# Current

- [ ] Suggest colours: make it idempotent, so repeated runs don't produce different colours for the same group
- [ ] Reorganize: make it idempotent, so repeated runs on the same vocabulary produce stable group assignments
- [ ] Reorganize: propose a new group for clusters of ungrouped words that fit no existing group
- [ ] Reorganize: run it on the real vocabulary against local Ollama (output outside the repo) and re-check the thresholds beyond qwen3-embedding-8b
- [ ] Reorganize: name new groups from a chat model instead of 'Mixed 2'
- [ ] Reorganize: after applying a reorganization, offer to apply new schema on all decks
- [ ] Reorganize: show a dry-run preview of proposed moves before applying
- [x] Reorganize: Embedding cache so re-running it, or re-running Suggest Colours does not re-embed unchanged words

# Backlog

- [ ] Fix the pop-up screenshot captures (deck-menu.png black or clock overlay, context-menu.png black pop-up rectangles under macOS 27.2 / Anki 26.09.4) and make the not-blank check catch solid black regions
- [ ] Review the Reorganize groups feature (already auto-committed locally, 9 commits not pushed), push it, then release; reorganize-groups.png must be on main before the release script runs
- [ ] Harness: investigate two one-off flakes seen once each, not reproduced on rerun: check_in_anki 'Discard current input?' modal from AddCards in the editor step, and check_harness no-seed case opening the profile instead of the language picker
