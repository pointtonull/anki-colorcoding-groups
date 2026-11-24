# Current

- [ ] Review the Reorganize groups feature (already auto-committed locally, 9 commits not pushed), push it, then release; reorganize-groups.png must be on main before the release script runs

# Backlog

- [ ] Fix the popup screenshot captures (deck-menu.png black or clock overlay, context-menu.png black popup rectangles under macOS 27.2 / Anki 26.09.4) and make the not-blank check catch solid black regions
- [ ] Run Reorganize on the real vocabulary against local Ollama (output outside the repo) and re-check the thresholds beyond qwen3-embedding-8b
- [ ] Embedding cache so re-running Reorganize or Suggest Colors does not re-embed unchanged words
- [ ] Reorganize: propose a new group for clusters of ungrouped words that fit no existing group
- [ ] Reorganize: name new groups from a chat model instead of 'Mixed 2'
- [ ] Helper to re-colour all notes after applying a reorganization
