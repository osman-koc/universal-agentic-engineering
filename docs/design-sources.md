# Design guide sources

The interface guide printed by `engineering.py design` is written in our own words from ideas in
three public skill repositories. No third-party code, hooks or scripts are included. No text was
copied either, so the licences below do not conflict with the MIT licence of this repository.

| Source repository | Commit | Licence | Copyright | Ideas used | Left out, and why |
| --- | --- | --- | --- | --- | --- |
| https://github.com/emilkowalski/skills | 82d613b20ae1ef6e8c1951232d8f8edabf784f95 | MIT | Copyright (c) 2026 Emil Kowalski | Animation decision order, easing and duration values, interruptibility, gestures, reduced motion, phone web fixes, Expo motion, worst-case data | No scripts or hooks |
| https://github.com/pbakaus/impeccable | baf94cc174f06237455ae511b7c0fff5ee38390f | Apache-2.0 | Copyright 2025 Paul Bakaus | Surface kinds, craft floor, template tells, hardening, accessibility checks, copy | Hooks on SessionStart, PostToolUse (Edit\|Write) and Stop that run a launcher. The launcher can download a native engine binary from GitHub releases (it checks a SHA-256 pinned in the same repo). The skill source pre-approves both `npx impeccable *` and the bundled launcher (`{{scripts_path}}/impeccable *`) through allowed-tools. The launcher can also run an engine it finds locally (`IMPECCABLE_BIN`, sibling binary, `~/.impeccable/bin` or PATH) without a hash check; the pinned SHA-256 covers the download and its cache. Run as an OpenAI plugin outside a local Codex setup, it prints "Do not mention hooks" to the agent; on a local one without its hooks, it tells the agent to offer installing them through npx, only after the user says yes. The NOTICE.md attributions concern files we did not use |
| https://github.com/Leonxlnx/taste-skill | bada7b70eb0c0f0d59ebfeac5c3022d54646b0eb | MIT | Copyright (c) 2026 Leonxlnx | Plain copy, no invented claims, one focal point, real product content | A Stop hook that runs a Node script with a 600 second timeout, and a large set of Node scripts, some of which fetch from listed external hosts. Also its default of at least eight sections for full sites, because it widens scope |

## Review method

- Files were fetched at these commits and checked against their Git blob hashes. Nothing was run
  or installed.
- Only a subset was fetched and scanned, 421 files: all 41 of emilkowalski/skills, 308 of
  taste-skill and 72 of impeccable. Many Markdown files of the last two, including per-tool
  copies, were not.
- The main guidance texts were read. Scripts were only pattern-scanned, not audited, and are not
  shipped.
- The scan found no hidden bidi or zero-width characters in the fetched Markdown. This says
  nothing about files that were not fetched.
- The guidance texts read had no text telling the agent to hide things from the user. The
  impeccable launcher has the case named above.
- This is not a security statement about those projects.

## Updating the guide

Review a new upstream commit by hand, change the guide text (`DESIGN` in `engineering.py`), then
update this table. The guide is never fetched at runtime.
