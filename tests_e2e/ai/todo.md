# To-do

## Scope

The To-do product's web UI (`apps/todo`, issue #161 and its sub-issues): tasks (#178), repeating tasks (#179),
comments and task references (#180), search and saved filters (#181), reminders (#182), AI date parsing (#183),
attachments and storage billing (#184), the "Add tasks by email" settings (#186), task states and resolutions
(#272), blockers (#273), the activity log (#274) and the polish of the E2E run (#224):

- the sidebar (a search box, then Today with a count, Upcoming, All, Closed, Labels, Trash, Settings, then
  a **Projects** section (issue #314: projects, the project page, moving, archiving, sections and the manual order, the API and CLI; TODO-63 to TODO-68) and
  a **Filters** section; a top bar of scrolling rows on phones), the "Tasks are blocked" and "Storage is paused"
  banners;
- **Today** `/todo/` (the quick-add box with the free-tasks line, the Overdue section with "Reschedule overdue to
  today", today's tasks, drag-and-drop and keyboard order), **Upcoming** `/todo/upcoming/` (14 days, "Nothing due"),
  **All** `/todo/all/` (sorts and their direction, 50 per page), **Closed** `/todo/closed/` (Done and Won't do, a
  filter), **Trash**;
- task titles are formatted as inline Markdown wherever they are shown, and notices and emails carry them
  without the marks (TODO-82);
- the **Write / Preview** switch of the description editor and the comment forms, rendered by the server with the
  task references the saved text gets (issue #436, TODO-93);
- the task page `/todo/<number>/`: inline title edit, the Markdown description (checklists, `#1234` references,
  links), Complete, Close as won't do, the state chip, Postpone, Move to trash, Restore, Delete forever, then the details (the "Or type a date" box, due
  date, time, priority, labels, repeat), reminders, subtasks (add, complete, reorder), "Referenced by", then,
  outside the panel, **Attachments** and **Comments** (with their own files), then the small **History** button that
  loads the task's activity log on demand;
- task states (To do, In progress, Blocked, On hold: the chip on rows and the page, quick add, Today and Upcoming grouping and
  drag order, muted tasks and where they show on Today, held reminders), blockers ("Blocked by" and "Blocks" on the task
  page and in quick add, the Blocked state, automatic unblocking and its notifications, a blocker coming back, the
  close question) and resolutions (Done, Won't do with an
  optional note, the close dialog for a parent with open subtasks, changing a resolution, reopening);
- repeating tasks (every rule the Repeat popover builds, fixed schedule and from completion, stop repeating, an
  owed next occurrence that blocks creation until a top-up settles it, the open-task cap's notice);
- comments (add, edit with a visible history, delete and restore, Markdown, files) and "Referenced by";
- attachments on a task and on a comment (uploaded straight to the local S3, Floci; Open in the browser only for a
  sniffed image or PDF; the size and per-task limits; trashed, completed and paused-storage states);
- shrinking image attachments (issue #403): the "Shrink images" box of each upload area and the setting that presets
  it, a big image saved as a smaller WebP with its original kept, Download original, Undo, the Shrink button, a pasted
  image following the box, comment files, the retention and the same through the JWT API and CLI (TODO-83 to TODO-89);
- reminders (presets, custom, edit, remove, the defaults from Settings, delivery in-app and by email, the history
  page `/todo/reminders/history/`);
- the AI date chip (with the fake parser, see Preconditions), and the `@label` / `#project` pills under the quick-add and
  subtask titles (TODO-78);
- **Search** `/todo/search/` (glob, regular expressions, the filter bar, number search, snippets) and **Filters**
  `/todo/filters/` (saved filters in the sidebar with counts, rename, reorder, delete, update, a deleted label);
- **Labels** `/todo/labels/` (add, edit, colour, description tooltip, reorder, delete) and **Settings**
  `/todo/settings/` (default due time, default reminder and channel, what tasks cost, the storage line, the email
  address with Copy and Regenerate, accepted senders, recent emails);
- **Exports** (issue #326, TODO-70 to TODO-77): the To-do block of the account page's App actions -- **Download files**
  (the task files and comment files as zip files, 3 credits per file, with `tasks.xlsx`) and **Export XLSX** (the task
  list as a spreadsheet, free) -- the dialog, the zip's folders and the workbook, the export's pages, refunds and
  paused storage -- and the same exports through the JWT API (`/api/todo/exports`, `/api/todo/export.xlsx`; TODO-74,
  TODO-75) and the `inv todo` commands (`export-files` and companions; TODO-76, TODO-77);
- **Thumbnails** (issue #344, TODO-80): a small preview of an attached image under its row, on the task and on a comment,
  none for other files, while storage is paused or for another user's file;
- credits: the first 10 tasks of a calendar month are free, then 10 credits each; subtasks and occurrences count;
- access control: logged-out visitors, another user's task numbers, attachments and filters.

Not covered here: inbound email itself (SES drops mail in S3 under `todo/inbound/`; the "Recent emails" list
therefore stays empty here, and the parser is unit-tested), the JWT API beyond the state, blocker and activity calls of
TODO-55, TODO-59 and TODO-60 (and the exports', TODO-74 and TODO-75; the shrink calls, TODO-89), and the `inv todo` CLI (unit tests; the exports'
commands are TODO-76 and TODO-77, the shrink ones TODO-89), the
daily trash purge and the real daily storage metering (unit tests; TODO-31 freezes the storage with a shell step
instead), a real AI model.

## Preconditions

- The test server is running at `http://localhost:8765`, freshly restarted (fresh database, empty bucket), as
  described in [`README.md`](README.md). Rate limiting is off. Tasks (emails, settling, the reminder email) run
  inline.
- **Time zone.** A seeded account has no time zone saved, but the site saves the **browser's** zone the first time
  a signed-in page loads (the account page shows it under the profile). So "today" is the browser's date. Cases
  below say "today", "tomorrow" and "yesterday"; compute the dates from the heading of **Today**'s list ("Today
  Wednesday, 10/28"). **Dates and times follow the account's format** (issue #245): a seeded account is
  `mm/dd/yyyy` + 12-hour, so everything below is written that way (`09:00` reads `9:00 AM`, `22:55` reads
  `10:55 PM`, the 5th of November reads `11/05/2026`); TODO-41 repeats the key checks with `dd/mm/yyyy` and 24-hour.
  The Date and Time controls are the site's own **text boxes** with a calendar button and half-hour suggestions
  (no native date or time inputs): type `10/28/2026` (or `2026-10-28`) and `10pm` (or `22:00`), then Tab, or pick
  from the calendar and the list.
- Prices are the defaults: **10 free tasks per calendar month**, then **10 credits** per task. Subtasks and every
  occurrence of a repeating task count. `qa.user@example.com` has 100 credits, `qa.broke@example.com` has none; an
  account registered during the run gets 1,000 welcome credits once confirmed.
- `qa.user@example.com` creates far more than 10 tasks in this file (TODO-22 alone adds 51). **Before TODO-02**, as
  `qa.admin@example.com`, add **3,000** credits to `qa.user@example.com` with the credit adjustment tool, so no later
  case runs out; the cases that check balances use fresh accounts or `qa.broke@example.com`.
- Cases run in order; later ones reuse tasks created earlier. Task numbers start at **1** per user: the first
  task created by `qa.user@example.com` is `#1`.
- **Email** is real SMTP read back over IMAP: open `/__e2e__/mail/?to=<address>` and reload until the message
  arrives (up to a minute). Links in it are absolute (`http://localhost:8765/...`) and clickable; the HTML body is
  shown as source.
- **Files** go to Floci (a local S3 at `http://localhost:4566`): an upload is a `PUT` from the browser to a
  presigned `localhost:4566` URL, and Download / Open redirect to one. Check what the user sees (the file
  downloads with its name and bytes, the image or PDF shows), not the URL.
- **The AI date parser is a fake** (`tests_e2e/todo_fakes.py`). It understands exactly five titles:
  `pay rent every month on the 1st at 9am` (the next 1st on or after today, 09:00, repeating monthly on the 1st,
  cleaned title `pay rent`), `call the bank tomorrow` (tomorrow, no time, cleaned title `call the bank`) and
  `pay rent 5/11` (a numeric date in the account's order: May 11 for `mm/dd/yyyy`, 5 November for `dd/mm/yyyy`,
  in the year after this one; TODO-41), `call dad in 2 hours` (two hours from now, cleaned title `call dad`) and
  `call dad at 10am` (10:00 with no date written, cleaned title `call dad`; TODO-34). The last two are worked
  out by the server from the account's own "now", not by the fake. Every other text has no date.
- **Shell steps.** A step marked "(shell step)" runs a command from the repo root on the machine running the
  server, through the wrapper that uses the running server's exact environment (database, bucket, mail):
  `python tests_e2e/ai/manage.py [--port <port>] shell -c "..."` (pass `--port` when the server is not on 8765).
  Emails it sends show in `/__e2e__/mail/`. Without a shell, mark those steps **BLOCKED (needs-setup)**. The
  scheduler does not run on this server, so the reminder delivery job is always a shell step.
- **Admin tools** used here: the credit adjustment tool `/admin/billing/credittransaction/adjust/` (User email,
  Direction Add / Spend, Amount, Description, **Apply**; success message "Adjusted credits for <email>. New
  balance: <n>.") and To-do settings `/admin/todo/todosettings/`, both as `qa.admin@example.com`. Use another
  browser context (or `<name>2.localhost`, see README) for the admin so the user's session stays signed in.

## Test data

| Name | Value |
|---|---|
| Main user | `qa.user@example.com` / `QaE2e-Passw0rd!` (100 credits) |
| Broke user | `qa.broke@example.com` / `QaE2e-Passw0rd!` (0 credits) |
| Admin | `qa.admin@example.com` / `QaE2e-Passw0rd!` |
| Visitor | a private/incognito browser context where nobody is logged in |
| Files user (`T2`) | `qa.todo.<random>@example.com` / `TodoQa-4821!`, registered in TODO-27 (1,000 welcome credits) |

Record as you go: `T_REPORT` (the number of `Write report`), `T_CALL`, `T_LATE`, `T_FUTURE`,
`T_PARENT`, the subtasks' numbers, and from TODO-27 on `T2` (the files user's address), `T2_TASK` and the ids
noted in the cases.

### Files

Files are built in the page with JavaScript, so nothing has to exist on disk (a browser tool that can attach real
files to an `<input type="file">` may use files with the same names, sizes and bytes instead).

| Name | What it is | Content |
|---|---|---|
| `photo.png` | 120x160 light-gray PNG, 280 bytes (`PNG_A`) | base64 `PNG_A` below |
| `scan.pdf` | one-page PDF, 588 bytes (`PDF_A`) | base64 `PDF_A` below |
| `notes.txt` | plain text, 12 bytes | `hello world\n` |
| `fake.png` | text pretending to be a PNG, 15 bytes, type `image/png` | `this is no png\n` |
| `empty.txt` | 0 bytes | (nothing) |
| `big.bin` | 2 MiB of zero bytes (used once the limit is lowered to 1 MiB) | `size: 2 * 1024 * 1024` |

`PNG_A` = `iVBORw0KGgoAAAANSUhEUgAAAHgAAACgCAIAAABIaz/HAAAA30lEQVR42u3QMQEAAAwCIPtXtYQttgcikHIiCkSLRrRo0YgWjWjRohEtGtGiRSNaNKJFi0a0aESLFo1o0YgWLRrRohEtWjSiRSNatGhEi0a0aNGIFo1o0aIRLRrRokUjWjSiRYtGtGhEixaNaNGIFi0a0aIRLVo0okUjWrRoRItGtGjRiBaNaNGiES0a0aJFI1o0okWLRrRoRIsWjWjRiBYtGtGiES1aNKJFI1q0aESLRrRo0YgWjWjRohEtGtGiRSNaNKJFi0a0aESLFo1o0YgWLRrRohEtWjSiRSP6zwBnGZcT9CKujQAAAABJRU5ErkJggg==`

`PDF_A` = `JVBERi0xLjQKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4KZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCAyMDAgMjAwXSAvQ29udGVudHMgNCAwIFIgL1Jlc291cmNlcyA8PCAvRm9udCA8PCAvRjEgNSAwIFIgPj4gPj4gPj4KZW5kb2JqCjQgMCBvYmoKPDwgL0xlbmd0aCA0NCA+PgpzdHJlYW0KQlQgL0YxIDEyIFRmIDIwIDEwMCBUZCAoU1RBUExFUyA0Mi4xMCkgVGogRVQKZW5kc3RyZWFtCmVuZG9iago1IDAgb2JqCjw8IC9UeXBlIC9Gb250IC9TdWJ0eXBlIC9UeXBlMSAvQmFzZUZvbnQgL0hlbHZldGljYSA+PgplbmRvYmoKeHJlZgowIDYKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDA5IDAwMDAwIG4gCjAwMDAwMDAwNTggMDAwMDAgbiAKMDAwMDAwMDExNSAwMDAwMCBuIAowMDAwMDAwMjQxIDAwMDAwIG4gCjAwMDAwMDAzMzUgMDAwMDAgbiAKdHJhaWxlcgo8PCAvU2l6ZSA2IC9Sb290IDEgMCBSID4+CnN0YXJ0eHJlZgo0MDUKJSVFT0YK`

Paste this helper into the task page's console once per page load (`window.todoPick` feeds the task's **Add
files** input, `window.todoPickComment` the **Attach files** input of the comment form that holds the textarea
`textareaId`: `comment-new` for the add box, `comment-text-<comment id>` for an edit form):

```js
window.PNG_A = '...'; window.PDF_A = '...';   // paste the two strings above
window.todoFiles = (specs) => {
  // spec: {name, type, base64} | {name, type, text} | {name, type, size} (size = that many zero bytes)
  const dt = new DataTransfer();
  for (const s of specs) {
    let bytes;
    if (s.base64 !== undefined) bytes = Uint8Array.from(atob(s.base64), (c) => c.charCodeAt(0));
    else if (s.text !== undefined) bytes = new TextEncoder().encode(s.text);
    else bytes = new Uint8Array(s.size);
    dt.items.add(new File([bytes], s.name, { type: s.type || '' }));
  }
  return dt.files;
};
window.todoFeed = (input, specs) => {
  input.files = todoFiles(specs);
  input.dispatchEvent(new Event('change', { bubbles: true }));
};
window.todoPick = (specs) => todoFeed(document.getElementById('attachment-file-input'), specs);
window.todoPickComment = (textareaId, specs) =>
  todoFeed(document.getElementById(textareaId).form.querySelector('[data-files-input]'), specs);
```

For the shrink cases (TODO-83 to TODO-88) a **big image** is needed, one whose pixels are noise so it is over 2000 px
wide and well over 1 MiB (the server shrinks those); this builds it in the page and feeds it to the same inputs:

```js
window.todoBigPng = async (name) => {          // 2400 x 300 noise: about 2 MB as a PNG
  const canvas = document.createElement('canvas'); canvas.width = 2400; canvas.height = 300;
  const ctx = canvas.getContext('2d'); const image = ctx.createImageData(2400, 300);
  for (let i = 0; i < image.data.length; i += 65536) crypto.getRandomValues(image.data.subarray(i, i + 65536));
  for (let i = 3; i < image.data.length; i += 4) image.data[i] = 255;
  ctx.putImageData(image, 0, 0);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
  return new File([blob], name, { type: 'image/png' });
};
window.todoFeedFile = (input, file) => {
  const dt = new DataTransfer(); dt.items.add(file); input.files = dt.files;
  input.dispatchEvent(new Event('change', { bubbles: true }));
};
window.todoPickBig = async (name) => todoFeedFile(document.getElementById('attachment-file-input'), await todoBigPng(name));
window.todoPickCommentBig = async (textareaId, name) =>
  todoFeedFile(document.getElementById(textareaId).form.querySelector('[data-files-input]'), await todoBigPng(name));
window.todoPasteBig = async (name) => {       // a pasted image file (Ctrl+V), on the page body
  const dt = new DataTransfer(); dt.items.add(await todoBigPng(name));
  const event = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
  document.body.dispatchEvent(event); return event.defaultPrevented;
};
```

Examples: `todoPick([{ name: 'photo.png', type: 'image/png', base64: PNG_A }])`,
`todoPickComment('comment-new', [{ name: 'notes.txt', type: 'text/plain', text: 'hello world\n' }])`.

---

### TODO-01 Logged-out visitors are sent to the login page

**Purpose:** every To-do page needs a login.
**Preconditions:** not logged in (fresh browser session).

| # | Action | Expected result |
|---|---|---|
| 1 | Go to `http://localhost:8765/todo/`. | Redirected to `/account/login/?next=/todo/`. |
| 2 | Go to `/todo/upcoming/`, `/todo/all/`, `/todo/completed/`, `/todo/trash/`, `/todo/labels/`, `/todo/settings/`, `/todo/search/?q=rent`, `/todo/filters/`, `/todo/reminders/history/` and `/todo/1/`. | Each redirects to the login page with its path in `next`. Nothing about any task is revealed. |
| 3 | Sign in as `qa.user@example.com` / `QaE2e-Passw0rd!` from the `/todo/` redirect. | Lands on `/todo/today/` (`/todo/` sends you to the list chosen in Settings, Today by default; TODO-78). |

### TODO-02 Empty Today and navigation

**Purpose:** a user with no tasks sees a clean empty state and the whole sidebar.
**Preconditions:** logged in as `qa.user@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | Go to `/` and click **To-do** in the top navigation (check-square icon). | Lands on `/todo/today/` (through `/todo/`). Tab title "Today - To-do - ZipTrigo". |
| 2 | Look at the page. | A sidebar with, from the top: a "Search tasks" box (a `?` help button, **Regex** and **Include closed** checkboxes); Today (highlighted, no count), Upcoming, All, Closed, Labels, Trash, Settings, each with an icon; then a **Filters** heading with "No saved filters". Heading "Today". A quick-add box: an "Add a task (#project @label)" field, an **Add task** button, Date, Time, Priority, State (a select showing "To do") controls and an "Add labels" button, and the line "0 of 10 free tasks used this month." Below, "Today <weekday date>" with an empty state (check icon, "Nothing due today", "Add a task above."). No Overdue section. No raw `{{ }}`/`{% %}`, broken icons or console errors. |
| 3 | Click each sidebar entry in turn. | Each page opens with its own heading and a sensible empty state ("No open tasks. Add one above.", "No closed tasks yet.", "The trash is empty.", "No labels yet. Add your first below."); Upcoming shows 14 day headings, the first "Tomorrow, <d Mon>", each with "Nothing due", and a "Later: see all tasks" link; the active entry is highlighted. |

### TODO-03 Quick add

**Purpose:** a task can be added from the box and errors are shown in the box.
**Preconditions:** TODO-02 done, on `/todo/`.

| # | Action | Expected result |
|---|---|---|
| 1 | Click **Add task** with the title empty. | The browser's own "fill out this field" prompt (the field is required); nothing is sent. |
| 2 | Type `Write report`, set the date to today and Priority to **Priority 1**, click **Add task**. | The button shows a spinner and "Adding..." briefly. The task appears under "Today" with a red flag (Priority 1), a green "Today" date and `#1` next to the title. The box is cleared (title empty, date empty, Priority None). The sidebar count beside Today becomes **1**; the free line reads "1 of 10 free tasks used this month." Record `T_REPORT`=1. |
| 3 | Add `Call dentist` with today's date and the time `10:30`. | Appears under Today with "Today 10:30 AM" (the Time box takes `10:30`, `10:30am` or `1030`). Count 2. `#2`. |
| 4 | Add `Overdue thing` with yesterday's date. | An **Overdue** section appears above Today with the task, its date in red ("<MM/DD>", and "(overdue)" for screen readers), and a **Reschedule overdue to today** button. Count 3. `#3`. |
| 5 | Add `Future thing` with the date 5 days from today. | It is not on Today. Count unchanged. `#4`. |
| 6 | Type only a time (`9am`, then Tab: the box shows `9:00 AM`) with no date and a title `Time only`, click **Add task**. | A red message above the fields: "Time: A time needs a date." Nothing is added; what you typed stays. |
| 7 | Type a title of 501 characters (paste), click **Add task**. | The browser stops it (`maxlength` 500) or a red "Title: ..." line appears; nothing is added. |
| 8 | Reload the page. | The same tasks, in the same order: Overdue; then Today: `Write report`, `Call dentist` (undated-time ordering: date-only before timed, so Write report first). |

### TODO-04 The task page

**Purpose:** every field of a task can be edited on its page.
**Preconditions:** TODO-03 done (`Write report` is `#1`).

| # | Action | Expected result |
|---|---|---|
| 1 | Click `Write report` in the list. | `/todo/1/`: a back link "All tasks"; "#1"; the title as a heading; then, in this order, a **Description** section with **Edit** and "No description."; the buttons **Complete**, **Close as won't do**, a state chip ("To do" with a chevron), **Postpone**, **Move to trash**; a **Details** section (an "Or type a date" box with the placeholder "Type a date... (every Monday at 9am)", then Date today, Time empty, Priority 1, "Add labels", **Repeat**, and no Save button: the details save themselves); **Reminders**; a **Subtasks** section with a "New subtask" box; and, at the bottom, **Attachments** and **Comments** (a **Referenced by** section sits between Subtasks and Attachments once another task mentions this one). |
| 2 | Click the pencil beside the title, change it to `Write the report`, press the check button. | The heading becomes `Write the report` (the whole panel re-renders; no page reload) and the browser tab title becomes `Write the report - To-do - ZipTrigo`. Press Escape (or the X) while editing instead: it cancels, and opening the editor again shows the saved title, not what you typed. |
| 3 | Click **Edit** on the description. | A textarea (monospace) with a hint line listing the Markdown syntax (bold, italic, code, headings, lists, checklists, quotes, links, `#1234`). **Cancel** and **Save**. Type something extra and press **Cancel** or Escape: reopening shows the saved text. |
| 4 | Enter `Plan:` then a blank line, then `- [ ] outline`, `- [ ] draft`, a blank line, `See #2 and https://example.com and **bold**`; click **Save**. | The description renders: "Plan:", two unchecked boxes (outline, draft), "See" with `#2` as a link, `https://example.com` as a link, **bold** in bold. |
| 5 | Click the `draft` checkbox. | It becomes checked without reloading the page. Click **Edit**: the text now reads `- [x] draft`. Cancel. Reload: still checked. |
| 6 | Click the `#2` link. | Opens `/todo/2/` (`Call dentist`). Go back. |
| 7 | Hover `https://example.com`; click it. | It opens in a new tab (`target=_blank`); close it. |
| 8 | In Details, set the time to `14:00` (Tab), then Priority to **Priority 3**. | Each change saves at once, with no button: "Saving…" then "Saved" next to the fields, and the panel re-renders with the value. A reload keeps both. The list (open `/todo/`) shows a blue flag and "Today 2:00 PM" for the task. |
| 9 | Clear the Date field (leave the time) and press Tab. | It saves at once: date and time are both empty afterwards (clearing the date clears the time). The task leaves Today. Set the date back to today (it saves on Tab). On a task with no date, typing a time first saves nothing and the status line says "Choose a date to save the time."; choosing a date then saves both. While a save is on its way, text typed into the Time box is kept. Typing in a field takes an earlier "Saved" away. |
| 9a | Open the description's **Edit**, then change the priority; open **Add labels**, tick one, then click the description's **Edit** (which closes the popover). | Each change saves ("Saved"), and the description editor stays open with what was typed in it: a save only refreshes the details, the repeat line and (for a date or time) the reminders. With "Type a date" showing a suggestion chip, changing the priority saves the priority only: the chip stays, not accepted. |
| 9b | Tick a label (leave the popover open) and click **All** in the sidebar, then come back. | The label is saved: a change not sent yet is sent when the page is left. |
| 10 | Edit the description to `<script>alert(1)</script> **x**` and save. | The text appears as plain text (escaped); no alert; **x** is bold. |
| 11 | Edit the description to 20,001 characters (paste a long text). | Either the textarea stops it (`maxlength`) or a red "Description: ..." message appears; nothing is saved. |

### TODO-05 Complete and uncomplete

**Purpose:** completing (closing as Done) takes a task off the open lists and puts it in Closed.
**Preconditions:** TODO-03 done; on `/todo/`.

| # | Action | Expected result |
|---|---|---|
| 1 | Click the circle beside `Call dentist`. | The row disappears from Today without a reload; the sidebar count drops by one. |
| 2 | Open **Closed**. | `Call dentist` with a filled circle, struck through, a green "Done" pill and "Closed <date>". |
| 3 | Click its filled circle (tooltip "Uncomplete"). | The row leaves Closed. Back on Today it is open again, as **To do**. |
| 4 | Open `/todo/2/` and click **Complete**. | The panel shows "Done <date, time>" in green and, instead of Complete/Postpone, a **Reopen** button, **Mark as won't do** and no state chip. Click **Reopen**: open again, as To do. |

### TODO-06 Postpone and reschedule overdue

**Purpose:** the presets, a chosen date, and moving everything overdue to today.
**Preconditions:** TODO-03 done; `Write report` due today with a time of 14:00 or none.

| # | Action | Expected result |
|---|---|---|
| 1 | On Today click the calendar-plus icon on `Write report`. | A menu: Tomorrow, Next week, Next weekend, and a "Pick a date" box with **Set**. |
| 2 | Click **Tomorrow**. | The row leaves Today (count drops). In **Upcoming** it is under "Tomorrow, <MM/DD>" with "Tomorrow" as its badge and its time unchanged. |
| 3 | From its page (`/todo/1/`) use **Postpone > Next week**. | The date becomes the **next Monday after today** (a Monday today moves it 7 days). The panel shows it; the badge reads the weekday or "<MM/DD>". |
| 4 | **Postpone > Next weekend**. | The date becomes the **next Saturday after today** (a Saturday today moves it 7 days). |
| 5 | **Postpone**, type yesterday in the date box, **Set**. | No request is sent: "Choose <today> or later." stays under the box (red border, `aria-invalid`, announced politely) and the box takes focus; nothing changes. The calendar greys the past out (`min` = today). Clearing the box and pressing **Set** is refused too: "Enter a date." (the Postpone date is required, and its calendar has no Clear). **Escape** inside the open calendar closes only the calendar; a second Escape closes the menu. |
| 5b | On a 375-px-wide screen open **Postpone** on a row near the right edge and the calendar button. | The 18rem calendar opens fully inside the screen (nothing cut off at the right edge). |
| 6 | **Postpone**, pick a date 3 weeks ahead, **Set**. | The task moves there; it is not in the 14-day Upcoming list but is in **All**, with that date. |
| 7 | Set it back to today via the Details form. Open `/todo/`. Click **Reschedule overdue to today**. | A confirmation dialog "Reschedule overdue tasks": "Move the date of 1 overdue task to today? Their times stay." with **Cancel** and **Reschedule**. |
| 8 | Click **Cancel**, then reopen the dialog and click **Reschedule**. | Cancel closes it and nothing changes. After Reschedule the page reloads with "1 overdue task moved to today." The Overdue section is gone and `Overdue thing` is under Today. |

### TODO-07 Subtasks

**Purpose:** subtasks are one level deep, ordered by hand, and closed with their parent after asking (TODO-46 has the dialog's other choices).
**Preconditions:** TODO-04 done; open `/todo/1/` (`T_PARENT`).

| # | Action | Expected result |
|---|---|---|
| 1 | In **New subtask** type `Sub one` and click **Add**. Repeat for `Sub two` and `Sub three`. | Each appears in the Subtasks list (rows with a drag handle, circle, title, `#number`) and the panel re-renders. Record their numbers (`#5`..`#7` if nothing else was created). |
| 2 | Open **All**. | `Write report` shows a subtask badge `0/3`; each subtask row shows "in Write report". |
| 3 | Back on the task page, drag `Sub three`'s handle above `Sub one`. | The order changes at once. Reload: the order is kept. (Keyboard ordering is TODO-24.) |
| 4 | Click the circle of `Sub one`. | It becomes a filled circle and stays in the list (struck through). The badge on All reads `1/3`. |
| 5 | Open `Sub two`'s page. | "Subtask of Write report" with a link; no Subtasks section (a subtask has no subtasks). |
| 6 | On the parent's page click **Complete**. | A dialog "Complete task" ("Write report will be marked as done."): "It has 2 open subtasks:" and three radios, "Close them as Done" (selected), "Close them as Won't do", "Leave them open", with **Cancel** and **Complete**. Cancel closes it (Escape too) and returns the focus to the button. (The count is 2 even if the page was loaded before step 4: completing a subtask refreshes the parent's button.) |
| 7 | Click **Complete** again, then **Complete** in the dialog ("Close them as Done" selected). | The page reloads showing the parent done and all three subtasks done. **Closed** lists all four, each with a "Done" pill. |
| 8 | Reopen only `Sub two` (its page or the Closed list). | `Sub two` is open (To do); the parent stays done. |
| 9 | Reopen the parent. | The parent is open; the other subtasks stay done. |

### TODO-08 Labels

**Purpose:** labels have a colour and a description tooltip and apply to any task.
**Preconditions:** logged in as `qa.user@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open **Labels**, add `Home` with a blue colour and the description `Around the house`. | The list shows a drag handle, a colour dot, a chip `Home` (blue text on a light blue background), "0 tasks" and the description. |
| 2 | Add `home` (lower case). | A red message "Name: You already have a label with this name."; the list is unchanged. |
| 3 | Add `Work` (any colour), then `Errands` with no description. | Both appear in order Home, Work, Errands. |
| 4 | Add a label with an empty name. | The browser's required prompt, or "Name: Name is required.". |
| 5 | Click the pencil on `Work`, change the name to `Office`, the colour, and the description, then the check button. | The row updates. Escape or the X cancels an edit without saving. |
| 6 | Drag `Errands` to the top. | The order changes and is kept after a reload. |
| 7 | Open `/todo/3/` (`Overdue thing`) and, in Details, open **Add labels**. | A panel lists the three labels as chips with checkboxes. Tick `Home` and `Office`: nothing is sent while the panel is open. Close it (click elsewhere or Escape): it saves, and the button reads "2 selected" afterwards and the chips are shown on the task's rows in every list. |
| 8 | Hover the `Home` chip in a list row. | The browser's native tooltip shows "Around the house" (nothing custom, nothing else). |
| 9 | Open **Labels**. | `Home` and `Office` read "1 task". |
| 10 | Click the trash icon on `Home`. | The shared confirmation dialog: "Are you sure you want to delete Home? 1 task uses it; they keep their other labels." Confirm. |
| 11 | Check `Overdue thing`. | It no longer has `Home` but still has `Office`. A flash message "Deleted the label Home. ..." was shown. |
| 12 | On Today, use **Add labels** in the quick-add box to add a task with `Office`. | The new task has the chip. |

### TODO-09 Trash, restore, delete forever

**Purpose:** soft delete with restore, no refund.
**Preconditions:** logged in as `qa.user@example.com`; note the credit balance (`/billing/credits/`).

| # | Action | Expected result |
|---|---|---|
| 1 | In a list click the trash icon on `Future thing`. | The row disappears at once, no confirmation. |
| 2 | Open **Trash**. | `Future thing` with "deleted in 30 days", a **Restore** button and a delete-forever icon. The text says tasks are deleted forever 30 days after being trashed and credits are not refunded. |
| 3 | Open its page from the Trash. | "In the trash since <date>", struck-through title, **Restore** and **Delete forever**, no edit buttons or forms; the description and details are read-only. |
| 4 | Click **Restore** on the task page. | The panel becomes the normal editable task. |
| 5 | Trash `Write report` (it has subtasks) from its page, then open **Trash**. | The parent and all of its subtasks are listed. Open the parent's page from there: it has no **Subtasks** section (they were trashed with it). |
| 6 | Restore `Sub two` from the Trash. | A red message "Restore the parent task first."; it stays in the Trash. |
| 7 | Restore the parent. | The parent and the subtasks that were trashed with it come back. |
| 8 | Trash `Future thing` again, then click its delete-forever icon in the Trash. | A dialog "Delete forever" naming the task and "This can't be undone." Confirm: it is gone from the Trash with a message "Task deleted." Its number `#4` is never reused: the next new task gets a higher number. |
| 9 | Open `/billing/credits/`. | The balance has not changed because of trashing or deleting (nothing is refunded). |
| 10 | Open `/todo/4/`. | A 404 page (the task is gone). |

### TODO-10 Sorting and the default order

**Purpose:** lists sort by date, then date-only before timed, then time, then priority, then oldest.
**Preconditions:** open tasks exist; create more as needed with the quick-add box.

| # | Action | Expected result |
|---|---|---|
| 1 | Make sure these open tasks exist: `A` (today, no time), `B` (today, 08:00), `C` (today 08:00, Priority 1), `D` (tomorrow), `E` (no date), `F` (no date, Priority 1). Open **All**. | Order: the date-only task of today, then timed tasks of today by time (`C` before `B`: same time, higher priority first), then tomorrow's, then undated `F` (Priority 1) before `E`. |
| 2 | Click **Priority** in "Sort by". | Priority 1 tasks first (by date), then 2, then 3, then none; the address becomes `/todo/all/?sort=priority`. |
| 2b | Click **Priority** again. | The order is reversed (priority none first, then 3, 2, 1) and the address becomes `/todo/all/?sort=priority&dir=desc`; the active link shows a down arrow with the tooltip "Click to sort ascending" (screen-reader text "sorted descending"). A third click goes back to ascending (no `dir`). |
| 3 | Click **Newest**, then **Title**. | Newest first by creation; then alphabetical (accents ignored). Clicking the active **Newest** again reverses it (oldest first). |
| 4 | Reload on `?sort=title`. | The same sort and the Title link marked as current. |
| 5 | On **Today** drag `B` above `A` using the grip handle (or focus the handle and press the up arrow, TODO-24). | The order changes. Reload: kept. Add another task for today: it goes to the end of the manual order. |
| 6 | Look at **Upcoming**. | Tasks grouped under their day headings in date order; empty days say "Nothing due"; each row has the same actions as on Today. |

### TODO-11 Credits: free allowance and price

**Purpose:** the first 10 tasks of the month are free, then 10 credits each, and a refused task costs nothing.
**Preconditions:** register and confirm a fresh account `qa.todo.credits.<random>@example.com` (password
`TodoQa-4821!`): `/account/register/`, then the link of the "Confirm your ZipTrigo account email" email in
`/__e2e__/mail/?to=<address>` and **Confirm my email**, then sign in. It has the 1,000 welcome credits and no tasks
(the seeded `qa.user` has used part of its allowance by now, so it can't show the count from 0).

| # | Action | Expected result |
|---|---|---|
| 1 | Create 10 tasks (titles `Free 1` to `Free 10`) with the quick-add box. | All succeed; the free line counts up to "10 of 10 free tasks used this month."; the balance (`/billing/credits/`) is still 1,000. |
| 2 | Create `Paid 1`. | It succeeds; the balance becomes **990**; the ledger has a line of -10 described "To-do: task #<number>" (`#11`). |
| 3 | Add a subtask under any task. | The balance becomes 980: subtasks count as tasks. |
| 4 | Open **Settings**. | "**10 of 10** free tasks used this month." (never more than 10, although 12 tasks were created), the line "After that each task costs 10 credits.", and "Subtasks and every occurrence of a repeating task count. Credits are not refunded when a task is completed or deleted." A link "account page" for the time zone. |
| 5 | Trash and delete forever `Paid 1`. | The balance is unchanged (980). Creating another task still costs 10 (the month's count never goes down): 970. |
| 6 | Log out and log in as `qa.broke@example.com`. Create tasks until the 11th. | The first 10 succeed. The 11th is refused with a red message "You do not have enough credits to add this task." and a **Top up your credits** link to `/billing/credits/`. No task is created and the free line is unchanged. |
| 7 | As `qa.broke@example.com`, add a subtask beyond the allowance. | The same refusal in the Subtasks section's message slot. |
| 8 | Log in as `qa.admin@example.com`, add 20 credits to `qa.broke@example.com` (admin credit adjustment tool), log in as the broke user again and add a task. | It succeeds and costs 10; the balance is 10. |

### TODO-12 Access control

**Purpose:** another user's tasks are invisible.
**Preconditions:** `qa.user@example.com` has `#1`; `qa.broke@example.com` has its own `#1`.

| # | Action | Expected result |
|---|---|---|
| 1 | Logged in as `qa.broke@example.com`, open `/todo/1/`. | Their own task `#1` (numbers are per user), not `qa.user`'s. |
| 2 | Open `/todo/9999/` and `/todo/1/`. | A 404 page for both. |
| 3 | Open `/todo/labels/` and look for another user's labels. | Only your own labels. |
| 4 | As `qa.user@example.com` write `#1` in a description of a task. | The reference links to `qa.user`'s own task; as `qa.broke@example.com` a `#500` that doesn't exist for them stays plain text. |

### TODO-13 Settings

**Purpose:** the default due time can be changed.
**Preconditions:** logged in as `qa.user@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open **Settings**. | Heading "Settings" and, in order: a "Start page" section with an "Open To-do on" select showing "Today" (TODO-78); a "Default due time" section with a time field showing `9:00 AM` and the note that it is the time a date-only task is treated as due and such a task is still shown date-only; "Default reminder" (TODO-21); "Reminders on your phone" with a "Snooze for" select (TODO-40); one **Save** button for them all; "What tasks cost"; "Files" ("No files stored." for this user); "Images" with a ticked "Shrink new images (free)" box (TODO-83); "Add tasks by email" (TODO-33). |
| 2 | Change it to `7:45am` (Tab) and **Save**. | "Saved." in green; reload shows `7:45 AM`. A nonsense value (`banana`) shows "Enter a time like 9:00 PM." under the box and saves nothing. |
| 3 | Clear the field and Save. | The browser's required prompt (or "Default due time: Enter a time."). |
| 4 | Click the "account page" link. | Goes to the account page where the time zone can be changed. |

### TODO-14 The blocked banner (admin-seeded)

**Purpose:** the layout shows "Tasks are blocked" while creation is blocked. Completing a repeating task without credits
reaches it (TODO-20 step 6); here it is set from the admin shell.
**Preconditions:** logged in as `qa.user@example.com`; a shell (see Preconditions: without one mark the case **BLOCKED (needs-setup)**).

| # | Action | Expected result |
|---|---|---|
| 1 | (shell step) `python tests_e2e/ai/manage.py shell -c "from django.utils import timezone; from apps.todo.models import TodoAccount; print(TodoAccount.objects.filter(user__email='qa.user@example.com').update(creation_blocked_at=timezone.now()))"` (prints `1`). Reload `/todo/`. | An amber banner "Tasks are blocked. A repeating task is waiting to be paid. Adding tasks resumes when you add credits." with a **Top up** link on every To-do page. |
| 2 | Try to add a task. | A red message "Top up your credits to add tasks: a repeating task is waiting to be paid."; nothing is created. |
| 3 | (shell step) The same command with `update(creation_blocked_at=None)`. Reload. | The banner is gone; adding works. |

### TODO-15 Admin

**Purpose:** staff can see tasks and the settings.
**Preconditions:** logged in as `qa.admin@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/admin/` and find the **To-do** section. | Entries (any order): Attachments, Comments, Inbound emails, Inbound messages, Labels, Recurrences, Reminder deliveries, Reminders, Saved filters, Tasks, To-do accounts, To-do settings (no "Deliverys"). |
| 2 | Open **Tasks**. | A read-only list (user, number, title, state, resolution, due date, priority, charged credits, unpaid, source) with filters for state, resolution, priority, source, closed, trash and unpaid, and a search box (title, number, email). No "Add" button; opening a task shows no Save button; deleting is refused. |
| 3 | Search `1`. | The tasks numbered 1 of every user. |
| 4 | Open **To-do settings**. | Straight to the one form: free tasks per month (10), task price (10), trash days (30), max open tasks per user (10000), max labels per user (200), max attachment bytes (52428800), max attachments per task (20), max inbound rows per day (500), each with its help text. Change the price to `0`, save; as `qa.user@example.com` the next task beyond the allowance costs nothing. Put it back to 10. |
| 5 | Open **To-do accounts**. | One row per user who visited, with next task number, "Created this month", "Task creation blocked", stored bytes and "Storage frozen"; opening one shows its email address codes inline (code, active, created, retired), read-only. Filters for blocked and frozen. |

### TODO-16 Dark mode and mobile layout

**Purpose:** the pages work in both themes and on a phone.
**Preconditions:** logged in as `qa.user@example.com` with some tasks, labels and a subtask.

| # | Action | Expected result |
|---|---|---|
| 1 | Set the theme to dark under Appearance on the account page; open Today, a task page, Labels and Settings. | Every surface has a dark twin: no white boxes, text readable (the due badges, flags, chips, red errors, the menu, the dialogs). |
| 2 | Set the viewport to 375 px wide and open `/todo/`. | No horizontal page scroll. The sidebar is a single horizontally scrolling row of links above the content (and a second one for **Filters** once any exist); when items are hidden to the right the last visible one fades out, a hint to scroll. The quick-add title is full width with the button below it; the date/time/priority controls wrap. |
| 3 | Open a task page and the Postpone menu. | The menu stays on screen; the Details controls wrap; the subtasks list fits. |
| 4 | Open Labels and edit a label. | The edit fields wrap onto several lines; the buttons stay reachable. |
| 5 | Tab through Today with the keyboard. | Every control (the drag handle, circle, title link, menu, trash) is reachable with a visible focus ring; the menus open with Enter and close with Escape. |
| 6 | Open a task page with a few comments, one edited and one deleted. | Comments, the "edited" marker, the deleted line and the add box all have dark twins; at 375 px the comment header, the menu and the textareas fit without horizontal scroll and the Save/Cancel buttons stay reachable. |

### TODO-17 Comments

**Purpose:** a task can be commented on in Markdown; a comment can be edited (its history stays visible), deleted
(its text stays viewable) and restored.
**Preconditions:** logged in as `qa.user@example.com` with a task `Write report` (`T_REPORT`, recorded in TODO-03)
that has no comments.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/todo/<T_REPORT>/` and scroll below the description and subtasks. | A **Comments** section with an "Add a comment" textarea (placeholder mentioning Ctrl+Enter), the Markdown hint ("... and `#1234` to link a task. Up to 10,000 characters.") and a **Comment** button. No comments yet. |
| 2 | Click **Comment** with the box empty. | A red message "Comment: Write a comment." under the Comments heading; nothing is added. |
| 3 | Type `First **comment** with a [link](https://example.com)` and press **Ctrl+Enter** (Cmd+Enter on a Mac). | The comment appears without a page reload: your initial in a round avatar, your name, "just now" (hover: the full local date and time), the text with "comment" in bold and "link" an underlined link that opens in a new tab. The heading reads "Comments (1)". The box is empty again. |
| 4 | Go to **All**. | The row of `Write report` shows a small comment icon with `1`. |
| 5 | Back on the task page, open the comment's menu (the "..." button) and choose **Edit**. | The comment text is replaced by a textarea holding the Markdown source, with the hint and **Cancel** / **Save**. Type something extra and click Cancel (or press Escape): it closes without changes, and opening Edit again shows the saved text, not what you typed. |
| 6 | Change it to `Second version` and **Save**. | The text shows `Second version` and a small "(edited)" marker appears after the time (hover: when). |
| 7 | Edit it again to `Third version`, then click "(edited)". | A box "Earlier versions" opens below the comment listing, newest first, `Second version` then `First comment with a link`, each with "Replaced <date and time>". **Hide** closes it. |
| 8 | Open the menu and choose **Delete**. | A confirmation dialog "Delete comment" ("You can still show and restore it afterwards."). **Cancel** closes it; confirm with **Delete**. |
| 9 | After confirming. | The page reloads at the comments; the comment is now a muted italic line "Comment deleted just now." with a **Show** link. The heading no longer counts it; on **All** the comment icon of the row is gone. |
| 10 | Click **Show**. | A dashed box with the last text (`Third version`) rendered, and **Restore**, **History** and **Hide** buttons. **History** lists the two earlier versions again. **Hide** closes the box. |
| 11 | Click **Show**, then **Restore**. | The comment is back as a normal comment with its "(edited)" marker and the text `Third version`; the heading counts it again. |
| 12 | Type `draft` in the add box (do not send it), then click **Complete**. | The task is completed and the page's panel updates, but the text `draft` is still in the add box (the comments section is not re-rendered). Send it: allowed, comments can be added to a completed task. |
| 13 | Move the task to the trash and open it from **Trash**. | The comments are visible and read-only: no add box, no menu. **Restore** the task afterwards. |
| 14 | Paste a 10,001-character text into the add box and submit. | A red message "Comment: Comment is too long (at most 10,000 characters)." (the browser may also stop typing at the limit). |
| 15 | Log in as `qa.broke@example.com` and open `/todo/<T_REPORT>/` (their own task with that number, if any) or `/todo/9999/`. | Nothing of `qa.user`'s comments is visible; an unknown number is a 404. |

### TODO-18 Task references

**Purpose:** `#12` (any number from 1 to 9 digits) and task URLs link to the task, and a task lists the tasks that mention it.
Numbers start at 1 (issue #431), so a reference is short (`#1`, `#12`); only a number of one of your own tasks becomes a link.
**Preconditions:** logged in as `qa.user@example.com` with at least three tasks: `T_REPORT`, `T_CALL` and `T_LATE`
(recorded earlier).

| # | Action | Expected result |
|---|---|---|
| 1 | Edit the description of `T_CALL` to `Prepare for #<T_REPORT> and #9999 and #8888 and #0 and #007.` and save. | The rendered description shows `#<T_REPORT>` as a link (green-ish task-ref link) to `/todo/<T_REPORT>/`; `#9999` and `#8888` stay plain text (no task of yours has those numbers), and so do `#0` and `#007` (a number has no leading zero and starts at 1). |
| 2 | Open `/todo/<T_REPORT>/`. | A **Referenced by** section (between Subtasks and Attachments, above the Comments) lists `#<T_CALL> Call ...` as a link; no "in a comment". |
| 3 | On `T_LATE`, add the comment `Related: http://localhost:8765/todo/<T_REPORT>/ and [that one](/todo/<T_REPORT>/)` (write the first address with the host you opened the site on: it must equal the server's base URL, e.g. `http://qr.localhost:8775` on a parallel server). | Both render as links to the task (the absolute one is not opened in a new tab). |
| 4 | Open `T_REPORT`. | **Referenced by** now also lists `#<T_LATE> ...` followed by "in a comment"; the entries are ordered by task number. Clicking the `T_LATE` entry opens its page scrolled to that comment. |
| 5 | On `T_LATE`, edit the comment to remove the links, then open `T_REPORT`. | The `T_LATE` entry is gone. |
| 6 | Edit the same comment to mention `#<T_REPORT>` again, then **Delete** it. Open `T_REPORT`. | The `T_LATE` entry is gone again (a deleted comment references nothing). **Restore** the comment: the entry returns. |
| 7 | Move `T_CALL` to the trash. Open `T_REPORT`. | `T_CALL` is no longer listed. Restore it: it is listed again. |
| 8 | On `T_REPORT`, add a comment `#<T_REPORT>` (itself). | It renders as a link to itself, but `T_REPORT`'s own **Referenced by** does not list `T_REPORT`. |
| 9 | Log in as `qa.broke@example.com`, write in a description of one of their tasks the number of a `qa.user` task that is higher than any of theirs (for example `qa.user`'s newest task; they have no task with that number). | It stays plain text, and `qa.user`'s task is unaffected. |
| 10 | As `qa.user@example.com` edit a description to `# Big heading` then a line `#<T_REPORT> next` (no space between `#` and the number). | `Big heading` renders as a level-1 heading (a space after `#` makes a heading) and `#<T_REPORT>` as a link, not a heading. |

### TODO-19 Repeating task, fixed schedule

**Purpose:** a fixed-schedule repeat keeps to its schedule when a task is postponed or completed late.
**Preconditions:** logged in as `qa.user@example.com` with at least 4 free tasks left this month (or enough credits); on `/todo/`.
Compute dates from the heading of **Today**; "the 1st" below means the first date of the rule on or after today: the 1st
of next month, **except when today is the 1st**, when it is today (then `Pay rent` is on **Today** at step 3, "the 5th"
at step 5 is the 5th of this month, and step 7's new occurrence is due on the 1st of next month).

| # | Action | Expected result |
|---|---|---|
| 1 | In the quick-add box type `Pay rent`. Open **Repeat**. | A popover with **Frequency** (Does not repeat, Day, Week, Month, Year), defaulting to "Does not repeat", and a **Remove repeat** / **Done** row. No mode radios yet. |
| 2 | Choose **Month**; under **On** choose **Day of the month** and type `1`. | The button label reads "Every month on the 1st". "Every [1] month" is shown; **Ends** offers Never / After a number of times / On a date; two radios: "Fixed schedule: the next one is due on schedule even if this one is late" (selected) and "From completion: the next one is counted from when I complete this one". |
| 3 | Click **Done**, then **Add task**. | The task is created. It is not on Today (it is due on the 1st, unless today is the 1st); open **All**: the row shows `Pay rent`, the date of the 1st and a repeat icon with "Every month on the 1st". Record the number as `T_RENT`. |
| 4 | Open `/todo/<T_RENT>/`. | The Date field is the 1st (a rule with no date takes its first date). Below Details: the chip "Every month on the 1st (fixed schedule)" and a **Stop repeating** link. |
| 5 | Click **Postpone** > **Pick a date**, choose the 5th (of the month the 1st is in). | The Date field is the 5th. The chip still says "Every month on the 1st". |
| 6 | Click **Complete**. | The task shows "Done <date, time>", with the note "Reopening this task keeps the next occurrence of the repeat if one was already created: nothing is deleted or refunded." |
| 7 | Open **All**. | A new `Pay rent` (number `T_RENT + 1`) is due on the 1st of the month **after** the one it was due in (not the 5th plus a month), with the same chip. Open **Closed**: the finished one is its own row. |
| 8 | Open `/todo/<T_RENT>/` and click **Reopen**. | It is open again; **All** still lists the next occurrence (two open `Pay rent` rows). Move this older one to the trash with its row's trash icon: with two open occurrences there is no "Also stop repeating" checkbox, it just moves. |
| 9 | On the newer occurrence's row click the trash icon. | Now the newest is the only open occurrence: a dialog "Move to trash" with an unticked checkbox "Also stop repeating". Tick it and confirm. The row leaves **All**. Open its page from **Trash**: "This task no longer repeats." and no chip. |
| 10 | Create `Weekly review` with Repeat = Week, ticking Monday and Wednesday, Ends "After a number of times" `2`. | The weekday boxes are listed **Sun, Mon, Tue, Wed, Thu, Fri, Sat** (the list under Month > "A weekday of the month" starts with Sunday too). The button reads "Every week on Monday, Wednesday, 2 times"; ticking Sunday too names it first ("Every week on Sunday, Monday, Wednesday, 2 times"): untick it again. After adding, its date is the next Monday or Wednesday on or after today. |
| 11 | Open `Weekly review`, click **Stop repeating**. | The chip and the link disappear and "This task no longer repeats." shows; the task stays open. Click **Repeat** > **Week** > **Done**: closing the popover saves, and the chip returns ("Every week"). Changing the controls inside the popover saves nothing until it closes. |
| 12 | In the Repeat popover enter Month with "On" = **Day of the month** `31` on a task and close the popover (it saves). Open its page. | The chip reads "Every month on the 31st". (Completing it later skips months without a 31st: not checked here.) |
| 13 | In the Repeat popover choose **Ends** > **On a date** and pick a date. | The button label ends with `until 11/02/2026`-style text (the account's date format), the same way the chip writes it. The last-date box is the site's date field: typing `11/02/2026` works as well as the calendar. |
| 14 | Open the page of a **subtask**, then of a **completed** task. | Neither has a **Repeat** control in Details (a subtask never repeats and only an open task can). The quick-add box and an open top-level task do. |

### TODO-20 Repeating task, from completion

**Purpose:** a from-completion repeat counts from the day the task was completed.
**Preconditions:** logged in as `qa.user@example.com`; on `/todo/`.

| # | Action | Expected result |
|---|---|---|
| 1 | Add `Rotate tires` with today's date, Repeat = **Month**, "Every" `3`, "On" = **The same day of the month**, mode **From completion**. | The label reads "Every 3 months" and the chip after adding says "Every 3 months (from completion)". The task is due today. |
| 2 | Complete it from Today. | It leaves Today. Open **All**: a new `Rotate tires` due exactly 3 months from **today** (the completion day). Its subtasks (if any were open) are copied; the closed original is in **Closed**. |
| 3 | Open the new task, change Date to a day last week (it saves on Tab), then **Complete**. | The next one is again 3 months from the day you completed it (today), not from the date you edited. |
| 4 | Create a task `Water plants`, Repeat = **Day**, Ends **On a date** = tomorrow, mode Fixed. Complete it twice. | After the first completion a new one is due tomorrow. After completing that one, no new `Water plants` is created and the last one shows "This task no longer repeats." |
| 5 | Add a task whose Repeat is **Year**, "On" = **A month and day**, left at day 1, month January. | The label reads "Every year on January 1" (month first; "1 January" for `dd/mm/yyyy`); after adding, the date is the next 1 January on or after today. |
| 6 | Nothing to do here: an occurrence the balance can't pay for (owed, the "Tasks are blocked" banner appearing at once, the refusals and the settling after a top-up) is TODO-36. | -- |

### TODO-21 Reminders

**Purpose:** a task's reminders are listed, added, edited and removed, a new task with a date gets the default one, and a
due reminder shows in the notification bell and the history.
**Preconditions:** logged in as `qa.user@example.com` with at least 3 free tasks left this month (or enough credits).
The delivery steps 9, 11 and 14 are shell steps (the scheduler does not run on this server): without a shell mark them
**BLOCKED (needs-setup)**. Delivery by email is TODO-32.

| # | Action | Expected result |
|---|---|---|
| 1 | Open **Settings**. | A "Default reminder" section: a select "New tasks with a date" showing "Get a reminder", an amount `5`, a unit "minutes before", a "Default channel" select showing "In-app", the note "Email reminders go to your confirmed address only" and a **Reminder history** link. Under it a "Reminders on your phone" section (TODO-40). |
| 2 | In the quick-add box type `Call the bank`, set Date = today and Time = 23:00 (if it is already past 22:55 in your zone the default reminder is due at once and shows "Skipped": pick a later date), **Add task**. Record the number as `T_BANK`. Open `/todo/<T_BANK>/`. | A **Reminders** block lists "5 minutes before (in-app)" with "Fires" and today's date at 10:55 PM. Its row on Today shows a small bell icon. Under it, **History** says "No reminders sent yet." |
| 3 | In the add row choose **1 hour before**, channel **Both**, and press **Add**. | The list now has "1 hour before (both)" (fires 10:00 PM) above the 5 minute one. |
| 4 | Add **1 hour before** again. | A red message "Reminder: There is already a reminder at that time." and the list is unchanged. |
| 5 | Choose **Custom...**, enter `2` and unit `days before`, channel Email, **Add**. | "2 days before (email)" is listed (shown as "Skipped": its time, two days before the due time, is more than a day past, so it is created already sent and never delivered; it has **no** History row, which still reads "No reminders sent yet."). |
| 6 | Click the pen on "5 minutes before", change the amount to `15`, **Save**. | The row reads "15 minutes before (in-app)" and fires at 10:45 PM. Press **Cancel** on another row's editor: nothing changes. |
| 7 | Click the bin on the "2 days before" row. | It is removed. |
| 8 | In **Details** clear the Date and press Tab. | A browser confirmation "Clearing the date removes its 2 reminders. Continue?". Cancel: nothing changes and the date is back in the field. Accept: the Reminders block says "Set a due date to add reminders." and the bell is gone from the row (the time was cleared with the date). Set the date to today and the time to 23:00 again (each saves on Tab): the default reminder ("5 minutes before (in-app)", fires 10:55 PM) is back, alone. |
| 9 | (shell step) Make the reminder due a minute ago: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.todo.models import Reminder; print(Reminder.objects.filter(task__user__email='qa.user@example.com', task__number=<T_BANK>).update(fire_at=timezone.now() - timedelta(minutes=1), sent_at=None))"` (prints `1`), then run the job: `python tests_e2e/ai/manage.py shell -c "from apps.todo.jobs import send_reminders; send_reminders()"`. Reload any To-do page. | The header bell shows a new notification titled `Call the bank` with the body "Due <today's date>, 11:00 PM" (the date in the public wording, `Nov 16, 2026`), which opens the task. |
| 10 | Open `/todo/<T_BANK>/`. | **History** lists the delivery (date, time, "In-app"). Open **Settings** > **Reminder history**: the same row with `#<T_BANK> Call the bank` linking to the task. |
| 11 | (shell step) Run the `send_reminders()` command of step 9 again. | Nothing new: the bell count and the history are unchanged (a reminder is delivered once). |
| 12 | In **Settings** choose "Get no reminder", **Save**, then add a task `No reminder please` with a date. | Its page says "No reminders." and its row has no bell. Restore the setting (5 minutes) afterwards. |
| 13 | Complete a repeating task that has a reminder (create `Pay rent`, Repeat = Week, with a 15 minute reminder, then **Complete**). Open the new occurrence. | It has the same reminder ("15 minutes before"), unsent, firing before the new date. |
| 14 | (Only if step 9 ran.) Postpone `Call the bank` to **Tomorrow** (the Postpone action on its row or the task page), open the notification bell, then open `/todo/<T_BANK>/`. | The bell no longer lists the `Call the bank` notification of step 9 (its "Due ..." line named the old date). The reminder it already delivered is armed again: the Reminders block shows "Fires" (not "Sent") with tomorrow's date at 10:55 PM. (shell step) Running `send_reminders()` now delivers nothing (it is not due yet). |
| 15 | (Only if step 14 ran.) (shell step) Make the reminder due again with the first command of step 9, run `send_reminders()`, and open the notification bell. | One `Call the bank` notification, saying "Due <tomorrow's date>, 11:00 PM" (the bell shows at most one reminder notice per task). The task's **History** lists both deliveries. |

### TODO-22 Search

**Purpose:** search finds tasks by title, description and comments, ignoring case, accents, punctuation and
formatting; `*` and `?` are wildcards, `/.../` or the Regex box is a regular expression.
**Preconditions:** logged in as `qa.user@example.com` with these tasks (create them first; the numbers do not
matter): `Pay the rent` (priority 1, label `Home`, due in 2 days), `Walk the Cão` (priority 2, description
`Take the **big** leash`, one comment `The plumber called`), `Old rent receipt` (completed) and `Parent 0`.

| # | Action | Expected result |
|---|---|---|
| 1 | Look at the sidebar of **Today**. | Above the menu a "Search tasks" box with a `?` button, a **Regex** checkbox and an **Include closed** checkbox; below the menu a **Filters** heading ("No saved filters" for now). On a 375 px wide screen the box sits at the top of the page. |
| 2 | Type `rent` in the box and press Enter. | `/todo/search/?q=rent`: the heading "Search", the search form with `rent` in it, "2 results" (`Pay the rent` and `Parent 0` -- "rent" inside "parent" --, and no completed task), each row with a line such as "Title: pay the **rent**" where the match is highlighted, and the note "matches shown without accents or formatting". `Old rent receipt` is not listed. |
| 3 | Tick **Include closed** (in the page's form; a "Closed as" select, All / Done / Won't do, appears next to it). | The list refreshes without a page reload and the address bar changes to `...?q=rent&include_completed=1`: 3 results, `Old rent receipt` last, struck through. |
| 4 | Replace the text with `CAO` (capitals, no accent). | `Walk the Cão` is found ("Title: walk the **cao**"). Try `walk the cão!` too: found. |
| 5 | Search `big leash`, then `**big**`. | Both find `Walk the Cão` with "Description: take the **big** leash" (the Markdown marks are not part of the text). |
| 6 | Search `plumber`. | `Walk the Cão` is found with "Comment: the **plumber** called". |
| 7 | Search `pay*rent`, then `pa?ent`, then `pa.ent`. | `pay*rent` finds `Pay the rent`; `pa?ent` finds `Parent 0` ("pa" + any letter + "ent"); `pa.ent` finds nothing (a dot is not a wildcard) and the list says "Nothing matches. Closed tasks are left out unless you tick Include closed." (the second sentence only while that box is unticked). |
| 8 | Search `/^pay (the )?rent$/`. | `Pay the rent` only. The slashes alone make it a regular expression. Then type `^pay` with the **Regex** box ticked: `Pay the rent`. Then `/^Pay/` (a capital): also `Pay the rent`, because the letters you type are lower-cased for you. |
| 9 | Search `/(/`. | A red line "Invalid regular expression." above the results; nothing else changes. Try `/(a)\1/`, `/a(?=b)/`, `/(?>a+)b/`, `/a++b/` and `/(?P<x>a)b/`: the same message. Clear the box and press Search: "Type something to search for." |
| 10 | Type 201 characters. | The browser stops at 200 characters in the box. |
| 11 | Open the `?` help. | A popover lists `*`, `?`, `/.../` or the Regex box (with the note that a regular expression is matched against the normalised, lower-case text and that its letters are lower-cased for you), the shared syntax, "case, accents, punctuation and formatting are ignored" and "deleted comments and earlier edits are not searched". Escape closes it. |
| 12 | Delete the plumber comment (on the task page), then search `plumber`. | `Walk the Cão` is no longer found. Restore the comment: found again. Edit the comment to `The electrician called`: `plumber` finds nothing (the earlier text is not searched), `electrician` does. |
| 13 | Open the filter bar: tick **Priority 1**, with the text box empty. | Only priority 1 tasks (`Pay the rent`); no text is needed when a filter is chosen. With **Labels > @Home**: the same. With **Due date > Next 7 days**: `Pay the rent`. With **No date**: the undated ones. With **Custom** two date fields (text boxes with calendar buttons, disabled until Custom is chosen) appear; typing a date in each searches when the box is left. |
| 14 | Combine `rent` with Priority 2. | Nothing matches. Change the **Sort by** to Title: the order follows. |
| 15 | Search for something with more than 50 results (create 51 tasks named `bulk N` if needed) and open page 2 from the pager. | Page 2 loads in place with the rest, and the address bar shows `&page=2`; a reload shows the same page. |
| 16 | In the results, complete a task with its circle. | The row stays in the list, shown as completed (a search keeps completed tasks it lists). |
| 17 | Log in as `qa.broke@example.com` and search `rent`. | None of `qa.user`'s tasks appear. |
| 18 | As `qa.user@example.com` search `1` (then `#1`). | The task numbered exactly `#1` is listed (without a snippet unless its text contains `1`), next to any task whose text contains "1". Searching `11` finds no task by number unless one is numbered `11` (an exact match only), and `1*` does not match by number either. |

### TODO-23 Saved filters

**Purpose:** a search can be saved under a name, listed in the sidebar with a count, run, updated, renamed,
reordered and deleted.
**Preconditions:** logged in as `qa.user@example.com` with the tasks of TODO-22.

| # | Action | Expected result |
|---|---|---|
| 1 | Search `rent*` with **Include closed** ticked and click **Save as filter**. | A dialog "Save as filter" with a Name box focused. |
| 2 | Click **Save** with the name empty. | The browser asks to fill in the field; nothing is saved. |
| 3 | Name it `Rent stuff` and press Enter. | The page goes to `/todo/filters/<id>/` headed "Rent stuff", with a green message "Saved the filter Rent stuff." and the summary `"rent*" · including closed`; the same results as the search. The sidebar's **Filters** now lists `Rent stuff` highlighted, with a count of its **open** tasks (the count appears a moment after the page, not with it). |
| 4 | Save the same search again as `rent stuff` (another case). | The dialog shows "Name: You already have a filter with this name." and stays open. Cancel closes it. |
| 5 | On the filter's page tick **Priority 1**. | The results refresh, the address bar becomes `/todo/filters/<id>/?q=rent*&include_completed=1&priorities=1&sort=date` and an **Update filter** button appears beside **Save as filter**. Untick it: the button goes away. |
| 6 | Tick **Priority 1** again and click **Update filter**. | The page reloads at `/todo/filters/<id>/` with "Updated the filter Rent stuff."; the summary now starts `priority 1 ·`; the sidebar count changed. |
| 7 | Open another filter in the sidebar (save `Urgent` for priority 1 from the search page first). | Each runs its own params; the sidebar entry of the current one is highlighted. |
| 8 | Open **Filters** (the sidebar heading) `/todo/filters/`. | A list: name (a link), "N open tasks" (filled in just after the page shows) and the summary line, a drag handle, a pencil and a trash can. |
| 9 | Click the pencil on `Urgent`, change the name to `Rent stuff` and save; then to `Important`. | The first is refused with "Name: You already have a filter with this name." (nothing changes); the second renames it in place. Escape cancels the edit. |
| 10 | Drag `Important` above `Rent stuff`, then reload. | The new order sticks, also in the sidebar (the sidebar's Filters list already shows it right after the drop, without a reload). |
| 11 | Delete a label that a filter uses (Labels page), then open that filter. | The filter still runs; the deleted label is gone from its summary, and an amber notice says "A label this filter used has been deleted, so it no longer narrows the results" (adding "this filter now selects every open task" if the label was its only criterion) and "Change the filter and choose "Update filter" to fix it." On `/todo/filters/` its row says "A label this filter used was deleted and is ignored." After **Update filter** the notices are gone. |
| 12 | Click the trash can on a filter. | A confirmation "Delete filter" ("Your tasks are not affected."); Cancel closes it; Delete removes it and shows "Deleted the filter ...". |
| 13 | Create 21 filters (name them `F01`..`F21`). | The sidebar lists the first 20 and "and N more" linking to the filters page, which lists all of them. The 51st is refused with "You can have up to 50 saved filters." |
| 14 | Open `/todo/filters/<id of another user's filter>/` (log in as `qa.broke@example.com` with an id from `qa.user`). | A 404. |
| 15 | In dark mode and at 375 px wide, open the search page, the filters page and the save dialog. | Every surface has a dark twin; the highlighted match is readable; nothing scrolls horizontally; the dialog fits. |

### TODO-24 Reordering with the keyboard

**Purpose:** every drag-to-reorder list can be ordered with the arrow keys.
**Preconditions:** logged in as `qa.user@example.com` with at least three tasks due today, a parent with three
subtasks, three labels and two saved filters (TODO-07, TODO-08, TODO-23).

| # | Action | Expected result |
|---|---|---|
| 1 | On **Today** Tab to the grip handle of the second task. | The handle takes focus with a visible ring; it is a `role="button"` named "Reorder <title>: use the up and down arrow keys" (its tooltip says "Drag to reorder, or use the up and down arrow keys"). |
| 2 | Press the up arrow once, then wait a moment. | The row moves above the first one at once and keeps the focus on its handle; a screen-reader announcement "<title> moved to position 1 of N." is made (a polite live region); one request is sent for the burst. Reload: the order is kept. |
| 3 | Press the down arrow twice quickly. | The row moves two places down; still only one save after the burst. At the top or bottom of the list another press in that direction moves nothing and announces "<title> is already first." / "... is already last." |
| 4 | Repeat on a parent's **Subtasks**, on **Labels** and on **Filters** (`/todo/filters/`). | Each list reorders the same way and keeps the order after a reload. After a move on Filters the sidebar's Filters list shows the new order without reloading. |
| 5 | Press the arrow keys with the focus on a checkbox or the title link of a row. | Nothing is reordered (only a handle reacts). |

### TODO-25 Lists fix themselves when the last row leaves

**Purpose:** an action that removes the last row of a list shows the empty state at once, and trashing a parent takes
its subtasks away too.
**Preconditions:** logged in as `qa.user@example.com` with exactly one task due today (nothing overdue), one overdue
task, and a parent with two open subtasks.

| # | Action | Expected result |
|---|---|---|
| 1 | On **Today** complete the only task due today (click its circle). | The row leaves and, without a reload, the empty state appears in its place: a check icon, "Nothing due today", "Add a task above." (after a reload with an overdue task still listed it would read "Nothing else due today"). The sidebar count drops. |
| 2 | Complete the only overdue task from its circle (or, on a fresh overdue task, use **Reschedule overdue to today** and confirm). | When the Overdue list loses its last task the whole Overdue section disappears (its heading and its button too) without a reload. |
| 3 | Open **Upcoming**; trash the only task of a day. | That day's list shows "Nothing due" in its place. Do the same on **All** with the last open task: "No open tasks. Add one above."; on **Closed**: "No closed tasks yet."; on **Trash** delete the last one forever: "The trash is empty." |
| 4 | On **All** trash the parent that has two open subtasks. | The parent's row **and** both subtask rows leave the list at once. In **Trash** all three are listed; restoring or deleting the parent forever there removes the subtask rows too. A subtask trashed on its own earlier stays listed. |
| 5 | Trash a parent with subtasks, open **Trash** and restore one subtask (red "Restore the parent task first."), then restore the parent. | The red message is cleared by the successful restore. |

### TODO-26 Editors, tab titles and the settings page

**Purpose:** small behaviours: Cancel discards, the title follows the task, the labels' dark chips, Settings title.
**Preconditions:** logged in as `qa.user@example.com` with a label `Home` and a task.

| # | Action | Expected result |
|---|---|---|
| 1 | Edit a label's name, then press its X (or Escape); open the editor again. Do the same for a saved filter's rename and the task's description. | Each shows the saved text again, not what you typed, and a refusal an earlier save left in the message slot is gone. |
| 2 | Open `/todo/settings/`. | Tab title `Settings - To-do - ZipTrigo`. |
| 3 | In dark mode (account page > Appearance) open a task with the `Home` label and the Labels page. | The label chip text is a lighter tint of its colour so it reads on the dark card (contrast of at least 4.5:1); a rendered checklist box in the description is dark too, not a white box. |
| 4 | With a screen reader or the accessibility tree, inspect a rendered checklist box and the sidebar's Filters label. | The box is named after its item's text; "Filters" is a link inside a paragraph (not a heading placed before the page's h1). |

### TODO-27 A fresh account for the files, email and storage cases

**Purpose:** set up the account TODO-28 to TODO-33 and TODO-37 use, so their files, emails and paused storage
never touch the seeded accounts.
**Preconditions:** signed out (or another browser context).

| # | Action | Expected result |
|---|---|---|
| 1 | On `/account/register/` create `qa.todo.<random>@example.com` (record it as `T2`), name `Todo Files`, password `TodoQa-4821!`. | The neutral "Check your email" page. |
| 2 | Open `/__e2e__/mail/?to=<T2>` (reload until it arrives, up to a minute) and click the link of "Confirm your ZipTrigo account email"; press **Confirm my email**. | "Email Confirmed!". |
| 3 | Sign in as `T2` and open `/todo/`. | Today is empty, "0 of 10 free tasks used this month.". The bell has the welcome notification; `/billing/credits/` shows 1,000 credits ("A gift for your new account"). `/account/` shows a Time zone: the browser's (saved by the first page after sign-in). |
| 4 | Add `Files task` due today. Record its number as `T2_TASK` (`1`). Open `/todo/1/`. | Under the panel an **Attachments** section: a dashed drop zone "Drop files here, or" with an **Add files** button and "Up to 50.0 MB each, 20 per task. Stored files are billed by size, daily."; below it "No files attached.". Then **Comments**, whose add form has an **Attach files** button and "Up to 50.0 MB each; they count toward the task's 20 files and are billed by size, daily.". |
| 5 | Open **Settings**. | The "Files" section reads "No files stored." and "Files attached to your tasks are billed by size, once a day, at the same rate as the other products. Files on tasks in the trash are billed until the trash is emptied." |

### TODO-28 Attachments: upload, open in the browser or download

**Purpose:** files go straight to the bucket and are listed on the task; Open shows only a file whose bytes are an
image or a PDF, whatever its name or declared type.
**Preconditions:** TODO-27 done, signed in as `T2` on `/todo/<T2_TASK>/`; paste the file helper (Test data > Files).

| # | Action | Expected result |
|---|---|---|
| 1 | Click **Add files**. | The browser's file chooser opens (cancel it). The button is reachable with Tab and has a visible focus ring. |
| 2 | `todoPick([{ name: 'photo.png', type: 'image/png', base64: PNG_A }])`. | A row appears in the drop zone's list with the name, the size "1 KB", a progress bar (named "Upload progress of photo.png") and a cancel x ("Cancel upload of photo.png"); the status moves through "Preparing…", "Uploading…", "Finishing…" (may be too quick to see). In the network log: `POST .../attachments/start/` (201), a `PUT` to `localhost:4566` (200), `POST .../attachments/<id>/complete/` (200). The row then goes and the list below shows `photo.png`, "280 bytes", an image icon, **Download**, **Open** and **Remove**, with a small preview of the image under the row (TODO-80). No console errors. |
| 3 | `todoPick([{ name: 'scan.pdf', type: 'application/pdf', base64: PDF_A }, { name: 'notes.txt', type: 'text/plain', text: 'hello world\n' }, { name: 'fake.png', type: 'image/png', text: 'this is no png\n' }])`. | Three rows upload in parallel; the list then holds four files, oldest first (the three new ones in the order their uploads started, normally as picked): `photo.png`, `scan.pdf` (PDF icon, "588 bytes", **Open**), `notes.txt` ("12 bytes", a plain file icon, **no Open**), `fake.png` ("15 bytes", a plain file icon, **no Open**: its bytes are not a PNG, so the name and the declared type don't count). |
| 4 | Click **Open** on `photo.png`. | A new tab shows the light-gray image itself (not a download prompt). Close it. **Open** on `scan.pdf`: the PDF shows in the browser's viewer ("STAPLES 42.10"). |
| 5 | Click **Download** on `notes.txt`, then on `fake.png`. | Each downloads (no new page) under its own name, `notes.txt` with the 12 bytes `hello world`, `fake.png` with the 15 bytes of text. `photo.png`'s **Download** also downloads (does not open). |
| 6 | Reload the page. | The four files are still listed, in the same order. The task's row on **Today** has no attachment marker (rows don't show one). |
| 7 | Open **Settings**. | "Files": "**895 bytes** stored, less than 0.01 credits a day." (280 + 588 + 12 + 15). |
| 8 | On the task page click **Remove** on `fake.png`. | The shared dialog "Remove file": "Remove fake.png from this task? This can't be undone." **Cancel** closes it. Confirm with **Remove**: the page reloads with the flash "Removed fake.png." and three files are left. Settings now says "880 bytes". |
| 9 | Sign in as `qa.broke@example.com` (another context) and open `http://localhost:8765/todo/attachments/<id of photo.png>/download/` (the id is in its Download link) and the same with `?inline=1`. | A 404 page for both: another user's file is never served. |

### TODO-29 Attachment limits and task states

**Purpose:** the size and per-task limits are enforced, and only an open task takes files.
**Preconditions:** TODO-28 done (`T2_TASK` has 3 files); signed in as `T2` on its page with the helper pasted; an
admin context for `/admin/todo/todosettings/`.

| # | Action | Expected result |
|---|---|---|
| 1 | `todoPick([{ name: 'empty.txt', type: 'text/plain', size: 0 }])`. | A row "empty.txt", "0 KB", red "✕ This file is empty." with a dismiss x ("Dismiss the message about empty.txt"); no request reaches the server. Dismiss it. |
| 2 | As admin, open **To-do settings**, set "Max attachment bytes" to `1048576` and "Max attachments per task" to `4`, save. Reload the task page. | The drop zone's hint reads "Up to 1.0 MB each, 4 per task. ...". |
| 3 | `todoPick([{ name: 'big.bin', size: 2 * 1024 * 1024 }])`. | Row "big.bin", "2 MB", red "✕ This file is larger than 1 MB."; no request. |
| 4 | The server checks too: in the console run `fetch(location.pathname + 'attachments/start/', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': document.cookie.match(/csrftoken=([^;]+)/)[1]}, body: JSON.stringify({name: 'big.bin', size: 2097152, content_type: '', checksum_sha256: '47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU='})}).then(async r => [r.status, await r.json()])`. | `[422, {error: "The file is too large (max 1 MB)."}]`. |
| 5 | `todoPick([{ name: 'photo-2.png', type: 'image/png', base64: PNG_A }])`. | It uploads: 4 files. |
| 6 | `todoPick([{ name: 'photo-3.png', type: 'image/png', base64: PNG_A }])`. | The row ends in red "✕ A task can have up to 4 files."; the list still has 4. Remove `photo-2.png` (flash "Removed photo-2.png."). |
| 7 | As admin put the two settings back to `52428800` and `20`. | Saved. The task page's hint is "Up to 50.0 MB each, 20 per task. ..." again. |
| 8 | **Complete** the task. | The panel shows it done. After a reload the Attachments section has **no** drop zone or **Add files** (a completed task takes no files), but the files are listed with Download / Open / Remove, and Download still works. The comment form still has **Attach files** (TODO-30). **Reopen** it. |
| 9 | **Move to trash**, then open the task from **Trash**. | No drop zone; the files are listed with **Download** (it works) and **Remove** (don't use it here). The comments are read-only. **Restore** the task: after a reload the drop zone is back. |
| 10 | Add a task `Throwaway` (no date), attach `scan.pdf` to it, note the "Files" line in Settings, then move it to the trash. | The Settings line is unchanged by the trash ("Files on tasks in the trash are billed until the trash is emptied"). |
| 11 | In **Trash** delete `Throwaway` forever and confirm. | "Task deleted."; Settings' "Files" drops by 588 bytes (its file was deleted with it). |

### TODO-30 Files on comments

**Purpose:** a comment carries files of its own, uploaded while the comment is written and saved with it.
**Preconditions:** TODO-29 done; signed in as `T2` on `/todo/<T2_TASK>/` (open), helper pasted.

| # | Action | Expected result |
|---|---|---|
| 1 | `todoPickComment('comment-new', [{ name: 'photo.png', type: 'image/png', base64: PNG_A }])`. | An upload row under the add box, then a chip: a paperclip, `photo.png`, "1 KB" and **Remove** ("Remove photo.png"). While it uploads the **Comment** button is disabled. The task's own **Attachments** list does not change. |
| 2 | Click **Comment** with the text empty. | Red "Comment: Write a comment." (and the same under the textarea); the chip stays. |
| 3 | Type `See the photo` and press Ctrl+Enter (Cmd+Enter on a Mac). | The comment appears with "See the photo" and, under it, `photo.png`, "280 bytes", **Download** and **Open**. The add box is empty and has no chip. The **Attachments** section still lists only the task's own files. |
| 4 | Click the comment's **Open**, then **Download**. | The image shows in a new tab; Download saves `photo.png`. |
| 5 | Pick `notes.txt` into the add box, then click the chip's **Remove** before sending. Send the comment `no file here`. | The chip goes (the draft file is deleted on the server); the new comment has no file. |
| 6 | Open the first comment's menu > **Edit**. | The edit form lists `photo.png` ("280 bytes") with a red **Remove** checkbox, and its own **Attach files** button. |
| 7 | `todoPickComment('comment-text-<that comment's id>', [{ name: 'scan.pdf', type: 'application/pdf', base64: PDF_A }])` (the id is in the comment's `id="comment-<id>"`), wait for the chip, **Save** without changing the text. | The comment now shows `photo.png` and `scan.pdf`, and **no** "(edited)" marker (a change of files only is not an edit of the text). |
| 8 | Edit again, tick **Remove** next to `photo.png`, **Save**. | Only `scan.pdf` is left under the comment. |
| 9 | Delete the comment (menu > **Delete**, confirm), **Show** it, then **Restore**. | While deleted its files are not shown; after Restore `scan.pdf` is back under it. |
| 10 | **Complete** the task and add a comment `done, receipt attached` with `notes.txt` attached. | Allowed: a completed task takes comment files (but no task attachments). **Reopen** the task. |
| 11 | As admin set "Max attachments per task" to the number of files the task has now (its Attachments list plus the files under its comments, deleted comments included), then attach one more file to a new comment. | The upload row ends in red "✕ A task can have up to <n> files." (comment files count toward the task's cap). Put the setting back to `20`. |
| 12 | Set the window to 375 px wide and dark mode (account page > Appearance). | The chips, the upload rows and the file lines under a comment wrap without horizontal scroll and have dark twins. |

### TODO-31 Paused storage

**Purpose:** when the storage can't be paid for, uploads and downloads stop (nothing is deleted), the owner is told by
email and in the app, and a top-up resumes it.
**Preconditions:** TODO-30 done (`T2` has stored files and about 1,000 credits); a shell; an admin context. The daily
metering that freezes an account does not run here, so the freeze is a shell step.

| # | Action | Expected result |
|---|---|---|
| 1 | (shell step) `python tests_e2e/ai/manage.py shell -c "from apps.todo.models import TodoAccount; from apps.todo.services.metering import freeze_account; freeze_account(TodoAccount.objects.get(user__email='<T2>'))"`. As `T2` reload `/todo/`. | An amber banner on every To-do page: "**Storage is paused.** Your credits couldn't cover the storage for your attachments. Nothing was deleted; uploads and downloads resume when you add credits." with **Top up** to `/billing/credits/`. |
| 2 | Open the bell. | A new notification "Your to-do file storage is paused" ("Your credit balance couldn't cover the storage for your attachments. Nothing was deleted; uploads and downloads are paused until you add credits."); clicking it opens `/todo/settings/`. |
| 3 | Open `/__e2e__/mail/?to=<T2>` (reload until it arrives). | One email "Your to-do file storage is paused": the balance couldn't cover the storage "(<size>, about 1 credit a day)", "Your files are safe, nothing was deleted.", uploads and downloads are paused and resume when the balance covers a day of storage; links **Add credits** and **Your to-do settings**, signed "The ZipTrigo Team". **Add credits** opens `/billing/credits/`, **Your to-do settings** `/todo/settings/`. |
| 4 | Open `/todo/<T2_TASK>/`. | The **Add files** button is disabled and the drop zone says "Uploads are paused until you add credits." with a **Top up** link; dropping a file or `todoPick(...)` does nothing. The comment form's **Attach files** is disabled with the same line. The files are still listed. |
| 5 | Click **Download** on a file, then **Open**. | Back on the task page with the red flash "Storage is paused: top up your credits to upload or download files."; nothing downloads. |
| 6 | Run the `fetch(... 'attachments/start/' ...)` of TODO-29 step 4 with `size: 280`. | `[422, {error: "Storage is paused: top up your credits to upload or download files.", frozen: true, top_up_url: "/billing/credits/"}]`. |
| 7 | **Remove** a file, and add a comment without files. | Both work ("Removed <name>."): removing saves money, and comments don't need storage. |
| 8 | Open **Settings**. | "Files" adds "Storage is paused until you add credits. **Top up**". As admin, `/admin/todo/todoaccount/` shows `T2` with "Storage frozen" ticked. |
| 9 | As admin, add 1 credit to `T2` with the adjustment tool. As `T2` reload the task page. | The banner is gone, **Add files** and **Attach files** work again, Download downloads. The "storage paused" notification is gone from the bell and `/notifications/`. |

### TODO-32 Reminders delivered by email and in the app

**Purpose:** a due reminder sends an email (with working links) and an in-app notification, once; a reminder long
past its time is skipped and says so; a completed task's reminder is not sent.
**Preconditions:** TODO-27 done; signed in as `T2`; a shell (without one mark this case **BLOCKED (needs-setup)**).

| # | Action | Expected result |
|---|---|---|
| 1 | Add `Email me <b>now</b>` due today at 23:30 (if it is later than 23:00 in your zone use tomorrow). Open it. Set the description to `Bring the **report** and #1` and save. Record its number as `T2_MAIL`. | The default reminder "5 minutes before (in-app)" is listed. The title shows the angle brackets as text. |
| 2 | Remove that reminder (bin), then add **At time of task** with channel **Both**. | One reminder: "At time of task (both)", "Fires <date>, 11:30 PM". |
| 3 | (shell step) `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.todo.models import Reminder; print(Reminder.objects.filter(task__user__email='<T2>', task__number=<T2_MAIL>).update(fire_at=timezone.now() - timedelta(minutes=1), sent_at=None))"` (prints `1`), then `python tests_e2e/ai/manage.py shell -c "from apps.todo.jobs import send_reminders; send_reminders()"`. | No error. |
| 4 | As `T2` reload the page and open the bell. | A notification titled `Email me <b>now</b>` (as text, not bold) with "Due <Mon D, YYYY>, 11:30 PM" (the public wording: a notification is the same for everyone); clicking it opens `/todo/<T2_MAIL>/`. The reminder now says "Sent <date, time>"; **History** lists two rows, "In-app" and "Email", with the time sent, and "All reminder history". |
| 5 | Open `/__e2e__/mail/?to=<T2>` (reload until it arrives). | One email "Reminder: Email me <b>now</b>". Text body: "Reminder: Email me <b>now</b>", "Due <Mon D, YYYY>, 11:30 PM (<your zone, e.g. Europe/Lisbon>)" (always this public wording, whatever the account's format), the description as written (`Bring the **report** and #1`), "Open the task: http://localhost:8765/todo/<T2_MAIL>/" and the footer "You set this reminder on "Email me <b>now</b>". Change or remove it on the task page (...); your default for new tasks is in To-do settings (http://localhost:8765/todo/settings/)." In the HTML source the title is escaped (`&lt;b&gt;now&lt;/b&gt;`), **report** is `<strong>report</strong>` and `#1` is plain text (no link). |
| 6 | Click "Open the task", then the To-do settings link. | They open `/todo/<T2_MAIL>/` and `/todo/settings/` (signed in as `T2`). |
| 7 | Open `/todo/reminders/history/` (Settings > **Reminder history**). | Heading "Reminder history", a back link "Settings", newest first: two rows `#<T2_MAIL> Email me <b>now</b>` (a link to the task), "In-app" and "Email", with the time. |
| 8 | (shell step) Run the `send_reminders()` command again. | No new email, notification or history row (one delivery per firing). |
| 9 | On `T2_MAIL` add **1 hour before** (in-app). (shell step) Make it long past: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.todo.models import Reminder; now = timezone.now(); print(Reminder.objects.filter(task__user__email='<T2>', task__number=<T2_MAIL>, minutes_before=60).update(fire_at=now - timedelta(hours=2), created_at=now - timedelta(hours=3), sent_at=None))"`, then `send_reminders()`. | The reminder shows "Skipped <date, time>" (not "Sent"); **History** adds "In-app (skipped: its time had already passed)"; no notification and no email for it. The reminder history page shows the same row. |
| 10 | Add a task `Done already` due today at 23:45 with the default reminder, **Complete** it, make its reminder due (step 3's command with its number) and run `send_reminders()`. | Nothing is delivered: its page still lists "Fires ..." (read-only, a completed task's reminders can't be changed), no notification or email. |
| 11 | Move `T2_MAIL` to the trash, delete it forever from **Trash**, then open the reminder history page. | Its rows stay, as `#<T2_MAIL> Email me <b>now</b>` in plain text followed by "(task deleted)". |

### TODO-33 Settings: default reminder, storage line and the email address

**Purpose:** every part of the Settings page saves, refuses and reloads correctly.
**Preconditions:** TODO-27 done; signed in as `T2` on `/todo/settings/`.

| # | Action | Expected result |
|---|---|---|
| 1 | Choose "Get a reminder", clear the amount, **Save**. | Red "Default reminder: Enter an amount." (under the amount too); nothing saved. |
| 2 | Set `31` "days before", **Save**. | Red "Reminder: Choose a reminder time between 0 minutes and 30 days before."; nothing saved (the due time is not saved either: both or neither). |
| 3 | Set `1` "hours before", channel **Email**, **Save**. | Green "Saved."; reload: `1`, "hours before", "Email". Add a task `Default check` due tomorrow at 10:00: its page lists "1 hour before (email)", "Fires <tomorrow>, 9:00 AM". |
| 4 | Choose "Get no reminder": the amount and unit hide. **Save**. Add `No default` due tomorrow. | Its page says "No reminders.". Then put the default back to 5 "minutes before", In-app. |
| 5 | Add `Date only` due tomorrow (no time). Open it. | "5 minutes before (in-app)", "Fires <tomorrow>, 8:55 AM" (9:00 AM, the default due time, minus 5 minutes). |
| 6 | In Settings set the default due time to `10:00`, **Save**; open `Date only` again. | Its reminder now fires at 9:55 AM (date-only tasks follow the default due time); the task itself still shows only its date. Put the due time back to `09:00`. |
| 7 | Look at "Add tasks by email". | An address `todo+<8 lower-case letters and digits>@<domain>` (default `ziptrigo.com`) in monospace, **Copy** and **Regenerate…** buttons; the text "Email a task to this address: the subject becomes the title, the text the description and the attachments are attached. A date in the subject ("pay rent on the 1st") is read for you. The task counts like any other: free allowance first, then 10 credits."; "Accepted senders" with **Anyone** selected and the textarea disabled; "Recent emails": "No emails yet.". Record the address. |
| 8 | Click **Copy**. | The button reads "Copied" with a check for a moment; the clipboard holds the address. |
| 9 | Click **Regenerate…**. | A dialog "Regenerate address": "Your old address stops working immediately. Mail already sent to it is dropped, so update any contacts or rules that use it." **Cancel** closes it with the address unchanged. Confirm with **Regenerate**: the page reloads with "Your new address is ready. The old one no longer works." and a different code. |
| 10 | Choose **Only these** (the textarea enables), leave it empty, **Save**. | Red "Accepted senders: Enter at least one address, or choose Anyone to accept all senders." above the radios and under the textarea; nothing saved. |
| 11 | Type `not-an-address bob@`, **Save**. | Red "Accepted senders: Use email addresses or *@domain.com. Not valid: not-an-address, bob@". |
| 12 | Type `Me+Shop@Example.com, *@Acme.com`, **Save**. | "Saved" with a check; the textarea now reads `me@example.com, *@acme.com` (lower-cased, the `+tag` dropped). Reload: **Only these** is still selected with the same text. |
| 13 | Choose **Anyone**, **Save**. | "Saved"; the textarea is disabled and empty after a reload. |
| 14 | Check the "Files" section. | "<size> stored, less than 0.01 credits a day." for `T2`'s files (a rate, not the 1-credit minimum); `qa.user`'s Settings says "No files stored.". |
| 15 | At 375 px wide and in dark mode look at the whole page. | The address breaks instead of overflowing, the buttons wrap, the radios and textarea stack; every section has a dark twin. |

### TODO-34 The AI date chip

**Purpose:** a date typed in the title is offered as a chip, applied only when accepted; the task page's "Or type a date"
box sets only the date fields.
**Preconditions:** signed in as `qa.user@example.com` on `/todo/all/`. The parser is the fake (see Preconditions): it
reads only the titles listed there (here `pay rent every month on the 1st at 9am`, `call the bank tomorrow`, `call dad in 2 hours` and `call dad at 10am`).

| # | Action | Expected result |
|---|---|---|
| 1 | Type `buy milk` in the quick-add title and wait two seconds. | No chip (a request to `/todo/parse/` may be made; it answers no date). |
| 2 | Type (key by key) `pay rent every month on the 1st at 9am` and stop. | About half a second after the last key a chip appears under the title (a group named "Suggested date"): a calendar icon, the label `<date>, 9:00 AM · Every month on the 1st` where `<date>` is the next 1st on or after today written `Today`, `Tomorrow`, `Tue 12/01` (within 6 days) or `12/01` (`12/01/2027` in another year), then **Accept** (check) and **Dismiss** (x). Hovering the chip shows "every month on the 1st at 9am". The Date, Time and Repeat controls are still empty. |
| 3 | Click **Accept**. | The chip goes; the title becomes `pay rent`, the Date the 1st (`MM/01/YYYY` in the Date box), the Time `9:00 AM`, the **Repeat** button reads "Every month on the 1st". Click **Add task**: the task is created as shown; its page has the chip "Every month on the 1st (fixed schedule)". |
| 4 | Type `call the bank tomorrow`. With the chip showing (label `Tomorrow`), click **Add task** without accepting. | Submitting accepts the chip: the task is created titled `call the bank` with tomorrow's date. Repeat with the chip **dismissed** first: the task is created with the title as typed and **no** date. Click **Add task** within a fraction of a second of the last key, before any chip has appeared: title as typed, no date (nothing had been read yet). |
| 5 | Type `call the bank tomorrow` again, set the Time to `18:00` by hand. | The chip reads `Tomorrow (time kept)` (the Time box: `6pm`, Tab, shows `6:00 PM`). Press Tab until the chip itself has focus and press Enter: accepted; the title is `call the bank`, the Date tomorrow, the Time still `6:00 PM`. Clear the form. |
| 6 | Type `call the bank tomorrow`, focus the chip, press Escape. | The chip goes and the form is unchanged; the same text is not offered again (wait 2 s). Add a letter and remove it: still dismissed. Change it to `call the bank tomorrow!`: no chip (the fake doesn't read it). |
| 7 | Open the page of an open top-level task (not a subtask). In "Or type a date" type `call the bank tomorrow`. | A chip `Tomorrow` (`(time kept)` / `(repeat kept)` / `(time and repeat kept)` appended when the Details form already has a time or a repeat). **Accept**: the Date field is tomorrow, the box is emptied, the title is unchanged; nothing is saved until **Save** (reload without saving: the old date). |
| 8 | In the same box type `buy milk` and press Enter. | "No date found." under the box. |
| 9 | Type `pay rent every month on the 1st at 9am` there and accept. | Date the 1st, Time 9:00 AM, Repeat "Every month on the 1st"; **Save** saves all three. |
| 10 | In dark mode and at 375 px look at both chips. | Readable, dark background, within the screen. |
| 11 | Back on `/todo/all/`, note the time now on the account's clock (its saved time zone, else UTC). Type `call dad in 2 hours`. | A chip with the time two hours from now, rounded down to the minute: `Today, <time>`, or `Tomorrow, <time>` when that is past midnight. **Accept**: the title is `call dad`, the Date and Time those. **Add task**: the task is due then. |
| 12 | (After clearing the form.) Type `call dad at 10am`. | The chip reads `Today, 10:00 AM` when 10:00 AM has not passed yet on the account's clock (10:00 itself counts as not passed), else `Tomorrow, 10:00 AM`: a time written without a day is never put in the past. **Accept** and **Add task**: the task has that date and 10:00 AM. |
| 13 | Type `call dad in 2 hours`, wait for the chip, then wait **two minutes** before clicking **Accept**. | The chip still shows the time it was read at, but the Time field is two minutes later than the chip's time (a relative time is moved on by how long the chip waited); the Date follows if that crosses midnight. |

### TODO-35 Every repeat the popover builds

**Purpose:** each shape of the Repeat popover gives the right sentence, first date and next date.
**Preconditions:** signed in as `qa.user@example.com` on `/todo/all/` (enough credits, see Preconditions). Create each
task with the quick-add box; "chip" is the repeat pill on its page.

| # | Action | Expected result |
|---|---|---|
| 1 | `Every other day`: Repeat > **Day**, "Every" `2`, date today. | Label "Every 2 days"; chip "Every 2 days (fixed schedule)". **Complete** it: the next is due today + 2 days. |
| 2 | `Fortnightly`: **Week**, "Every" `2`, tick only **Tuesday**, no date. | Label "Every 2 weeks on Tuesday"; the date is the next Tuesday on or after today. |
| 3 | `Month end`: **Month**, On **The last day**, no date. | Label "Every month on the last day"; the date is the last day of this month (today if today is the last day). |
| 4 | `Second Tuesday`: **Month**, On **A weekday of the month**, "second" "Tuesday". | Label "Every month on the second Tuesday"; the date is the next second Tuesday of a month on or after today. Then change it to "last" "Friday" on its page and **Save**: the chip reads "Every month on the last Friday (fixed schedule)" and the date stays as it was (a changed rule starts its series at the task's date). |
| 5 | `Birthday`: **Year**, On **The same date**, date today. | Label "Every year"; **Complete**: the next is due on the same day and month next year. |
| 6 | `Month 31`: **Month**, On **The same day of the month**, date 31 January of next year. **Complete** it, then complete the new one. | The next is due 28 February (29 in a leap year), then 31 March: a short month gets its last day and the series goes back to the 31st. |
| 7 | On any repeating task's page open Repeat, Ends **On a date** a week ago, **Done**, **Save**. | Red "Repeat: This repeat rule has no upcoming date."; nothing changes. |
| 8 | Open Repeat on a repeating task and click **Remove repeat**, then **Save**. | The button reads "Repeat"; the chip goes and "This task no longer repeats." shows. |
| 9 | Open the popover with the keyboard (Tab to **Repeat**, Enter), move through its controls with Tab, press Escape. | Every control is reachable; Escape closes the popover and the focus returns to the **Repeat** button. |
| 10 | Look at the rows of these tasks on **All**. | A fixed-schedule row shows the repeat icon and the sentence only; a from-completion one also says the mode (TODO-20). |

### TODO-36 An occurrence the balance can't pay for

**Purpose:** completing a repeating task always works; when its next occurrence can't be paid it is created owed,
task creation is blocked at once, the owed task can't be deleted forever, and a top-up settles it.
**Preconditions:** TODO-11 done: `qa.broke@example.com` has used this month's 10 free tasks and has **10** credits (if
not, set it to 10 with the adjustment tool). An admin context.

| # | Action | Expected result |
|---|---|---|
| 1 | As `qa.broke`, add `Owed rent` due today with Repeat **Day**. | Created; `/billing/credits/`: balance 0, a "-10" line "To-do: task #<N>". |
| 2 | Open its page and click **Complete**. | It completes. At once, without a reload, the amber banner "**Tasks are blocked.** A repeating task is waiting to be paid. Adding tasks resumes when you add credits." with **Top up** (to `/billing/credits/`) appears above the page. |
| 3 | Open **All** and the new `Owed rent` (`#<N+1>`, due tomorrow). | Under its number "Waiting for credits (10)" in amber. The balance is still 0 (owed, not spent). |
| 4 | Try to add a task, and a subtask under `Owed rent`. | Both refused with red "Top up your credits to add tasks: a repeating task is waiting to be paid."; nothing created. |
| 5 | Trash the owed `Owed rent` from its row: in the dialog leave "Also stop repeating" unticked, confirm. In **Trash** click its delete-forever icon and confirm. | Red "This task has not been paid for yet. Top up your credits first: it can be deleted forever once it is settled." with a **Top up your credits** link; the row stays. From its own page **Delete forever** gives the same message in the panel. **Restore** it. |
| 6 | As admin add **10** credits to `qa.broke@example.com`. | "Adjusted credits for qa.broke@example.com. New balance: 0." (the owed task was paid the moment the credits arrived). |
| 7 | As `qa.broke` reload. | The banner is gone; `#<N+1>` has no "Waiting for credits"; the ledger shows "+10" (the adjustment) and "-10" "To-do: task #<N+1>". |
| 8 | Add a task. | Refused with "You do not have enough credits to add this task." and **Top up your credits** (the allowance is used and the balance is 0), not the "blocked" message. |
| 9 | On `#<N+1>` click **Stop repeating**. | "This task no longer repeats."; completing it later creates nothing. |

### TODO-37 The open-task limit

**Purpose:** a user can't hold more open tasks than the limit, and a repeating task whose next occurrence doesn't fit
says so in the app.
**Preconditions:** TODO-27 done; signed in as `T2`, who has at least one open task besides the ones below
(`T2_TASK`); an admin context.

| # | Action | Expected result |
|---|---|---|
| 1 | As `T2` add `Cap repeat` due today, Repeat **Week**. | Created. |
| 2 | As admin set To-do settings "Max open tasks per user" to `1`. | Saved. |
| 3 | As `T2` add a task. | Red "Too many open tasks. Complete or delete some to add more."; nothing created. |
| 4 | **Complete** `Cap repeat`. | It completes, but no new `Cap repeat` appears in **All**. The bell has a notification "Couldn’t create the next “Cap repeat”" saying the next occurrence was not created, usually because of the open-task limit, and how to retry; clicking it opens the closed task. |
| 5 | As admin put the limit back to `10000`. As `T2`, **Reopen** then **Complete** `Cap repeat`. | The next `Cap repeat` is created (due a week after the first). The "Couldn’t create" notification is gone. |

### TODO-38 Markdown rendering

**Purpose:** the description and comments render exactly the supported Markdown, safely.
**Preconditions:** signed in as `qa.user@example.com`, on an open task's page.

| # | Action | Expected result |
|---|---|---|
| 1 | Set the description to the lines: `# Big heading`, `> a quote`, ``Some `code` here``, a fenced block (```` ```python ````, `print("hi")`, ```` ``` ````), `1. first`, `2. second`, `---`, `line one` and on the next line `line two`; **Save**. | A heading (no anchor link), a block quote, inline code, a monospace code block, a numbered list, a horizontal rule; "line one" and "line two" on two lines (a single newline is a line break). |
| 2 | Set it to `www.example.com, README.md, settings.py, someone@example.com and https://example.com/a?b=1`. | `www.example.com` and the https URL are links that open in a new tab; `someone@example.com` is a `mailto:` link; `README.md` and `settings.py` stay plain text. |
| 3 | Set it to `![logo](https://example.com/logo.png)` and `[bad](javascript:alert(1))` and `<b>raw</b>`. | No image is loaded: "logo" is a link to the image URL; "bad" is plain text with no link; `<b>raw</b>` shows literally. No alert, no console error. |
| 4 | Set it to a three-line Markdown table (a header row `a`, `b`, a dashes row and a row `1`, `2`, each cell between pipe characters), then `~~strike~~` and `[^1]`. | Shown as literal text (tables, strikethrough and footnotes are not supported). |
| 5 | Add a comment with the same text as step 2. | The comment renders the same way. |

### TODO-39 Quick add on Upcoming and All

**Purpose:** the quick-add box works on every page that has one and refreshes that page's list.
**Preconditions:** signed in as `qa.user@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | On **Upcoming** add `In three days` with the date today + 3. | It appears under that day's heading without a reload; the box is cleared. The free-tasks line is under the box. |
| 2 | On **Upcoming** add `No date here` with no date. | Created (it shows on **All**, not on Upcoming). |
| 3 | On **All** (heading "All tasks") add `From All`. | It appears in the list in its sorted place. **Closed** and **Trash** have no quick-add box. |

### TODO-40 A reminder pushed to a phone: Complete and Snooze

**Purpose:** an in-app reminder also goes to the devices where push is on, with **Complete** and **Snooze** buttons;
a tap completes the task or reminds again after the "Snooze for" setting, and the phone is told what happened. No
phone is needed: the shell makes the token a pushed reminder carries and `curl` posts it the way the service worker
does (a real phone: README, "Push notifications").
**Preconditions:** signed in as `qa.user@example.com`; a shell for steps 3-9, otherwise **BLOCKED (needs-shell)**;
push configured on this server (NOTIF-20's preconditions: without it the endpoint answers `404`).

| # | Action | Expected result |
|---|---|---|
| 1 | Open **Settings**. | A "Reminders on your phone" section: a "Snooze for" select showing "15 minutes" (choices 15 minutes, 1 hour, 8 hours, 1 day) and the note that in-app reminders also go to the devices where notifications are on (linking the account page), with Complete and Snooze buttons. |
| 2 | Choose **1 hour**, **Save**, reload. | "Saved."; after the reload the select shows "1 hour". |
| 3 | Add a task `Water the plants` due today at 23:00 (if it is past 22:55 pick tomorrow). Record its number as `T_PLANT`. **(shell step)** `python tests_e2e/ai/manage.py shell -c "import uuid; from django.utils import timezone; from apps.core.services import push; from apps.todo.models import Reminder, ReminderDelivery; r = Reminder.objects.select_related('task__user').get(task__user__email='qa.user@example.com', task__number=<T_PLANT>); t = r.task; u = t.user; p = uuid.uuid4(); ReminderDelivery.objects.create(reminder=r, task=t, user=u, task_number=t.number, task_title=t.title, channel='push', push_id=p, sent_at=timezone.now(), fire_at=r.fire_at); print(push.make_action_token(u.pk, p, 'todo.reminder', ['complete', 'snooze'], push.password_fingerprint(u)))"` | Prints a token: record it as `TOKEN_1`. (This is the row and token a real push of that reminder has.) |
| 4 | **(shell step)** `curl -s -X POST http://localhost:8765/push/action/ -H 'Content-Type: application/json' -d '{"token": "<TOKEN_1>", "action": "snooze"}'` | `{"message": "Snoozed until H:MM AM/PM."}` with the time an hour from now on your clock (another day: "Snoozed until Thu Oct 29, 9:15 AM." style; always the public wording, whatever the account's format). |
| 5 | Open `/todo/<T_PLANT>/`. | The reminder reads "Snoozed until" and that date and time. **History** lists a "Push" row. |
| 6 | Step 4 again with `"action": "complete"`. | An empty answer (`204`): the first answer to a push is kept, and the task is still open. |
| 7 | Step 3 again (a new token, `TOKEN_2`), then step 4 with `TOKEN_2` and `"action": "complete"`. | An empty answer (`204`: on a phone the notification just disappears, so the phone confirms nothing). Reload the task page: it shows the task done (this is the only confirmation; check it). |
| 8 | Step 3 again (`TOKEN_3`; the task is completed), then step 4 with `TOKEN_3` and `"action": "snooze"`. | `{"message": "Already completed."}`; nothing changes. |
| 9 | Move the task to the Trash, step 3 again (`TOKEN_4`) and step 4 with `"action": "complete"`. | `{"message": "This task is in the Trash."}`. |
| 10 | Set **Snooze for** back to "15 minutes" and Save. | Saved. |

### TODO-41 Date and time format: pages, typed and picked dates, the time field and the AI chip

**Purpose:** every date and time in To-do follows the account's format (`mm/dd/yyyy` or `dd/mm/yyyy`, 12-hour or
24-hour); the Date and Time boxes accept what a person types in that format (ISO too) and offer a calendar and
half-hour suggestions; words stay words (`Today`, `Tomorrow`, weekdays); messages (the reminder email, the bell) are
always the public wording.
**Preconditions:** signed in as `qa.user@example.com`; `/account/` Appearance set to `mm/dd/yyyy` and `12-hour`
(ACC-46); the task `Pay rent` exists (any), and today is not the 1st or the 31st (to keep `05/11` readings
unambiguous, pick a "next November 5" in step 4 if today is near it). `<Y>` is the current year.

| # | Action | Expected result |
|---|---|---|
| 1 | Add `Fmt A` due today at `10:05 PM`, `Fmt B` due on `11/05/<Y+1>` at `9:05 PM` and `Fmt C` due tomorrow (no time). Open **All**. | Badges: `Today 10:05 PM`, `11/05/<Y+1>, 9:05 PM` (a date with a time is set off with a comma, the year shows because it isn't this year's), `Tomorrow`. |
| 2 | Account page: choose `dd/mm/yyyy` and `24-hour`; open **All** and **Upcoming**. | Badges: `Today 22:05`, `05/11/<Y+1>, 21:05`, `Tomorrow`; day headings `Tomorrow, <DD/MM>` and `<Weekday>, <DD/MM>`; **Today**'s heading `Today <Weekday>, <DD/MM>`. |
| 3 | Open `Fmt B`. | The Date box reads `05/11/<Y+1>`, the Time box `21:05`; hovering the badge on **All** shows `Due 05/11/<Y+1>, 21:05`. Reminders: `Fires Thu 05/11/<Y+1>, 21:00` style (weekday, date, 24-hour time). |
| 4 | In the Date box type `07.11.<Y+1>` (day first, dots), Tab; then `2030-01-02` (ISO), Tab; then `31/02/<Y+1>`, Tab. | The box shows `07/11/<Y+1>`, then `02/01/2030`; the third is refused under the box: "Enter a date as dd/mm/yyyy, for example <today as DD/MM/YYYY>." with a red border, `aria-invalid="true"`, and the saved date does not change: press **Save**: nothing is sent (no request, the message stays and the box takes focus); reload, the Date is still `02/01/2030`. Typing a month first date with a month over 12 (`05/13/<Y+1>`) is refused the same way. |
| 5 | Click the calendar button next to the Date box. | A calendar for the month of the date opens (`November 2030`-style header, weeks starting on Sunday, `Su` to `Sa`, with Saturday and Sunday muted); the chosen day is highlighted; pick another day: the box shows it as `DD/MM/YYYY` and the popover closes. **Clear** empties the box; **Today** picks today. Escape closes it. |
| 6 | In the Time box type `10pm`, Tab; `2200`, Tab; `9.30 p`, Tab; `banana`, Tab. | `22:00`, `22:00`, `21:30` (24-hour clock shows 24-hour), then "Enter a time like 21:00." under the box and the previous time kept. Click the box: a list of half-hour times opens (`00:00` ... `23:30`) with the current one highlighted; ArrowDown/ArrowUp move, Enter picks, Escape closes without changing. **Save**: reload shows the saved time. |
| 7 | Account page: `mm/dd/yyyy` + `12-hour`. Open `Fmt B`. | The Date box shows the date saved in steps 4 and 5 written month first (`MM/DD/YYYY`), the Time box `9:30 PM`. |
| 8 | Postpone menu (a row's calendar-plus icon): open the date box's calendar. | Days before today are greyed out and cannot be picked (past weekends look the same as other past days); typing yesterday's date shows "Choose <today as MM/DD/YYYY> or later." |
| 9 | **Search** (`/todo/search/`): choose **Due date > Custom**. | Both date boxes become enabled (they are disabled and greyed before); type `01/01/<Y>` in the first box and Tab: the results refresh once and the URL has `date_from=<Y>-01-01` (ISO whatever the display order). |
| 10 | Quick add: type `pay rent 5/11` (key by key, with `mm/dd/yyyy` saved) and wait for the chip. | The chip reads `05/11/<Y+1>` (May 11): Accept fills the Date box with `05/11/<Y+1>`. Now set `dd/mm/yyyy` on the account page, reload and repeat: the chip also reads `05/11/<Y+1>` but it is 5 November (check the Date box's calendar header: `November <Y+1>`). |
| 11 | Add `Repeat yearly` with Repeat > Year > a month and day (March 3) and Ends > On a date `12/31/<Y+1>` (typed in the account's order). | The button label reads `Every year on March 3, until 12/31/<Y+1>` for month first and `Every year on 3 March, until 31/12/<Y+1>` for day first. |
| 12 | Open a comment's time (add one on any task; hover its relative time). | The tooltip reads `<MM/DD/YYYY>, <h:mm AM/PM>` (or `DD/MM/YYYY, HH:MM` with the other format) in the browser's time zone. |
| 13 | **Settings > Default due time**: the box shows `9:00 AM` (`09:00` on a 24-hour account). Reminder history (`/todo/reminders/history/`). | Times written in the account's format. The reminder email of TODO-32 and the bell notification are the public wording in both formats. |
| 14 | Restore `mm/dd/yyyy` and `12-hour`. | - |

### TODO-42 Task states: the chip, quick add and independence

**Purpose:** an open task is To do, In progress or On hold; the state is set from a row's chip, the task page and
quick add; a parent and its subtasks have their own.
**Preconditions:** logged in as `qa.user@example.com` on `/todo/`; TODO-07 done (`Write report` is `T_PARENT` and
`T_REPORT`, its subtasks `Sub one` to `Sub three`, open: Reopen any that are closed). Today is `<today>`.

| # | Action | Expected result |
|---|---|---|
| 1 | In the quick-add box look at the **State** select. | Options "To do" (selected), "In progress", "On hold". |
| 2 | Add `State doing` due today with State **In progress**, and `State paused` due today with State **On hold**. | Both are added. Their rows show a pill: "In progress" (blue, half-filled circle) and "On hold" (grey, pause icon), each with a small chevron. `State paused`'s title is grey (not struck). A plain task shows "To do". |
| 3 | Click the pill on `Write report`'s row. | A menu (named "State of Write report") with "To do" (ticked), "In progress", "On hold". Escape closes it and returns the focus to the pill. |
| 4 | Open it again and choose **In progress**. | The whole Today list refreshes: `Write report` moves above the To do tasks of its day (groups: In progress first, then To do, then On hold); its pill reads "In progress". The sidebar count is unchanged. |
| 5 | Open `/todo/<T_REPORT>/`: next to **Close as won't do** there is the state chip ("In progress"). Open it and choose **On hold**. | The panel re-renders without a page reload; the chip reads "On hold" and a note says "This task is on hold: it is shown dimmed, never as overdue, and its reminders wait." The sentence "Set it to To do or In progress to get one reminder for what you missed." is added only once a reminder of the task has come due while it is on hold (none yet here, so it is absent). |
| 6 | Open the page of `Sub one` and set it **In progress**; reopen `/todo/<T_REPORT>/`. | The parent is still On hold and `Sub one` In progress: nothing propagates either way. Set the parent back to **To do**. |
| 7 | Open **All**. | Same order as before the states (by due date, then the usual order: states do not change All). Every open row has its state pill. |
| 8 | Complete `State doing` and open **Closed**. | Its row has no state pill; reopen it from its circle: it is open again as **To do** (not In progress). |
| 9 | Send `POST /todo/<T_REPORT>/state/` with `state=blocked` (browser console: `fetch('/todo/<T_REPORT>/state/', {method: 'POST', headers: {'X-CSRFToken': document.cookie.match(/csrftoken=([^;]+)/)[1], 'HX-Request': 'true', 'Content-Type': 'application/x-www-form-urlencoded'}, body: 'state=blocked&ctx=page'}).then(r => r.status)`). | `422`; the page's message slot would read "State: Choose To do, In progress or On hold." and nothing changes. |
| 10 | Complete `Write report`'s subtask `Sub two` from the task page, then open `Sub two` and try its state chip. | A closed task has no chip; `fetch` the same URL for `Sub two` with `state=on_hold`: 422 "Reopen the task before changing its state." |
| 11 | As another account (`qa.broke@example.com`) request `/todo/<T_REPORT>/state/`. | 404. |

### TODO-43 On hold tasks: never overdue, never rescheduled, where they show on Today

**Purpose:** a muted (On hold) task is dimmed, never red, never moved by "Reschedule overdue", and the Settings choice
decides where it shows on Today.
**Preconditions:** TODO-42 done; no other overdue tasks (move or complete them); Today is `<today>`.

| # | Action | Expected result |
|---|---|---|
| 1 | Add `Late todo` and `Late hold` with yesterday's date; set `Late hold` to **On hold** from its chip. Open **Today**. | An **Overdue** section: `Late todo` (red date, "(overdue)" for screen readers) first, then `Late hold` at the bottom, dimmed with a **grey** date (not red, no "(overdue)"). The sidebar count beside Today counts both. |
| 2 | Click **Reschedule overdue to today**. | The dialog says "Move the date of 1 overdue task to today? Their times stay. Tasks that are on hold stay where they are." Confirm: `Late todo` moves to Today; `Late hold` stays in Overdue with yesterday's date (also open it: its date is unchanged). |
| 3 | Complete `Late todo` (so only `Late hold` is overdue). Open Today. | The Overdue section lists only `Late hold` and has **no** Reschedule button (nothing it could move). |
| 4 | **Settings > On hold and blocked tasks on Today** shows "When an On hold or Blocked task is overdue" with "Today, dimmed" (selected), "Hidden from Today", "On hold & blocked section". Choose **Hidden from Today** and **Save**. | "Saved." Open Today: `Late hold` is not on the page and the sidebar count no longer counts it; it is still on **All** with a grey date. |
| 5 | Choose **On hold & blocked section**, Save, open Today. | At the bottom of Today a collapsed section "On hold & blocked (1)"; expanding it (click, Enter or Space on the summary) lists `Late hold`. The Overdue section is gone. The sidebar count excludes it. |
| 6 | Set `Late hold`'s date to today (Details > Save). Open Today with each of the three settings. | It is in Today's list, in the On hold group (at the bottom of the day), in every setting. |
| 7 | Send `POST /todo/settings/` with `default_due_time=09:00&muted_overdue=nowhere` (console, as TODO-42 step 9). | `422` and the message "On hold or blocked, and overdue: Choose Today (dimmed), Hidden from Today or On hold & blocked section." Nothing saved. Restore "Today, dimmed". |
| 8 | **Search** `/todo/search/`, choose **Due date > Overdue**. | `Late hold` is not listed (a muted task is never overdue). |
| 9 | In dark mode and at 375 px wide check the pills, the dimmed rows and the collapsed section. | Readable text (the dimmed title is grey-500 on white), no horizontal scroll. |

### TODO-44 Reminders are held while a task is on hold

**Purpose:** a reminder due while the task is muted waits; leaving the state sends one reminder on the channels the
held ones used, and marks them skipped.
**Preconditions:** signed in as `T2` (TODO-27; it has a confirmed email), a shell (without one mark this case
**BLOCKED (needs-setup)**); `T2` has push on or not (push is only checked when set up, see TODO-40).

| # | Action | Expected result |
|---|---|---|
| 1 | Add `Held reminder` due today at 23:30 (use tomorrow after 23:00), set it **On hold** from its chip. Its default reminder is "5 minutes before (in-app)"; add **1 hour before** with channel **Email** and **At time of task** with channel **Both**. Record `T2_HELD`. | Three reminders listed. |
| 2 | (shell step) Make them all due: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.todo.models import Reminder; print(Reminder.objects.filter(task__user__email='<T2>', task__number=<T2_HELD>).update(fire_at=timezone.now() - timedelta(minutes=2), sent_at=None))"` (prints `3`), then `python tests_e2e/ai/manage.py shell -c "from apps.todo.jobs import send_reminders; send_reminders()"`. | No error. As `T2` the bell has **no** notification and `/__e2e__/mail/?to=<T2>` shows no email. On the page the reminders still say "Fires ...", none "Sent". |
| 3 | (shell step) Make them very old (`fire_at` 5 hours ago, `created_at` 6 hours ago) and run `send_reminders()` again. | Still nothing: the stale sweep leaves a muted task's reminders alone (no "Skipped"). |
| 4 | On `/todo/<T2_HELD>/` change the state to **To do**. | The panel re-renders. The bell gets **one** notification titled `Held reminder` ("Due <date>, 11:30 PM") and `/__e2e__/mail/?to=<T2>` one email "Reminder: Held reminder" (the union of the held channels: in-app and email, each once, not one per reminder). All three reminders say "Skipped <date, time>" and **History** lists two rows, "In-app" and "Email" (plus "Push" when a device has push on). |
| 5 | Set it **On hold** again, then **In progress** straight after (shell: make a new reminder due first if needed). | Leaving On hold for In progress releases too (nothing is held now, so nothing is sent). Moving between To do and In progress never sends anything. |
| 6 | Add `Held and closed` with a default reminder, set it **On hold**, make its reminder due (as in step 2), run `send_reminders()`, then **Complete** it and make the reminder old (step 3). Run `send_reminders()`. | Closing does not release anything (no notification, no email). The old reminder ends as "Skipped" by the ordinary rule once the sweep runs. |
| 7 | Trash a muted task with a due reminder, make it old and run `send_reminders()`. | Nothing is delivered; the reminder is swept as skipped (a trashed task follows the ordinary rules). |

### TODO-45 Today and Upcoming: grouped by state, dragged inside a group

**Purpose:** within each day In progress comes first, then To do, then On hold; Today's manual order only exists
inside a group, by mouse and by keyboard.
**Preconditions:** logged in as `qa.user@example.com`; today has no tasks (move or complete them); then add, due
today: `G1` (To do), `G2` (To do), `G3` (To do), `P1` (In progress), `P2` (In progress), `H1` (On hold), `H2` (On hold),
and due tomorrow `UH` (On hold), `UT` (To do), `UP` (In progress).

| # | Action | Expected result |
|---|---|---|
| 1 | Open **Today**. | Order: `P1`, `P2`, `G1`, `G2`, `G3`, `H1`, `H2` (the usual order inside each group: oldest first). Each row has `data-group` in the DOM (`in_progress`, `todo`, `muted`). |
| 2 | Open **Upcoming**. | Under tomorrow: `UP`, `UT`, `UH`. |
| 3 | Drag `G3`'s grip above `G1`. | `G3` goes first **among the To do rows**; reload: kept, and the groups are still In progress, To do, On hold. |
| 4 | Try to drag `G3` above `P1` (into the In progress group) and below `H1`. | The row cannot be dropped there: it stays inside the To do group. |
| 5 | Focus `G3`'s handle and press the up arrow until it is first in its group, then once more. | Each press moves it one place and announces "G3 moved to position <n> of 7."; at the top of its group the next press announces "G3 is already first in its group." and moves nothing. Down arrows at the bottom of its group: "G3 is already last in its group." |
| 6 | Set `G2` to **In progress** from its chip. | The list refreshes and `G2` is in the In progress group, after `P1` and `P2` (the end of the group, since Today has a manual order). |
| 7 | Add `New one` due today (State To do) with the manual order in place. | It is the last To do row (not above the older ones). |
| 8 | Open **All**, **Search** `*`, and a saved filter. | Their order is unchanged by states (All: by due date and the usual order; search by its sort). |

### TODO-46 Close as won't do, and closing a parent with open subtasks

**Purpose:** "Close as won't do" lives on the task page with an optional note that becomes a comment; closing a
parent asks what to do with its open subtasks; a closed task's resolution can be changed; a won't do row has a
crossed circle.
**Preconditions:** logged in as `qa.user@example.com`; `Write report` (`T_REPORT`) with three open subtasks (TODO-07;
reopen them) and no comments; a task `Plain` (no subtasks).

| # | Action | Expected result |
|---|---|---|
| 1 | Look at a **row** of `Plain` on Today/All. | No "won't do" button anywhere on a row (the circle completes; the state pill and Postpone are the only other actions besides the trash). |
| 2 | Open `/todo/<Plain>/` and click **Close as won't do**. | A dialog "Close as won't do" ("Plain will be closed as won't do."), a **Note (optional)** textarea ("Why won't this be done?", focused), "A note is added to the task as a comment.", **Cancel** and **Close as won't do**. No subtask question (it has none). Escape closes it and returns the focus to the button. |
| 3 | Open it again, type `Not worth the trouble`, click **Close as won't do**. | The page reloads on the task: "Won't do <date, time>" (grey, crossed-circle icon), a **Reopen** button and **Mark as done**; the **Comments** section has a comment `Not worth the trouble` by you. |
| 4 | Open **Closed**. | `Plain` with a crossed circle, a struck-through title, a grey "Won't do" pill and "Closed <date>". Click the crossed circle (tooltip "Reopen"): the row leaves Closed; `Plain` is open as **To do**. |
| 5 | Close `Plain` as won't do again with an **empty** note, then in the dialog of another task paste a note of 10,001 characters and send. | No comment is added for the empty one. For the long one the page returns with the message "Note: Note is too long (at most 10,000 characters)." and the task is still open (the textarea stops typing at 10,000: `maxlength`; send it with the console as in TODO-42 step 9 to see the message: `POST /todo/<n>/wont-do/` with `note=<10,001 x>&ctx=page` answers 422). |
| 6 | On `Plain`'s page (closed as won't do) click **Mark as done**. | The panel says "Done <time>" (the time it was closed at is unchanged), the buttons are **Reopen** and **Mark as won't do**; no new comment, no new task. Click **Mark as won't do**: back. |
| 7 | Open `Write report`'s page and click **Complete**. | The dialog "Complete task" with the three radios of TODO-07 step 6. Choose **Leave them open** and **Complete**: the parent is Done, the three subtasks are still open (rows in its Subtasks list, not struck). |
| 8 | Reopen the parent. Click **Close as won't do**. | The dialog has the note box **and** "It has 3 open subtasks:" with the radios. Choose **Close them as Won't do**, type a note and confirm: the parent and all three subtasks are "Won't do" (crossed circles in the Subtasks list); the note is a comment on the parent only. |
| 9 | Reopen all four. On **All**, click the circle of the parent (it has open subtasks). | The same close dialog opens (not the old confirmation) with "Close them as Done" selected; confirm: parent and subtasks leave All and are in **Closed** as Done. |
| 10 | Reopen them. On a **repeating** task (`Pay rent`, TODO-19) use **Close as won't do**. | The next occurrence is created exactly as on Complete (due on schedule) and starts **To do**; the closed one is Won't do. Use **Mark as done** on the closed one: **no** second occurrence appears. |
| 11 | Push: (TODO-40 step 4 with `"action": "complete"`) on a parent with open subtasks. | `{"message": "Completed, with 2 open subtasks."}` (the website asks first; the phone says what it did): the subtasks are Done, not Won't do; there is no won't do button on a push. Open the parent's page: it and its subtasks are Done. |
| 12 | Console: `POST /todo/<Plain>/resolution/` with `resolution=maybe&ctx=page` on a closed task, then with `resolution=done` on an **open** task. | 422 "Resolution: Choose Done or Won't do." and 422 "Only a closed task has a resolution to change." Another user's task number: 404 for `/wont-do/`, `/resolution/`, `/complete/` and `/state/`. |

### TODO-47 The Closed page

**Purpose:** the Completed page became Closed: both resolutions, each row says which, a filter.
**Preconditions:** TODO-46 done: at least one task closed as Done and one as Won't do; one open task.

| # | Action | Expected result |
|---|---|---|
| 1 | Open **Closed** in the sidebar. | `/todo/closed/`, heading "Closed", tab title "Closed - To-do - ZipTrigo". Tabs "All" (current), "Done", "Won't do" with a sliding underline. Both kinds of task are listed, newest closed first; a Done row has a filled circle and a green "Done" pill, a Won't do row a crossed circle, a struck-through title and a grey "Won't do" pill; both show "Closed <date>". The open task is not listed. |
| 2 | Click **Won't do**. | The list refreshes without a reload; the address bar becomes `/todo/closed/?resolution=wont_do`; only Won't do tasks. **Done** shows only Done. Reload keeps the filter. With nothing in a tab: "No tasks closed as done yet." / "No tasks closed as won't do yet." |
| 3 | Open `/todo/completed/` and `/todo/completed/?resolution=done`. | Redirected to `/todo/closed/` and `/todo/closed/?resolution=done`. Logged out, `/todo/completed/` goes to the login page. |
| 4 | Open `/todo/closed/?resolution=junk`. | Treated as All. |
| 5 | Page through (more than 50 closed tasks, if present) with a filter on. | The pager keeps `resolution`. |

### TODO-48 Search and saved filters: state and resolution

**Purpose:** search and saved filters can select open states and the resolution of closed tasks.
**Preconditions:** TODO-42 to TODO-47 done (open tasks in each state, closed tasks of both resolutions).

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/todo/search/`. | The filter bar has a **State** group (To do, In progress, Blocked, On hold) next to Priority and Labels, and **Include closed** (renamed) in the switches row. The "Closed as" select is hidden. |
| 2 | Tick **On hold**. | The list refreshes; the address bar gets `states=on_hold`; only On hold tasks. Tick **In progress** too: both (any of them). Nothing else selected is not required for results (a state alone is a criterion). |
| 3 | Tick **Include closed**. | A "Closed as" select appears (All, Done, Won't do). The results add every closed task (a state filter does not narrow closed tasks). Choose **Won't do**: only won't do closed tasks are added (the open ones are still the selected states); the URL has `include_completed=1&resolution=wont_do`. Untick **Include closed**: the select hides and `resolution` leaves the URL. |
| 4 | With **On hold** and **Include closed** > **Won't do** ticked, click **Save as filter**, name it `Paused or skipped`. | The filter's page summary reads `state on hold · including won't do`; the sidebar lists it with a count of its **open** tasks. |
| 5 | Open the filter, change the state to **To do**, click **Update filter**. | Saved; the summary changes. Reopening from the sidebar shows the saved criteria in the form. |
| 6 | Search for a term that matches nothing (`zzzz`). | "Nothing matches. Closed tasks are left out unless you tick Include closed." |
| 7 | The sidebar search box. | Its checkbox reads **Include closed**. |


### TODO-49 Blockers: adding and removing on the task page

**Purpose:** a task can be blocked by other tasks of the same user; the links show on both tasks, an open blocker
makes the task Blocked, and every refusal says why (issue #273).
**Preconditions:** logged in as `qa.user@example.com` on `/todo/`; no overdue tasks. Add `Block main`, `Block one`,
`Block two` and a subtask `Block sub` under `Block two` (note the numbers `B_MAIN`, `B_ONE`, `B_TWO`, `B_SUB`).

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/todo/<B_MAIN>/`. Under the subtasks there is a section **Blocked by** with an input "Add a blocker" (placeholder "A task number or title") and an **Add** button, and no **Blocks** list. | The chip next to the actions reads "To do". |
| 2 | Click into the box and type `Block o`. | A native suggestion list offers `#<B_ONE> Block one` (and nothing that is closed, itself or already a blocker). Typing digits (`<B_ONE>` or its first figures) filters by number. |
| 3 | Type `<B_ONE>` and click **Add**. | The panel re-renders without a reload: the list shows `#<B_ONE> Block one` with a small x (Remove) and no marker (it is open); the chip reads **Blocked** (grey, a ban icon) and the page note says "This task is blocked: it is shown dimmed, never as overdue, and its reminders wait. It goes back to To do when everything blocking it is closed." Hovering the chip shows "Blocked by #<B_ONE> Block one". |
| 4 | Add `#<B_TWO>` (with the hash) and `block sub` (a title) one after the other. | Both are added (the title matches exactly one open task). The list is ordered by number. |
| 5 | Open `/todo/<B_ONE>/`. | Under **Blocks**: `#<B_MAIN> Block main` as a link, read-only (no Remove button). The chip of `Block one` is still "To do". |
| 6 | Back on `<B_MAIN>`, add each of these in turn and read the message in red above the box: `<B_MAIN>`; `999999`; `abc!`; `call` after creating two tasks `Call Ann` and `Call Bob`; an empty box; a task in the trash (trash `Block trashed` first, then use its number); one of another account's numbers (ask for one from `qa.broke@example.com`'s page). | In order: "Blocker: A task cannot block itself." / "Blocker: There is no task #999999." / "Blocker: Choose a task from the suggestions, or type its number." (for `abc!` and for the ambiguous `call`) / "Blocker: Enter the number of a task." / "Blocker: #<n> is in the trash. Restore it first." / "Blocker: There is no task #<n>." (the same words as an unknown number: a number can't be probed). Nothing is added; the box keeps the focus under its message. |
| 7 | Open `/todo/<B_ONE>/` and add `<B_MAIN>` (the other way round: `Block main` is already blocked by `Block one`). | "Blocker: #<B_MAIN> is already blocked by #<B_ONE>, directly or through other tasks." Nothing is added. |
| 8 | A loop through other tasks: add tasks `Loop a`, `Loop b`, `Loop c`; on `Loop b` add `Loop c` as a blocker, on `Loop a` add `Loop b`; then on `Loop c` add `Loop a`. A diamond is fine: on a new `Loop d` add both `Loop a` and `Loop b` (two paths to the same task). | The last add on `Loop c` is refused with "Blocker: #<A> is already blocked by #<C>, directly or through other tasks." The diamond is accepted. A subtask is an ordinary task here: on `/todo/<B_SUB>/` add its parent `<B_TWO>` as a blocker (works), then on `/todo/<B_TWO>/` try to add `<B_SUB>` (the cycle message). |
| 9 | Add the same blocker twice. | Nothing changes (no error, no duplicate). |
| 10 | On a task with 20 blockers (add 20 tasks as blockers of `Block cap`, quick add makes this fast: `Block cap` with Blocked by `<n1>, <n2>, ...`) try a 21st. | "Blocker: A task can have at most 20 blockers." In quick add (TODO-50) more than 20 numbers is refused with "Blocked by: A task can have at most 20 blockers." |
| 11 | Click the x of one blocker. | The row disappears, the panel re-renders; if it was the last **open** blocker and the task was Blocked the chip reads "To do" again, with **no** notification in the bell. A task you had set to **On hold** by hand keeps On hold when its blockers go. |
| 12 | Set `Block main` (Blocked) to **In progress** from the chip menu; the menu lists To do, In progress and On hold only (no Blocked, none ticked while blocked). Then add one more open blocker. | After the choice the chip reads "In progress" and the links stay; adding the open blocker makes it **Blocked** again. |
| 13 | Move `Block main` to the trash and open its page; open the page of one of its blockers. | A trashed task's lists are read-only: no box, no Remove buttons. The blocker's page lists `Block main` under **Blocks** with an "In the trash" marker, struck through. Restore it: the box is back. |
| 14 | As `qa.broke@example.com` request `/todo/<B_MAIN>/blockers/` (POST) and `/todo/<B_MAIN>/blockers/open/`. | 404 for both. |

### TODO-50 Blockers: quick add, rows and Today

**Purpose:** the quick-add box takes blockers, a Blocked task is muted everywhere, and the Today setting's section is
named after both states (issue #273).
**Preconditions:** TODO-49 done; Today is `<today>`.

| # | Action | Expected result |
|---|---|---|
| 1 | In the quick-add box look at the fields after **State**. | A **Blocked by** text box ("e.g. 1200, 1201"); the State select still lists only To do, In progress, On hold. |
| 2 | Add `Quick blocked` with Blocked by `<B_ONE>, #<B_TWO>`. | Added; its row shows the **Blocked** chip (tooltip "Blocked by #<B_ONE> Block one, #<B_TWO> Block two"), a grey dimmed title (not struck), and its page lists both blockers. Choosing State "In progress" together with open blockers still gives Blocked. |
| 3 | Add `Bad blocked` with Blocked by `abc`, then with `999999`. | 422 in the quick-add message line: "Blocked by: Enter task numbers, like 1200, 1201." / "Blocked by: There is no task #999999."; nothing is created and no credit is spent. |
| 4 | Add `Closed blocker ok` with Blocked by a task you completed earlier. | The task is created **To do** (a closed blocker only links). |
| 5 | Give `Quick blocked` yesterday's date and open **Today** (Settings: "Today, dimmed"). | It is dimmed at the bottom of Overdue with a grey date, no "(overdue)"; "Reschedule overdue to today" does not move it. |
| 6 | **Settings > On hold and blocked tasks on Today**: choose **On hold & blocked section**, Save, open Today. | A collapsed section "On hold & blocked (N)" at the bottom of Today lists the Blocked (and On hold) overdue tasks; the sidebar count leaves them out. Restore "Today, dimmed". |
| 7 | Hover and read the Blocked chip of a row whose blocker is closed afterwards (TODO-51), at 375 px wide and in dark mode. | The chip and the dimmed row are readable (grey text on the card, contrast 4.5:1), no horizontal scroll. |

### TODO-51 Blockers: closing the blocker frees the task, and the notices

**Purpose:** when the last open blocker ends (closed with either resolution, trashed, deleted), a Blocked task goes
back to To do and the owner is told in-app; a task set by hand keeps its state but is still told (issue #273).
**Preconditions:** TODO-49 done: `Block main` Blocked by `Block one` and `Block two`; the bell is empty (dismiss).

| # | Action | Expected result |
|---|---|---|
| 1 | Complete `Block one` (its circle). | `Block main` is still Blocked (one open blocker left) and nothing is added to the bell. |
| 2 | Close `Block two` as **won't do** (task page). | `Block main`'s chip reads **To do**. The bell has one new notification `#<B_MAIN> Block main is no longer blocked` (body "Everything that was blocking it is closed."); clicking it opens `/todo/<B_MAIN>/`. Its **Blocked by** list still shows both blockers with "Done" and "Won't do" markers, struck through (the links are kept). |
| 3 | Add `Block three` as an open blocker of `Block main`, set `Block main` to **On hold** from its chip, then complete `Block three`. | `Block main` is still **On hold**; the bell has a notification for it again (the previous one was replaced, not piled up: still one `... is no longer blocked` entry). |
| 4 | Make `Block four` a blocker of `Block main` (it is Blocked) and move `Block four` to the **trash**. | `Block main` goes back to To do and is told. Restore `Block four`: `Block main` stays To do (a restored blocker does not block again), and the bell gets `#<B_FOUR> was reopened and blocks #<B_MAIN>`. |
| 5 | Trash `Block main`; complete the (open) blocker `Block four` meanwhile; restore `Block main`. | While trashed it was corrected to To do silently (no notification); after the restore it is To do with no notice. |
| 6 | Delete a blocker forever: trash `Block five` (an open blocker of Blocked `Block six`) and then in the Trash **Delete forever**. | `Block six` went to To do when `Block five` was trashed, and the delete says nothing more (one notice only). |
| 7 | A parent with an open subtask that blocks another task: `Block sub` blocks `Block main`; close `Block two` (its parent) with "Close them as Done". | `Block sub` is closed with it and `Block main` is freed and told. With "Leave them open" it stays Blocked. |
| 8 | A repeating task: `Block repeat` (every day) blocks `Block main`; complete it. | `Block main` is freed; the next occurrence of `Block repeat` blocks nothing and has no blockers (its page has no **Blocked by** entries). |
| 9 | With a phone reminder (TODO-40's curl answer) complete a blocker through the push action. | The same unblocking happens (the notice appears in the bell). |

### TODO-52 Blockers: a blocker coming back, and reopening a task

**Purpose:** a reopened or restored blocker only tells what it blocks; reopening a task decides Blocked or To do from
its blockers (issue #273).
**Preconditions:** TODO-51 done; the bell is empty.

| # | Action | Expected result |
|---|---|---|
| 1 | `Block main` (open, To do) has the closed blocker `Block one`. Reopen `Block one`. | `Block main` stays To do. The bell: `#<B_ONE> was reopened and blocks #<B_MAIN>` (body names both and says `Block main` keeps its state). Reopening again replaces the notice. |
| 2 | Complete `Block main`, then reopen `Block one` again. | No notice for the completed `Block main` (only open tasks are told). |
| 3 | `Block main` is closed and has the **open** blocker `Block one`. Reopen `Block main`. | It comes back **Blocked** (an open blocker). Close `Block one` first and reopen `Block main`: it comes back **To do**. A trashed blocker does not count. |
| 4 | Restore a task from the trash that blocks an open task. | That task gets the "was reopened and blocks" notice and keeps its state. Restoring a closed task from the trash does not notify. |

### TODO-53 Blockers: closing a task that still has open blockers

**Purpose:** closing with open blockers asks first and names them; the links stay (issue #273).
**Preconditions:** TODO-49 done: `Block main` is Blocked by `Block one` and `Block two`.

| # | Action | Expected result |
|---|---|---|
| 1 | On **All**, click the circle of `Block main`. | The close dialog opens (not the old instant close): "Complete task", and an amber box "2 open tasks are still blocking it:" listing `#<B_ONE> Block one` and `#<B_TWO> Block two` (loaded as the dialog opens) and "Closing it keeps the links.". Cancel and Escape close it and return the focus to the circle; nothing changes. |
| 2 | Click the circle again and **Complete**. | `Block main` closes as Done and leaves the list; open its page: **Blocked by** still lists both. |
| 3 | Reopen it (back to Blocked, TODO-52 step 3) and on its page click **Complete**, then **Close as won't do**. | The same box in both dialogs (the won't-do one also has the note box); confirming closes it. A task with open subtasks **and** blockers shows both questions. |
| 4 | Remove the dialog's protection by hand: in the console `fetch('/todo/<B_MAIN>/complete/', {method: 'POST', headers: {'X-CSRFToken': ..., 'HX-Request': 'true', 'Content-Type': 'application/x-www-form-urlencoded'}, body: 'ctx=page'})` for a Blocked task. | 422 "This task is still blocked by #<B_ONE> Block one, #<B_TWO> Block two. Confirm to close it anyway."; nothing closes. With `confirm_blockers=1` added it closes. |
| 5 | A task whose only blocker is closed or trashed: click its circle. | It closes at once, no question. |
| 6 | The phone's **Complete** button (TODO-40) on a task with open blockers. | It completes without asking (links kept). |

### TODO-54 Blockers: search, saved filters and the admin

**Purpose:** Blocked is a searchable state, and the links are visible to staff (issue #273).
**Preconditions:** TODO-49 done (at least one Blocked task and one On hold task); a staff session (`qa.admin`).

| # | Action | Expected result |
|---|---|---|
| 1 | `/todo/search/`: the **State** group now lists To do, In progress, **Blocked**, On hold. Tick **Blocked**. | Only Blocked tasks; the address bar has `states=blocked`. Tick **On hold** too: both. The rows show the chip with the blockers' tooltip. |
| 2 | **Save as filter** `Stuck`. | Summary `state blocked, on hold` (also `state blocked` alone). The sidebar count is the open tasks of the filter. |
| 3 | **Due date > Overdue** with a Blocked task dated yesterday. | It is not listed (muted tasks are never overdue). |
| 4 | As `qa.admin`: `/admin/todo/taskblocker/`. | A read-only list "Blocker", "Blocked", "User", "Created at", searchable by title and number; there is no Add button and a row cannot be deleted. |
| 5 | Open `Block main` at `/admin/todo/task/`. | Two read-only inlines: **Blocked by** (its blockers) and **Blocks**. |

### TODO-55 Blockers and states over the API (version 2)

**Purpose:** the JWT API reports the state, the resolution and the blockers, and the rules above apply to what it does (issues #273, #275).
**Preconditions:** TODO-49 done; a JWT for `qa.user@example.com` (`POST /api/auth/login`), sent as `Authorization: Bearer <token>` on every call below.

| # | Action | Expected result |
|---|---|---|
| 1 | `GET /api/todo/tasks/<B_MAIN>` for a Blocked task. | The keys include `closed_at`, `state` (`blocked`), `resolution` (`null`), `has_open_blocker` (`true`), `blocked_by` (a list of `{number, title, open, trashed}`) and `blocks`; there is no `completed_at`. For a closed task `state` is `null`, in the list too. |
| 2 | `PATCH /api/todo/tasks/<B_MAIN>` with `{"state": "blocked"}`; then `POST /api/todo/tasks/<B_MAIN>/state` with `{"state": "blocked"}`; then `POST /api/todo/tasks` with `{"title": "x", "state": "blocked"}`. | Each is a 400 `state: Choose To do, In progress or On hold.`; nothing is created or changed. `{"state": "on_hold"}` on the state endpoint is 200 and the website shows the chip On hold. |
| 3 | `POST /api/todo/tasks/<B_ONE>/close` with `{}`. | 200, `resolution` `done`; `Block main` is freed in the website (chip To do, the notice in the bell). `POST .../reopen` on a task with an open blocker answers `state` `blocked`. |
| 4 | `POST /api/todo/tasks/<B_MAIN>/close` with `{"resolution": "wont_do", "note": "not needed"}` for a task with open blockers. | Closes without any question (the API never asks): 200, `resolution` `wont_do`; the note is a comment on its page; the links are kept on the website. The same call with `"resolution": "done"` and a note is a 400 `note: A note can only be added when closing as Won't do.` |
| 5 | `POST /api/todo/tasks` with `{"title": "Api blocked", "blocked_by": [<B_MAIN>]}`, then `PATCH` it with `{"blocked_by": []}`. | 201 with `state` `blocked` and `blocked_by` listing `<B_MAIN>` (`open` false after step 4); then 200, `blocked_by` `[]`. An unknown number in `blocked_by` is a 400 `blocked_by: There is no task #N.` and creates nothing. |
| 6 | `POST /api/todo/tasks/<B_ONE>/blockers` with `{"number": <B_TWO>}`, the same again, then `DELETE /api/todo/tasks/<B_ONE>/blockers/<B_TWO>` twice. | 200 and 200 (the second changes nothing), 204 and 204. Making `<B_TWO>` block a task it is blocked by (a cycle) is a 400 `... directly or through other tasks.` |
| 7 | `GET /api/todo/tasks?view=all&date_range=overdue` with a Blocked overdue task; then `GET /api/todo/tasks?state=blocked` and `?view=closed&resolution=wont_do`. | The Blocked task is not in the overdue list (muted tasks are never overdue); the state filter lists Blocked tasks; the closed view lists the Won't do ones only. `?view=completed` is a 400. |
| 8 | `POST /api/todo/tasks/<B_MAIN>/close` on a task that is already closed (also with `{"resolution": "wont_do", "note": "late"}`). | 409 `{"detail": "This task is already closed as Done."}` (or `... as Won't do.`); nothing changes, no comment is added, and no rate-limit budget is spent. `POST .../resolution` with the resolution it already has, `POST .../reopen` on an open task and `POST .../state` with its current state are 200 and change nothing. |
| 9 | `PATCH /api/todo/tasks/<B_MAIN>` on a task with an open blocker `X` moved to In progress: `{"state": "todo", "blocked_by": [X]}`; then `{"state": "in_progress", "blocked_by": [X]}` on a To do task with no blockers and `{"state": "on_hold", "blocked_by": []}` on a Blocked one. | `blocked` (an open blocker wins over `state`); then `blocked` again (the new open link); then `on_hold` (no open blocker left, so the requested state applies). `{"state": "blocked"}` on a Blocked task is a 200 no-op, on any other open task a 400. |
| 10 | `POST /api/todo/tasks/<B_MAIN>/complete` and `.../uncomplete`; `GET /api/todo/tasks?include_completed=true`. | Each of the first two is a 410 `{"detail": "This app is out of date. Update it to keep using To-do."}` and does nothing; the third is a 400 `include_completed: Use include_closed.` Blocker refusals are keyed by the field used: `number: ...` for `POST .../blockers`, `blocked_by: ...` for `POST /tasks` and `PATCH`. |

### TODO-56 Activity log: hidden until History is pressed

**Purpose:** the log of a task is not part of the page; a small button loads it, 20 entries at a time (issue #274).
**Preconditions:** Session A (`qa.user@example.com`, formats `mm/dd/yyyy` and 12-hour); a task `Log main` created in
the quick-add box (no other change yet).

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/todo/<L_MAIN>/`. | Below the comments there is only a small muted **History** button (`aria-expanded="false"`); no entries are on the page and the network shows no `/activity/` request. |
| 2 | Press **History** (mouse, then try again from the keyboard with Tab and Enter). | A **History** heading and a list appear, focus is on the heading. One entry: `Created` with its time (`11/11/2026, 8:35 PM` style, the zone of the browser) and no "Automatic" pill. The button now reads **Hide history** (`aria-expanded="true"`). |
| 3 | Change the title of `Log main` to `Log main 2` (click the title, edit, save). | The open history shows `Title changed from "Log main" to "Log main 2"` on top, by itself (it re-fetches after the action). |
| 4 | Press **Hide history**, then **History** again. | The list hides and shows again with the same entries; the button text follows. |
| 5 | Reload the page. | The history is closed again and nothing of it is in the page source. |
| 6 | Open `/todo/<L_MAIN>/activity/` directly (address bar, as the same user). | A bare fragment with the heading and the list (it is a partial for the button); `?before=x` is a 404. As a **different** user (Session B) both are 404. Signed out: redirected to the login page. |

### TODO-57 Activity log: what is recorded, in the viewer's formats

**Purpose:** every kind of change is a sentence with its time, automatic ones are marked, and dates follow the
account's formats (issue #274).
**Preconditions:** TODO-56 done; `Log main` (open), two other tasks `Log blocker` and `Log sub`, a label `logone`.

| # | Action | Expected result |
|---|---|---|
| 1 | On `Log main`: set priority 1 then none, set a due date (`<tomorrow>` 3:00 PM), change it to the day after at 9:00 AM, add the label `logone` then remove it, set a repeat "every week", change to "every 2 weeks", **Stop repeating**, edit the description, tick and untick a checklist box (`- [ ] buy milk`). | The history (reload it with History) lists, newest first: `Checklist item unticked: buy milk`, `Checklist item ticked: buy milk` (not "Description edited"), `Description edited`, `Repeat stopped (it was: Every 2 weeks)`, `Repeat changed from Every week to Every 2 weeks`, `Repeat set: Every week`, `Labels: removed @logone`, `Labels: added @logone`, `Due date changed from 11/12/2026, 3:00 PM to 11/13/2026, 9:00 AM`, `Due date set to 11/12/2026, 3:00 PM`, `Priority changed from priority 1 to no priority`, `Priority changed from no priority to priority 1`, ... The details save themselves on every change, so setting a date and then a time is two saves: when the date and the time are set one after the other there is also a `Due date set to 11/12/2026` entry before the one with the time (type the time first, then the date, to get a single entry: a time alone waits for its date). Setting a field to the value it already has sends nothing and adds no entry. |
| 2 | Postpone `Log main` to tomorrow from the Postpone menu. | A `Due date changed from ... to ...` entry (a postpone is a due date change). |
| 3 | Add `Log blocker` as a blocker of `Log main`. | Two entries: `Blocker added: #<n> Log blocker` and, with the **Automatic** pill, `Blocked by #<n> Log blocker`. |
| 4 | Complete `Log blocker`; reopen `Log main`'s history. | An **Automatic** entry `Unblocked: #<n> Log blocker was closed`. |
| 5 | Set `Log main` to **In progress** from its chip, then close it as **Won't do**, then **Reopen**, then mark it done again from the Closed page. | `State changed from To do to In progress`, `Closed as Won't do`, `Reopened`, `Resolution changed from ...` entries, no pill on any (all by the user). |
| 6 | Add `Log sub` as a subtask of `Log main` (Subtasks "Add"), complete `Log sub` by its circle, then trash `Log main` and restore it from the Trash. | `Log main`'s history has `Subtask added: #<n> Log sub`, `Subtask #<n> Log sub closed as Done`, `Moved to the Trash`, `Restored`. `Log sub`'s own page: `Created, as a subtask of #<L_MAIN> Log main`, `Closed as Done`. |
| 7 | Create a subtask `Log sub 2`, then close `Log main` choosing **Close them as Done**. | `Log sub 2`'s history has `Closed as Done with its parent, #<L_MAIN> Log main` with the **Automatic** pill; `Log main`'s says `Closed as Done, with 1 open subtask closed as Done`. |
| 8 | Attach a PNG to `Log main` (Attachments), then remove it. | `File attached: <name>` and `File removed: <name>`. Attach a file to a **comment** and save it: `File attached to a comment: <name>`; a file added to the comment form and then removed before saving adds nothing. |
| 9 | Account page > Appearance: set the date format to `dd/mm/yyyy` and the clock to 24-hour. Reload `Log main`'s history. | The due date entries now read `Due date changed from 12/11/2026, 15:00 to 13/11/2026, 09:00`; the time under each entry follows the 24-hour clock; the repeat sentences keep working. Switch back. |
| 10 | Create a task whose title is `<img src=x onerror=alert(1)>` and rename it; open its history. | The markup shows as text (no alert, no image). |
| 11 | Make a task by the quick add with a due date, complete it (a repeating one, every day) and open the **next occurrence**'s history. | `Created as the next occurrence of #<n>` with the **Automatic** pill. |

### TODO-58 Activity log: paging, the Trash and deletion

**Purpose:** Show more, a trashed task, and the log going with its task (issue #274).
**Preconditions:** TODO-56 done.

| # | Action | Expected result |
|---|---|---|
| 1 | On a task `Log page`, change its priority 25 times (1, 2, 3, 1, 2, ...). Open its history. | 20 entries and a **Show more** button. |
| 2 | Press **Show more** (also try from the keyboard: Tab to it, Enter). | The remaining 6 entries are added below (26 in all, the last is `Created`), focus is on the first new entry, the button is gone. Changing the priority again while the history is open adds the new entry on top. |
| 3 | Move `Log page` to the Trash and open it from the Trash list. | The page is read-only (Restore only) and **History** works: the newest entry is `Moved to the Trash`. |
| 4 | Restore it, then delete it forever from the Trash (move to Trash again first), then open `/todo/<L_PAGE>/`. | 404; nothing of its log remains (the admin's Task events list, ADM-57, has no entry for it). |
| 5 | Another user (Session B) opens `/todo/<L_PAGE>/activity/` of a task of `qa.user`. | 404. |

---

### TODO-59 The activity log over the API

**Purpose:** `GET /api/todo/tasks/<n>/activity` returns the log in the public wording, newest first, with a cursor (issue #275).
**Preconditions:** TODO-56 done (the task `Log main`, with at least 25 entries; make them with the title field, or reuse its history); the JWT of TODO-55; Session A's date format is `dd/mm/yyyy` with the 24-hour clock (Account > Appearance).

| # | Action | Expected result |
|---|---|---|
| 1 | `GET /api/todo/tasks/<L_MAIN>/activity`. | `{"results": [...], "next": "<cursor>"}`: 20 entries, newest first, each with `id`, `kind`, `text`, `data`, `automatic`, `channel`, `created_at`. A due date entry reads like `Due date changed from Nov 5, 2026, 3:00 PM to ...` (month name first, 12-hour clock) although the account uses `dd/mm/yyyy` and 24-hour times. |
| 2 | `GET /api/todo/tasks/<L_MAIN>/activity?before=<cursor>`. | The older entries, none repeated; `next` is `null` on the last page. `?limit=3` returns 3; `?limit=500` returns at most 100. The `next` cursor contains only letters, digits, `-` and `_` and works pasted into the URL without escaping; `?before=junk` and `?before=2026-01-01T00:00:00+00:00_x` are a 400 `before: Not a valid cursor.` |
| 3 | `PATCH /api/todo/tasks/<L_MAIN>` with `{"priority": 1}`, then read the first entry. | `kind` `priority`, `channel` `api`, `automatic` false. |
| 4 | Move `Log main` to the Trash and read the log; then read another user's task number. | The log is still returned (`trashed` is the newest entry); another user's number is a 404. |

### TODO-60 API 2.1: sort direction, comment files, filter counts, suggestions and snippets

**Purpose:** the additions the Android app needs, over the JWT API (issue #284, `docs/openapi.yml` 2.1.0).
**Preconditions:** TODO-55's JWT for `qa.user@example.com`; at least four open tasks with different due dates, titles
and priorities (`Api one` ... `Api four`), one containing the word `landlord` in its description and another with it
in a comment; two saved filters (one with search text `landlord`, one with priority 1); `Api two` blocked by `Api
one`; a second user (Session B) with a task.

| # | Action | Expected result |
|---|---|---|
| 1 | `GET /api/todo/tasks?sort=title`, then `?sort=title&dir=desc`, `?sort=created`, `?sort=created&dir=asc`, `?dir=desc`, `?dir=sideways`. | Each `dir=` is the exact reverse of the same sort without it (`title` ascending and `created` newest first by default; `dir` alone is the date sort); the last is a 400 `dir must be one of: asc, desc.` With `include_closed=true&dir=desc` the closed tasks are still after the open ones. |
| 2 | `POST /api/todo/tasks/<n>/attachments` with `"for_comment": true` (and a valid `size`, `checksum_sha256`) on a **completed** task, then without `for_comment`, then on a task in the Trash. `PUT` the bytes and `POST .../complete` for the first. | 201 for the draft; the second is a 400 `Files cannot be attached to a completed task.`; the third a 400 `Files cannot be attached to a task in the trash.` |
| 3 | `POST /api/todo/tasks/<n>/comments` with `{"body": "See the file", "attachment_ids": ["<draft id>"]}`. Then `GET .../comments` and the task's page in the website. | 201; the comment has `attachments` with `{id, filename, size_bytes, inline_type, inline}`; the website shows the file under the comment (Download, and Open for an image or PDF) and the task's own Attachments list and `attachment_count` do not include it. |
| 4 | Post a comment with `"attachment_ids": ["not-a-uuid"]`, then with an id of a draft that is still uploading, then with the id of a file that is already on a comment. | Each a 400 `attachment_ids: A file is not ready to be attached. Wait for uploads to finish.`; no comment is created. |
| 5 | `PATCH .../comments/<id>` with the same text and `"remove_attachment_ids": ["<file id>"]`. | 200; the file is gone from the comment and from the website; `revision_count` is unchanged (no "(edited)"). |
| 6 | Upload another draft; `POST /api/todo/attachments/<id>/discard` twice; then on a file that is on a comment or on a task. | 204 and 204 (the draft is gone from the bucket); the saved file is a 400 `This file is attached.` and still there. |
| 7 | `GET /api/todo/inbox`. | `address`, `sender_allowlist` and `recent_emails` (empty here: nothing delivers mail, see Out of scope; with a row made by `todo_ingest_eml`, `{from_address, subject, status, note, task, ...}` newest first, at most 20). A task made that way has `email_from` and `email_from_authenticated`; every other task has them `null`. |
| 8 | `GET /api/todo/filters/counts`; then reload the website's Filters page. | An object keyed by the filters' ids with the same numbers the sidebar shows; a filter whose label was deleted counts every open task, like the website. |
| 9 | `GET /api/todo/tasks/<Api two>/blockers/suggest`, `?q=api`, `?q=#<number>` and `?q=` words of a closed task's title. | Up to 10 `{number, title}`, open tasks only, never `Api two` itself, `Api one` (its blocker) or a task that `Api two` blocks directly or through others; `?q=#<n>` finds that task alone; the closed task is not offered. Another user's task number is a 404. |
| 10 | `GET /api/todo/tasks?q=landlord`. | Each result has `search_field` (`description` / `comment`), `search_snippet` (plain text: no `<mark>`, no HTML, lower case) and `match_start` / `match_end` that frame `landlord` inside it; the same snippet text the website's Search page shows. Without `q` all four fields are `null`. `GET /api/todo/filters/<filter with search text>/tasks` carries them too. |
| 11 | `GET /api/todo/settings`. | `credits_balance` equals the number the website shows next to the account's credits. |
| 12 | `GET /api/todo/settings`; note `max_attachment_bytes` and `max_attachments_per_task`. In `/admin/todo/todosettings/` set "Max attachment bytes" to 1048576 and "Max attachments per task" to 3, save, and read `GET /api/todo/settings` again. Then, on a task, `POST .../attachments` with a `size` of 2 MB, and (after attaching two files to the task and one to a comment of it) once more with a small file. Finally `GET /api/todo/tasks/<n>`. | The first read shows the defaults (52428800 and 20); the second the new values at once. The 2 MB start is a 400 `The file is too large (max 1 MB).`; the next one is a 400 `A task can have up to 3 files.` (the comment's file counts). The task's `attachment_count` is 2 while `files_toward_limit` is 3, equal to `max_attachments_per_task`. Restore the defaults afterwards. |

### TODO-61 All tasks: the Manual sort and clicking a row

| # | Step | Expected |
|---|------|----------|
| 1 | Open **All tasks** with at least four open tasks. | The "Sort by" bar reads Due date, Priority, Newest, Title, **Manual** (Manual last); no drag handles on the rows. |
| 2 | Click **Manual**. | The URL gets `?sort=manual`; every row shows a drag handle (grip icon, left of the circle). Manual has no arrow: clicking it again changes nothing, and adding `&dir=desc` to the URL is ignored. |
| 3 | On Manual, drag the last row to the top, then reload. | The order is kept after the reload. **Title**, **Newest** and **Today** show their own orders, unchanged by the drag. |
| 4 | Focus a handle and press the Up / Down arrow keys. | The row moves and the order is saved (as on Today). |
| 5 | Add a new task above, with Manual selected. | The new task is at the end of the list. |
| 6 | With more than 50 open tasks, drag a row on page 1 to a different place on that page, then open page 2. | Page 2's tasks keep their order; the tasks on page 1 follow the new order. |
| 7 | Click the empty space of a row (to the right of the title, or beside the chips) on All, Today, a search and the Trash. | The task page opens, as the title link does. Ctrl/Cmd-click opens it in a new tab. |
| 8 | Click the state pill, the Postpone button, the trash button, the circle, a label chip's neighbours that are links (the parent link), and the drag handle; also select some title text by dragging. | Each does only its own thing (menu opens, task completes...); no navigation. Selecting text does not open the task. Closing the state menu by clicking elsewhere on the row does not open the task. |

### TODO-62 Pasting an image: into the task and into a comment

**Purpose:** a pasted image is attached to the task, or, with the focus in a comment form, to the comment (issue #313).
**Preconditions:** an open task T with the Attachments block, signed in as `qa.user@example.com`. Where the clipboard cannot be filled, use the console snippet of FT-70 (`file_transfer.md`); its `selector` can be `textarea[name="body"]` to paste "into" the comment box.

| # | Step | Expected |
|---|------|----------|
| 1 | Open T and look under **Add files**, and under the comment form's **Attach files**. | Both show a small "You can also paste an image: Ctrl+V" / "Paste an image here to attach it: Ctrl+V" (**⌘V** on a Mac). Neither is shown on a touch-only device. |
| 2 | Click the page background (not a text box) and paste text, then a PDF. | Nothing is added. |
| 3 | Paste a screenshot. | A row `YYYY-MM-DD-HH-mm-SS.webp` uploads and the file is listed under Attachments (Download, Open, Remove). |
| 4 | Click in the comment box, type "my note", paste text. | The text is inserted as usual. |
| 5 | Paste a screenshot with the focus in the comment box (and, separately, an image copied together with text, e.g. spreadsheet cells). | The screenshot becomes a chip under the comment form (a file of the comment, not of the task); the text in the box is unchanged. The cells paste as text, and no file is added. **Comment** saves it with the file, listed under that comment, and Attachments still shows only the first pasted file. |
| 6 | Paste a screenshot while editing an existing comment (Edit, focus in its box). | It is added to that comment when saved. |
| 6b | Click in the description editor (or the title box, the subtask box) and paste a screenshot alone. | Nothing is added: no row, no attachment (it would be billed storage); the page background still takes a screenshot. |
| 7 | Complete T (Complete). | The Attachments block and its drop zone are gone: a paste outside a comment box does nothing; a paste into the comment box still attaches a file to a comment. |
| 8 | Move T to the Trash, open it. | No drop zone, no comment form: pasting does nothing. |
| 9 | Pause storage (TODO-31, frozen account) and open an open task. | "Uploads are paused until you add credits" and no paste hint; pasting does nothing. |
### TODO-63 Projects: create, rename, reorder and the sidebar

| # | Step | Expected |
|---|------|----------|
| 1 | Open **To-do**. | The sidebar has a **Projects** block between the menu and Filters: "No projects yet" and a `+` link. |
| 2 | Click **Projects** (or `+`). Add `Website relaunch` with a blue colour, then `House move`. | `/todo/projects/`: tabs **Active 2** and **Archived 0**; each project shows its colour dot, a progress bar and `0 open · 0 closed`. The sidebar lists both at once, without a reload. Under the list: "No project  N open tasks in no project". |
| 3 | Add `website RELAUNCH`. | Refused in the message slot: `Name: You already have a project with this name.` Nothing is added. |
| 4 | Add a project with an empty name (remove `required` in the inspector), and one of 81 characters. | `Name: Name is required.` and `Name: Name is too long (at most 80 characters).` |
| 5 | Click the pencil of `House move`, change the name to `Moving house` and the colour, save. Press the pencil again, change the text and press Escape. | The row shows the new name and colour; Escape discards the second edit. |
| 6 | Drag `Moving house` above `Website relaunch` (or focus its handle and press Up). Reload any To-do page. | The list keeps the order, and the sidebar shows it after the reload. |
| 7 | As `qa.admin@example.com`, open `/todo/projects/<id of qa.user's project>/`. | 404. |
| 8 | On a wide window, hover a project in the **sidebar**: a grip handle appears at its left. Drag `Website relaunch` above `Moving house` (or focus the handle with Tab and press Up). Reload. | The sidebar keeps the new order, and the Projects page lists it in the same order. On a phone-width window the sidebar strip has no handles. |

### TODO-64 Projects: tasks in a project, the project page and moving

**Preconditions:** TODO-63 done (`Website relaunch`, `Moving house`).

| # | Step | Expected |
|---|------|----------|
| 1 | On **Today**, the quick-add box now has a **Project** select (No project, then the active projects). Add `Agree the launch date` due today with Project `Website relaunch`, and `Water the plants` with No project. | Both are listed; the first row shows a chip with the project's colour dot and name, linking to the project; the second has none. The sidebar count beside `Website relaunch` is 1. |
| 2 | Click the chip (or the project in the sidebar). | `/todo/projects/<id>/`: the name with its dot, `1 open · 0 closed`, a progress bar (`0 of 1 task closed`), the quick-add box with Project preselected, a "Sort by" bar (Manual, Due date, Priority, Newest, Title) and **Show closed**. The row has no project chip here. The sidebar entry is highlighted. |
| 3 | Press **Edit**, write a description with `**bold**` and a `#<number of a task>`, save. | A flash "Project saved."; the description is rendered (bold, the task number is a link). |
| 4 | Add `Review mockups` from this page's quick-add box, then add a subtask `Check contrast` on its task page. | "Task added." and the task is in the list. The subtask's page says "In Website relaunch, with its parent" and has no Project select. The project page counts both. |
| 5 | Complete `Agree the launch date` from the project page, then press **Show closed**. | The row is struck in place; with Show closed the closed task is listed in a **Closed** block below and the link reads **Hide closed**. The progress bar and counts follow after a reload. |
| 6 | On **All**, press the folder button of `Water the plants`. | The **Move to project** dialog: the task's title, radios No project (selected) and each active project. Escape and Cancel close it and return the focus to the button. |
| 7 | Choose `Website relaunch`, press **Move**. | A flash "Moved Water the plants to Website relaunch."; the row has the chip. |
| 8 | Open `Review mockups`' page; change the **Project** select (under Details) to `Moving house`. | The panel re-renders: "In Moving house" in the top line. Its subtask moved too. Press **History**: "Moved from the project Website relaunch to Moving house"; the subtask's history says the same "with its parent, #n Review mockups", marked Automatic. |
| 9 | Post `project=<uuid of nothing>` to `/todo/<n>/project/` (inspector), and try to move a subtask the same way. | `Project: Unknown project.` and `Project: A subtask is in its parent's project. Move the parent instead.` Nothing changes. |
| 10 | Make a repeating task in `Website relaunch` and complete it. | The next occurrence is in `Website relaunch` too. |

### TODO-65 Projects: archive, what it mutes, unarchive and delete

**Preconditions:** TODO-64 done. In `Moving house`: an open task `Book the van` due today at a time a few minutes ahead (so its default reminder is still ahead), and one due three days ago. An open task `Unpack` in no project that is **Blocked by** `Book the van`.

| # | Step | Expected |
|---|------|----------|
| 1 | On the project page of `Moving house` press **Archive**. | The question names its open tasks, says their reminders wait and that "1 task outside it is blocked by tasks in it and stays blocked", and "Nothing is deleted." |
| 2 | Confirm. | A flash "Archived Moving house. Its open tasks are off your lists and their reminders wait."; the page shows an **Archived** pill, the note "This project is archived. ...", no quick-add box, an **Unarchive** button. The sidebar no longer lists it and shows "1 archived". |
| 3 | Open **Today**, **Upcoming** and **All**. | None lists the project's tasks; the count beside Today leaves them out; the Overdue section does not show the old one and "Reschedule overdue to today" does not count it. `Unpack` is still Blocked. |
| 4 | Open `Book the van`'s page (from the archived project's page). | The note "This task's project is archived: the task is off Today, Upcoming and All, never overdue, and its reminders wait." The Project select shows `Moving house (archived)`. |
| 5 | Wait until the reminder's time has passed, then run `python tests_e2e/ai/manage.py shell -c "from apps.todo.services import reminders; print(reminders.deliver_due())"`. | `0`: nothing is delivered, the bell shows no reminder. The task page's note now adds "Unarchive the project, or move the task out of it, to get one reminder for what you missed." |
| 6 | Try to add a task into the archived project (post `project=<its id>` to `/todo/new/`), and to move a task into it. | `Project: This project is archived. Unarchive it to add tasks to it.` both times. |
| 7 | Projects > **Archived** tab > **Unarchive** (confirm). | "Moving house is active again."; its tasks are back on Today and All, the old one is overdue again, and the bell has **one** reminder for `Book the van`. |
| 8 | Archive it again, then on the Archived tab press **Delete** and confirm. | The question says its tasks are kept, in no project. A flash "Deleted the project Moving house. Its N tasks are kept, in no project." The tasks are back on the lists with no chip; each history has "The project Moving house was deleted: the task is in no project" (Automatic). |

### TODO-66 Projects: search and saved filters

**Preconditions:** two active projects with an open task each, an archived project with an open task, and an open task in no project.

| # | Step | Expected |
|---|------|----------|
| 1 | Open **Search**. | The filters have **Project** (a checkbox per project, archived ones marked "(archived)", and **No project**) and, next to Include closed, **Include archived projects**. |
| 2 | Tick one active project. | Only its tasks; the URL gets `projects=<id>`. Tick **No project** too: the unfiled tasks join. |
| 3 | Clear Project, tick **Priority: No priority**. | The archived project's task is not listed. Tick **Include archived projects**: it is (`include_archived=1`). |
| 4 | Untick it and tick the archived project under Project. | Its tasks are listed (choosing a project lists it, archived or not). |
| 5 | Tick one active project and **Save as filter** `Site`. | The filter page's summary reads `in <project name>`; the sidebar count is the project's open tasks. |
| 6 | Delete that project (Projects page), then open the filter `Site`. | The summary reads `in a deleted project` and the filter lists no task (it does not fall back to every task). |
| 7 | On the Projects page click **No project**. | The search page with `projects=none`: the open tasks in no project. |

### TODO-67 Projects: sections and the manual order

**Preconditions:** a project `Website relaunch` with three open tasks (`One`, `Two`, `Three`), one of them with a subtask.

| # | Step | Expected |
|---|------|----------|
| 1 | Open the project's page. | "Sort by" starts with **Manual** (selected, no arrow), then Due date, Priority, Newest, Title. Every row has a drag handle. Below the list: **Add section**. |
| 2 | Press **Add section**, type `Design`, submit; add `Content` too. Then try `design` again and an empty name. | "Added the section Design." Each section has a heading with a handle, a chevron, a count `0`, rename and delete buttons, an empty list and "Add a task to Design". The repeats are refused: `Name: This project already has a section with this name.` / `Name: Name is required.` |
| 3 | Type `Mockups` in "Add a task to Design" and press Enter. | "Task added."; `Mockups` is in Design (count 1). Its task page says "In Website relaunch / Design". |
| 4 | Drag `Two` from the top list into Design, below `Mockups`. Reload. | The row stays in Design in that place after the reload; Design's count is 2. `Two`'s History: "Moved to the section Design". |
| 5 | Drag the task that has a subtask into Content, then try to drag only its subtask row back to the top list. | The parent's subtask row follows it to Content after a reload. The subtask row alone cannot be dropped in another list. |
| 6 | Inside Design, drag `Two` above `Mockups`; then focus a handle and press Up / Down. Reload. | The order is kept. **Today** and **All** (Manual) keep their own orders. |
| 7 | Drag the `Content` section's handle above `Design` (or focus it and press Up). Reload. | The sections keep the new order. |
| 8 | Collapse Design with its chevron, reload, expand it. | It stays collapsed across the reload (this browser only) and expands again. |
| 9 | Click **Title** in the sort bar. | The sections stay, each sorted by title; no drag handles on rows or sections. **Manual** brings the dragged order back. |
| 10 | Press **Show closed** after completing a task. | A **Closed** block below the sections lists it; the open lists are unchanged. |
| 11 | On `Mockups`' task page change **Section** to `Content`, then to `No section`. | The top line follows ("/ Content", then no section); History: "Moved from the section Design to Content", "Removed from the section Content". A subtask's page has no Section select. |
| 12 | Move `Mockups` to another project (Project select or the row's folder button). | It is in the other project with no section. |
| 13 | Rename `Design` to `Visuals` (pencil), then delete it (confirm). | "Section renamed."; the question says its tasks stay in the project; "Deleted the section Visuals. Its N tasks stay in the project." The tasks are in the top list, at its end; each History has "The section Visuals was deleted: the task is in no section" (Automatic). |
| 14 | Archive the project and open its page. | Sections and tasks are listed, with no handles, no rename / delete, no "Add a task to ..." and no Add section. Posting to `/todo/projects/<id>/sections/` is refused: `Unarchive the project to change its sections.` |
| 15 | With the project archived, open one of its tasks and post a different `section` to `/todo/<n>/project/` (inspector; the Section select is not shown). Then post the project's own id as `project` with no section. | The section change is refused: `Unarchive the project to change its sections.` Posting the project it already has succeeds and changes nothing. |

### TODO-68 Projects and sections over the API and the CLI

**Preconditions:** TODO-55's JWT for `qa.user@example.com`; no project named `Api project`.

| # | Step | Expected |
|---|------|----------|
| 1 | `POST /api/todo/projects` `{"name": "Api project", "color": "#5b8def"}`, then the same again, then `{"name": "x", "colour": "#000"}`. | 201 with `archived_at: null`, `sections: []`, `open_count: 0`; the repeat is a 400 `name: You already have a project with this name.`; the unknown key a 422. |
| 2 | `POST /api/todo/projects/<id>/sections` `{"name": "Design"}`; `POST /api/todo/tasks` `{"title": "Api filed", "project": "<id>", "section": "<section id>"}`; then with a made-up `project` UUID. | The project comes back with the section; the task has `project.name` `Api project` and `section.name` `Design`; the made-up id is a 400 `project: Unknown project.` and creates nothing. |
| 3 | `GET /api/todo/tasks?project=<id>`, `?project=none`, `?project=<id>&sort=manual`, `?sort=manual`. | Only the project's tasks; only tasks in no project; the project's tasks in its own order; a 400 `sort: manual needs project to be exactly one project id.` |
| 4 | `PATCH /api/todo/tasks/<n>` `{"section": null}`, then `{"project": null}`; on a subtask `{"project": "<id>"}`. | The section, then the project, are `null`; the subtask is a 400 `project: A subtask is in its parent's project. Move the parent instead.` |
| 4b | `PATCH` the same task with `{"title": "Renamed", "project": <the project it is in>}`; on a subtask, `{"parent": null, "project": "<id>"}`; then `POST /api/todo/projects/<id>/tasks/reorder` with only two of the project's task ids, swapped, and `GET /api/todo/tasks?project=<id>&sort=manual`. | The title changes (the project it already has is no refusal); the subtask becomes a top-level task in the project; the two tasks trade places, the others keep theirs, and every `project_position` in the list is different. |
| 5 | Put the task back in the project; `POST /api/todo/projects/<id>/archive` twice; `GET /api/todo/tasks?view=all`, `?include_archived=true`, `?project=<id>`. | `archived_at` is set and the same both times; the task is missing from the plain list, present with `include_archived` and with `project=` (its `project.archived` is `true`). The website's All page does not list it either. |
| 6 | `POST .../unarchive`, then `DELETE /api/todo/projects/<id>`, then `GET /api/todo/tasks/<n>`. | The project is active; 204; the task still exists with `project: null` and `section: null`. |
| 7 | `inv todo project-add local Cli project`, `section-add local "Cli project" Design`, `add local "cli filed" --project "cli project" --section design`, `list local --project "Cli project"`, `projects local`. | The project and section are made; the task is listed with `Cli project / Design` in the Project column; `projects` shows 1 open and the section. |
| 8 | `inv todo edit local <n> --no-section`, `edit local <n> --no-project`, `add local x --project Nope`, `project-archive local "Cli project"` (answer n), `project-delete local "Cli project" --yes`. | Each edit succeeds; the unknown project exits 1 with `No project called "Nope"` and creates nothing; the archive asks and does nothing on `n`; the delete succeeds. |

### TODO-69 A project and labels from the title

**Preconditions:** a project `WSA` and a label `home` for `qa.user@example.com`; no project `Nowhere`.

| # | Step | Expected |
|---|------|----------|
| 1 | On Today, quick-add `BSpacey integration #WSA @home` (Project select left empty). | The row reads `BSpacey integration` with the `WSA` project chip and the `home` label chip. |
| 2 | Quick-add `Call Bob #Nowhere @nobody`. | The task is created with the title `Call Bob #Nowhere @nobody` as typed, in no project, without labels; no project or label `Nowhere`/`nobody` appears on the Projects or Labels page. |
| 3 | Quick-add `x #wsa` with the Project select set to another project. | The task is in the chosen project and its title is `x #wsa`. |
| 4 | Quick-add `Follow up #1234`. | The title stays `Follow up #1234`, in no project. |
| 5 | On a task's page add the subtask `Sub #WSA @home`. | The subtask is `Sub #WSA` (a subtask is in its parent's project) with the `home` label. |
| 6 | `POST /api/todo/tasks` `{"title": "Api #WSA @home"}` with TODO-55's JWT. | 201: `title` `Api`, `project.name` `WSA`, the `home` label. |

### TODO-70 Exports: the To-do block of App actions and the dialog

**Purpose:** To-do's **Download files** and **Export XLSX** live on the account page, next to Receipts' (issue #326); the dialog
says what would be downloaded and what it costs for the **Task created** range chosen there.
**Preconditions:** `qa.user@example.com` with a task in a project (`WSA`) that has a file attached and a comment with a
file (TODO-24 and TODO-62 make such tasks), another task with a file in no project, and one task in the Trash with a file
(never included); the export price at its default (**3 credits per file**, admin > To-do settings > **Export per file**).
**Record** `N` = the number of files on live tasks and comments (the Trash's is not counted) and the balance `B0` on
`/billing/credits/`.

| # | Step | Expected |
|---|------|----------|
| 1 | Open `/account/` and scroll to **Apps** > **App actions**. | There are two blocks: **Receipts** (with **Receipt date**) and **To-do** (checkbox icon): "Download your task files as zip files, or your tasks as a spreadsheet.", a **Task created** select (All, Last 15 days, Last 30 days, This month, This quarter, This year, Custom; no date fields until Custom), the buttons **Download files** (zip icon) and **Export XLSX** (spreadsheet icon) and a **Your exports** link to `/todo/exports/`. Choosing Custom in one block does not change the other. |
| 2 | In the To-do block click **Download files**. | A dialog "Download files" opens with focus on a button: "**N files** (size) in **1 zip file** of about 100.0 MB each. Each zip opens on its own, and the first one also holds `tasks.xlsx`, a spreadsheet of the tasks and their comments with the files listed against them.", "All your tasks. To download only some, choose a date range first. Files of tasks in the Trash and of deleted comments are not included.", "This costs **3N credits** (3 per file). Your balance is `B0`. You are charged now; if we can't make the files, you get the credits back." and "... You can download them for 30 days, then they are deleted."; **Cancel** and **Download for 3N credits**. There is no folder-layout choice. Nothing was charged yet. |
| 3 | Press Escape; open it again and click **Cancel**; open it and click the backdrop. | The dialog closes each time and focus returns to the button. Balance still `B0`. Receipts' dialog (`#export-modal`) is not affected. |
| 4 | Choose **This month**, open the dialog. | It counts only files of tasks **created** this month (not when the file was attached), says "Only tasks created in this range: Task created: <first> to <last>." and the price follows. Choose **Custom**, enter a from and a to date, open it again: the count follows; the dates are the account's day, from midnight to midnight in the account's time zone. |
| 5 | Choose a custom range in 2001. | "No files in this range; use Export XLSX for the task list."; the download button is disabled. |
| 6 | Open `/todo/exports/new/` directly. | You land on `/account/#apps`. |
| 7 | As `qa.admin` set **Export per file** to `5` (admin > To-do > To-do settings); as `qa.user` open the dialog. | "This costs **5N credits** (5 per file)": the price is read live. Set `0`: "This is free." and the button reads **Download files**. Set it back to `3`. |
| 8 | As a user with fewer credits than `3N` open the dialog. | "Your balance is ..." and, in the message line, a **Top up your credits** link to `/billing/credits/`. |

### TODO-71 Exports: confirm, download the zip and open the workbook

**Purpose:** confirming charges once, builds the zip, and the export's page offers it; the zip has the files in
`<project>/<number> - <title>/` folders and `tasks.xlsx` (issue #326).
**Preconditions:** TODO-70; `qa.user@example.com` with balance `B0`; no other export. The server runs tasks inline, so the
export is ready when its page opens.

| # | Step | Expected |
|---|------|----------|
| 1 | Open the dialog (**All**) and click **Download for 3N credits**. | A spinner ("Starting..."), then `/todo/exports/<id>/` opens with the flash "We're preparing your zip files. We'll tell you here and by email when they are ready." |
| 2 | Look at the page. | Heading **Export**; a green **Ready** pill, "N files, <size>, in 1 zip file . asked for <date, time>"; "Available to download until **<date in 30 days>**, then it is deleted."; one row `task-files-<YYYY-MM-DD>.zip` (the date is the day the export was asked for **in the account's time zone**: set the account to a zone behind UTC, such as Pacific, and ask for it in the evening there, and it is still that day, not the UTC one) with "N files, with tasks.xlsx" and a **Download** button; "Charged 3N credits."; **Delete**. The sidebar of To-do is still there, **Settings** highlighted. |
| 3 | `/billing/credits/`. | Balance `B0 - 3N`; the newest row is a Spend "To-do export: N files" for 3N, source To-do. |
| 4 | Click **Download**, open the zip. | `WSA/<number> - <title>/<file>` for the project task's own files, `WSA/<number> - <title>/comments/<file>` for its comment's, `No project/<number> - <title>/<file>` for the other task, and `tasks.xlsx` at the root. The task in the Trash and its file are absent. Every file's bytes equal the attachment's. |
| 5 | Open `tasks.xlsx`. | Two sheets, **Tasks** and **Comments**, header row bold and frozen. **Tasks**: number, title, description, state, resolution, priority, due date, due time, project, section, labels, parent, created, closed, comments, files -- one row for every live task created in the range, **including ones with no file, closed ones and subtasks**, not the trashed one; the dates are real dates in the account's time zone; **Files** has one line per file, its path in the zip. **Comments**: task number, task title, created, edited, comment, files; no deleted comment. |
| 6 | Add a task titled `=1+1` with a comment `@SUM(1,1)`, export again (delete the first export first) and open the workbook. | The two cells show the text exactly as typed (`=1+1`, `@SUM(1,1)`), **no visible apostrophe**: they are text cells with the quote-prefix style (select one: the formula bar shows the text, and a spreadsheet that edits it keeps it text), nothing is a formula. |
| 7 | Open the bell, then `/todo/exports/`. | "Your to-do export is ready": "N files in 1 zip file. Available until <date>." opening the export's page. The list shows it with its date, "N files . size . 1 zip file . until <date>", a **Ready** pill and **Open**. |
| 8 | Delete the export on its page (a confirmation first). | "The export was deleted."; it is gone from the list and its page is a 404; no refund. |
| 9 | (Shell, before the worker builds: use a stopped worker, or `TodoSettings.objects.update(export_part_bytes=...)` and build by hand) Create an export, then move one of its tasks to the Trash and delete the comment that has a file, then let part 1 build and open `tasks.xlsx`. | The zips still hold both files, and the workbook still has the trashed task's row and the deleted comment's row, each with its file path in **Files**; a comment written after the export was asked for is not listed. No file of the zips is missing from the workbook. If a task or comment row was deleted for good, a last sheet **Files not listed above** lists its files by id. |

### TODO-72 Exports: Export XLSX

**Purpose:** the quick download is the same workbook on its own, free (issue #326).
**Preconditions:** TODO-70; balance `B0`.

| # | Step | Expected |
|---|------|----------|
| 1 | On `/account/`, To-do block, **All**, click **Export XLSX**. | `tasks-<today>.xlsx` downloads and the page stays; the balance is still `B0` and `/todo/exports/` has no new export. |
| 2 | Open it. | The same two sheets as TODO-71 step 5, but **Files** holds file names (`report.pdf`), not zip paths. |
| 3 | Choose **Last 15 days** and export again; then a Custom range in 2001. | Only tasks created in the range; for 2001 just the header rows. |
| 4 | Pause the storage (TODO-31's shell step) and export again. | It still works (the workbook holds no files). Unpause afterwards. |
| 5 | Open `/todo/export.xlsx` signed out. | The sign-in page. |

### TODO-73 Exports: several zip files, a file that is gone, a failed build, paused storage and other people's exports -- shell steps

**Purpose:** the rules around an export's life (issue #326; the engine is shared with Receipts' RCPT-66 to RCPT-70).
**Preconditions:** `qa.user@example.com` with at least four files on tasks; balance noted. Shell steps need the repo's
shell (`python tests_e2e/ai/manage.py shell -c "..."`); without one mark them **BLOCKED (needs-shell)**.

| # | Step | Expected |
|---|------|----------|
| 1 | (Shell) `from apps.todo.models import TodoSettings; TodoSettings.objects.update(export_part_bytes=1500)`, open the dialog. | "N files (size) in **P zip files** of about 1.5 KB each", P at least 2. Confirm: the page lists `task-files-<date>-part-01-of-0P.zip` ... and only the first says "with tasks.xlsx". Each opens on its own; part 1's workbook lists every file with ` (part N)` after its path. Put the part size back (`100*1024*1024`). |
| 2 | (Shell) delete one attachment's object (`get_storage().delete_object(attachment_key(user.pk, attachment.pk))`), then export. | **Ready**, "1 file was no longer there and left out; 3 credits refunded.", "Charged 3N credits, 3 refunded."; the zip and the workbook do not have that file; `/billing/credits/` has a Refund "To-do export: 1 file(s) no longer there". |
| 3 | (Shell) make the build fail three times, as RCPT-69 does but with `from apps.todo.services import exports as e`, `from apps.todo.models import TodoExport` and `engine.write_part` (from `apps.core.services.exports`) replaced by a function `boom(kind, export, part)` that raises, then `e.create_export(user, None)` and three `e.build_part.call(str(ex.pk), 1)` calls (clearing `lease_until` before each). | The export is **Failed**: "We couldn't prepare the zip files. The 3N credits you paid were refunded." A Refund "To-do export could not be prepared"; the bell says it could not be prepared; **no email**. |
| 4 | (Shell) start an export without queueing its build (as RCPT-70 step 1), open the dialog and confirm another. | The page shows **Preparing**; the second is refused with "An export is already being prepared. Wait for it to finish first." |
| 5 | Pause storage (TODO-31's shell step) and open the dialog; try to download a ready export's zip. | The dialog says "Storage is paused, so files can't be downloaded until you add credits." with a Top up link and a disabled button; the download redirects back to the export's page with "Storage is paused: top up your credits to upload or download files." Unpause afterwards. |
| 6 | As another user open `/todo/exports/<id>/` and its `/parts/1/download/`. | A 404 page for each; the other user's `/todo/exports/` does not list it. |
| 7 | (Shell) set an export's `expires_at` in the past and run `from apps.todo import jobs; jobs.purge_exports()`. | The export reads **Expired** ("These zip files were deleted <date>..."), its download button is gone and its objects are deleted. |

### TODO-74 Exports through the API: quote, create, poll, other users

**Purpose:** `/api/todo/exports` does what the dialog does, with the same costs, refusals and ownership (issue #326, PR 2).
**Preconditions:** TODO-71 done and its export deleted (step 8); `qa.user@example.com` (`F`) with `N` files on live tasks and
comments and balance `B0`, the price at `3`; `BASE=http://localhost:8765`; a bearer token `T` for `F`
(`curl -s -X POST $BASE/api/auth/login -H 'Content-Type: application/json' -d '{"email":"<F>","password":"<P>"}'`); another
user `G` with a token `TG`. The server runs tasks inline, so an export is `ready` when its `POST` answers.

| # | Action | Expected result |
|---|---|---|
| 1 | `curl -s -X POST $BASE/api/todo/exports/quote -H "Authorization: Bearer $T" -H 'Content-Type: application/json' -d '{}'`. | 200 `{"file_count": N, "total_bytes": ..., "part_count": 1, "price_per_file": 3, "cost": 3N, "balance": B0, "affordable": true, "frozen": false, "retention_days": 30, "part_bytes": ...}`. Nothing is charged. With `{"date_range":"this_month"}` or `{"date_from":"2026-01-01","date_to":"2026-12-31"}` the count follows the dialog's **Task created** range; with `{"date_range":"custom","date_from":"2001-01-01","date_to":"2001-12-31"}` it is 0. |
| 2 | The same endpoint with `{"date_range":"next_decade"}`, `{"date_from":"soon"}`, `{"date_from":"20260101"}`, `{"date_from":"2026-W01-1"}`, `{"date_range":"this_month","date_from":"2026-01-01"}`, `{"date_from":"2026-02-01","date_to":"2026-01-01"}` and `{"expected_cost":1}`. | 400 for the first six (`date_range must be one of: any, last_15_days, ...`, `date_from must be a date like 2026-10-09.` for the three malformed ones (only `YYYY-MM-DD` is read: the compact and ISO-week forms are refused too), `date_from and date_to go with date_range=custom, not with this_month.`, `date_from must not be after date_to.`), 422 for the unknown key; nothing is charged. |
| 3 | `POST /api/todo/exports` with `{"expected_cost": 1}`. | **409** `{"detail": "The cost changed: it is now 3N credits. Send expected_cost=3N to confirm it."}`; no export, nothing charged. |
| 4 | `POST /api/todo/exports` with `{"expected_cost": <3N>}`. | **201**: `status` (`ready` here), `file_count` N, `charged_credits` 3N, `refunded_credits` 0, `parts` with one entry `{number: 1, filename: "task-files-<date>.zip", size_bytes, file_count: N, built: true}`, `expires_at` in 30 days, `filters` `{summary: [], params: {}}`, and no `layout`. Balance `B0 - 3N`. **Record** the id as `AX`. |
| 5 | `GET /api/todo/exports` and `GET /api/todo/exports/<AX>`. | The list is `{count, limit, offset, results}`, newest first, with `AX`; the single answer is the same object. As `G` (`TG`): the list does not have `AX` and `GET /exports/<AX>`, `.../parts/1/url` and `DELETE /exports/<AX>` are all **404**; a malformed id is 422. |
| 6 | `POST /api/todo/exports` with `{"date_from":"2001-01-01","date_to":"2001-12-31"}`. | **400** `No files in this range; use Export XLSX for the task list.`; nothing is charged. |
| 7 | (Shell step) start one that stays "preparing" (TODO-73 step 4), then `POST /api/todo/exports` again and `DELETE /api/todo/exports/<that id>`. | The `POST`: **409** `An export is already being prepared. Wait for it to finish first.`; the `DELETE`: **409** `This export is still being prepared.`. `GET` on it shows `status: building` and `parts[0].built: false`. Finish it by building it by hand, as RCPT-70 step 4 does but with `from apps.todo.services import exports as e`. |
| 8 | Pause storage (TODO-31's shell step) and `POST /api/todo/exports`; then unpause. Spend the balance below 3N (or raise the price above it) and `POST` again. | Frozen: **402** `Storage is paused: top up your credits to upload or download files.`; short of credits: **402** `Insufficient credits`; no export is created and nothing is charged. |

### TODO-75 Exports through the API: a zip's URL, delete and the quick workbook

**Purpose:** a part's URL is short-lived and never the key, deleting removes the files, and `GET /api/todo/export.xlsx` is the free quick export.
**Preconditions:** TODO-74 through step 4 (`AX` ready, tokens `T` and `TG`).

| # | Action | Expected result |
|---|---|---|
| 1 | `GET /api/todo/exports/<AX>/parts/1/url`; then `curl -s -o part1.zip "<url>"` (no `Authorization` header); then `.../parts/2/url`. | 200 `{"url": "<storage URL>", "filename": "task-files-<date>.zip", "size_bytes": ..., "expires_in": 900}` (no object key in any field); the zip downloads, is `size_bytes` long and opens as in TODO-71 step 4; part 2: **404** `There is no such file in this export.` As `G`: **404**. |
| 2 | `curl -s -o tasks.xlsx "$BASE/api/todo/export.xlsx" -H "Authorization: Bearer $T" -D -`. | 200, `Content-Disposition: attachment; filename="tasks-<today>.xlsx"`, `Cache-Control: private, no-store`; the workbook opens as in TODO-72 step 2 (file names, not paths). The balance is unchanged and no export is created. |
| 3 | The same with `?date_range=last_15_days`, `?date_from=2001-01-01&date_to=2001-12-31` and `?date_range=bogus`. | The first two narrow the Tasks sheet like the website's range (the second is just the header row); the last is a **400**. Without a token: **401**. |
| 4 | `DELETE /api/todo/exports/<AX>`, then `GET` it and `DELETE` it again. | 204 (the zip's S3 object is gone, nothing refunded); then **404** twice; it is no longer in `GET /api/todo/exports`. |

### TODO-76 Exports through the CLI: `inv todo export-files`

**Purpose:** the command line asks before it spends, waits, downloads safely and can finish an interrupted run (issue #326, PR 2).
**Preconditions:** a shell in the repo root; `TODO_PASSWORD='QaE2e-Passw0rd!'` exported; `API_BASE_URL=http://localhost:8765`;
`inv todo <command> local ...` with `local` the environment; `F` as in TODO-74.

| # | Action | Expected result |
|---|---|---|
| 1 | `inv todo login local <F>`, then `inv todo export-files local --out ./zips` and answer `n`. | The quote lines: `N files (<size>) in 1 zip file of about 100.0 MB each, with a tasks.xlsx of the tasks and comments.` and `Cost: 3N credits (3 per file). Your balance is B0. They stay available for 30 days.`; the question `This costs 3N credits. Continue? [y/N]`; `n` exits 1 `Cancelled; nothing was charged.`; no export, no `./zips`, balance unchanged. |
| 2 | Run it again and answer `y`. | `Charged 3N credits.`, `Export <id> started.`, `Preparing your zip files (Ctrl-C stops waiting...)...`; the zip is downloaded to `./zips/task-files-<date>.zip` (no `.task-files-...part` left); `Downloaded 1 zip file to ./zips.` The balance fell by 3N once. The zip opens as in TODO-71 step 4. |
| 3 | `inv todo export-files local --out ./zips --yes` (the file from step 2 is still there). | The folder already holds `task-files-<date>.zip`: exit 1 `... Use an empty folder (--out), or --force ... Nothing was charged.`; no export is made. With `--force` it is charged, prepared and replaces the file. |
| 4 | `inv todo export-files local --out ./z3 --range this-year --yes`, then with `--from 2001-01-01 --to 2001-12-31`, then with `--range this-month --from 2026-01-01` and `--range bogus`. | The first charges for the files of tasks created this year and downloads; the 2001 range: exit 1 `There are no files to download in this range. Use `todo export-xlsx local --out tasks.xlsx` for the task list.`; the last two exit 1 before any request (`--from and --to go with --range custom, not with another range.`, `Choose --range any, last-15-days, ...`). |
| 5 | Set **Export per file** to `0` (admin) and run `inv todo export-files local --out ./z4`. | No question (`This costs...` is not asked); the export is created with `expected_cost` 0 and downloaded; nothing is charged. Set it back to `3`. |
| 6 | (Shell step) start one that stays "preparing" (TODO-73 step 4), then `inv todo export-download local <id> --out ./z2` and press Ctrl-C after a few seconds. | `Preparing your zip files...`, `Written so far: 0 of 1 zip files.`; Ctrl-C exits 130 with `Stopped waiting. The export is still being prepared. Fetch it later with: todo export-download local <id> --out ./z2`. Then build it by hand (as TODO-74 step 7 says) and run that command: the zip is downloaded and no credits are charged. Running it a third time says `already downloaded, skipped`. |

### TODO-77 Exports through the CLI: `exports`, `export-get`, `export-delete` and `export-xlsx`

**Purpose:** the companions list, inspect and delete exports, and `export-xlsx` writes the free workbook safely.
**Preconditions:** TODO-76; at least one ready export `<id>`.

| # | Action | Expected result |
|---|---|---|
| 1 | `inv todo exports local`, then `inv todo export-get local <id>`. | A table (id, created, status, files, charged, expires) and, for `export-get`, `Status: ready`, `Selection: every task` or `Task created: ...`, the size, `Charged: 3N credits` and the table of zip files. |
| 2 | `inv todo export-delete local <id>` answering `n` then `y`; then `export-delete` on the same id again, and on one that is still being prepared. | `n` exits 1 `Cancelled.`; `y` prints `Deleted.`; again: `404: Not Found` (exit 1); the preparing one: `409: This export is still being prepared.` `--yes` skips the question. |
| 3 | `inv todo export-xlsx local --out tasks.xlsx`, then again, then again with `--force`. | `Wrote tasks.xlsx (<n> bytes).` and the workbook opens as in TODO-72 step 2; the second exits 1 `tasks.xlsx already exists. Use --force to replace it.` **before** any request (the website's budget is untouched); `--force` replaces it. No credits are charged and no `.tasks.xlsx.part` is left behind. |
| 4 | `inv todo export-xlsx local --out ./exports --range last-15-days` (an existing folder), then `--from 2001-01-01 --to 2001-12-31 --out old.xlsx`, then `--out ./nope/t.xlsx`. | The first writes `./exports/tasks-<today>.xlsx`; the second a workbook with only the header rows; the last exits 1 `Not a folder: nope` before any request. |

### TODO-78 The list To-do opens on

**Purpose:** the user chooses whether To-do opens on Today, Upcoming or All; the other lists stay one click away.
**Preconditions:** logged in as `qa.user@example.com`; Settings shows "Open To-do on: Today".

| # | Action | Expected result |
|---|---|---|
| 1 | Open **Settings**. | A "Start page" section first, with the select "Open To-do on" (choices Today, Upcoming, All; "Today" selected) and the note "The list you see whenever you open To-do, from the menu, the home page or a bookmark. The others stay one click away in the sidebar." |
| 2 | Choose **Upcoming** and **Save**. | "Saved." in green; a reload still shows "Upcoming". |
| 3 | Click **To-do** in the top navigation, then go to `/` and click the To-do card. | Both land on `/todo/upcoming/` (heading "Upcoming", the Upcoming entry highlighted in the sidebar); the To-do header link is marked as the current product. |
| 4 | Click **Today** in the sidebar. | `/todo/today/` opens with heading "Today", whatever the setting. |
| 5 | Back in Settings choose **All**, Save, and open `/todo/?sort=priority` in the address bar. | Redirected to `/todo/all/?sort=priority`: the All list sorted by priority. |
| 6 | (Console) `POST /todo/settings/` with `default_due_time=09:00&default_view=trash`. | `422` and "Open To-do on: Choose Today, Upcoming or All."; the setting stays "All". |
| 7 | (Shell) `inv todo settings local --default-view today`, then `inv todo settings local`. | `Saved.` and a table whose first line is `Open To-do on  Today`; `--default-view closed` exits 2 (`use today, upcoming or all.`) before any request. |
| 8 | Click **To-do** in the top navigation. | Lands on `/todo/today/` again. |

### TODO-79 Renaming attachments: a task's file and a comment's files

**Purpose:** a file's name can be changed after it is attached (a pasted image is named after the time); the extension is kept.
**Preconditions:** an open task with an attached image pasted from the clipboard (TODO-62), named like `2026-11-21-10-45-30.webp`, and a comment with one file.

| # | Action | Expected result |
|---|---|---|
| 1 | In **Attachments**, click **Rename** on the pasted image's row. | The name becomes a box holding `2026-11-21-10-45-30` (selected, focused) with `.webp` beside it, a check (Save) and a cross (Cancel); Download, Open, Rename and Remove are hidden meanwhile. |
| 2 | Press Escape. | The row shows the old name again, unchanged. |
| 3 | Rename again, clear the box, type `Whiteboard after the meeting` and press Enter. | The row reads `Whiteboard after the meeting.webp` and the focus is on its **Rename**; Download saves it under that name; **History** shows "File renamed from 2026-11-21-10-45-30.webp to Whiteboard after the meeting.webp". |
| 4 | Rename, type `Plan.webp` and save; then rename, type `a/b` and save. | `Plan.webp` (not `Plan.webp.webp`); then `a_b.webp`. |
| 5 | Rename, empty the box (spaces only) and save. | Nothing changes; under the list in red: `File name: Give the file a name.` A later successful rename clears it. |
| 6 | Move the task to the Trash and open it. | The rows have no Rename (Download and Remove stay). Restore it. |
| 7 | Edit the comment that has a file. | Each file of the comment shows its name in a box (without the extension, which is shown beside it) next to its Remove box. Change it to `Signed copy` and **Save**. The comment shows `Signed copy.<ext>`; the comment is not marked "(edited)" when its text did not change. |
| 8 | Add a comment and paste an image into its box. | The finished file appears as a chip whose name is an editable box (`2026-...` without `.webp`); type `Sketch` and post the comment: its file is `Sketch.webp`, and **History** has one entry, "File attached to a comment: Sketch.webp" (no rename entry). Emptying a chip's box to spaces and posting refuses with `File name: Give 2026-....webp a name.` under that box. |
| 9 | `inv todo get local <n>` to read an attachment id, then `inv todo rename-file local <id> Board photo`. | `Renamed to Board photo.webp.`; the task page lists the new name after a reload. |

### TODO-80 Thumbnails of attached images

**Purpose:** an attached image shows a small preview under its row, on the task and under a comment; only a file whose
bytes are an image gets one; nothing shows while storage is paused or for someone else's file.
**Preconditions:** TODO-28 and TODO-30 done as `T2` (the task `T2_TASK` has `photo.png`, `scan.pdf`, `notes.txt` and a comment
with a `photo.png` file); paste the file helper (Test data > Files).

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/todo/<T2_TASK>/` and look at the Attachments list. | Under the `photo.png` row (name, size, **Download**, **Open**, **Remove**) a small preview of the light-gray image, about 5 rem high, with a thin border. `scan.pdf` and `notes.txt` have **no** preview, and neither has `fake.png` if it is still there (its bytes are not an image, whatever its name). An image over 10 MiB would have none either (not tried here: unit-tested). |
| 2 | Scroll to the comment with `photo.png`. | The same small preview under the file's row. In the network log each preview is a `GET /todo/attachments/<id>/thumbnail/` answered 302 to `localhost:4566` with `disposition=inline`, and the image loads (no broken-image icon). |
| 3 | Click the preview (plain click). Press Escape. Click it again and use **Close**. Then Ctrl/Cmd-click it. Then click the row's **Open**. Finally Tab through the row's controls. | A plain click shows the full image in a popup over the **same page** (no new tab, the URL unchanged), with **Open in new tab** and **Close**; focus is on Close. Escape, **Close** and a click on the dark backdrop all close it, and focus goes back to the preview. A Ctrl/Cmd-click skips the popup and opens the image in a new tab, and **Open** in the row still opens it in a new tab. The preview is **not** a tab stop (Tab goes Download, Open, Rename, Remove, then on) and is hidden from assistive technology (`aria-hidden`, empty `alt`): **Open** is the keyboard and screen-reader path to the same image. |
| 4 | Reload the page twice quickly, then `todoPick` another PNG into the drop zone. | The list refreshes by itself when the file lands and the new file has its preview too. No error text or message appears anywhere. |
| 5 | Switch to dark mode and to a phone width (375 px). | The preview's border and background follow the theme and it never makes the row wider than the screen (it sits on its own line below the name and links). |
| 6 | (Shell step) freeze the account's storage: `tests_e2e/ai/manage.py shell -c "from django.utils import timezone; from apps.todo.models import TodoAccount; TodoAccount.objects.update(frozen_at=timezone.now())"`, then reload. | The "Storage is paused" banner shows and **no** file has a preview. Open `/todo/attachments/<id of photo.png>/thumbnail/` directly: a plain 404 page and, after going to the task page, **no** red "Storage is paused" flash message came from it. Clear `frozen_at` again. |
| 7 | Sign in as `qa.broke@example.com` (another context) and open `/todo/attachments/<id of photo.png>/thumbnail/`. | A 404 page: another user's file never gets a preview. A request for `scan.pdf`'s or `notes.txt`'s `.../thumbnail/` as `T2` is a 404 too. |

### TODO-81 Checklists render as boxes everywhere (also without a `- `)

**Purpose:** `[x]` / `[ ]` lines become checkboxes in a description, a comment, and the same way in Notes and a transfer message.
**Preconditions:** a task `T3` signed in as the usual user.

| # | Action | Expected result |
|---|---|---|
| 1 | Edit `T3`'s description to `Check:` + blank line + `[x] Power`, `[ ] Car insurance`, `[ ] Renters insurance` (three lines, no `- `), save. | The description shows three real checkboxes (the first ticked) with no bullet, the box aligned where a bullet would be and a small gap before the text; no literal `[x]` brackets. |
| 2 | Tick the second box. Reopen the editor. | The source now reads `[x] Car insurance` and the line stays without `- `. |
| 3 | Switch to dark mode. | The boxes are dark (greyed when disabled, as in a comment or shared note; the accent colour shows on an editable description); the same boxes look identical in a comment with `- [ ] a`, in a note (Notes) and in a file transfer message preview. |

### TODO-82 Titles are Markdown (issue #402)

**Purpose:** bold, italic, `code` and links in a task's title are formatted wherever a page shows the title;
where only plain text can go (dialogs, notices, emails) the title is written without the marks. The edit box
keeps the source.
**Preconditions:** signed in as the usual user, on All tasks. Write down the numbers of the tasks you add.

| # | Action | Expected result |
|---|---|---|
| 1 | Quick-add ``Set up `ntfy` on the **server** with *care*``. | The row reads "Set up ntfy on the server with care": `ntfy` in the monospace font on a grey chip, "server" bold, "care" italic; no backticks or asterisks. |
| 2 | Click on the word `ntfy` in the row. | The task opens. The heading is formatted the same way; the browser tab reads "Set up ntfy on the server with care - To-do - ZipTrigo". |
| 3 | Press the pencil next to the heading. | The box holds the source, backticks and asterisks included. Change `ntfy` to `gotify` and save: the heading and the tab title show `gotify`, formatted. |
| 4 | Add a subtask ``Read [the docs](https://example.com/docs) at https://example.com/a``. | Its row under Subtasks reads "Read the docs at https://example.com/a" as plain text inside the row's own link: clicking "the docs" opens the subtask, not example.com. "in Set up gotify ..." on its row in All tasks is formatted too. |
| 5 | Open the subtask. | In the heading "the docs" and the URL are underlined links that open in a new tab. "Subtask of ..." above it shows the parent's title formatted. |
| 6 | Quick-add, one at a time: `1. Buy milk`, `# ideas`, `- call Bob`, `> quoted`, `---`, `[ ] pack`. | Each title shows exactly as typed, in its row and on its page: no list, heading, quote, line or checkbox. |
| 7 | Quick-add `<script>alert(1)</script> [bad](javascript:alert(1))`. | The tags show as text and "bad" is plain text, in the row and the heading. No alert, no console error. |
| 8 | On the first task's page add the subtask as a blocker of it (**Add a blocker**, its number). | "Blocked by" lists `#<n> Read the docs at https://example.com/a`; the Blocked chip's tooltip and the dialog that **Complete** opens name it without any Markdown marks. Press Escape. |
| 9 | Search for `gotify`. | The task is found; its title in the results is formatted (the snippet under it stays plain). |
| 10 | Complete the `1. Buy milk` task and open **Closed**; then move the first task to the Trash and open **Trash**. | Both rows are struck through, formatted code included. The **Delete forever** question names the task without Markdown marks. Restore it. |
| 11 | Switch to dark mode, then turn **High contrast** on in the account's Appearance. | The code chips stay readable on the cards in every combination. At a phone width a long title is still cut with "…" on one line. |
| 12 | Complete the subtask that blocks the first task (step 8), then open the bell. | The notice reads `#<n> Set up gotify on the server with care is no longer blocked`: no backticks or asterisks. (Reminder notices and emails: NOTIF-15, MAIL-22.) |

### TODO-83 Shrink images: the setting and the box of each upload area

**Purpose:** "Shrink new images" (on by default) presets the "Shrink images" box of the task's drop zone and of every comment form; the
settings page says how long originals are kept (the site's setting, issue #403). **Note:** this server starts every account with the
setting **off** (so the other cases check what they uploaded); the case turns it on.
**Preconditions:** TODO-27 done, signed in as `T2` on `/todo/<T2_TASK>/`; paste the file helpers (Test data > Files).

| # | Action | Expected result |
|---|---|---|
| 1 | Look at the Attachments drop zone and at the comment form's file control. | Under **Add files** a box **Shrink images (free)** (unticked on this server) with "Photos and screenshots are saved as smaller WebP pictures, 2000 pixels at most. The original is kept for a while: you can download it or undo."; the comment form has **Shrink images** (unticked) with "(free: smaller WebP pictures; the original is kept for a while)". Both are reachable with Tab and have a visible focus ring. |
| 2 | Open **Settings**, section **Images**. | A checkbox **Shrink new images (free)** (unticked) with the help "A new photo or screenshot, attached to a task or a comment or sent by email, is saved as a smaller WebP picture, at most 2000 pixels on its long side. Its camera and location data are not copied. ... The original is kept for 30 days so you can download it or undo, and is billed as storage until then. Images you already have are not changed." and a line "Originals of shrunk images are kept for 30 days, then deleted." |
| 3 | Tick the box. | The section is replaced in place and a green "Saved" shows; no page reload. In the network log one `POST /todo/settings/shrink/` (200). Reload: still ticked. |
| 4 | Go back to `/todo/<T2_TASK>/`. | Both boxes (the drop zone's and the comment form's) are now ticked. |
| 5 | Settings again; untick the box and, in the network log, watch the request. | Saved; the task page's boxes are unticked again. (With JavaScript off a **Save** button appears and the same happens through a redirect.) |
| 6 | In the page's console post the form without its marker: `fetch('/todo/settings/shrink/', { method: 'POST', headers: { 'X-CSRFToken': document.cookie.match(/csrftoken=([^;]+)/)[1], 'HX-Request': 'true' }, body: new URLSearchParams({ shrink_new_images: '1' }) }).then((r) => r.status)`. | `422`, and the setting is unchanged (a request that does not say it is the form is refused with "Nothing to save."). |
| 7 | Open the Costs page (`/billing/costs/`). | The To-do section has the line **Shrink images to save storage**, Free, noting the original is billed as storage while it is kept. |

### TODO-84 A big image is shrunk, its original downloaded, the shrink undone and redone

**Purpose:** an image uploaded with the box ticked comes back as a smaller WebP with a line saying so; the original is kept and can be
downloaded; Undo restores it; Shrink shrinks it again by hand.
**Preconditions:** TODO-83 step 4 (the setting is on, the boxes ticked), on `/todo/<T2_TASK>/` as `T2`; the helpers pasted.

| # | Action | Expected result |
|---|---|---|
| 1 | `todoPickBig('whiteboard.png')`. | A progress row, then the list shows **`whiteboard.webp`** (not `.png`), a size well under the original's, and under the row the line "**Shrunk from 2.x MB to ... KB. The original is kept until <date 30 days ahead>.**" with **Download original** and **Undo shrink**. It may show "Shrinking this image..." for a moment first: the row then replaces itself by itself (a `GET /todo/attachments/<id>/row/?polls=1` about every 3 s, then stops). The page did not reload. |
| 2 | Look at the preview under the row. | A thumbnail of the noise image loads (a WebP now: no broken-image icon); a plain click opens the popup as in TODO-80. **Open** shows the WebP in a new tab. |
| 3 | **Download** the file, then **Download original**. | The first is `whiteboard.webp` (a WebP file, `RIFF....WEBP`); the second is `whiteboard.png`, the full PNG, 2400 x 300, several times larger. |
| 4 | Settings: the Files line. | The stored size is the **sum of both files** (the shrunk copy and the original are billed while the original is kept). |
| 5 | Press **Rename** on the row, type `Board`, save. | The row reads `Board.webp` (the extension stays); the line still says shrunk; **Download original** is now named `Board.png`. |
| 6 | Press **Undo shrink**. | The list is replaced: the row reads **`Board.png`** with the original size, the line "Shrunk from" is gone and only a **Shrink** button remains ("Free. A smaller WebP picture; the original is kept for a while so you can undo it."); the thumbnail is the PNG. The Files size drops back to the original's alone. |
| 7 | Press **Shrink**. | The row is shrunk again like step 1 (a new `.webp` object each time, the old shrunk file gone). Open the History: **no** entry for the shrink or the undo (only "Attached Board.png"/the rename, as in TODO-79). |
| 8 | Press **Remove** on the row and confirm; then (shell step) list the bucket: `tests_e2e/ai/manage.py shell -c "from apps.todo.services.storage import get_storage; print(get_storage().list_keys('todo/users/'))"`. | The row goes and **no** object of that file remains (neither the WebP nor the original); the stored size returns to what it was before step 1. |

### TODO-85 Images that are left as they are

**Purpose:** an unticked box, a small image, a file that is not an image, and one the engine can't shrink are left alone, and say why.
**Preconditions:** TODO-84 done; on `/todo/<T2_TASK>/`.

| # | Action | Expected result |
|---|---|---|
| 1 | Untick **Shrink images**, then `todoPickBig('plain.png')`. | The row stays **`plain.png`**, with no "Shrunk from" line but a **Shrink** button (an upload that opted out can still be shrunk by hand). |
| 2 | Tick the box again, then `todoPick([{ name: 'photo.png', type: 'image/png', base64: PNG_A }])`. | `photo.png` is small (280 bytes, 120 x 160): after a moment the line "**Already as small as it gets: the image was kept as it is.**" shows and there is **no** Shrink button; the name and size are unchanged. |
| 3 | `todoPick([{ name: 'scan.pdf', type: 'application/pdf', base64: PDF_A }, { name: 'fake.png', type: 'image/png', text: 'this is no png\n' }])`. | `scan.pdf` has no shrink line or button at all. `fake.png` (text pretending to be a PNG) is **not** queued: no line, no **Shrink** button (its bytes are not an image). |
| 4 | Press **Shrink** on `plain.png`, then, in the network log, press it again quickly on a second tab of the same page. | The first request answers the list with the row shrunk or "Shrinking this image..."; the second (a stale page) shows a red message in the attachments' message slot: "This file is already shrunk." or "This file is already being shrunk." and nothing else changes. |
| 5 | (Shell step, once) make the engine refuse a file: `tests_e2e/ai/manage.py shell -c "from apps.todo.models import Attachment; a=Attachment.objects.get(filename='photo.png'); a.shrink={'state':'refused','reason':'animated'}; a.save()"`, reload. | The row reads "**Not shrunk: it is animated. The image was kept as it is.**" and has no **Shrink** button. |
| 6 | (Shell step) set `shrink={'state':'failed'}` on `photo.png`, reload. | "**Couldn't shrink this image: it was kept as it is.**" and a **Shrink** button (it can be tried again). |
| 7 | (Shell step) set `shrink={'state':'refused','reason':'unsupported_mode'}`, reload; then `'reason':'too_complex'`, reload. | "**Not shrunk: its colour format is not supported. The image was kept as it is.**" and, for the second, "**Not shrunk: it is too large or complex to shrink. ...**" (a file over the shrink child's memory or CPU budget is refused for good). No **Shrink** button in either. |
| 8 | Upload a big image through the JWT API instead of the page: `inv todo login local qa.t2@example.com`, then `inv todo upload local <T2_TASK> big.png` (any image over 2000 px wide or over 1 MiB; the setting is on), reload the task. | The CLI line says `big.png: attached as <id> (waiting to be shrunk)`; after a moment the row is shrunk like TODO-84 step 1 (`big.webp` with the "Shrunk from" line): the API follows the account setting. The rest of this goes to TODO-89. |

### TODO-86 A pasted image follows the box of the area it is pasted into

**Purpose:** pasting uses the same box as picking, with no extra question.
**Preconditions:** TODO-84; on a task page with the drop zone and the comment form visible; the setting on.

| # | Action | Expected result |
|---|---|---|
| 1 | Untick the drop zone's **Shrink images**; `todoPasteBig('shot.png')` (anywhere outside a text box). | The pasted file is uploaded as it is: a row named like `2026-12-09-14-05-33.png` (the paste's timestamp, the original's extension) with no shrink line and a **Shrink** button. No question is asked. |
| 2 | Tick the box and paste the same image again. | The new row ends as `<timestamp>.webp` with the "Shrunk from ..." line. |
| 3 | Click in the comment form's text box and paste the image there (the form's own **Shrink images** is ticked). | The file is added to the **comment** as a chip (not to the task's list) and, once the comment is saved, shows as `<timestamp>.webp` shrunk under the comment. Untick the comment form's box first and paste again: it is saved as `.png`. |

### TODO-87 Comment files: shrunk, undone and removed with their original

**Purpose:** a comment's file is shrunk like a task's; its row has plain forms that come back to the comment.
**Preconditions:** TODO-84; on `/todo/<T2_TASK>/`, the comment form's box ticked.

| # | Action | Expected result |
|---|---|---|
| 1 | `todoPickCommentBig('comment-new', 'diagram.png')`, write `With a big picture` and **Add comment**. | The comment shows `diagram.webp` and, under the file's name, "Shrunk from ... to ...", **Download original**, **Undo shrink** and a thumbnail. (The chip before saving shows the name `diagram.png`: the shrink happens as the file finishes uploading.) |
| 2 | Press **Undo shrink**. | The page reloads at the comment (the URL ends `#comment-<id>`) with the flash "The original file is back." and the file reads `diagram.png`. |
| 3 | Press **Shrink** under it. | A flash "Shrinking the file. This takes a moment." and, after a reload, `diagram.webp` shrunk again. |
| 4 | Edit the comment, tick **Remove** on the file, save. Then run the bucket listing of TODO-84 step 8. | The file is gone from the comment and **no** object of it (shrunk or original) remains. |

### TODO-88 The kept original: how long, paused storage and what the daily job deletes

**Purpose:** originals follow the site's "Keep originals for" setting; while storage is paused Undo still works and Download original does not;
an original past its date is deleted by the daily job, and the file stays.
**Preconditions:** TODO-84 step 7 done (a shrunk file `Board.webp` with its original kept); `qa.admin@example.com` in another context.

| # | Action | Expected result |
|---|---|---|
| 1 | (Shell step) freeze storage: `tests_e2e/ai/manage.py shell -c "from django.utils import timezone; from apps.todo.models import TodoAccount; TodoAccount.objects.update(frozen_at=timezone.now())"`, reload the task. | The "Storage is paused" banner; the row has **Undo shrink** but **no** Download original (and no thumbnail). Open `/todo/attachments/<id>/download/?original=1` directly: you land back on the task with the red "Storage is paused: top up your credits to upload or download files." Press **Undo shrink**: it works. Clear `frozen_at`; press **Shrink** to get the shrunk state back. |
| 2 | As admin open `/admin/core/coresettings/` and set **Keep originals for (days)** to `10`, **Save**. | Saved, with a message saying the kept originals moved (the originals of **both** To-do and Receipts: at least 1 here). The row's line now reads "The original is kept until <date 10 days after it was shrunk>". |
| 3 | Set it to `0` without ticking **Confirm deleting originals**. | Refused with a message that counts the originals that would be deleted (including this task's). Tick the box and save: saved. The row's line still says "Shrunk from ..." but **Download original** and **Undo shrink** are gone, and `/todo/attachments/<id>/download/?original=1` goes back to the task with "The original of this file is no longer kept." (The kept original is deleted at the next daily run, step 5.) |
| 4 | Put the setting back to `30`. Shrink another image (TODO-84 step 1). On **Settings > Images** the line reads "Originals of shrunk images are kept for 30 days, then deleted." Set the setting to `0` as admin and look at the page. | The line reads, in red, "Originals of shrunk images are not kept: shrinking an image deletes its original at once, with no undo." and the help text says "The original is deleted as soon as the image is shrunk: there is no undo." Shrinking a new image with the setting at 0 leaves **no** Download original or Undo on its row at once. Put it back to `30`. |
| 5 | (Shell step) make an original due and run the daily job: `tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.todo.models import Attachment; from apps.todo import jobs; Attachment.objects.exclude(kept_file_key='').update(kept_until=timezone.now()-timedelta(minutes=1)); jobs.purge_kept_originals()"`, reload. | The shrunk file remains; its line says only "Shrunk from ..."; no Download original or Undo. The stored size on Settings fell by the original's size. `/admin/core/scheduledjob/` lists `todo.purge_kept_originals` (daily) and `todo.resume_shrinks` (every 5 minutes), each with its description. |
| 6 | (Shell step) mark a file lost: on an image set `shrink={'state':'pending','attempts':0}` and `shrink_pending_at` to an hour ago (`timezone.now()-timedelta(hours=1)`; the job only looks at that column and at files pending for over 30 minutes), then `from apps.todo import jobs; jobs.resume_shrinks()` and reload. | The image is shrunk (or says "kept as it is" if small): a shrink whose task was lost is queued again. A file marked a few minutes ago is left alone. |
| 7 | (Shell step) a file that kills the worker: on another image set `shrink={'state':'pending','attempts':2}` and `shrink_pending_at` to an hour ago, run `jobs.resume_shrinks()` and reload. | It is **not** shrunk and not decoded again: the row reads "Couldn't shrink this image: it was kept as it is." (the attempts were used up; `shrink.error` is `gave_up`) and has a **Shrink** button. Press it: the shrink runs as a fresh attempt. With `attempts` 1 instead of 2 the job queues it again (a file is tried twice before it is given up on). |

### TODO-89 Shrinking through the JWT API and the CLI

**Purpose:** the `shrink` flag of an upload, the shrink report on every attachment, `shrink` / `shrink/undo`, `url?original=true` and the settings, over
`/api/todo/...` and `inv todo ...` (issue #403).
**Preconditions:** TODO-84 done (so the setting is on); `inv todo login local qa.t2@example.com` done (`TODO_PASSWORD` or the prompt); `<T2_TASK>` the task of TODO-84; a big
image on disk: `python -c "from PIL import Image; import os; Image.frombytes('RGB', (2400, 300), os.urandom(2400 * 300 * 3)).save('big.png')"`. For the API calls use a token
(`inv todo login` stores it in `~/.todo_token.local`) with `curl -H "Authorization: Bearer $TOKEN" http://localhost:<port>/api/todo/...`.

| # | Action | Expected result |
|---|---|---|
| 1 | `inv todo settings local`, then `inv todo settings local --no-shrink-new-images`, then `GET /api/todo/settings`. | The table has **Shrink new images** `yes` and **Originals kept (days)** `30`; the change prints `Saved.` and the table says `no`; the JSON has `"shrink_new_images": false, "original_retention_days": 30`. Put it back with `--shrink-new-images`. |
| 2 | `PATCH /api/todo/settings` with `{"shrink_new_images": null}`, then `{"original_retention_days": 5}`. | The first is a 400 `shrink_new_images: Choose true or false.`; the second a 422 (the days are read-only, the site's setting); nothing changes. |
| 3 | `inv todo upload local <T2_TASK> --no-shrink big.png`, then `inv todo get local <T2_TASK>`. | The upload line has no shrink note; `get` lists `big.png` (full size) with **no** bracketed shrink note. |
| 4 | `inv todo upload local <T2_TASK> big.png` (the setting is on), wait a few seconds, `inv todo get local <T2_TASK>`. | The line says `(waiting to be shrunk)` at first; then `get` shows `big.webp  (... bytes)  [shrunk from 2.x MB to ... KB; original kept until <30 days ahead>]`. Via the API, `POST /api/todo/tasks/<n>/attachments` with `"shrink": true` and `"shrink": "maybe"` (a 422), and with `"shrink": false` for a file the account setting would shrink (it stays as uploaded). |
| 5 | `inv todo shrink local <the big.png id from step 3>`. | `big.png is being shrunk. Run \`todo get local <T2_TASK>\` in a moment...`; a moment later `get` shows it shrunk. Run the command again: exit 1 `This file is already shrunk.` (or `... already being shrunk.` straight away). `POST /api/todo/attachments/<id>/shrink` answers the attachment with `shrink.state` `pending`. |
| 6 | `mkdir orig`, then `inv todo download local <id of big.webp> --original --out ./orig`, then `--out ./orig --original` again. | The first writes `./orig/big.png` (the full PNG, 2400 x 300, several times larger than the WebP) with no `.part` file left; the second exits 1 `... already exists. Use --force to overwrite it.` `GET /api/todo/attachments/<id>/url?original=true&disposition=inline` is a 400; without `original` the URL is the WebP. |
| 7 | `inv todo shrink-undo local <id>`. | `The original is back: big.png (2.x MB).`; `get` shows `big.png` with `[shrink undone]`. Run it again: exit 1 `The original of this file is no longer kept.`; `download --original` says the same. `inv todo shrink local <id>` shrinks it again (an undone file can be shrunk by hand). |
| 8 | Freeze the storage (TODO-88 step 1) and run `shrink-undo` on a shrunk file, `download --original` on another and `GET .../url` for a file. | The undo works; the original's URL and the plain URL are a 402 `Storage is paused: top up your credits to upload or download files.`; `shrink` itself still works. Clear `frozen_at`. |
| 9 | `inv todo shrink local <the id of another user's attachment>` (log in as `T1` and use T2's id) and `POST .../shrink/undo` the same way. | Both are a 404 `Not Found`; nothing changes. |

### TODO-90 Download your data: To-do's records

**Purpose:** the account export holds every task with everything the site shows and its whole history (issue #416).
**Preconditions:** `qa.user@example.com` (or the To-do account of the earlier cases) with tasks in every state (open, in progress, on hold, blocked, closed as done and as won't do, one in the Trash), a subtask, a repeating task, labels, a project with sections, comments (one edited, one deleted), reminders, a saved filter, blockers and the address for tasks by email; a JSON and XLSX export without files (ACC-57); the snippet of ACC-61 reads an entry.

| # | Action | Expected result |
|---|---|---|
| 1 | Read `todo/tasks.json`. | One object per task by number: `id`, `number`, `title` (your Markdown as typed), `description`, `priority`, `due_date`, `due_time` (`HH:MM:SS`, your local time), `closed_at`, `state`, `resolution`, `deleted_at`, `source`, `email_from`, `email_from_authenticated`, `parent`, `labels` (names), `label_ids`, `project_id`, `project`, `section_id`, `section`, `recurrence`, `recurrence_anchor`, `blocked_by`, the four `*position` columns, `charged_credits`, `unpaid`, `created_at`, `updated_at`. |
| 2 | Check the states. | An open task has its `state` (`todo`, `in_progress`, `on_hold`, `blocked`) and `resolution: null`; a closed one has `state: null`, `closed_at` and `resolution` `done` or `wont_do`; the one in the Trash has a `deleted_at`. A subtask has its parent's **number** in `parent`; `blocked_by` lists the numbers of the tasks that block it (closed ones too). |
| 3 | The repeating task. | `recurrence` is `{"id", "rrule": "FREQ=MONTHLY;BYMONTHDAY=1", "mode": "fixed", "anchor_date", "anchor_day", "ended_at", "occurrences_created"}`; every occurrence has it. |
| 4 | Read `todo/comments.json`. | Each comment: `task` (number), `body`, `created_at`, `edited_at`, `deleted_at`, `revision_count`, **`revisions`** (`[{"body", "replaced_at"}]`, oldest first: the text before each edit) and `attachment_ids`. The deleted comment is there, with its text and `deleted_at`. |
| 5 | Read `todo/activity.json`, `todo/reminders.json`, `todo/reminder_history.json`, `todo/references.json`. | The activity log of every task (`task`, `kind`, `data`, `automatic`, `channel`, `created_at`), the reminders (`minutes_before`, `channel`, `fire_at`, `sent_at`, `snoozed_until`, `skipped`), each delivered reminder (`task`, `task_title`, `channel`, `note`, `sent_at`; no push id) and the `#1234` mentions (`from_task`, `to_task`, `comment_id`). |
| 6 | Read `todo/labels.json`, `todo/projects.json`, `todo/saved_filters.json`, `todo/settings.json`, `todo/inbound_emails.json`, `todo/exports.json`. | Labels with `color`/`description`; projects with `sections`; saved filters with `params` (`include_closed`, not the stored `include_completed`); **one** settings object (`default_due_time`, `default_reminder_*`, `snooze_minutes`, `muted_overdue`, `default_view`, `shrink_new_images`, `inbox_address` equal to the Settings page's address, `sender_allowlist`, `storage_paused`); emails with the task each made; past exports (no zips). |
| 7 | Search the To-do folder for `description_text`, `title_text`, `file_key`, `users/`, `todo/inbound`, `push`, `sha256`. | None. |
| 8 | Open `todo/todo.xlsx`. | A sheet per file (`tasks`, `comments`, `attachments`, `labels`, `projects`, `reminders`, `reminder_history`, `activity`, `references`, `saved_filters`, `settings`, `inbound_emails`, `exports`); nested values (`recurrence`, `revisions`, `data`) as JSON text. |
| 9 | As `qa.broke` (no To-do account), read `todo/tasks.json` and `todo/settings.json`. | `[]` and `null`; no To-do account was created. |

### TODO-91 Download your data: To-do's files

**Purpose:** attachments (a task's and a comment's, the Trash's) are files at the price per file, with the original of a shrunk image as a second kind (issue #416).
**Preconditions:** TODO-90's account with attachments: on a task, on a comment, on a task in the Trash and a shrunk image whose original is kept (TODO-83); `N` of them uploaded (a draft in an unsaved comment form and an unfinished upload do not count); a balance of at least 100 credits.

| # | Action | Expected result |
|---|---|---|
| 1 | Open the dialog, tick the files, leave only To-do ticked. | To-do's line: `N files (size), 3N credits (3 each)` (**Export per file** in `/admin/todo/todosettings/`). Tick **Kept originals**: the count rises by the number of kept originals. |
| 2 | Start with current files only. | "Charged 3N credits." and the ledger line `Data export: N To-do file(s)`, app To-do. |
| 3 | List the zip. | `todo/files/<number> - <title>/<name>` for a task's file, `todo/files/<number> - <title>/comments/<name>` for a comment's, `todo/files/_Trash/<number> - <title>/...` for a trashed task's; a title written with Markdown marks (`**x**`) is shown without them in the folder. |
| 4 | Read `todo/attachments.json`. | Each attachment: `task`, `comment_id` (for a comment's file), `filename`, `size_bytes`, `declared_type`, `inline_type`, `shrink`, `file` (`files/...`, a zip entry with the file's bytes), `original` (`null`, or for a shrunk image `{"filename", "content_type", "size_bytes", "kept_until", "file": null}` since originals were not ticked), `created_at`. The draft and the unfinished upload are not listed. |
| 5 | Export again with **Kept originals** ticked as well. | `todo/files/_Originals/<number> - <title>/<original name>` for each kept original, and `original.file` is its path in `attachments.json`. |
| 6 | Freeze To-do's storage (TODO-31) and export the files. | It works (the files are yours); `todo/settings.json` has `storage_paused: true`. A balance below the total: "You don't have enough credits for the files." and nothing charged. |

### TODO-92 Download your data: another user's data is not in it

**Purpose:** nothing of anyone else's is in your export, and nothing the site keeps for itself (issue #416).
**Preconditions:** TODO-90 and TODO-91 have run; `qa.broke` has a task titled `BROKE SECRET TASK`, a comment `BROKE SECRET COMMENT` and a file `broke-secret.png`.

| # | Action | Expected result |
|---|---|---|
| 1 | Search the whole zip of `qa.user`'s export (every `.json`, the workbooks' text and the file names) for `BROKE SECRET`. | Not found anywhere. |
| 2 | Search it for a reminder's push endpoint, a hash of a password, `session` and a JWT (`eyJ`). | Not found (see the README's "HELD BUT NOT EXPORTED"). |

### TODO-93 Write / Preview on the description and the comment boxes (issue #436)

**Purpose:** the description editor and every comment form (the add box and each comment's edit form) have a **Write / Preview** switch, core's shared component (the same one File transfer's message box uses, FT-73): choosing Preview shows the text rendered the way it will be shown once saved, with `#number` links to your own tasks.
**Preconditions:** logged in as `qa.user@example.com` with a task `Write report` (`T_REPORT`) with a saved description `Saved *text*`, a second task `Call Ana` (`T_CALL`), one comment on `T_REPORT`, and a trashed task `Old` (`T_OLD`); `qa.broke@example.com` has a task numbered `<BROKE_N>` that `qa.user` does not have. Open the browser's network panel.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/todo/<T_REPORT>/` and click **Edit** next to **Description**. | The textarea (Markdown source) takes the focus. Above it, at the right, a small segmented switch **Write** (pressed) / **Preview**, then the Markdown hint below the textarea. Without the Edit click there is no switch. |
| 2 | Type `# Plan`, a blank line, `Some **bold** words, see #<T_CALL> and #<BROKE_N> and #<T_OLD>.`, a blank line and `- [ ] one box` / `- [x] two`; click **Preview**. | The pane shows "Rendering..." for a moment, then a rendered heading **Plan**, "bold" in bold, `#<T_CALL>` as an underlined link to `/todo/<T_CALL>/`, `#<BROKE_N>` and `#<T_OLD>` as plain text (not links), and two checkboxes. The textarea is hidden, **Preview** is the pressed button, and the network panel shows exactly one `POST /todo/preview/description/` whose form data is only `text` and `csrfmiddlewaretoken` (no `description`, `part` or `ctx`). Typing in Write sends nothing. |
| 3 | Click a checkbox in the preview. | Nothing happens (they are disabled); reload the page later: the saved description is unchanged. |
| 4 | Click **Write**. | The textarea is back with exactly the typed text and has the focus; the pane is hidden. |
| 5 | Replace the text with `<script>alert(1)</script>` / `<img src=x onerror=alert(2)>` / `[x](javascript:alert(3))` and click **Preview**. | The raw tags are shown as text or not shown; no alert appears; the `javascript:` link is not a link. |
| 6 | Paste a text of 20,001 characters (script the textarea's `maxlength` away if the browser stops you), click **Preview**. | A red message `Description is too long (at most 20,000 characters).` replaces the rendered text. Click **Save**: the form goes back to **Write**, the textarea has a red border and the same message sits under it and in the page's message line; nothing is saved. |
| 7 | Type a new text, open **Preview**, then click **Cancel**. Click **Edit** again. | The editor closed; the description is still `Saved *text*`. Reopened, the textarea holds `Saved *text*` and **Write** is pressed (never left on Preview). |
| 8 | Type something, open **Preview**, press **Escape**, reopen **Edit**. | The same: closed, saved text, on Write. |
| 9 | Type `Saved **again**` and **Save** (from Write). | The description shows "again" in bold; checklist boxes in the saved description still tick (unchanged). |
| 10 | In **Add a comment** type `A **comment** about #<T_CALL>`, click **Preview** (network: one `POST /todo/preview/comment/`, form data only `text` and the token), then, with the focus in the preview or on a switch button, press **Ctrl+Enter** (Cmd+Enter on a Mac). | The comment is sent from the preview: it appears in the list with "comment" in bold and the `#<T_CALL>` link; the add box is empty and on **Write**. Ctrl+Enter from the textarea in Write still sends too. |
| 11 | Open the new comment's menu, **Edit**; change the text to `Edited *text*`; click **Preview**, then **Cancel**, then open **Edit** again. | The preview shows "text" in italics; after Cancel and reopening, the textarea holds the saved comment text, on Write. Sending an empty text and pressing Preview shows "Nothing to preview yet."; Save says "Comment: Write a comment." |
| 12 | Paste 10,001 characters into the add box and **Preview**. | `Comment is too long (at most 10,000 characters).` in red. |
| 13 | In the browser console run `for (let i = 0; i < 130; i++) fetch('/todo/preview/comment/', {method: 'POST', headers: {'X-CSRFToken': document.cookie.match(/csrftoken=([^;]+)/)[1]}, body: new URLSearchParams({text: 'x'})}).then(r => console.log(i, r.status))`, then click **Preview** in a comment box within the same minute. | The first 120 requests answer 200 and the rest 204; the pane says "The preview is busy. Switch back and try again in a moment." (nothing is swapped in). A minute later Preview works again. Nothing else on the page is rate limited by it (Save still works). |
| 14 | Open the page in a second tab, log out there, return to the first tab (the editor still open with text typed) and click **Preview**. | The pane says "Your session has ended. Sign in again to preview." and the page is not replaced; the typed text is still in the textarea (Write). |
| 15 | Open `/todo/<T_OLD>/` (trashed). | No description editor and no comment forms, so no switch (read-only). Restore it and the switches are back. |
| 16 | Turn JavaScript off and reload a task page. | No switch; the plain textareas work and the forms save as before. |
| 17 | Switch the account to dark mode and a phone-sized window; repeat step 2. | The switch, the pane (border, background, text, links) are readable in both and nothing scrolls sideways. |
| 18 | Log in as `qa.broke` and run step 2's `POST /todo/preview/description/` by script with `text=#<T_CALL>` (qa.user's number that qa.broke lacks). | Rendered as plain text, never a link to qa.user's task; and a GET of the URL is a 405. |

## Out of scope

- **Tasks added by email** (and the images in them: an emailed image follows the account's "Shrink new images" setting, `test_inbound_shrink.py`). Mail to the `todo+<code>@` address reaches the site only through SES, which drops it
  in S3 for the poller; nothing in this environment delivers it, so the "Recent emails" list stays "No emails yet."
  and the parser, sender authentication, attachments from mail and the `rejected_*` outcomes are unit-tested
  (`apps/todo/tests/test_inbound.py`). `./manage.py todo_ingest_eml` can feed a local `.eml` by hand, but it is a
  developer tool, not a user flow.
- **A real AI model.** The date chip runs against the fake of `tests_e2e/todo_fakes.py`; how a real model reads
  other phrasings, its time-outs and the "busy" back-off are unit-tested (`test_parsing.py`).
- **The real daily storage metering and trash purge.** They are scheduler jobs that act on a day's worth of time;
  TODO-31 freezes the storage directly and the purge is unit-tested. Likewise reminder delivery runs only through
  the shell steps (the scheduler does not run on this server).
- **A reminder email to an unconfirmed address** ("not sent: your email address is not confirmed"): reaching it
  needs an email change through the JWT API, which is out of scope here; unit-tested.
- **Rate limits** (switched off on this server), the rest of the JWT API `/api/todo/` and the `inv todo` CLI (unit tests;
  only the exports' and the shrink API and CLI are driven here, TODO-74 to TODO-77 and TODO-89). The
  activity log's entries made through the email intake (automatic, with the files), the phone's Complete
  button and the daily purge, and the channel each is recorded under, are unit-tested (`test_activity_log.py`); the
  API's own endpoints are exercised only by TODO-55, TODO-59 and TODO-60 (every status code is unit-tested).
- **A reminder reaching a real phone** and the notification the phone shows after a tap ("Snoozed until ..."): that
  needs a phone and HTTPS; TODO-40 posts the same answer with `curl`. That a due in-app reminder is pushed, with
  which buttons, and that a snoozed reminder is left alone by a time-zone change and replaced by a new due date, are
  unit-tested (`test_push_reminders.py`).

### TODO-78 Label and project pills while typing a title

**Preconditions:** for `qa.user@example.com` the labels `home` and `hobby` and an active project `Website relaunch`
(no other label starting with `ho`), and an open top-level task to add subtasks to.

| # | Step | Expected |
|---|------|----------|
| 1 | On All tasks, type `Call Bob @h` in the quick-add title (do not submit). | Under the title two pills appear at once (no wait): `home` and `hobby`, each with a tag icon in the label's colour and a green check, then a small × (**Hide suggestions**). Nothing is ticked yet: the Labels button still says **Add labels**. |
| 2 | Type `om`. | Only the `home` pill is left. |
| 3 | Press Escape. | The pills are hidden. |
| 4 | Type `e`. | The `home` pill is back (the tag changed). |
| 5 | Click the `home` pill. | The title is `Call Bob ` (the tag is gone, the caret after the space), the pills are gone, the Labels button says **1 selected** and `home` is ticked in its menu. |
| 6 | Type `@ho`. | `hobby` comes first; `home` comes after it with a muted **added**. Delete `@ho`. |
| 7 | Type `#rel, then call`. | A pill **Website relaunch** (a coloured dot) appears; `#rel` is not removed until it is clicked. |
| 8 | Click it. | The title is `Call Bob, then call`, the Project select shows **Website relaunch**. |
| 9 | Put the caret at the end of the title, type ` #12`, then delete those 4 characters and press **Add task**. | No pill shows for `#12` (a number is a task reference). The task is added. |
| 10 | Open the new task. | It is `Call Bob, then call` in **Website relaunch** with the `home` label. |
| 11 | Quick-add `Water the plants @hom` without clicking the pill. | The task is created as typed (`@hom` names no label exactly), with no label. |
| 12 | Type `meet @Hóme` (accented, other case). | The `home` pill is offered. |
| 13 | On the task's page, type `Sub @hom` in **New subtask** and click the `home` pill. | The box reads `Sub @home ` and no pill is left. **Add** creates the subtask `Sub` with the `home` label. |
