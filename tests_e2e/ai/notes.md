# Notes

## Scope

The Notes product (`apps/notes`, issue #260, foundation: PR 2 of 6, renewals: PR 3, sharing: PR 4, search and
saved filters: PR 5, the JWT API and the CLI: PR 6): Markdown notes with a live-preview editor, tags, versions, free
slots, creation billing and renewals, archive and Trash, share links and the public pages, search and saved filters,
and the JWT API and `inv notes` CLI over all of it:

- the sidebar (a **New note** button, a "Search notes" box, then Notes, Archived, Trash, Tags, Settings, then the saved
  **Filters** with their counts; a row of scrolling links on phones);
- the lists **Notes** `/notes/` (manual drag-and-drop order, the sort bar, the tag filter, 50 per page),
  **Archived** `/notes/archived/` and **Trash** `/notes/trash/` (days left, Restore, Delete forever);
- the note page `/notes/<id>/`: title, tag chips with the "Edit tags" popover, the rendered content (coloured code
  blocks, tables, checklist boxes, links), the buttons Edit, History, Duplicate, Download, Copy, Archive, Move to trash,
  and the banners for the Trash and a locked note;
- the editor `/notes/new/` and `/notes/<id>/edit/`: the view switch (Content, the default; Content + preview, side by
  side from 1024 px wide and stacked below; Preview) and the live preview, Save, Ctrl+S / Cmd+S, the unsaved-changes warning, the cost confirmation of a note that is not free and
  the **conflict panel** of an edit that lost a race;
- history `/notes/<id>/history/` (who and when, view, restore) and the one-version page;
- tags `/notes/tags/` (add, edit in place, colour, description tooltip, reorder, delete);
- billing: the first 5 notes a user has outside the Trash are free for as long as they live; every other note costs 1
  credit to create and 5 credits every 365 days after that: the daily `notes.renew` job charges the renewal silently,
  **locks** a note whose renewal the balance can't cover (read-only, nothing deleted), unlocks it when credits arrive
  (oldest first) and warns 7 days ahead; the note page says "Free" or "Renews <date>" (NOTES-16 to NOTES-19);
- sharing (NOTES-21 to NOTES-26): the owner's **Share** panel (links that are read-only or editable, a label, an expiry,
  a QR code, revoking), the public pages `/n/<code>` (the note, **Raw**, **Download**, **QR code**, **Duplicate** for a
  signed-in visitor, the neutral page every dead link shows), editing through an editable link (content only, the
  conflict panel, who is recorded), reporting a note, and an admin's takedown as the owner sees it;
- search and saved filters (NOTES-27, NOTES-28): `/notes/search/` (glob and regular expressions over titles and
  content, the scope, tags, sharing and updated filters, snippets), **Save as filter**, the sidebar's **Filters** with
  their counts and `/notes/filters/` (rename, reorder, delete, the deleted-tag notice);
- the JWT API `/api/notes/` and the `inv notes` CLI (NOTES-29 to NOTES-34): the same notes, versions, links, tags and
  saved filters over HTTP, the version a save must carry, the 409 of a conflict, the cost a client confirms with
  `expected_cost`, and a status code per kind of refusal;
