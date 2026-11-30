# Steamworks pages: what is where (checked 30 Nov 2026)

`steamstore.py pages` lists the shortcuts below. Steam changes its site now and then: when something here is wrong, fix this file
in the Agentic Tools package source and say what you found. Partner pages are Valve confidential: screenshots and backups of
them stay on this computer, never in a repo, a chat with other people or a post.

## Login

- The partner home first shows a "Sign in to Steamworks" panel; its button `#login_btn_signin` opens the account name and
  password fields (`setup` and `open` press it). The person types; you never do. Logged in = cookie `steamLoginSecure`.

## The store page editor (`store`, `description`, `tags`, `sysreqs`, `screenshots`, `capsules`, `library`, `trailers`, `localization`, `publish`)

- `/admin/game/editbyappid/<app>?activetab=tab_...` redirects to `/admin/game/edit/<store item id>`. It is **one page with
  tabs and one form**: every tab's fields are in the page at once (closed tabs are hidden: `snapshot --all`, `--grep`), and
  **every Save button submits the whole form** (`/admin/game/save/<id>`). Saving only makes a draft; nothing goes live.
- Each text field has a language select next to it (`#..._select`); the default view is English. Other languages keep their
  own text: a new English text leaves old translations in place, so tell the person which languages still hold the old text
  (the Localization tab downloads and uploads all text as JSON).

### Description tab

| What | How |
| --- | --- |
| Short description (300 max) | `#app_content_short_description__textarea`: `fill` |
| About This Game | A rich text editor, `[contenteditable=true]`, with no BBCode source view. Replace it with `paste "[contenteditable=true]" --file about.bbcode --bbcode` (the tool converts BBCode to formatting and pastes; plain `fill` does not work). The editor stores BBCode per language in hidden `input[name="app[content][about][english]"]`: click any other field, then read that input with `eval` to check. It writes paragraphs as `[p]...[/p]` and list items as `[*][p]...[/p][/*]`; that is normal. |
| Reviews box | `app[content][reviews][N][site]`, `[url]`, `[score]` and the quote `#app_content_reviews_N_quote__textarea`; "Add review" adds a row |
| Save | the `Save` submit button at the bottom of the tab |

### Basic Info tab

- System requirements: `#app_content_sysreqs_windows_min_osversion__textarea` (pattern `..._{windows|mac|linux}_{min|rec}_{osversion|processor|graphics|soundcard|vrsupport|notes}__textarea`); memory, DirectX and storage are separate controls next to them (snapshot `--grep` the label).
- Tags: section `#genre_form` (shortcut `tags`). Not yet walked through: snapshot it and add what you learn here.

### Graphical Assets tab, Screenshots (`screenshots`)

- Upload: the drop zone's file input `input[type=file][accept*="image/png"]` (multiple files): `upload "input[type=file][accept*='image/png']" a.jpg b.jpg`. Steam sorts uploads by size into the right category.
- Per screenshot N: category `select[name="app[assets][screenshots][N][category]"]` (Gameplay ...), the all-ages switch
  `#checkbox_app_assets_screenshots_N_all_ages_` (a styled link: `click`), a delete link (`DeleteScreenshot(...)`: only when
  the person asked to remove screenshots). Order: drag the thumbnails (not yet automated: try Playwright drag via `eval`, then
  check the order after a reload). Steam requires at least 5 Gameplay screenshots marked suitable for all ages (table at the bottom).
- Save with `Save Changes`.
- Capsules (`capsules`): before an upload Steam asks whether this is a temporary override for an event or sale, or the base
  art; choose the base art unless the person said it is for an event.

### Publish tab (`publish`)

- **View Diffs**: saves and shows what differs from the live page. Safe; use it to show the person what will go live.
- **Revert Changes**: throws away all saved, unpublished work at once, **with no confirmation**. Guarded in the tool.
- **Publish to public**: makes all saved changes live. Guarded in the tool. Only when the person asked in this request.
- Publishing history: earlier published revisions with View links.

## Other pages

- `landing` (`/apps/landing/<app>`): the app's dashboard with links to everything, including a checklist of what the store page still lacks.
- `traffic` (`/apps/navtrafficstats/<app>`): store visits and wishlist traffic (read only).
- `store-live`: the public store page, to check what visitors see after a publish (it can take a few minutes to update).
