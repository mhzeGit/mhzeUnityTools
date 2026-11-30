---
name: steam-store
description: Change a game's Steam store presence in Steamworks for the person - store page text (short description, About This Game, reviews box), screenshots, trailers, capsule art, tags, languages, system requirements, events - by driving a dedicated Chrome that stays logged in to Steamworks (tools/steamstore/steamstore.py). Use when asked to update, fix, upload to, read or check the Steam page, Steamworks store settings, Steam tags, Steam screenshots or Steam capsules. Saves drafts; publishes only when the person says so in that request.
---

# Steam store changes through Steamworks

Steamworks has no API for store pages, so this skill drives the real partner site in a Chrome window with its own profile.
The person logged in there once (`setup`); the login is kept, so normally nobody logs in again. All commands:
`python tools/steamstore/steamstore.py <command>` (if a project lacks it: `~/.agentic-tools/steamstore/steamstore.py`).
`steamstore.py --help` lists them; any command opens the browser if it is closed.

## What the person decides, what you do

- **You may**: open, read, back up, fill fields, upload files, reorder, and press the page's **Save** buttons. Saved changes in
  Steamworks are a draft until published, so saving is safe.
- **Only when the person asked for it in this request**: **Publish** (makes the draft live for every visitor), **Revert
  Changes** (throws away every saved, unpublished change at once, with no confirmation), deleting screenshots, trailers or
  art, removing tags. `click` and `eval` refuse publish, revert, release and submit without `--allow-publish`.
- **Never**, even when asked in passing: type a password or Steam Guard code (the person logs in in the window), change price,
  discounts, release state or date, the app's type, builds, depots, branches, keys, partner users, payments, tax or legal pages.
  For those, say what to change and where; the person does it.
- If a page shows the login, Steam Guard, or "Confirm on your mobile": stop, tell the person what the window is waiting for,
  and continue after they say done.

## Workflow

1. `status`: browser up, `logged_in`, default app. Not logged in: `open landing`, ask the person to log in in that window
   (tick *Remember me*), wait for "done". First time ever on this computer: `setup --app <id> --name "<game>"` (the person logs
   in once; it waits up to 10 min).
2. Get the new content first. The project's marketing doc (a marketing row in `AGENTS.md`, often `Docs/MARKETING*.md`) says
   where paste-ready store copy and screenshots live. Never invent claims (hours, endings, controller support, languages):
   use the project's facts or ask.
3. `open store` (or another page: `pages` lists them; [references/steamworks-pages.md](references/steamworks-pages.md) says
   what is where and the quirks of each page). Then `snapshot` (add `--grep about` to find one field, `--all` for hidden
   languages and closed tabs, `--text` for the page's words).
4. **`backup` before the first change** on every page. It saves every field (all languages) to
   `~/.agentic-tools/steamstore/backups/<app>/`; say its path in your report. To undo, `fill` the old values back from it.
5. Change: `fill REF --file text.txt` for plain fields (write long text to a file first), `paste REF --file x.bbcode --bbcode`
   for rich text editors (About This Game), `select`, `check`, `upload REF FILE...`, `click REF`. Refs are the snapshot's
   numbers and die when the page changes: snapshot again after every click that reloads or opens something. A Playwright
   selector (`"#id"`, `"input[value='Save']"`) works as a ref too.
   **One browser command per shell call, never chained** (`a && b; c`): every command acts on whatever page is in front, so
   after a failed `open` the next `click` lands on the old page. Read each result, check the URL, then send the next.
6. Save with the page's own Save button, then verify: reload (`open store`), `read REF` the fields you changed and compare
   with what you meant to write. Take `shot` (or `shot --full`) and show it to the person.
7. Report: what changed, the backup path, that it is saved but **not published**, and what the person should look at
   (Steamworks shows a preview). Ask whether to publish. Publish only on a yes, through the Publish page, and only what was
   asked; the Publish page lists every pending change, including any the person made by hand.

## Good to know

- One browser, one profile, one Steam login for every project on this computer; `--app NAME|ID` picks the game
  (`setup` again adds another one). Close the window or leave it: `close` keeps the login.
- The window is a normal Chrome the person can watch and use. Do not fight them: if the page changed under you, snapshot again.
- Text: keep the Steam limits (short description 300 characters), keep the person's voice, no AI-sounding filler, no spoilers.
  Screenshots: 1920x1080 or larger, 16:9; Steam shows the first four in search hovers, so order matters.
- When a page behaves differently from the reference (Steam changes its site), work it out with `snapshot --text`, `shot` and
  `eval`, finish the task, then correct `references/steamworks-pages.md` in the Agentic Tools package source (not the
  installed copy) so the next agent knows. Add a page you found with `page add NAME URL` (`{app}` for the id).