- images (issue #407, NOTES-35 to NOTES-42): adding them in the editor (button, drop, paste), the Images section of a
  note (copy reference, download, delete), shrinking and Undo, the **Settings** page, images on shared notes, paused
  image storage, duplicating and deleting, the API and the CLI;
- access control: logged-out visitors and another user's notes, tags and versions.

The staff side
of reports and takedown is in `admin.md` (ADM-60, ADM-61) and the owner's edit notice in `notifications.md` (NOTIF-30). The
renewal cases use shell steps: the scheduler does not run on the test server, so the daily job is run by hand. The two
emails and three notices they cause are checked in full in `emails.md` (MAIL-24, MAIL-25) and `notifications.md`
(NOTIF-27 to NOTIF-29).

## Preconditions

- The test server is running at `http://localhost:8765`, freshly restarted, as described in [`README.md`](README.md).
  Rate limiting is off.
- **Prices** are the defaults: **5 free notes**, creation price **1 credit**. `qa.user@example.com` has 100 credits,
  `qa.broke@example.com` has none. Cases that need "the free slots are full" fill them (NOTES-12) or lower **Free notes**
  in the admin (`/admin/notes/notessettings/`, as `qa.admin@example.com`, in another browser context).
- Dates and times follow the account's format (a seeded account is `mm/dd/yyyy` + 12-hour); a time on a page is shown
  in the browser's own zone.
- **Shell steps** run `python tests_e2e/ai/manage.py [--port <port>] shell -c "..."` from the repo root (see the README).
  Without a shell, mark them **BLOCKED (needs-setup)**.
- Cases run in order; later ones reuse notes created earlier. A note's id is the UUID in its URL.

## Test data

| Name | Value |
|---|---|
| Main user | `qa.user@example.com` / `QaE2e-Passw0rd!` (100 credits) |
| Broke user | `qa.broke@example.com` / `QaE2e-Passw0rd!` (0 credits) |
| Admin | `qa.admin@example.com` / `QaE2e-Passw0rd!` |
| Visitor | a private/incognito browser context where nobody is logged in |

`CONTENT_A` (type it into the editor with real line breaks):

````
# Shopping

```python
def total(prices):
    return sum(prices)
```

| item | qty |
|:-----|----:|
| eggs | 12  |
| milk | 2   |

- [ ] buy eggs
- [ ] buy milk
````

Record as you go: `N_A` (the id of `Shopping list`), `N_B`, `N_C`, ... the notes created below.

---

### NOTES-01 Access control and the empty states

**Purpose:** every page needs a login and a new account starts empty.
**Preconditions:** a brand-new account `qa.notes.<random>@example.com` (register, confirm; it gets welcome credits) is
signed in in Context A; Visitor has no session.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: open `/notes/`, `/notes/new/`, `/notes/archived/`, `/notes/trash/`, `/notes/tags/`, `/notes/search/?q=a` and `/notes/filters/`. | Each redirects to `/account/login/?next=...`. |
| 2 | Context A: open `/`. | The header has a **Notes** link (icon `fa-note-sticky`) and the home page a **Notes** card, "Markdown notes with code blocks, tags and share links.", opening `/notes/`. |
| 3 | Open `/notes/`. | Tab title `Notes - ZipTrigo`; heading **Notes**; the sidebar has a primary **New note** button, a "Search notes" box (a `?` help button, **Regex** and **Include archived** checkboxes), the entries Notes (current, highlighted, `aria-current="page"`), Archived, Trash, Tags, Settings, and below them a **Filters** heading (a link to `/notes/filters/`) with "No saved filters". The list shows the empty state **No notes yet** / "Write your first note." with a **New note** button. The sort bar says **Sort by** Manual (active), Updated, Created, Title. |
| 4 | Open `/notes/archived/` and `/notes/trash/`. | **Nothing archived** with a hint; **The Trash is empty**. The Trash page says "Notes are deleted for good 30 days after being trashed. Credits spent on them are not refunded." The Archived sort bar has **Updated, Created, Title** but no **Manual**. |
| 5 | Open `/notes/tags/`. | Heading **Tags**; the list says "No tags yet. Add your first below." and a **New tag** form. |

### NOTES-02 Create a note: the editor and its live preview

**Purpose:** the editor previews Markdown as you type (colours and tables included), and saving creates a free note.
**Preconditions:** NOTES-01, Context A.

| # | Action | Expected result |
|---|---|---|
| 1 | Click **New note**. | `/notes/new/`, heading **New note**; a **Title** input; above the content a switch of three buttons, **Content** (selected), **Content + preview** and **Preview**; a full-width monospace **Content (Markdown)** textarea and no preview; a hint line listing the Markdown; **Cancel** and **Save**. In devtools' Network tab no request to `/notes/preview/` was made. |
| 1a | Type a few characters into the content, wait a second. | Still no request to `/notes/preview/` (the preview is hidden, so it isn't asked for). Clear the content. |
| 1b | Click **Content + preview**. | It becomes the selected button; the textarea on the left and a **Preview** pane on the right (from 1024 px wide; stacked under the textarea below that). The preview says "Nothing to preview yet." |
| 2 | Type `Shopping list` as the title and type `CONTENT_A` into the content. | About half a second after you stop typing the preview shows a heading **Shopping**, a code block with **coloured** Python (`def` and `return` in one colour, the rest in another; the block is light gray on a light theme), a table with the header cells `item` and `qty` (the `qty` column right-aligned) and two unticked checkboxes. Nothing flickers while typing. |
| 3 | Append a line `<script>alert(1)</script>` to the content. | The preview shows it as plain text (raw HTML is never rendered); no script runs. |
| 3a | Click **Preview**, then **Content**, then **Content + preview**. | **Preview**: the textarea and its hint are gone, the preview fills the width (if the focus was in the textarea it moves to the preview, not the top of the page). **Content**: the textarea is back, the preview gone. **Content + preview**: both again, the preview showing the current text. The text is never lost. |
| 4 | Remove that line and press **Ctrl+S** (**Cmd+S** on a Mac) with the focus in the textarea. | The note is saved exactly as if **Save** was clicked (see step 5); the browser's own "save page" dialog does not open. |
| 5 | (If step 4 did not save, click **Save**.) | The page goes to the note page `/notes/<id>/`; a flash message **Note created.**; no "leave page" warning appeared. Record `N_A`. |
| 6 | Look at the note page. | Tab title `Shopping list - Notes - ZipTrigo`; heading **Shopping list**; "Updated <time>" (in your zone); **No tags** and an **Edit tags** button; the buttons **Edit**, **History**, **Duplicate**, **Download**, **Copy**, **Archive**, **Move to trash**; the content as in the preview, with the code coloured, the table (a thin border, header cells bold) and two enabled checkboxes whose accessible names are `buy eggs` and `buy milk`. Hovering the code block shows a **Copy** button on it. |
| 7 | Narrow the window below 1024 px and open `/notes/new/`. | The same three buttons (they may wrap); **Content** is selected. **Content + preview** shows the preview stacked under the textarea, **Preview** only the rendered text. |
| 8 | On `/notes/new/`, type `x` into the title and then click the **Notes** sidebar link. | The browser asks whether to leave the page (unsaved changes). Cancel the question, clear the title (the form is as it opened) and click **Notes**: no question. |
| 9 | On `/notes/new/`, click **Save** with an empty title. | Nothing is created. The red box above the form says `Title: Give the note a title.` and the same message shows under the Title input (red border; keyboard focus on it). |
| 10 | Paste 201 characters into the Title and click **Save**. | `Title: Keep the title to 200 characters or fewer.` Nothing is created. (The input's own limit may also stop the typing at 200.) |
| 11 | Put 50,001 characters into the content (the textarea may stop at 50,000: build the text with a script `document.querySelector('#note-content').value = 'x'.repeat(50001)` and click Save). | `Content: Keep the note to 50,000 characters or fewer.` Nothing is created. |

### NOTES-03 The note page: ticking boxes, copy, download

**Purpose:** checklist boxes save on the rendered note; Copy and Download give the raw Markdown.
**Preconditions:** NOTES-02; Context A on `N_A`.

| # | Action | Expected result |
|---|---|---|
| 1 | Tick **buy eggs**. | The box stays ticked without a page reload (and the page keeps its scroll position); no message. |
| 2 | Reload the page. | **buy eggs** is ticked, **buy milk** is not. |
| 3 | Open **History** (`/notes/<id>/history/`). | Version 1 only, marked **Current**, "by You": ticking the box changed the note but, being the same editor within ten minutes, did not add a version. |
| 4 | Back on the note, click **Copy**. | The button reads **Copied** for two seconds. Paste into the title box of `/notes/new/` or any text field: the note's Markdown (starting `# Shopping`, with `- [x] buy eggs`). |
| 5 | Click the **Copy** button on the code block. | It reads **Copied**; pasting gives only the Python code (`def total(prices):` ...). |
| 6 | Click **Download**. | A file `shopping-list.md` downloads, containing the Markdown. Opening `/notes/<id>/download/` directly shows the same as an attachment. |
| 7 | Edit the page's HTML in devtools so a checkbox's `data-index` is `9`, tick it. | A red message `Item: That checklist item no longer exists.` appears above the tags; nothing changes. |

### NOTES-04 Edit a note, and the conflict panel

**Purpose:** a save of an out-of-date note is refused and the person merges by hand.
**Preconditions:** NOTES-02; Context A on `N_A`; a second tab B (same account) for the race.

| # | Action | Expected result |
|---|---|---|
| 1 | Tab A: click **Edit** and choose **Preview**. Tab B: open `/notes/<N_A>/edit/` too. | Both editors open with the current text on **Content**; tab A shows only the rendered preview. |
| 2 | Tab B: change the content to `from tab B` and **Save**. | Saved: flash **Saved.** on the note page. |
| 3 | Tab A: change the content to `from tab A`, change the title to `Shopping list (A)` and click **Save**. | The page stays; the editor is replaced by itself with a yellow panel: **This note was changed by someone else while you were editing.**, "Your text is kept below...", a block **Current version (title: Shopping list)** with `from tab B`, a **Copy current version** button, and the buttons **Save mine anyway** and **Discard my changes**; the normal Save / Cancel buttons are hidden. The textarea still holds `from tab A` and the title `Shopping list (A)`; the view moved from **Preview** to **Content + preview** (so your own text is visible next to the panel) and the preview shows `from tab A`. |
| 4 | Click **Copy current version** and paste somewhere. | `from tab B` (the stored text). |
| 5 | Click **Discard my changes**. | The editor reloads with the stored text `from tab B`; no "leave page" question (the discard was deliberate). |
| 6 | Make the conflict again (tab B saves `again from B`, tab A edits and saves). Click **Save mine anyway**. | Saved: the note page shows tab A's text and title `Shopping list (A)`. |
| 7 | Open **History**. | Versions: 1 ("by You", the first text), 2 (tab B's save, "by You"), 3 (tab A's text) and the numbers keep counting; newest first, the newest marked **Current**. (Saves by the same person within ten minutes overwrite the newest version, so fewer rows than saves is expected.) |
| 8 | Click **Edit**, change nothing, and click **Save**. | **Saved.** and the note page; no new version, "Updated" unchanged. |
| 9 | In tab A's editor, change something; in tab B press **Move to trash** on the same note; then **Save** in tab A. | `This note is in the Trash.` in the red box; nothing is saved. Restore the note from the Trash (NOTES-10 step 4) before going on. |

### NOTES-05 History: view and restore a version

**Purpose:** the owner can read an earlier version and restore it; restoring keeps what it replaced.
**Preconditions:** NOTES-04. To get versions that do not coalesce, use a shell step first (an editor's saves within ten minutes
overwrite the newest version): **(shell step)** `python tests_e2e/ai/manage.py shell -c "from datetime import UTC, datetime; from apps.notes.models import NoteVersion; NoteVersion.objects.all().update(updated_at=datetime(2020, 1, 1, tzinfo=UTC))"`.

| # | Action | Expected result |
|---|---|---|
| 1 | On `N_A` click **Edit**, set the content to `version four text`, **Save**. | Saved. |
| 2 | Open **History**. | A new top row **Version N**, **Current**, "by You"; the one below it has a **View** and a **Restore** button; the **Current** row has **View** only. |
| 3 | Click **View** on an older row. | `/notes/<id>/history/<version id>/`: that version's title and rendered content, "Version N, <time> by You", a link **Back to the history** and a **Restore this version** button (none when it is the current one). |
| 4 | Click **Restore this version**, then **Restore** in the dialog (`Restore version N?`, "The note's title and content become what they were in version N. The current version stays in the history."). | The note page with the older text and title; a flash **Restored version N.** |
| 5 | Open **History**. | One more row than before, **Current**; the text that was replaced is still listed. |
| 6 | Open another user's note's history URL (use a note id of `qa.admin`'s, NOTES-14). | A 404 page. |

### NOTES-06 Tags

**Purpose:** Notes' own tags: managed like To-do's labels, but a separate set.
**Preconditions:** Context A; the user has a To-do label named `Home` (TODO-xx or create one at `/todo/labels/`).

| # | Action | Expected result |
|---|---|---|
| 1 | `/notes/tags/`: add the tag `Work` with colour `#336699` and description `Office things`. | The list shows a row with the chip **Work** (blue), "0 notes" and the description in muted text; the form is cleared of errors. |
| 2 | Add `Home`. | It is added even though a To-do label `Home` exists (separate sets). |
| 3 | Add `work`. | Red `Name: You already have a tag with this name.` (also under the Name field). Nothing is added. |
| 4 | Add a tag with an empty name; then one named with 51 characters; then one with colour `red` (edit the input's value in devtools). | `Name: Name is required.`; `Name: Name is too long (at most 50 characters).`; `Colour: Use a colour like #8fa89e.` |
| 5 | Click the pencil on `Home`, change the name to `House` and the colour, Save. Then click the pencil and Escape. | The row updates; after the Escape the inputs go back to the saved text. |
| 6 | Hover the `Work` chip anywhere. | The tooltip shows `Office things`. |
| 7 | Tab to the drag handle of `House` and press Up. | `House moved to position 1 of 2.` (screen-reader text); the order is kept after a reload. |
| 8 | On `N_A`'s page click **Edit tags**, tick `Work` and `House`. | The chips appear next to the button as each box is ticked (no reload, the popover stays open); untick `House`: its chip goes. Press Escape or click outside: the popover closes. |
| 9 | Open `/notes/` and look at `N_A`'s row. | The chip **Work** is on the row. A **Tag** row above the list offers **All**, **House**, **Work**; clicking **Work** shows only tagged notes and the URL gets `?tag=<id>`. |
| 10 | On `/notes/tags/` the `Work` row says "1 note"; click its trash icon and confirm the dialog (`Delete tag`, "Are you sure you want to delete Work? 1 note uses it; they keep their other tags."). | The page reloads with **Deleted the tag Work. Its notes keep their other tags.**; `N_A` is intact without the chip. |
| 11 | In dark mode, look at a chip with a dark colour such as `#0000ff` (add the tag `Dark blue`). | The chip text is lightened until it is readable on the dark card. |

### NOTES-07 The list: manual order, sorts, the tag filter and paging

**Purpose:** the list is in the owner's drag-and-drop order, with other sorts and a filter available.
**Preconditions:** Context A with three more notes created from `/notes/new/`: `Alpha`, `Bravo`, `Charlie` (in that order).
A tag `Work` on `Bravo` only. Notes are free (5 free slots: `Shopping list` + 3 = 4 used).

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/notes/`. | Newest first: Charlie, Bravo, Alpha, Shopping list. Each row has a **drag handle** (six dots), the title (a link), an excerpt of the text without Markdown marks (e.g. `Shopping def total(prices): return sum(prices) item qty ...`), tag chips and `Updated <time>`. The excerpt is one line and ends in `…` when long. |
| 2 | Drag Alpha above Charlie with the mouse. | The row moves with an animation; a reload keeps the order Alpha, Charlie, Bravo, Shopping list. |
| 3 | Tab to Bravo's handle (a role=button named `Reorder Bravo: use the up and down arrow keys`) and press Down. | It moves one place (to the bottom); the focus stays on the handle; `Bravo moved to position 4 of 4.` is announced and one request saves the move. Press Down again: `Bravo is already last.` and no request. |
| 4 | Click **Title** in the sort bar. | A to Z; the active sort shows an arrow icon (screen reader: `, sorted ascending`) and its tooltip says **Click to sort descending**; there are **no drag handles**; the URL is `/notes/?sort=title`. |
| 5 | Click **Title** again. | Z to A; `?sort=title&dir=desc`; the tooltip now says **Click to sort ascending**. |
| 6 | Click **Updated**, then **Created**, then **Manual**. | Updated: newest edit first (`N_A` was edited last); Created: newest first; Manual: your drag order again, with the handles, and the URL has no `sort`. |
| 7 | Click **Work** in the tag row. | Only Bravo. No drag handles (a filtered list cannot be reordered). The sort links keep `tag=`. |
| 8 | Open `/notes/?tag=junk` and `/notes/?tag=<another user's tag id>`. | The full list (an unknown tag is ignored). |
| 9 | (shell step) create 51 more notes: `python tests_e2e/ai/manage.py shell -c "from apps.accounts.models import User; from apps.notes.services import create_note; u=User.objects.get(email='qa.user@example.com'); [create_note(u, title=f'Bulk {n:02}') for n in range(51)]"` with the creation cost confirmed by the shell (the user has the credits; use `expected_cost=None`). Reload `/notes/`. | `Page 1 of 2` with 50 rows; **Next** goes to `?page=2` (via htmx, the URL updates) with the rest; **Previous** goes back. |
| 10 | Open `/notes/list/?view=trash` in the address bar. | A redirect to the full page `/notes/trash/` (the partial is only for htmx). |

### NOTES-08 Free slots and what a note costs

**Purpose:** a note created while the user has fewer than 5 notes outside the Trash is free; otherwise it costs 1 credit,
confirmed first. Trashing a free note frees its slot; a paid note never becomes free.
**Preconditions:** a **fresh** account `qa.notes.<random>@example.com` (1,000 welcome credits), Context A. Clean state: no notes.

| # | Action | Expected result |
|---|---|---|
| 1 | Create five notes `Free 1` ... `Free 5` (each: title only, **Save**). | Each saves at once, no cost question; the balance (the credits history page `/billing/credits/`) is unchanged: no ledger line from Notes. |
| 2 | Click **New note**, type `Paid 6`, click **Save**. | Nothing is created yet. A yellow panel appears above the buttons: "Your free notes are all in use, so this one costs **1 credit** to create, then 5 credits every 365 days. Your balance is <n> credits." and a button **Create the note for 1 credit**. |
| 3 | Click **Create the note for 1 credit**. | The note is created (**Note created.**); the balance is down by 1; the ledger has `Notes: "Paid 6"` (-1, source Notes). |
| 4 | Open **Duplicate** on `Free 1`. | A dialog `Duplicate this note?` "Your free notes are all in use, so the copy costs 1 credit." with **Duplicate for 1 credit** and **Cancel**. Confirm: a new note `Free 1 (copy)` opens (flash **Note duplicated.**), no tags; balance down by 1. |
| 5 | Move `Free 1` to the Trash (its page, **Move to trash**). | Flash **Note moved to the Trash.**; the note page now shows a red banner **This note is in the Trash.** with "It is deleted for good in 30 days. Restore it to edit it again." |
| 6 | Create `After trash`. | Free again: no cost question (the trashed free note freed its slot). Then create another: it asks for 1 credit again (the slots are full). |
| 7 | Open the Trash: `Free 1`'s row. | Its **Restore** button opens a dialog `Restore this note?` "Your free notes are all in use, so restoring this one makes it a paid note: it costs 1 credit." (**Restore for 1 credit**). Cancel. |
| 8 | Trash `After trash` (a free note: that frees a slot). Open the Trash: `Free 1`'s **Restore** now has no dialog; click it. | `Free 1` is restored free: flash **Note restored.**, redirected to its page, no ledger line. |
| 9 | Trash `Paid 6` and restore it. | Restored without a charge (it is paid through a year from its creation). |
| 10 | Admin (another context): set **Free notes** to `0` in `/admin/notes/notessettings/`. In Context A, open **New note**, type a title and click **Save**: the cost panel quotes 1 credit (do not confirm yet). In the admin set **Creation price** to `2`. In Context A click **Create the note for 1 credit**. | Nothing is charged or created: the panel is replaced by a new one quoting **2 credits** (the cost changed since the person saw it). Restore the settings (Free notes 5, Creation price 1). |
| 11 | As `qa.broke@example.com` (0 credits, with five notes made through a shell step) create a sixth: confirm the cost. | A red `You don't have enough credits for this note.` with a **Top up your credits** link to `/billing/credits/`; no note is created; no ledger line. The cost panel (before confirming) also shows the **Top up your credits** link next to the button. |
| 12 | As admin set **Max notes per user** to `3`; then as a user with 3 notes outside the Trash click **Save** on a new note. | `You have too many notes. Delete some first.` with no cost question; restore the setting. |

### NOTES-09 Archive and unarchive

**Purpose:** archived notes leave the main list and have their own view; nothing is lost.
**Preconditions:** Context A with notes from NOTES-07.

| # | Action | Expected result |
|---|---|---|
| 1 | On a row's menu (three dots) of `Alpha` choose **Archive**. | The page reloads on `/notes/`; **Note archived.**; Alpha is not in the list. |
| 2 | Open `/notes/archived/`. | Alpha is there (no drag handles); the sort bar has no **Manual**. The note page shows an **Archived** pill and the button **Unarchive**. |
| 3 | Edit the archived note and save. | Works (an archived note is editable). It stays in Archived. |
| 4 | Open the row menu on the Archived page: **Unarchive**. | **Note moved back to your notes.**; Alpha is on `/notes/` again in its place by position. |
| 5 | The sidebar: with `Alpha` archived, the **Archived** entry is highlighted on its page and **Notes** is not. | Right. |
| 6 | Archived notes still hold their free slot. | Archive five free notes: **New note** still asks for the cost (NOTES-08 step 2). |

### NOTES-10 Trash, restore and delete forever

**Purpose:** deleting moves a note to the Trash for 30 days; restoring brings it back; deleting forever ends it.
**Preconditions:** Context A.

| # | Action | Expected result |
|---|---|---|
| 1 | Row menu of `Charlie` > **Move to trash**. | **Note moved to the Trash.** on `/notes/`; Charlie is gone from the list. |
| 2 | Open `/notes/trash/`. | Charlie's row: "deleted in 30 days" (muted), a **Restore** button and a trash icon button. No drag handle, no sort bar, no tag row. |
| 3 | Open Charlie's page. | Red banner **This note is in the Trash.**; the buttons **Download**, **Copy**, **Restore**, **Delete forever** only (no Edit, History is also hidden, no tags popover). Its checkboxes (if any) are disabled. |
| 4 | Click **Restore**. | **Note restored.**; the note page without the banner. (A note with active share links says so: NOTES-21 step 16.) |
| 5 | Trash it again; on the Trash page click the trash icon. | A dialog `Delete forever`, "Are you sure you want to delete Charlie forever? This can't be undone." |
| 6 | Confirm. | **Note deleted for good.** and back on `/notes/trash/`, Charlie gone; opening its old URL is a 404. |
| 7 | Open the URL of a note that is **not** in the Trash with `/delete/` appended through a form POST (devtools). | A 404 (only a trashed note can be deleted forever). |
| 8 | (shell step) make a note look 31 days in the Trash and run the job: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.notes.models import Note; from apps.notes.jobs import purge_trash; n=Note.objects.filter(title='Bravo').first(); Note.objects.filter(pk=n.pk).update(deleted_at=timezone.now()-timedelta(days=31)); purge_trash()"`. Reload `/notes/trash/`. | Bravo is gone. A note trashed 29 days ago would have stayed. |
| 9 | `/admin/core/scheduledjob/` as admin. | A job `notes.purge_trash` exists (once the scheduler has run it; its page describes it as deleting notes in the Trash longer than the Trash period). |

### NOTES-11 Duplicate

**Purpose:** a copy of a note: same content, no tags, no history, a normal new note.
**Preconditions:** Context A; a note with a tag and two versions.

| # | Action | Expected result |
|---|---|---|
| 1 | On a note with a tag, click **Duplicate** (a free slot is open, so no dialog). | The new note opens (**Note duplicated.**) titled `<title> (copy)`, same content, **No tags**, **History** shows only version 1. |
| 2 | Duplicate a note with a 200-character title. | The copy's title is cut so it still ends in ` (copy)` and is 200 characters. |
| 3 | Open a trashed note's URL and POST `/duplicate/` (devtools). | A 404. |

### NOTES-12 The cost confirmation is not bypassable

**Purpose:** credits are only spent on the amount the person saw.
**Preconditions:** a user whose free slots are full (NOTES-08 step 6), 1,000 credits.

| # | Action | Expected result |
|---|---|---|
| 1 | Open a note's page and, in devtools, change the `confirm_cost` value of the Duplicate dialog's hidden input to `0` (the dialog posts `confirm_cost`); confirm. | A red flash `Duplicating this note costs 1 credit. Confirm it from the Duplicate button to continue.`; no copy; balance unchanged. |
| 2 | Same for the Restore dialog of a trashed free note with the slots full. | `Restoring this note costs 1 credit. Confirm it from the Restore button to continue.` |
| 3 | In the editor, POST the form with `confirm_cost=7` (edit the panel button's value). | The panel is shown again quoting 1 credit; nothing is created. |

### NOTES-13 Phone width and the dark theme

**Purpose:** the pages work on a phone and in dark mode.
**Preconditions:** Context A; the window 375 px wide, then the theme set to Dark on `/account/`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/notes/`. | The sidebar is a row of links at the top (it scrolls sideways; **New note** is full width above it); rows wrap; nothing is clipped; the row menu opens inside the screen. |
| 2 | Open a note with a wide table and a long code line. | The table and the code block scroll sideways inside the page; the page itself does not. |
| 3 | Dark mode: list, note page, editor, history and tags. | Cards are dark, the code block is dark with its own colours (not white), links are readable, tag chips readable, no white flash. |
| 4 | High contrast and another color scheme (e.g. Ember) on `/account/`, then `/notes/`. | The primary buttons follow the scheme; text stays readable. |

### NOTES-14 Another user's notes

**Purpose:** a note, tag or version that is not yours is a 404, never a 403.
**Preconditions:** MAIN has `N_A`; `qa.admin@example.com` (Context B) has a note `Admin note` and a tag.

| # | Action | Expected result |
|---|---|---|
| 1 | Context A: open `/notes/<id of Admin note>/`, `/edit/`, `/history/`, `/download/`. | Each is a 404 page. |
| 2 | Context A: in devtools POST to `/notes/<id of Admin note>/archive/`, `/trash/`, `/duplicate/`, `/tags/` with the CSRF token. | Each is a 404. |
| 3 | Context A: POST to `/notes/tags/<admin's tag id>/edit/`. | A 404. |
| 4 | Context A: ticking a tag that is not yours in the tag popover (add its id to a checkbox's value in devtools). | A red `Tags: Choose your own tags.`; nothing changes. |
| 5 | Context A: POST `/notes/reorder/` with `ids[]=<id of Admin note>`. | 204 and nothing changes for the admin's note. |

### NOTES-15 No JavaScript

**Purpose:** the pages keep working without JavaScript where they can.
**Preconditions:** JavaScript disabled in the browser.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/notes/new/`, fill the title and content, **Save**. | A normal POST; the note page with **Note created.**. The preview is empty (it needs JavaScript). |
| 2 | Save with an empty title. | The whole editor comes back (status 422) with what you typed and the red message `Title: Give the note a title.`. |
| 3 | On a note page: **Archive**, **Move to trash**, **Restore**. | Each is a plain form: a flash message and a redirect. Duplicate when a cost applies shows `Duplicating this note costs ... Confirm it from the Duplicate button to continue.` (the confirm dialog needs JavaScript). |
| 4 | The tag popover. | Its box list works with a **Save tags** button (the checkboxes do not save on their own). |

### NOTES-16 A paid note renews silently, once per period

**Purpose:** the daily job charges each paid note whose renewal date has passed, one period at a time, with a ledger
line and nothing else; free notes, notes in the Trash and notes not yet due are untouched.
**Preconditions:** a **fresh** account `NOTES_USER` = `qa.notes.renew.<random>@example.com` (1,000 welcome credits),
Context A, with `Free 1` ... `Free 5` (free) and three paid notes `Paid A`, `Paid B`, `Paid C` made as in NOTES-08
(each cost 1 credit). Record the balance as `B0` (the credits history `/billing/credits/`). `<DUE>` below is the shell
step `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.notes.models import Note; Note.objects.filter(user__email='<NOTES_USER>', title='<TITLE>').update(paid_through=timezone.now()-timedelta(hours=1))"`
and `<RENEW>` is `python tests_e2e/ai/manage.py shell -c "from apps.notes.jobs import renew; renew()"`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `Paid A` and `Free 1`. | Under the title, after "Updated ...", `Paid A` says **Renews <mm/dd/yyyy>** (a year from its creation); `Free 1` says **Free**. |
| 2 | Run `<RENEW>` now. | No traceback. Nothing is due: the balance is still `B0`, no ledger line from Notes since the creations. |
| 3 | Run `<DUE>` for `Paid A`, then `<RENEW>`. Reload `/billing/credits/`. | A new line `Notes renewal: "Paid A"` for **-5** (source Notes); the balance is `B0 - 5`. No notification in the bell and no email in `/__e2e__/mail/?to=<NOTES_USER>` (a successful renewal is silent). |
| 4 | Open `Paid A`. | **Renews <date>** is now one year after the old date (about a year from today minus one hour), the note is not locked and is editable. |
| 5 | Run `<RENEW>` again. | No second charge (the note is paid for a year). |
| 6 | Archive `Paid B`, run `<DUE>` for it and `<RENEW>`. | The ledger has `Notes renewal: "Paid B"` -5: archived notes renew like active ones; it is still archived. |
| 7 | Move `Paid C` to the Trash, run `<DUE>` for it and `<RENEW>`. | No charge, no lock, no notification: a note in the Trash on its renewal date is skipped. Open it: the page says **Renewal was due <date>** and the red Trash banner; the Trash row's button is **Restore for 5 credits**. |
| 8 | Click **Restore for 5 credits** and confirm the dialog ("Its renewal fell due while it was in the Trash, so restoring it costs 5 credits."). | **Note restored.**; the ledger has `Notes renewal: "Paid C"` -5; the page says **Renews <a year from now>** and is not locked. |
| 9 | Admin (Context B): `/admin/notes/notessettings/`, **Renewal price (credits)** `0`, save. Run `<DUE>` for `Paid A` and `<RENEW>`. | No new ledger line; `Paid A`'s **Renews** date moved on by a year. Restore the price to 5. |
| 10 | Admin: **Renewal days** `30`, save. Run `<DUE>` for `Paid A` and `<RENEW>`. | -5 and **Renews** about 30 days from the old date. Restore 365. |
| 11 | Set `Paid A`'s date two years back with `Note.objects.filter(...).update(paid_through=timezone.now()-timedelta(days=800))` and run `<RENEW>` twice. | Each run charges one period (-5 each) and moves the date on by a year only; after the second the date is still not in the future (the third run would charge again). |

### NOTES-17 A renewal the balance can't cover locks the note

**Purpose:** when the renewal can't be paid the job locks the note: read-only, nothing deleted, the owner told in the
app and by one email; trashing, deleting, copying and downloading still work.
**Preconditions:** a **fresh** account `LOCK_USER` = `qa.notes.lock.<random>@example.com` (1,000 welcome credits),
Context A, with `Free 1` ... `Free 5` and three paid notes `Lock A`, `Lock B`, `Lock C` (content `- [ ] one`). Admin
(Context B): `/admin/billing/credittransaction/adjust/`, User email `LOCK_USER`, Direction **Spend**, Amount = the
balance minus 7 (leave **7** credits). Use the `<DUE>` / `<RENEW>` steps of NOTES-16 with `LOCK_USER`.

| # | Action | Expected result |
|---|---|---|
| 1 | Run `<DUE>` for `Lock A`, `Lock B` and `Lock C` (set `Lock A` two days back, `Lock B` one day back, `Lock C` one hour back), then `<RENEW>`. | No traceback. With 7 credits: `Lock A` (the oldest) is renewed for 5 (the ledger line `Notes renewal: "Lock A"`), the other two are locked; the balance is 2. |
| 2 | Open `Lock B`. | An amber banner **This note is locked until its renewal is paid.** "You can still read, copy, download and delete it. Nothing was deleted; it unlocks when you add credits." with a **Top up** button to `/billing/credits/`; under the title **Renewal unpaid since <date>**. No **Edit**, **Archive** or **Edit tags** controls; the checkbox `one` is disabled; **Download**, **Copy**, **Duplicate** and **Move to trash** are there. |
| 3 | Open `/notes/<id of Lock B>/edit/` directly and press Save after a change. | A 422 with `This note is locked until its renewal is paid.`; nothing changes. (`/notes/<id>/archive/`, `/tags/` via a form POST give the same message.) |
| 4 | `/notes/`. | The rows of `Lock B` and `Lock C` have an amber lock icon (tooltip "Locked until its renewal is paid"); `Lock A` does not. |
| 5 | The bell. | Two new notifications `Your note "Lock B" is locked` and `Your note "Lock C" is locked`, body "Its renewal of 5 credits (every 365 days) could not be paid. Top up to unlock it."; clicking one opens that note's page. |
| 6 | `/__e2e__/mail/?to=<LOCK_USER>` (reload until it arrives). | **One** email, subject `Some of your notes are locked`, naming both `Lock B` and `Lock C` (see MAIL-24). |
| 7 | Run `<RENEW>` again. | Nothing changes: no new charge, no new notification, no new email (a locked note isn't renewed again). |
| 8 | Move `Lock C` to the Trash, then restore it (the button names the cost, "Restore for 5 credits"; the balance is only 2). | The dialog opens; confirming shows the red `You don't have enough credits to restore this note.` with a **Top up your credits** link; the note stays in the Trash and locked. |
| 9 | Delete `Lock C` forever from the Trash. | **Note deleted for good.** (a locked note can be deleted); the bell no longer has `Your note "Lock C" is locked` (its notice went with the note; `Lock B`'s stays). |
| 10 | (Purge) Lock a note again, trash it, shell: `Note.objects.filter(title='Lock D').update(deleted_at=timezone.now()-timedelta(days=400))` and run `from apps.notes.jobs import purge_trash; purge_trash()`. | The note is gone and so is its `Your note "Lock D" is locked` notification. |
| 11 | (Inactive account) Deactivate a second fresh account with a due paid note and no credits (`User.objects.filter(email=...).update(status='INACTIVE')`), run `<RENEW>`. | The note is locked, but no notification is written for that account (and no email, MAIL-24 step 9); an account with credits is still charged. |

### NOTES-18 Topping up unlocks automatically, oldest first

**Purpose:** a top-up unlocks the user's locked notes without any click, oldest lock first, stopping at the first the
balance can't cover; the locked days are not billed; the notices go.
**Preconditions:** NOTES-17 done up to step 7 but with `Lock C` still locked (re-lock it if you deleted it: make a
new paid note, run `<DUE>` and `<RENEW>`); `LOCK_USER` has 2 credits; Admin in Context B. Make sure `Lock B` was locked
before `Lock C` (`Note.objects.filter(title='Lock B').update(locked_at=...)` a day earlier if needed).

| # | Action | Expected result |
|---|---|---|
| 1 | Admin: **Adjust credits**, User email `LOCK_USER`, Direction **Add**, Amount `3` (balance 5), **Apply**. | "Adjusted credits ...". The background task runs inline on this server. |
| 2 | Context A: reload `/notes/`. | `Lock B` (the older lock) is unlocked: no lock icon; `Lock C` is still locked. The balance is 0 and the ledger has `Notes renewal: "Lock B"` -5. |
| 3 | The bell / `/notifications/`. | `Your note "Lock B" is locked` is **gone** (deleted, not just read); `Your note "Lock C" is locked` is still there. |
| 4 | Open `Lock B`. | No banner, **Edit** is back, **Renews <a year from today>** (a new period starting now, not from the old date); the checkbox works. |
| 5 | Admin: add `10` credits. | `Lock C` is unlocked too (ledger -5), its notice is gone, the balance is 5. |
| 6 | Admin: add `1` credit (a user with no locked note). | Nothing happens to any note; no error. |
| 7 | (A trashed locked note is left alone.) Lock a note again (`<DUE>`, `<RENEW>` with a balance under 5), move it to the Trash, then add 20 credits. | The note stays in the Trash and locked (restoring it pays the renewal: NOTES-16 step 8); the balance is unchanged by the top-up. |

### NOTES-19 The daily job's snapshot rule and the Trash restore of a locked note

**Purpose:** one run does not lock a note and unlock it again at once; restoring a locked note from the Trash pays its
renewal and clears its notice.
**Preconditions:** `LOCK_USER` from NOTES-18 with the balance at 5 and no locked notes (adjust with **Spend** or **Add**);
two paid notes `Snap A`, `Snap B` (create them, 1 credit each; balance 3: add credits to get back to 5).

| # | Action | Expected result |
|---|---|---|
| 1 | Run `<DUE>` for both `Snap A` (two days back) and `Snap B` (one hour back), then `<RENEW>`. | The balance covers one renewal: `Snap A`, the older due date, is renewed (-5, balance 0) and `Snap B` is locked. It is **not** unlocked by the same run (the job never offers a resume to a note it locked itself). |
| 2 | Run `<RENEW>` again twice. | Nothing changes: no new charge, notification or email (the note was already locked before those runs, and a locked note is not renewed again; it is only unlocked when the owner can pay). |
| 3 | Move the locked `Snap B` to the Trash. Add 5 credits in the admin. Open the Trash page. | The note is still locked (a top-up leaves a trashed note alone); its row says **Restore for 5 credits** (the renewal it skipped). |
| 4 | Restore it (confirm). | **Note restored.**; the note is unlocked, **Renews <a year from now>**, the ledger has `Notes renewal: ...` -5, and its `Your note ... is locked` notification is gone. |

### NOTES-20 The renewal warning, seven days ahead

**Purpose:** a user whose balance won't cover the notes renewing in the next 7 days gets one notice and one email per
window; none when the balance covers them.
**Preconditions:** a **fresh** account `WARN_USER` = `qa.notes.warn.<random>@example.com`, five free notes and two paid
notes `Soon A`, `Soon B`; then in the admin **Spend** credits so that exactly 7 remain. `<DUE+n>` is the shell step with
`paid_through=timezone.now()+timedelta(days=n)` in place of the `-hours=1` of `<DUE>`.

| # | Action | Expected result |
|---|---|---|
| 1 | Run `<DUE+3>` for `Soon A` and `<DUE+5>` for `Soon B`; run `<RENEW>`. | Neither is renewed or locked (not due). The bell has `Notes renewal: not enough credits` with the body "2 notes renew in the next 7 days for 10 credits and your balance is 7." linking to `/billing/credits/`; one email `Your notes renew soon` (MAIL-25). |
| 2 | Run `<RENEW>` again. | No second notice and no second email (once per 7-day window). |
| 3 | Admin: add `3` credits (balance 10) and `Spend` back to 7; shell: `NotesAccount.objects.filter(user__email='<WARN_USER>').update(renewal_warned_at=timezone.now()-timedelta(days=8))` and run `<RENEW>`. | A new warning (a new window): the bell still has **one** such entry (the old one was replaced), now new again; one more email. |
| 4 | Admin: add `3` credits (balance 10, exactly the cost), reset `renewal_warned_at` as in step 3 and run `<RENEW>`. | No warning (the balance covers the renewals). |
| 5 | Move `Soon B` to the Trash, spend back to 7, reset the stamp, run `<DUE+3>` for `Soon A` and `<RENEW>`. | No warning (one renewal = 5 credits, balance 7; trashed and free notes don't count). |

### NOTES-21 The Share panel: create, copy, QR code, edit and revoke a link

**Purpose:** the owner makes read-only and editable links, sees their addresses and QR codes, changes and revokes them.
**Preconditions:** Context A as `qa.user@example.com`; a note `Shared note` with `CONTENT_A`; Visitor (no session) in a
private window. Record `LINK_R` and `LINK_E` (the addresses) as you go.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `Shared note`. | A **Share** button between **Edit** and **History**; no **Shared** pill yet. |
| 2 | Click **Share**. | A panel **Share this note** opens above the note ("Anyone who has a link can open the note without signing in. 0 of 10 active links used."): two radios **Read-only** (checked; "Anyone with the link can read, copy and download the note.") and **Editable** ("Anyone with this link can change the note's content."), a **Label (optional)** ("Only you see it."), an **Expires on (optional)** date field and **Create link**; "This note has no links yet." below. |
| 3 | Leave the defaults, label `for Ann`, **Create link**. | The list shows one link: a **Read-only** pill, the label `for Ann`, an address `http://localhost:8765/n/<22 characters>` in mono type, **Copy link**, "Created <date>", and the buttons **QR code**, **Edit**, **Revoke**. A **Shared** pill appears next to the title. Record `LINK_R`. |
| 4 | Click **Copy link**, paste it into the address bar of Visitor's window. | The button says **Copied** for a moment; the pasted text is `LINK_R` (NOTES-22). |
| 5 | Click **QR code**. | A dialog **QR code** ("Scan it with a phone to open this note.") with a black-on-white image, also in dark mode, and the address under it; focus is on **Close**; Tab stays on **Close**; Escape or a click outside closes it and focus returns to the button. A phone scan (or a QR reader) opens `LINK_R`. |
| 6 | Choose **Editable**, label `team`, expiry = tomorrow's date (type it in your date order, or use the calendar), **Create link**. | The new link is listed first (newest) with an **Editable** pill (amber), `team` and "Expires <tomorrow>"; "2 of 10 active links used". Record `LINK_E`. |
| 7 | Expiry `01/01/2020` (any past date), **Create link**. | A red `Expires on: Choose a date that has not passed.` above the form; no link is made. |
| 8 | Click **Edit** on `LINK_R`'s row; change **Editable**, label `Ann edit`, clear nothing, **Save link**. | The row now says **Editable** and `Ann edit`; its address is unchanged. Edit it back to **Read-only**. |
| 9 | Click **Edit** on `LINK_E`, clear the expiry date (the calendar's **Clear**), **Save link**. | The "Expires ..." text is gone from that row. |
| 10 | Click **Revoke** on `LINK_R`; the dialog says "Revoke this link?" / "Anyone who has it can no longer open the note through it. This can't be undone: you can make a new link."; **Revoke**. | **Link revoked.**; the note page reloads with the panel open: `LINK_R`'s row is greyed with a **Revoked** pill and has no QR code, Edit or Revoke; `LINK_E` is still active. |
| 11 | Make links until 10 are active (create 8 more), then try an 11th. | A red `A note can have at most 10 active links.`; revoked links do not count. Revoke the extras. |
| 12 | Close the panel (**Close**), reload the note, open **Notes** (`/notes/`). | The panel stays closed; the note's row on the list has a small link icon (tooltip "Shared by link"). Revoke `LINK_E` too: the **Shared** pill and the row icon disappear (after a reload). |
| 13 | Open a trashed note and a locked note (NOTES-17) that have **no** active link. | Neither has a **Share** button (they can't be shared); a taken-down note neither once its links are revoked (NOTES-26). |
| 14 | Give a note an **Editable** link `LINK_L`, then lock it (NOTES-17) and open it. | No **Shared** pill (the link doesn't work while the note is locked), no link icon on its list row, but a **Share** button. The panel has no create form, no **Edit**, **QR code** or **Copy link**: a line "This note can't be shared right now, and its links don't work while that is so. You can still revoke them." and the link's row with **Revoke** only. |
| 15 | Click **Revoke** on `LINK_L` (the dialog as in step 10). | **Link revoked.**; the row is greyed with **Revoked**. Revoking works the same for a note in the Trash and for a taken-down note: an owner can always kill a link. The **Share** button is gone after a reload (no active link left). Creating or changing a link on that note stays refused (`This note is locked until its renewal is paid.`; the unlocked state is NOTES-18). |
| 16 | Give a trashed note two active links, **Restore** it. | The flash is **Note restored. 2 share links work again.** (one link: `1 share link works again.`; none active: just **Note restored.**), and the **Shared** pill is back. A note unlocked by a renewal or a top-up has no notice of its own: look at its Share panel. |
| 17 | On **Notes** (`/notes/`), open the row menu (the **⋮** button) of `Shared note`. | The menu is **Edit**, **Share**, **Duplicate**, **Archive**, **Move to trash**. **Share** opens the note page scrolled to the panel, which opens on its own. The same item is on the Archived page and on search results; a locked note's row has it only while the note still has an active link, and a row in the Trash has no menu. |

### NOTES-22 The public page of a read-only link

**Purpose:** a visitor with no account reads the note and uses its buttons; nothing about the owner shows.
**Preconditions:** NOTES-21 steps 1 to 3 (an active read-only link `LINK_R` for `Shared note`); `Shared note` has a tag and `CONTENT_A`.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: open `LINK_R`. | The site header (with the sign-in links), the title `Shared note`, "Updated <local time>", the tag chip (name and colour, not a link), the rendered content with the coloured Python block and the table; buttons **Copy note**, **Raw**, **Download**, **QR code**, **Duplicate**; **Report this note** at the bottom. No **Edit**, nothing about the owner's name or email and no label (`for Ann`). The tab title is `Shared note - ZipTrigo`. |
| 2 | In devtools check the response headers and the page source. | `Cache-Control: no-store, private`, `X-Robots-Tag: noindex, nofollow`, `Referrer-Policy: strict-origin`, and `<meta name="robots" content="noindex">`. |
| 3 | The checklist boxes. | Disabled: clicking does nothing. |
| 4 | **Copy note**, paste into a text editor. | The note's Markdown (the content, not the title). **Raw**: the Markdown as plain text in the browser (`text/plain`), no HTML. **Download**: a file `shared-note.md` with the Markdown. |
| 5 | **QR code**. | As NOTES-21 step 5; the address under the image is `LINK_R`. |
| 6 | Open `LINK_R/edit`, `LINK_R/preview` (GET) and POST `LINK_R/checklist` (devtools). | `/edit` is the page **This note isn't available** (404): a read link has no editor. The others give the same page or a 405. |
| 7 | Edit the note as the owner (add a line), reload Visitor's page. | The new text shows at once (the page is not cached). |
| 8 | Archive the note as the owner. | The link keeps working (archiving changes nothing for links). Unarchive it. |
| 9 | A note with a very long content (about 50,000 characters of text) shared by a link. | The page renders (a plain, escaped text if it is over the Markdown limit) and does not fail. |
| 10 | Dark theme in Context A is **not** Visitor's: set the browser to dark (prefers-color-scheme). | The page follows the browser's theme (a visitor has no account setting); the code block and table are readable; the page is readable at 375 px wide (the table scrolls inside the page). |

### NOTES-23 Every dead link shows the same page

**Purpose:** an unknown code, a revoked or expired link, a note in the Trash, a locked note and a taken-down note all give
one neutral page that never says why.
**Preconditions:** NOTES-22; one link per case below (make them as `qa.user`): `L_REV` (revoked), `L_EXP`, `L_TRASH`
(its note in the Trash), `L_LOCK` (its note locked, NOTES-17 or `Note.objects.filter(...).update(locked_at=timezone.now())`), `L_DOWN` (its note taken down in
the admin, ADM-61 step 4), and `L_OK` (alive). Expire `L_EXP` with the shell step
`ShareLink.objects.filter(label='expired').update(expires_at=timezone.now()-timedelta(days=1))`.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: open `L_OK`. | The note (control). |
| 2 | Visitor: open `http://localhost:8765/n/doesnotexist1234567890` and each of `L_REV`, `L_EXP`, `L_TRASH`, `L_LOCK`, `L_DOWN`. | The **same** page every time: no site header, the logo, **This note isn't available** and "The link may have expired, been switched off, or been removed.", a **Go to ZipTrigo** link; HTTP 404; `Cache-Control: no-store, private`. No difference in wording, timing of the page or title between the cases. |
| 3 | The same for `<link>/raw` and `<link>/download` of each. | The same page (404), never the Markdown. |
| 4 | Restore `L_TRASH`'s note from the Trash; unlock `L_LOCK`'s note (add credits, NOTES-18). | Both links work again. `L_REV` and `L_DOWN` never do. |
| 5 | As the owner extend `L_EXP`'s expiry to tomorrow (Share panel, **Edit**). | It works again; a revoked link cannot be edited at all (its row has no **Edit**). |
| 6 | Visitor: open `<L_OK>/` (trailing slash) and a different case of the code. | The slash works; the different case is the neutral page (codes are case-sensitive). |

### NOTES-24 Editing through an editable link

**Purpose:** anyone with an editable link can change the content (not the title); conflicts are caught; the owner sees who.
**Preconditions:** `Shared note` with an active **Editable** link `LINK_E` (NOTES-21 step 6; remove its expiry), the owner in
Context A, Visitor (no session) and `qa.admin@example.com` (Context B).

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: open `LINK_E`. | As NOTES-22 plus an **Edit** button; the checklist boxes are enabled, with a line above them: "This note can be changed through this link. Your changes are saved as 'Someone'." |
| 2 | Click **Edit**. | The editor titled **Edit note** with "You are editing the content of a shared note. Only its owner can change the title." and under it "Your changes are saved as 'Someone'."; the title is a grey read-only box ("The title can only be changed by the note's owner."); no tags; the editor opens on **Content**, and **Content + preview** shows the live preview (side by side from 1024 px wide); **Cancel** returns to the page. |
| 3 | Change the content, **Save**. | The page shows **Saved.** and the new text; the title is unchanged. In devtools POST a different `title` to `LINK_E/edit`: the title still does not change. |
| 4 | Tick a checklist box on the shared page. | It saves (no reload): the box stays ticked after a reload. |
| 5 | Context A (owner): open the note, then **History**. | New rows by **Someone via a shared link** (the edit, and the ticked box if it was more than 10 minutes later or by another editor); **View** shows the text; the oldest row is by **You**. Visitor's page shows nothing about who edited. |
| 6 | Context B (`qa.admin`, signed in): open `LINK_E` and edit the content. | Both the shared page and the editor say "You're signed in: the note's owner will see your account name next to your changes." (the owner, opening their own link, sees no such line). Saved. The owner's History row says `<qa.admin's name> via a shared link`. A second edit by Visitor within 10 minutes is a **separate** row (different editor). |
| 7 | Two editors at once: Visitor opens the editor; Context B saves a change; Visitor then **Save**s. | A red **This note was changed by someone else while you were editing.** panel over the editor with Visitor's text kept in the box, a read-only **Current version** with **Copy current version**, and the buttons **Save mine anyway** and **Discard my changes**; nothing was written. **Save mine anyway** saves it and the owner's History keeps the text it replaced. |
| 8 | The owner opens `LINK_E` themselves and saves. | It is recorded as **You via a shared link** (the owner, through a link), and the owner gets **no** notice for it (NOTIF-30). |
| 9 | The owner restores the version before the edits (**History > Restore**). | The note has the earlier content; the visitor sees it after a reload; the owner's History keeps every version. |
| 10 | The owner revokes `LINK_E` while Visitor has the editor open; Visitor presses **Save**. | The page reloads into **This note isn't available**; nothing was written. |
| 11 | Visitor: save content over 50,000 characters (paste a long text). | The editor stays with `Content: Keep the note to 50,000 characters or fewer.` and the text kept. |
| 12 | Switch `LINK_E` to **Read-only** in the Share panel while Visitor is on the page. | Visitor's next save or tick is the neutral page / a reload; a read link has no **Edit**. |

### NOTES-25 Duplicate from a shared page

**Purpose:** a signed-in visitor copies the note into their own notes; a visitor without a session is asked to sign in.
**Preconditions:** `Shared note` with an active link `LINK_R`; `qa.admin` (Context B) with free slots; a user whose slots are full and 100
credits (NOTES-08 step 6).

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor (no session): open `LINK_R`, click **Duplicate**. | The sign-in page (`/account/login/?next=/n/<code>`); after signing in as `qa.admin` you land on the shared page again. |
| 2 | Context B: click **Duplicate**. | **Note duplicated.**; the new note opens in `qa.admin`'s notes titled exactly `Shared note` (no "(copy)"), same content, **No tags**, History with version 1 only, no links; the owner's note is unchanged. |
| 3 | As the user with full slots: open `LINK_R`, click **Duplicate**. | A dialog "Duplicate this note?" "Your free notes are all in use, so the copy costs 1 credit."; **Duplicate for 1 credit** creates the note and spends 1 credit (the ledger has `Notes: "Shared note"`). |
| 4 | In devtools change the dialog's `confirm_cost` to `0` and confirm. | A flash `Duplicating this note costs 1 credit. Confirm it from the Duplicate button to continue.`; no copy; balance unchanged. |
| 5 | A user with no credits and full slots confirms. | `You don't have enough credits to duplicate this note.` with a **Top up your credits** link. |
| 6 | The owner opens their own link while signed in and duplicates. | A copy is made in the owner's notes (the same rules and cost). |
| 7 | A user who has not accepted the current terms (`User.terms_version=''` by shell) opens a shared page and clicks **Duplicate**. | The shared page itself opens (it is never gated); **Duplicate** goes to the accept-terms page first. |
| 8 | A taken-down or revoked link: POST `<link>/duplicate`. | The neutral page (404); nothing is created. |

### NOTES-26 Reports and takedown, as the reporter and the owner see them

**Purpose:** anyone can report a shared note; an admin's takedown makes the note read-only for its owner and kills its links.
**Preconditions:** `Shared note` with an active link `LINK_R` (read-only) and `LINK_E`; Visitor; the owner in Context A;
`qa.admin` (Context B) for the admin steps (ADM-60, ADM-61).

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: open `LINK_R`, click **Report this note**. | A form opens under it: **Reason** (Choose a reason, Phishing or scam, Malware, Spam, Illegal content, Copyright infringement, Other), **Details (optional)**, **Your email (optional)** ("In case we need to follow up. We won't share it with the owner of the note.") and **Submit report**. |
| 2 | Submit with no reason. | The form stays with a red `Reason` error; nothing is sent. |
| 3 | Choose **Spam**, details `ads`, **Submit report**. | A green **Thank you, your report has been submitted.** (no reload). |
| 4 | Submit again within 10 minutes (reload and report). | `You already reported this note recently. Thank you.`; no second report. After 10 minutes (or from another network) it works. |
| 5 | Submit with `not-an-email` as the email. | A red error under the email field. |
| 6 | The owner revokes the link while the form is open; Visitor submits. | The page reloads into **This note isn't available**; no report is stored. |
| 7 | (Only with rate limiting on, which this server has off: otherwise skip, the unit tests cover it.) Submit 6 reports from one address within an hour. | The sixth is `Too many requests. Please wait a moment and try again.` (429). |
| 8 | Admin takes the note down (ADM-61 step 4) with the reason `Copyright complaint`. Owner: reload the note page. | A red banner **This note was taken down.** "It can no longer be changed, shared or copied, and its links don't work. You can still read, download, trash and delete it." and **Reason:** `Copyright complaint`; the internal note and the reporter appear nowhere. No **Edit**, **Duplicate**, **Archive**, **Edit tags**, no **Shared** pill; a **Share** button only while a link is still active, whose panel says "This note was taken down; its links no longer work." and offers **Revoke** only; the checkboxes are disabled; **Download**, **Copy**, **History** (no **Restore**) and **Move to trash** are there; the list row has a red ban icon (tooltip "Taken down"). |
| 9 | Owner: open `/notes/<id>/edit/` directly. | Redirected to the note with the flash `This note was taken down and can no longer be changed.` |
| 10 | Owner: POST `/notes/<id>/duplicate/` and `/notes/<id>/share/new/` (devtools). | `This note was taken down and cannot be copied.` / `This note was taken down and cannot be shared.`; nothing changes. |
| 11 | Visitor: reload `LINK_R` and `LINK_E`. | **This note isn't available**, like NOTES-23. |
| 12 | Owner: **Move to trash**, then **Restore**, then **Move to trash** and **Delete forever**. | All work; after the restore the note is still taken down. The owner has no email and no notification about the takedown. |
| 13 | Run `<RENEW>` for a paid taken-down note due for renewal (as NOTES-16). | It is renewed like any note (a taken-down note keeps renewing until it is deleted). |

### NOTES-27 Search

**Purpose:** search finds notes by title and content, ignoring case, accents, punctuation and Markdown formatting; `*` and
`?` are wildcards, `/.../` or the Regex box is a regular expression; the scope, tags, sharing and updated filters narrow it.
**Preconditions:** Context A as `qa.user@example.com` with these notes (the creation cost is confirmed in the editor; more
than 5 notes cost 1 credit): `Deploy plan` (content `Ship the release on Friday`, tag `Work`), `Release notes` (content
`The **deploy** steps are in the [wiki](https://example.com/secret-path)`), `Cão walk` (content `Take the big leash`),
`Old plan` (content `deploy checklist`, **archived**, tag `Work`), `Gone note` (content `deploy`, in the **Trash**), and
`Shared plan` (content `deploy now`) with an active **Read-only** link (NOTES-21).

| # | Action | Expected result |
|---|---|---|
| 1 | Look at the sidebar of `/notes/`. | Below **New note** a "Search notes" box with a `?` button, a **Regex** and an **Include archived** checkbox; below the menu a **Filters** heading. On a 375 px wide screen the box sits at the top of the page. |
| 2 | Type `deploy` in the box and press Enter. | `/notes/search/?q=deploy`: heading "Search", the form with `deploy` in it, "3 results" (`Deploy plan`, `Release notes`, `Shared plan`; not `Old plan` -- archived --, not `Gone note` -- in the Trash), each row with "Title: **deploy** plan" or "Content: the **deploy** steps are in the wiki" with the match highlighted, and the note "matches shown without accents or formatting". A row has the tag chips, "Updated <time>", the share icon on `Shared plan` and the same row menu as the list (Edit, Duplicate, Archive, Move to trash). |
| 3 | Change **Look in** to **Notes and archived**. | The list refreshes without a reload and the address becomes `...?q=deploy&scope=all`: 4 results, `Old plan` carries an **Archived** pill. **Archived** alone: only `Old plan`. `Gone note` is in none of them. |
| 4 | Search `secret-path`, then `wiki`. | `secret-path` finds nothing (a link's address is not text) and the list says "Nothing matches. Archived notes are left out unless you choose to look in them too."; `wiki` finds `Release notes` ("Content: ... in the **wiki**"). |
| 5 | Search `CAO WALK`, then `cão walk!`. | Both find `Cão walk` (case, accents and punctuation are ignored). `leash` finds it with "Content: take the big **leash**". |
| 6 | Search `ship*friday`, then `shi?`, then `sh.p`. | `ship*friday` finds `Deploy plan`; `shi?` finds it ("ship"); `sh.p` finds nothing (a dot is not a wildcard). |
| 7 | Search `/^deploy/`, then type `^deploy` with the **Regex** box ticked, then `/^Deploy/` (a capital). | Each finds the same 2 results: `Deploy plan` (its title starts with `deploy`) and `Shared plan` (its content does); `Release notes` is not found (its content only contains the word). The slashes alone make it a regular expression, and the capital version works because letters you type are lower-cased for you. |
| 8 | Search `/(/`. | A red line "Invalid regular expression." above the results. Try `/(a)\1/`, `/a(?=b)/`, `/(?>a+)b/`, `/a++b/` and `/(?P<x>a)b/`: the same message. Clear the box and press Search: "Type something to search for." |
| 9 | Type 201 characters. | The browser stops at 200 characters in the box. |
| 10 | Open the `?` help. | A popover says titles and content are searched and the Trash is not; lists `*`, `?`, `/.../` or the Regex box (matched against the normalised text, letters lower-cased for you), the shared regular-expression syntax, "Case, accents, punctuation and Markdown formatting are ignored." and "Earlier versions of a note are not searched." Escape closes it. |
| 11 | Edit `Deploy plan`'s content to `Ship the build on Friday`, then search `release`. | `Deploy plan` is no longer found by `release` (the earlier text is not searched: also not through **History**); `build` finds it. Restore the earlier version from **History**: `release` finds it again. |
| 12 | Filter bar, text box empty: tick the tag **Work** (under **Tags**). | `Deploy plan` only (`Old plan` is archived). With **No tag**: the untagged active notes. With both checked: either. No text is needed when a filter is chosen. |
| 13 | **Sharing > Shared**. | Only `Shared plan` (a note with an active link that works). **Not shared**: all the others. Revoke the link (NOTES-21) and reload: `Shared plan` is "Not shared". Lock a shared note (NOTES-17): it is "Not shared" too, because its link doesn't work. |
| 14 | **Updated > Today**, then **Last 7 days**, then **Last 30 days**. | Every note you just made. After `<age>` (shell: `Note.objects.filter(title='Cão walk').update(updated_at=<20 days ago>)`) `Cão walk` leaves **Last 7 days** and stays in **Last 30 days**. **Custom** shows two date fields (text boxes with calendar buttons, disabled until Custom is chosen); a date in each, the day itself included, searches when the box is left; one date alone is open-ended. |
| 15 | Set the account's time zone (Account page) to `Pacific/Auckland` and shell `updated_at` to 23:30 UTC on yesterday for one note. | **Today** follows the account's zone: the note counts as today in Auckland, not in UTC. |
| 16 | Combine `deploy` with the tag `Work` and **Sharing > Not shared**; change **Sort by** to Title. | Only the notes that satisfy all of them; the order follows the title. **Manual** orders by your drag order. |
| 16a | Beside **Sort by** there is a direction box (Ascending / Descending). With Title it reads Ascending; set it to Descending. Then choose Updated, then Created, then Manual. | Descending writes `sort=title&dir=desc` in the address and reverses the order. Each sort puts the box back to its own default (Updated and Created: Descending, newest first; Title and Manual: Ascending) and the address has no `dir` while it is the default (`dir=asc` appears only for Updated or Created reversed). The notes list's own **Sort by** bar agrees: Updated and Created start newest first, Title and Manual ascending, a second click on the active sort reverses it. |
| 17 | Create 51 notes named `bulk N` (shell, `expected_cost=None`), search `bulk` and open page 2 from the pager. | Page 2 loads in place with the rest, the address bar shows `&page=2`, a reload shows the same page. |
| 18 | In the results use a row's menu: **Archive**, then **Move to trash**. | Each returns to the same search; the row leaves the results (it is no longer active / in the Trash). |
| 19 | Log in as `qa.broke@example.com` and search `deploy`. | None of `qa.user`'s notes appear. |
| 20 | Open `/notes/search/list/?q=deploy` directly (not by htmx). | A redirect to `/notes/search/?q=deploy`. |
| 20a | Choose **Updated > Custom** with a start date **after** the end date (for example 30 Nov to 1 Nov) and search. | The two dates are swapped: the fields now read the earlier date first, the address has `updated_from=<earlier>&updated_to=<later>` and the notes of the days between them are listed (not an empty result). |
| 21 | With rate limiting on (skip on this server: it is off; the unit tests cover it), run 61 searches in a minute. | The 61st is a 429. |

### NOTES-28 Saved filters

**Purpose:** a search can be saved under a name, listed in the sidebar with a count, run, updated, renamed, reordered and
deleted; a deleted tag drops out of a filter and says so.
**Preconditions:** Context A as `qa.user@example.com` with the notes of NOTES-27.

| # | Action | Expected result |
|---|---|---|
| 1 | Search `deploy` with **Look in: Notes and archived** and click **Save as filter**. | A dialog "Save as filter" with a Name box focused. |
| 2 | Click **Save** with the name empty. | The browser asks to fill in the field; nothing is saved. |
| 3 | Name it `Deploys` and press Enter. | The page goes to `/notes/filters/<id>/` headed "Deploys", with a green "Saved the filter Deploys." and the summary `"deploy" · including archived`; the same results as the search. The sidebar's **Filters** lists `Deploys` highlighted with a count of its notes (4; the count appears a moment after the page, not with it). |
| 4 | Save the same search again as `deploys` (another case). | The dialog shows "Name: You already have a filter with this name." and stays open. Cancel closes it. |
| 5 | On the filter's page tick the tag **Work**. | The results refresh, the address becomes `/notes/filters/<id>/?q=deploy&scope=all&tags=<id>&sort=updated` (`&dir=...` only when the direction isn't the sort's default) and an **Update filter** button appears beside **Save as filter**. Untick it: the button goes away. |
| 6 | Tick **Work** again and click **Update filter**. | The page reloads at `/notes/filters/<id>/` with "Updated the filter Deploys."; the summary now starts `@Work ·`; the sidebar count changed. |
| 7 | Save `Open plans` for **Sharing: Not shared** with an empty text box. | Saved; its page lists every active note that is not shared. Each filter counts the notes **its own scope** selects (never the Trash): `Deploys` counts archived ones, `Open plans` doesn't. |
| 8 | Open **Filters** (the sidebar heading) `/notes/filters/`. | A list: name (a link), "N notes" (filled in just after the page shows), the summary line, a drag handle, a pencil and a trash can. |
| 9 | Click the pencil on `Open plans`, change the name to `Deploys` and save; then to `Not shared`. | The first is refused with "Name: You already have a filter with this name." (nothing changes); the second renames it in place and in the sidebar. Escape cancels the edit. |
| 10 | Drag `Not shared` above `Deploys`, then reload; also try the arrow keys on a focused handle. | The new order sticks, also in the sidebar, which is reordered in place right after the drop with no new request and its counts unchanged (the network panel shows only the POST to `filters/reorder/`: no counts, no sidebar, so a drag spends none of the search budget). `Not shared moved to position 1 of 2.` is announced; at the ends "already first/last". |
| 11 | Delete the tag `Work` (Tags page), then open `Deploys`. | The filter still runs; `@Work` is gone from its summary and an amber notice says "A tag this filter used has been deleted, so it no longer narrows the results" and "Change the filter and choose "Update filter" to fix it." (adding "this filter now selects every note in its scope" if the tag was its only criterion). On `/notes/filters/` its row says "A tag this filter used was deleted and is ignored." After **Update filter** the notices are gone. |
| 12 | Click the trash can on a filter. | A confirmation "Delete filter" ("Your notes are not affected."); Cancel closes it; Delete removes it and shows "Deleted the filter ...". The notes are untouched. |
| 13 | Create 21 filters (`F01`..`F21`). | The sidebar lists the first 20 and "and N more" linking to the filters page, which lists all of them. The 51st is refused with "You can have up to 50 saved filters." |
| 14 | A saved "Last 7 days" filter, a week later (or shell the notes' `updated_at`). | It stays relative: the count follows today, not the day it was saved. |
| 15 | Open `/notes/filters/<id of another user's filter>/` (log in as `qa.broke@example.com` with an id from `qa.user`), and POST to its `rename`, `update` and `delete`. | A 404 each; the filter is unchanged. |
| 16 | In dark mode and at 375 px wide, open the search page, the filters page and the save dialog. | Every surface has a dark twin; the highlighted match is readable; nothing scrolls horizontally; the dialog fits. |
| 17 | (Admin) open `/admin/notes/savedfilter/`. | A read-only list (name, user, position, search text, created); search by user email; no Add, no Save, no Delete; deleting a user who has filters is not blocked. |

### NOTES-29 The JWT API: notes

**Purpose:** `/api/notes/` lists, creates, reads, changes and moves notes, and a save must carry the version it read (issue #260 PR 6).
**Preconditions:** Context A as `qa.user@example.com` with the notes of NOTES-27 (some tagged `Work`, one archived, one in the
Trash, one shared); a JWT for the account (`POST /api/auth/login` with `{"email": ..., "password": ...}`), sent as
`Authorization: Bearer <token>` on every call below; shell access as in NOTES-16.

| # | Action | Expected result |
|---|---|---|
| 1 | Without the header: `GET /api/notes/notes`. | 401. With a malformed token: also 401. |
| 2 | `GET /api/notes/notes`. | 200 `{count, limit: 50, offset: 0, results}` of the **active** notes, in the website's manual order. A result has `id, title, excerpt, version, tags [{id, name, color}], archived_at, deleted_at, is_free, paid_through, locked, taken_down, takedown_reason, has_active_link, charged_credits, restore_cost, created_at, updated_at` and **no** `content`; `excerpt` is the first 140 characters of the text without Markdown marks (`...` at the end of a longer one). `Shared plan` has `has_active_link` true. `search_field`, `search_snippet`, `match_start` and `match_end` are `null`. |
| 3 | `?view=archived`, `?view=trash`, `?view=all`. | Archived only; the Trash only (each with `restore_cost`: a number); active and archived, never the Trash. `?view=everything` is a 400 `view must be one of: active, archived, trash, all.` |
| 4 | `?sort=title`, `?sort=title&dir=desc`, `?sort=updated`, `?sort=updated&dir=asc`, `?dir=desc` (active view), `?view=trash&dir=asc`, `?sort=size`. | Each `dir` is the exact reverse of the same sort without it (`title` and `manual` ascending, `updated` and `created` newest first by default); `?dir=desc` alone reverses the manual order; the Trash with a bare `dir` is a 400 `dir: Choose a sort to reverse.`; the last is a 400 `sort must be one of: manual, updated, created, title.` |
| 5 | `?q=deploy`, `?q=cao%20walk`, `?q=%2F%5Edeploy%2F`, `?q=(&mode=regex`, `?q=` plus 201 characters. | The notes the website's search finds (case, accents and punctuation ignored; the Trash and earlier versions are not searched); each result has `search_field` (`title` or `content`), `search_snippet` (plain text, no HTML) and `match_start` / `match_end` that frame the match inside it. The invalid pattern and the long one are 400s (`Invalid regular expression.` / `The pattern is too long.`). `?view=trash&q=gone` finds `Gone note`. |
| 6 | `?tag=<Work id>`, `?tag=none`, `?tag=<Work id>,none`, `?tag=work`, `?shared=yes`, `?shared=no`, `?updated=last_7_days`, `?updated=custom&updated_from=2026-01-01`, `?updated_from=10/11/2026`, `?limit=2&offset=1`, `?limit=500`. | The website's filters (any of the tags; shared means an active link that works); a non-id tag is a 400 `tag must be a comma-separated list of tag ids and "none".`; a bad date a 400 `updated_from must be a date like 2026-10-09.`; paging shows `count` as the total and `limit` is clamped to 100. |
| 7 | `POST /api/notes/notes` with `{"title": "Api note", "content": "# Hi\n\n- [ ] one\n- [ ] two\n", "tags": ["<Work id>"]}`. Record `N_API`. | 201 with the keys above plus `content` and `content_html` (an `h1` and the two boxes); `version` 1, `source` is not a field; `is_free` true while a slot is open (else `charged_credits` is the price), the note is first in the website's list, and **History** shows one version by You. |
| 8 | The same with `{"title": " "}`, with a title of 201 characters, with content of 50,001 characters, with `"tags": ["<another user's tag id>"]`, `{"title": "x", "color": "red"}` and `{"content": "x"}`. | 400 `title: Give the note a title.`, 400 `title: Keep the title to 200 characters or fewer.`, 400 `content: Keep the note to 50,000 characters or fewer.`, 400 `tags: Choose your own tags.`, then two 422s (an unknown key; a missing title) whose `detail` is a list. Nothing is created. |
| 9 | `GET /api/notes/notes/<N_API>`, and for a note of the other account (`qa.broke@example.com`'s). | 200 with `content`; 404 `Not Found` for the other account's (never 403). `GET` of a note in the Trash is 200 with `deleted_at` and `restore_cost` set. |
| 10 | `PATCH /api/notes/notes/<N_API>` with `{"content": "# Hi again"}`. | 400 `base_version: Send the version you edited.` Nothing changes. The same with `{"title": "Api note 2", "base_version": 1}`: 200, `version` 2 and the website's page shows the new title; the first history version is overwritten in place (same editor within 10 minutes) -- open **History**. |
| 11 | `PATCH` with `{"content": "mine", "base_version": 1}` (stale). | **409** `{"detail": "This note was changed by someone else while you were editing.", "current_version": 2, "current_title": "Api note 2", "current_content": ...}`; the website shows the note unchanged. Retrying with `"base_version": 2` is 200. |
| 12 | `PATCH` with `{"tags": []}`, then `{"tags": ["<Work id>"]}`, then `{"content": null, "base_version": <current>}`, then `{"title": null, "base_version": <current>}`, then `{}`, then `{"archived_at": null}`. | Tags alone need no version and do not move **Updated**; `content: null` empties the content (a new version); a null title is a 400 `title: Give the note a title.`; `{}` changes nothing; an unknown key is a 422. |
| 13 | `POST /api/notes/notes/<N_API>/checklist` with `{"index": 1, "checked": true}`, then `{"index": 9, "checked": true}`, then `{"index": -1, "checked": true}`. | 200 and the second box is `- [x] two` on the website (no version sent); the next is a 400 `index: That checklist item no longer exists.`; the last a 422. |
| 14 | `POST .../archive`, `.../archive` again, `.../unarchive`; then `DELETE /api/notes/notes/<N_API>` twice; then `GET` it. | 200 each (the repeat changes nothing); the DELETE is 204 both times and the note is in the website's Trash, with its slot freed; `GET` shows `deleted_at`. Archiving a note in the Trash is a 400 `This note is in the Trash.` |
| 15 | `POST .../restore`, then `POST .../delete-forever` on a note that is not in the Trash, then trash it again and `POST .../delete-forever`. | The restore is 200 (`deleted_at` null; restoring a note that isn't in the Trash returns it as it is); delete-forever of a note outside the Trash is a **404**; after trashing it is 204 and it is gone from the website's Trash and from `GET`. |
| 16 | `POST /api/notes/notes/reorder` with `{"ids": [<three of your note ids, one of them in the Trash, one of the other account's, one random>]}`, then 501 ids. | 200 `{"count": 2}` and the website's manual order follows the ids sent; the notes not listed keep their places; 501 ids is a 422. |
| 17 | `POST /api/notes/notes/<id>/duplicate`. | 201: `<title> (copy)`, the same content, **no tags**, no links, one version; free while a slot is open. |

### NOTES-30 The JWT API: what a refusal looks like

**Purpose:** each kind of refusal has its own status, and a client that has no one to ask confirms costs with `expected_cost`.
**Preconditions:** NOTES-29's JWT; the account's free slots **full** (NOTES-08/12), 100 credits; the shell steps of NOTES-16/17 (lock a note) and
NOTES-26 (take one down).

| # | Action | Expected result |
|---|---|---|
| 1 | `GET /api/notes/settings`. | `{free_notes: 5, free_notes_used: 5, creation_price: 1, renewal_price: 5, renewal_days: 365, next_note_cost: 1, trash_days: 30}`. Trash a free note: `free_notes_used` 4 and `next_note_cost` 0. |
| 2 | `POST /api/notes/notes` with `{"title": "Paid", "expected_cost": 0}` while the slots are full. | **409** `The cost changed: it is now 1 credit. Send expected_cost=1 to confirm it, or leave expected_cost out to accept any cost.` Nothing is created and no credit is spent. With `"expected_cost": 1`: 201, `is_free` false, `charged_credits` 1, `paid_through` a year ahead, and the credits page shows one line. Without `expected_cost`: accepted at whatever it costs. |
| 3 | With a balance of 0 (`qa.broke@example.com`'s JWT, slots full): `POST /api/notes/notes` `{"title": "x"}`, `POST .../duplicate` and the restore of a trashed note that would cost credits. | **402** `Insufficient credits` each time; no note is made. (Refusals like this spend none of the create rate-limit budget: unit-tested, not visible on this server.) |
| 4 | Trash a free note, make another free one take its slot (website), then `POST /api/notes/notes/<trashed id>/restore?expected_cost=0`, then `?expected_cost=1`, then without it. | `GET` of the trashed note first shows `restore_cost` 1. The first is 409 (the cost is 1 now); the second restores it, **paid** from now (`is_free` false, `paid_through`, one credit spent); the third on a restored note changes nothing. A trashed paid note whose renewal fell due has `restore_cost` 5. |
| 5 | `POST /api/notes/notes/<id>/duplicate?expected_cost=0` with the slots full, then `?expected_cost=1`. | 409 with the same message, then 201 and one credit spent. |
| 6 | Lock a note (NOTES-17). `PATCH` it with `{"title": "x", "base_version": <v>}`, `POST .../checklist`, `.../archive`, `POST .../links`, `POST .../versions/<id>/restore`. | Each is **402** `This note is locked until its renewal is paid.`; reading it, `DELETE` (to the Trash) and `POST .../duplicate` still work. Topping up unlocks it (NOTES-18) and the same calls work. |
| 7 | Take a note down (NOTES-26). `PATCH`, `.../checklist`, `.../archive`, `POST .../links`, `.../duplicate`. | Each is **409**: `This note was taken down and can no longer be changed.` (`... cannot be shared.` / `... cannot be copied.`). `GET` shows `taken_down` true and `takedown_reason` (never the internal note); `DELETE` still works. |
| 8 | `PATCH` a note that is in the Trash. | 400 `This note is in the Trash.` |
| 8a | `POST .../restore?expected_cost=-1` and `POST .../duplicate?expected_cost=-1`. | **422** (a list-valued `detail`): `expected_cost` is never negative. With `expected_cost=0` while a slot is open the duplicate is 201. |
| 9 | With `qa.broke@example.com`'s JWT use an id of `qa.user`'s note on `GET`, `PATCH`, `DELETE`, `POST .../archive|restore|delete-forever|duplicate|checklist`, `GET .../versions`, `GET|POST .../links`, and a tag and a filter id. | **404** every time, never 403. |

### NOTES-31 The JWT API: versions, links, tags and saved filters

**Purpose:** the history, share links, tags and saved filters over HTTP.
**Preconditions:** NOTES-29's JWT; a note `N_V` with three saved versions (two by You, one made through an editable link by an anonymous visitor: NOTES-24).

| # | Action | Expected result |
|---|---|---|
| 1 | `GET /api/notes/notes/<N_V>/versions`. | Newest first; each `{id, number, title, editor_kind, editor_name, via_link, created_at, updated_at}` and **no content**. The anonymous one has `editor_kind` `anonymous`, `editor_name` null and `via_link` true; yours `owner`. `GET .../versions/<id>` adds `content`. A version id of another note is a 404. |
| 2 | `POST .../versions/<oldest id>/restore`. | 200, the note holds that version's title and content with `version` one higher; **History** shows a new version by You and the text it replaced is still there. Restoring the newest version changes nothing. |
| 3 | `POST /api/notes/notes/<N_V>/links` with `{}`, then `{"mode": "edit", "label": "for Sam", "expires_at": "<a date 10 days ahead>"}`, then `{"expires_at": "<an ISO date-time 3 days ahead, with Z>"}`, then `{"expires_at": "2020-01-01"}`, `{"mode": "admin"}` and `{"label": "<101 characters>"}`. | 201 each for the first three: `{id, url, mode, label, expires_at, revoked_at, active, created_at, last_edited_at}`, `url` = `<site>/n/<22-character code>` that opens the page of NOTES-22; the date means the end of that day in the account's zone (the website's panel shows it), the date-time that instant. Then a 400 `expires_on: Choose a date that has not passed.`, a 422 and a 400 `label: Keep the label to 100 characters or fewer.` An eleventh active link is a 400 `A note can have at most 10 active links.` |
| 4 | `GET .../links`; `PATCH .../links/<id>` with `{"mode": "edit"}`, `{"label": null, "expires_at": null}`, `{"mode": null}`, `{}`. | Active first. The PATCHes change what is sent (null clears the label and the expiry; the mode cannot be null: 400 `mode: Cannot be null.`; `{}` changes nothing). The website's Share panel agrees. |
| 5 | `DELETE .../links/<id>` twice, then `PATCH` it, then open its URL as a Visitor. | 204 and 204; the PATCH is a 400 `This link was revoked and can no longer be changed.`; the page is the neutral one of NOTES-23. Revoking works on a locked note too. |
| 6 | `GET /api/notes/tags`; `POST` `{"name": "Api tag", "color": "#336699", "description": "x"}`; again with `"API TAG"`; `{"name": "t", "color": "red"}`; `PATCH` `{"name": "Api tag 2", "description": null}`; `POST .../tags/reorder`; `DELETE`. | 201 with `note_count` 0; 400 `name: You already have a tag with this name.`; 400 `color: Use a colour like #8fa89e.`; the PATCH renames and clears the description; the reorder answers the list in the new order (ids that aren't yours are ignored); the DELETE is 204 and notes that had it keep their other tags. The Tags page agrees. |
| 7 | `POST /api/notes/filters` with `{"name": "Api deploys", "params": {"q": "deploy*", "scope": "all", "tags": ["<Work id>"], "shared": "no", "updated": "last_7_days", "sort": "title", "dir": "desc"}}`. | 201 `{id, name, position, params, summary, created_at}`; `summary` is `@Work · not shared · last 7 days · "deploy*" · including archived · by title (Z to A)`; the website's sidebar lists it. |
| 8 | The same with a duplicate name, with `"q": "/(/"`, with `"mode": "fuzzy"`, `"scope": "trash"`, `"tags": ["work"]`, `"priority": 1`. | 400 `name: You already have a filter with this name.`; 400 `Invalid regular expression.`; the rest are 422s. Nothing is saved. |
| 9 | `GET /api/notes/filters/<id>/notes`; `?limit=1&offset=1`. | The notes the website's page for that filter lists (never the Trash), in its sort and direction, each with the snippet fields; `count` the total. |
| 10 | `PATCH /api/notes/filters/<id>` with `{"name": "Renamed"}`, `{"params": {"scope": "archived"}}`, `{"name": null}`, `{}`; `POST .../filters/reorder` with the ids (an extra key in that body, or in `tags/reorder`'s, is a 422); delete the tag `Work` on the website and `GET /api/notes/filters`; `DELETE` the filter. | The rename keeps the params; `params` replaces them as a whole (the rest take their defaults); a null is a 400 `name: Cannot be null.`; `{}` changes nothing; the reorder lists the new order; the deleted tag is gone from `params.tags` and the `summary`; the DELETE is 204. |

### NOTES-32 Copying a shared note over the API

**Purpose:** `POST /api/notes/shared/<code>/duplicate` copies a note someone shared into the caller's account.
**Preconditions:** a note of `qa.user@example.com` with a read-only link `LINK_R` (code `<CODE>`) and the other
account's JWT (`qa.other@example.com`, or a second registered account) with the free slots full and 100 credits.

| # | Action | Expected result |
|---|---|---|
| 1 | Without a token: `POST /api/notes/shared/<CODE>/duplicate`. | 401. |
| 2 | With the other account's JWT and `?expected_cost=0`. | **409** (the copy now costs 1 credit); nothing is created. |
| 3 | The same with `?expected_cost=1`. | 201, a note in the **other** account named exactly like the shared one (the title is kept), the same content, no tags, no links, `charged_credits` 1; the other account's website shows it first in its list. |
| 4 | Revoke the link, let one expire, trash the note, lock it, take it down (one at a time) and repeat. A made-up code too. | **404** `Not Found` every time, the same body for each reason (a takedown is **not** a 409 here: it never says why), and nothing is created. |
| 5 | With a balance of 0. | **402** `Insufficient credits`. |

### NOTES-33 The `inv notes` CLI: notes

**Purpose:** the command line over the same API (issue #260 PR 6).
**Preconditions:** a shell in the repo root; `NOTES_PASSWORD='QaE2e-Passw0rd!'` exported; the test server of the README
(`API_BASE_URL=http://localhost:8765`); `inv notes <command> local ...` with `local` the environment.

| # | Action | Expected result |
|---|---|---|
| 1 | `inv notes list local` before logging in; then `inv notes login local qa.user@example.com`; then the same with a third argument. | The first exits 1 `Not authenticated on local. Please login first.`; the login prints `Successfully authenticated!` and `~/.notes_token.local` exists and is readable by you only; a third argument is a usage error (exit 2): the password is never an argument. |
| 2 | `inv notes list local`, then `--view trash`, `--q "deploy*" --tag Work --shared --sort updated --dir desc`, `--regex --q "^deploy"`, `--tag nope`. | A table (title, tags, flags, updated, id) like the website's list; the Trash view has a **Restore** column (`free` or N credits); a search prints "Where it matched" with the match in bold; an unknown tag stops with `No tag called "nope". Make it with `tag-add`.` before any request. A title with `[bold]` in it is printed as typed. |
| 3 | `printf '# Plan\n\n- [ ] one\n' \| inv notes add local Weekly plan --yes`, then `inv notes add local "From a file" --file plan.md --tag Work`. | `Added "Weekly plan".` with the id (and `Charged N credits.` when it cost); the title words were joined; the content came from the pipe; the second used the file and the tag. With a pipe and **no** `--yes` while the slots are full: exit 1 `... costs 1 credit, and the content came from standard input, so it cannot be confirmed. Read it with --file, or pass --yes to accept the cost.` |
| 3a | With the slots full: `inv notes add local Plan --file plan.md`, answer `n`, then again and answer `y`. | `Adding this note costs 1 credit. Continue? [y/N]`; `n` exits 1 `Cancelled; nothing was charged.` and creates nothing; `y` creates it and says `Charged 1 credit.` |
| 4 | `inv notes get local <id> > out.md`. | `out.md` holds exactly the note's Markdown; the terminal shows the title, id, version, tags, "Free" or "renews by <date>" (stderr). |
| 5 | `inv notes edit local <id> --title "Weekly plan v2" --file plan.md`, then `--tag Home --remove-tag Work`, then with no option. | `Saved "Weekly plan v2" (version N).`; the tags change without touching the text (no new version); no option: exit 1 `Nothing to change: pass at least one option.` |
| 6 | Run `inv notes edit local <id> --title X` while saving the same note from the website between the CLI's read and write (or `PATCH` it with the old version over HTTP). | Exit 1: `409: This note was changed by someone else while you were editing. It is at version N now: read it with `get`, then edit it again.` The website's note is unchanged by the CLI. |
| 7 | `inv notes archive local <id>`, `unarchive`, `trash`, `restore` (free), `trash` again, `delete` (answer `n`, then `y`), `delete` on a note that is not in the Trash. | Each prints what it did; `restore` of a free note asks nothing; `delete` asks `Delete "..." for good? This cannot be undone.` and the second ask removes it; outside the Trash: exit 1 `... is not in the Trash. Move it there with `trash`, then delete it.` |
| 8 | With the slots full: trash a free note, fill its slot, `inv notes restore local <id>` (answer `n`, then `y`), and `inv notes duplicate local <id>` (answer `y`). | Both ask `Restoring "..." costs 1 credit. Continue?` / `Duplicating this note costs 1 credit. Continue?`; `n` charges nothing; with `y` the restored note is paid and the copy is `<title> (copy)`. With `--yes` neither asks. `inv notes duplicate local <id of a taken-down note>` exits 1 `This note was taken down and cannot be copied.` **without** asking a price. |
| 9 | `inv notes download local <id> --out ./plans/`, again, again with `--force`, and with an unknown folder. | A `weekly-plan-v2.md` (the title slugified) written through a `.part` file; the second run exits 1 `... already exists. Use --force to overwrite it.`; `--force` overwrites; an unknown folder: `Not a folder: ...`. |

### NOTES-34 The `inv notes` CLI: versions, sharing, tags and filters

**Purpose:** the rest of the commands.
**Preconditions:** NOTES-33's shell and token; a note `N_V` with a few versions (NOTES-31) and a saved filter `Api deploys`.

| # | Action | Expected result |
|---|---|---|
| 1 | `inv notes versions local <N_V>`, then `inv notes version-restore local <N_V> <version id>` (answer `n`, then `y`). | A table of versions (number, when, by `You` / `Someone (via a link)`, title, id); the restore asks `Restore version N ("...")? The current text stays in the history.` and then says `Restored version N: "..." is now version M.`; `--yes` skips the question. |
| 2 | `inv notes share local <N_V>`, then `--edit --label "for Sam" --expires 2026-12-31`, `--expires "2026-12-31 18:00"` and `--expires soon`. | `Made a read-only link: <url>` / `Made an editable link: <url>` with the link id; a date means the end of that day in your time zone, a date-time that moment; `soon` is a usage error (exit 2) before any request. |
| 3 | `inv notes links local <N_V>`, `inv notes unshare local <N_V> <link id>` (answer `n`, then `y`), `links` again. | A table (mode, state, expires, label, url, id); `n` exits 1 and keeps the link; `y` says `Revoked the link.` and the link is `revoked` in the table; the page is the neutral one for a Visitor. |
| 4 | `inv notes tags local`, `tag-add local Api --color "#336699" --description x`, `tag-edit local api --name Apis`, `tag-delete local Apis` (answer `n`, then `y`). | The tags table with their note counts; the add and edit print the tag's name and colour; the delete asks `Delete the tag Apis (N notes)?`; an unknown tag: `No tag called "...". Make it with `tag-add`.`; `tag-edit` with no option: `Nothing to change: pass at least one option.` |
| 5 | `inv notes filters local`, `inv notes filter-run local "api deploys" --limit 5`, `inv notes filter-run local <id>`, `inv notes filter-run local nope`; rename a filter on the website to `Work [/] [bold]x` and run it. | The filters table (name, summary, id); the run prints the filter's notes like `list` (by name ignoring case, or id); an unknown one: `No saved filter called "nope". See `filters`.` The renamed one prints its name as typed (the table's title shows `Work [/] [bold]x`, no markup error). |
| 6 | Let the token expire or edit `~/.notes_token.local` to garbage and run `inv notes list local`; then trigger a 429 (not possible here: skip) and a 422 (`inv notes list local --limit abc`). | `401: Unauthorized (run `login` again)`; `--limit abc` is rejected by the CLI itself (exit 2). |

### NOTES-35 Add images: the button, drop and paste

**Purpose:** the owner adds images in the editor and they show inline (issue #407).
**Preconditions:** Context A (`qa.user`); a saved note `Pictures` with a line of text; a few image files on disk: a large
photo (over 2000 px on a side, JPEG or PNG), a small PNG, a `.heic` photo if you have one, and a text file renamed to
`fake.png`. The server's accounts have **Shrink new images** on.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/notes/new/`. | Under the content a line "Save the note first, then you can add images to it." and no **Add image** button. |
| 2 | Open the editor of `Pictures`. | Under the content a dashed box: an **Add image** button, a **Shrink images** checkbox (ticked), "Or drop images on the editor." and, with a mouse, "You can also paste an image: Ctrl+V" (⌘V on a Mac). |
| 3 | Click in the middle of the text, then **Add image** and choose the large photo (the file dialog offers images only). | A progress row with the file name and size; it disappears and `![<name without extension>](image:<id>)` is inserted where the cursor was, on a line of its own. While it uploads **Save** is disabled. |
| 4 | Click **Content + preview**. | The preview shows the picture, no wider than the pane. |
| 5 | Drag the small PNG from the desktop onto the textarea. | Another reference is inserted and the preview shows it. Dragging a few selected words of the text to another place in the textarea still moves them. |
| 6 | Take a screenshot to the clipboard and paste it with the cursor in the text. | A reference named like `![2026-12-09-14-05-33](image:<id>)` and the picture in the preview. Pasting ordinary text still pastes text. |
| 7 | Add the `.heic` photo (skip if you have none). | After a moment the picture shows (it was converted to WebP). |
| 8 | Add `fake.png`. | The row says "✕ Only JPEG, PNG, WebP, GIF and HEIC images can be added." with a dismiss button; nothing is inserted. |
| 9 | Click **Save**. | The note page shows the pictures inline, and below the note an **Images** section. |
| 10 | Reload the editor, change nothing, click **Cancel**. | No "leave page" warning. While an upload is in progress, leaving the page does warn. |
| 11 | Make a photo that says where it was taken, and lies on its side: `python -c "from PIL import Image; e = Image.Exif(); e[0x010F] = 'QaCamera'; e[0x0112] = 6; g = e.get_ifd(0x8825); g[1] = 'N'; g[2] = (38.0, 43.0, 12.0); im = Image.new('RGB', (600, 400), 'red'); im.paste('blue', (0, 0, 200, 100)); im.save('gps.jpg', exif=e)"`. Untick **Shrink images** and add `gps.jpg`; save. | The picture shows upright (taller than wide, the blue patch at the top right). |
| 12 | On the note page, **Download** it from the Images section and read it: `python -c "from PIL import Image; e = Image.open('gps (1).jpg').getexif(); print(dict(e), dict(e.get_ifd(0x8825)))"` (use the downloaded file's name). | `{274: 6} {}`: only the orientation is left, no camera name and no position. The same for a copy downloaded from a shared link of the note (right-click the picture, save). |

### NOTES-36 The Images section: copy, download, delete, the unused marker

**Purpose:** every image of a note is listed and can be managed.
**Preconditions:** NOTES-35; on the note page of `Pictures`.

| # | Action | Expected result |
|---|---|---|
| 1 | Look at **Images**. | A row per image: a thumbnail, the file name, its size, a **Copy reference** button, **Download** and a trash button. A shrunk image also says "Shrunk from X to Y. The original is kept until <date>." with **Download original** and **Undo shrink**. |
| 2 | Click **Copy reference** on one, paste into a text field. | `![<name>](image:<id>)`; the button reads **Copied** for a moment. |
| 3 | Click **Download**. | The file downloads under its name. |
| 4 | Edit the note and remove one reference line; save. | That image's row now says **Not used in the note**; the picture is gone from the text. |
| 5 | Click the trash button of an image the text still shows. | A dialog **Delete this image?**: "It is used in the note; it will show as its description instead. This can't be undone." **Delete image**. |
| 6 | Confirm. | "Removed <name>."; the row is gone; where the note showed the picture it shows the description as plain text. |
| 7 | Delete the unused one. | The dialog says "Delete <name>? This can't be undone." and it is removed. |
| 8 | Open **History** and view a version saved while a deleted image was in the text. | That version shows the description instead of the picture; images still there are shown. |
| 9 | **Download** the note (the Markdown). | The references are in the file as written. |

### NOTES-37 Shrinking images, Undo and the setting

**Purpose:** images are made smaller, the original is kept and can come back.
**Preconditions:** Context A; the large photo of NOTES-35.

| # | Action | Expected result |
|---|---|---|
| 1 | Sidebar > **Settings** (`/notes/settings/`). | Heading **Settings**, a section **Images**: **Shrink new images (free)** (ticked) with an explanation that names the 30 days the original is kept, and a line "X of images stored: ... a day." with **What things cost**. |
| 2 | Untick it. | "Saved" appears; no page reload. In a note's editor the **Shrink images** box is now unticked. |
| 3 | Add the large photo. Look at the Images section. | The file keeps its name and size; the row offers **Shrink**. |
| 4 | Click **Shrink**. | "Shrinking this image…" briefly (or at once the result): "Shrunk from X to Y. The original is kept until <date>."; the name ends in `.webp`; the picture in the note still shows; **Undo shrink** and **Download original**. |
| 5 | **Download original**. | The original file, under its original name. |
| 6 | **Undo shrink**. | The row is back to the original name and size, with **Shrink** offered again; the note still shows the picture. |
| 7 | Tick the setting again; add a small screenshot. | Its row says "Already as small as it gets." |
| 8 | Add a HEIC with **Shrink images** unticked (skip if you have none). | It is converted anyway: "Converted from HEIC to WebP (X to Y)." with **Download original** and no **Undo shrink**. |
| 9 | Make a damaged photo (`head -c 200 photo.jpg > broken.jpg`, and the same with a `.heic` if you have one) and add it. | The row says "✕ This image couldn't be read well enough to remove its location and camera data, so it wasn't added. Save it again (as a JPEG or PNG, say) and try once more."; nothing is inserted and nothing is listed under Images. |

### NOTES-38 Images on a shared note

**Purpose:** a share link shows the images only while it works; only the owner adds them.
**Preconditions:** `Pictures` has at least one image in its text; a **read-only** link and an **editable** link.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: open the read-only link. | The note with its pictures. No Images section, no way to add one. |
| 2 | Visitor: right-click a picture, "Open image in new tab". | The picture opens. The address the page used is `/n/<code>/images/<id>`. |
| 3 | Visitor: open that address with the id changed to random characters. | The neutral page "This note isn't available" (404). |
| 4 | Visitor: open the editable link, **Edit**. | The editor has no **Add image** button. Moving a reference line and saving works; the picture moves. Removing it removes it from the page, and the owner's Images section still lists the image as **Not used in the note**. |
| 5 | Owner: revoke the read-only link; Visitor: reload the image address from step 2. | The neutral page. |
| 6 | Owner: move the note to the Trash; Visitor: open the editable link and an image address of it. | The neutral page for both. Restore the note: both work again. |

### NOTES-39 Image storage paused

**Purpose:** when the balance can't pay for the storage the images are hidden, nothing is deleted, and credits bring them back.
**Preconditions:** NOTES-38; a shell. Run the shell step below (it empties `qa.user`'s balance, pretends 20 GB are stored and runs the daily job):

```bash
python tests_e2e/ai/manage.py shell -c "
from datetime import timedelta
from django.utils import timezone
from apps.accounts.models import User
from apps.billing.services import get_balance, spend_credits
from apps.notes import jobs
from apps.notes.models import NotesAccount
u = User.objects.get(email='qa.user@example.com')
if get_balance(u): spend_credits(u, get_balance(u), description='QA drain', source='qa')
NotesAccount.objects.filter(user=u).update(stored_bytes=20 * 1024**3, last_billed_at=timezone.now() - timedelta(days=2))
jobs.meter_storage()
"
```

| # | Action | Expected result |
|---|---|---|
| 1 | Owner: open the note. | A banner "**Storage is paused.** Your balance couldn't cover the storage for your images, so your notes show their descriptions instead. Nothing was deleted; they come back when you add credits." with **Top up**. The text shows each picture's description; the Images section lists the files without thumbnails or Download. |
| 2 | Owner: open the editor. | "Image storage is paused, so images can't be added. Top up your credits". The text can still be edited and saved. |
| 3 | Visitor: open the share link. | The note with descriptions instead of pictures, and no mention of why. |
| 4 | Owner: **Duplicate** the note (confirm if asked). | "Image storage is paused: top up your credits to add, view or copy images." with **Top up your credits**; no copy was made and nothing was charged. |
| 5 | **Top up** (redeem a promo code, or in the admin add 100 credits to `qa.user`). Reload the note. | The banner is gone and the pictures are back. |
| 6 | Shell: set the stored size back: `python tests_e2e/ai/manage.py shell -c "from django.db.models import Sum; from apps.notes.models import NoteImage, NotesAccount; [NotesAccount.objects.filter(pk=a.pk).update(stored_bytes=sum(i.stored_size for i in NoteImage.objects.filter(user_id=a.pk, uploaded=True))) for a in NotesAccount.objects.all()]"` | The Settings page shows the real size again. |

### NOTES-40 Duplicating and deleting a note with images

**Purpose:** a copy gets its own images; deleting a note for good removes them.
**Preconditions:** `Pictures` with two images in its text; `qa.user` has credits. A second account `qa.broke@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | With the free slots full, click **Duplicate** on the note. | The cost dialog adds "Its 2 images are copied too, and count toward your storage." |
| 2 | Confirm. | `Pictures (copy)` shows both pictures; its Images section has two images (with their own references). |
| 3 | Delete an image from the copy. | The original note still shows both. |
| 4 | Move the original to the Trash, then **Delete forever**. | The copy's pictures still show. |
| 5 | Share the copy; sign in as `qa.broke` in another context, open the link, **Duplicate**. | The new note in `qa.broke`'s list shows the pictures (the free slot is used; `qa.broke`'s Notes Settings now show a stored size). |
| 6 | Trash the copy, then **Restore** it. | The pictures are still there. |

### NOTES-41 Images over the JWT API

**Purpose:** the API adds, lists and manages images (issue #407).
**Preconditions:** a JWT for `qa.user` as in NOTES-29; a note id `N`; a small PNG `a.png`.

| # | Action | Expected result |
|---|---|---|
| 1 | `GET /api/notes/settings`. | Also `images_available: true`, `storage_paused: false`, `max_image_bytes` 20971520, `max_images_per_note` 50, `allowed_image_types`, `shrink_new_images`, `original_retention_days` 30. |
| 2 | `POST /api/notes/notes/N/images` with `{"filename":"a.png","size":<bytes>,"checksum_sha256":"<base64 sha256>","shrink":false}`. | 201 with `image_id`, `url`, `headers`, `expires_in`. |
| 3 | `PUT` the file to `url` with exactly those headers, then `POST .../images/<image_id>/complete`. | 200: the image, with `reference` `![a](image:<id>)`, `used: false`. |
| 4 | `PATCH /api/notes/notes/N` adding the reference to the content (with `base_version`). `GET` the note. | `image_count` 1; `content_html` has an `<img>` whose address opens the picture without any header. |
| 5 | `GET .../images`, `GET .../images/<id>/url`. | The list shows `used: true`; the URL downloads the file. |
| 6 | `POST .../images/<id>/shrink` twice (use a large image), then `.../shrink/undo`. | First 200 with `shrink.state` `pending` or `shrunk`; a second one while shrunk is 400 `This image is already shrunk.`; undo answers the original. |
| 7 | `PATCH /api/notes/settings` `{"shrink_new_images": false}`, then `{"max_image_bytes": 1}`. | 200 with the new value; 422. |
| 8 | Start an upload with `size` 0; on a note in the Trash; on another user's note. | 400 `The image is empty.`; 400 `This note is in the Trash.`; 404. |
| 9 | `DELETE .../images/<id>`. | 204; the list is empty; the note's text still has the reference, shown as its description. |
| 10 | Start an upload and `PUT` the file (steps 2 and 3, without `complete`). Pause the storage: `python tests_e2e/ai/manage.py shell -c "from django.utils import timezone; from apps.notes.models import NotesAccount; NotesAccount.objects.filter(user__email='qa.user@example.com').update(frozen_at=timezone.now())"`. Then `complete` it, and `GET .../images`. | 402 "Image storage is paused: ..."; the upload is gone from the list and nothing was added to the stored size. Undo the pause with the same command and `update(frozen_at=None)`. |

### NOTES-42 Images with the `inv notes` CLI

**Purpose:** the command line over the same endpoints.
**Preconditions:** NOTES-33's shell and token; a note id `N`; a large photo `photo.jpg`.

| # | Action | Expected result |
|---|---|---|
| 1 | `inv notes images local N` on a note without images. | `This note has no images. Add one with `image-add`.` |
| 2 | `inv notes image-add local N photo.jpg --insert`. | `photo.jpg: added as <id> (...)`, the `![photo](image:<id>)` line, `Added to the note (version M).`, `1 of 1 added.`; the website shows the picture at the end of the note. |
| 3 | `inv notes images local N`. | A table: name, size, pixels, in the text **yes**, the shrink line, the id. `get` shows `Images 1`. |
| 4 | `inv notes image-download local N <id> --out ./`, again, then with `--force`. | The file is written; the second run exits 1 `... already exists. Use --force to overwrite it.` |
| 5 | `inv notes download-original local N <id> --out ./original.jpg`. | The original (when the image was shrunk), else `400: The original of this image is no longer kept.` |
| 6 | `inv notes image-shrink-undo local N <id>`, `inv notes image-shrink local N <id>`. | `The original is back: ...`; `... is being shrunk. ...` |
| 7 | `inv notes image-add local N notes.txt`. | Exit 1 with `Only JPEG, PNG, WebP, GIF and HEIC images can be added.` and `0 of 1 added.` |
| 8 | `inv notes image-delete local N <id>` (answer `n`, then `y`). | It asks `Delete photo.webp? It is used in the note; it will show as its description instead. This cannot be undone.`; `n` keeps it; `y` says `Deleted photo.webp.` |

## Out of scope

- **Rate limits over the API** (switched off on this server): the budgets are the website's and are unit-tested
  (`apps/notes/tests/test_api_*.py`), as is every status code of every endpoint. The cases above exercise one of each.
- The scheduler actually running `notes.purge_trash` and `notes.renew` on this server (NOTES-10 step 8 and NOTES-16 to NOTES-20 run the jobs from a shell).
