# Design guide sources

The interface guide printed by `engineering.py design` is written in our own words from ideas in
three public skill repositories. No third-party code, hooks or scripts are included.

| Source repository | Commit | Licence | Copyright | Ideas used | Left out, and why |
| --- | --- | --- | --- | --- | --- |
| https://github.com/emilkowalski/skills | 82d613b20ae1ef6e8c1951232d8f8edabf784f95 | MIT | Copyright (c) 2026 Emil Kowalski | Animation decision order, easing and duration values, interruptibility, gestures, reduced motion, phone web fixes, Expo motion, worst-case data | Markdown only, no scripts or hooks |
| https://github.com/pbakaus/impeccable | baf94cc174f06237455ae511b7c0fff5ee38390f | Apache-2.0 | Copyright 2025 Paul Bakaus | Surface kinds, craft floor, template tells, hardening, accessibility checks, copy | Hooks on SessionStart, PostToolUse (Edit\|Write) and Stop that run a launcher. The launcher can download a native engine binary from GitHub releases (it checks a SHA-256 pinned in the same repo). The skill pre-approves `npx impeccable *` through allowed-tools |
| https://github.com/Leonxlnx/taste-skill | bada7b70eb0c0f0d59ebfeac5c3022d54646b0eb | MIT | Copyright (c) 2026 Leonxlnx | Plain copy, no invented claims, one focal point, real product content | A Stop hook that runs a Node script with a 600 second timeout, and a large set of Node scripts, some of which fetch from listed external hosts. Also its minimum of eight sections per page, because it widens scope |

## Review method

- Files were fetched at these commits and checked against their Git blob hashes. Nothing was run
  or installed.
- The main guidance texts were read. Scripts were only pattern-scanned, not audited, and are not
  shipped.
- The scan found no hidden bidi or zero-width characters in the Markdown, and no text telling the
  agent to hide things from the user in the parts read.
- This is not a security statement about those projects.

## Updating the guide

Review a new upstream commit by hand, change the guide text (`DESIGN` in `engineering.py`), then
update this table. The guide is never fetched at runtime.
