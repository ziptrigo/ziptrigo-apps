# File transfer

## Scope

The `apps/file_transfer` web UI, against the real local S3 (Floci) and real email:

- the logged-in send page `/transfer/send/` (file picker, folders, remove, progress, multipart
  uploads of several parts with per-part checksums, resuming an interrupted upload after a reload
  with `?resume=`, the options form and its validation, the credit minimum) and the sent page
  `/transfer/sent/<id>/`;
- every email the app sends, and the links in them: to recipients, the sender's copy, "was
  downloaded", "expires tomorrow", "files deleted", "suspended (out of credits)", and the anonymous
  confirmation and sender copy;
- the dashboard `/transfer/` (Active/Ended filters, the row, the download log, and the actions:
  copy link, resend and its 10-minute cooldown, add recipients, extend/shorten the expiry, max
  downloads, password, disable, re-enable, delete now, the "Resume it" link for an unfinished
  upload);
- the public download page `/t/<slug>/` (file list, per-file download with the right name and
  bytes, password gate, "Download all (.zip)" built by streaming from S3, the **QR code** popup of
  the page's own link, no expiry text for a transfer that never expires, the neutral "no longer
  available" page, "Report this transfer", and **file previews** (issue #311: the hint line, the
  Preview buttons and the dialog; a preview is a **sample**: a downsized image, a PDF's downsized
  pages, the first 64 KB of a text file; "View full image / document" counts as a download;
  FT-64, FT-65, FT-67 to FT-69);
- sending **without recipients** (issue #310: FT-06 and FT-66);
- **pasting an image** from the clipboard into the send, anonymous send and request upload pages (issue #313: FT-70);
- the **optional title** of a send and of a request (issue #318: FT-02, FT-54 and FT-71);
- the **Markdown message** of a send and of a request, with a Write / Preview switch on the sender's forms and the
  formatted text on the recipient's pages (issue #356: FT-73);
- the daily jobs' visible effects (metering, suspension and its in-app notification, re-enabling
  on a top-up, the suspension grace period, the expiry reminder, natural expiry, the deferred file
  deletion after the last allowed download), triggered with shell steps because the scheduler does
  not run on the test server;
- anonymous sending `/transfer/send/anon/` (off by default, switched on in the admin), its email
  confirmation by code and by link, resending the code, the anonymous limits, the anonymous sent
  page, the one-time manage link, and claim on login (including the zero-balance deferral);
- **file requests** (issue #306): the **Request files** page `/transfer/request/new/`, the created page,
  the link `/t/<slug>/` as an upload page while the request is open and as the download page once it is
  done, the three audiences (anyone, anyone signed in, only invited people), the password and the
  access order, uploading and removing one's own files, the limits, "Mark as done" by an uploader or
  the owner, reopen, the dashboard's **Sent | Requests** tabs and a request row (files with their
  uploaders, download, remove, download all, settings, invitees, the log), expiry, metering and
  suspension (FT-54 to FT-63);
- the transfers, requests and download log in "Download your data" (metadata only, no files: FT-74);
- the sender **viewing the recipients' page** from the dashboard and the sent page, uncounted (issue #437: FT-75);
- **editing** a sent transfer's title and message, and the password box's show / hide eye (FT-76);
- **photo albums** on the send page: the suggestion, the warnings, order, cover, what recipients can download, sending and the
  dashboard row (issue #491: FT-77; switched off by default);
- **many files at once**: three upload at a time and Send asks about unfinished ones (FT-78);
- **the photo album page**: the grid, full screen, photo info, slideshow, photo links and the password (FT-79);
- access control (logged out, another user's transfer), phone width and dark mode.

Out of scope here (see the end of the file): rate limits, the admin moderation tools (takedown,
block list, auto-hold: `admin.md`), and the `/api/ft/` JWT API and `admin/filetransfer.py` CLI.

## Preconditions

- The AI test server is running at `http://localhost:8765` with a fresh database (see
  [`README.md`](README.md)). All URLs below are relative to it.
- Seeded accounts (password `QaE2e-Passw0rd!` for all):
  - `qa.user@example.com` -- the main sender, 100 credits;
  - `qa.broke@example.com` -- "another user", 0 credits;
  - `qa.admin@example.com` -- superuser, for the admin settings and the credit adjustment tool
    (`/admin/billing/credittransaction/adjust/`: User email, Direction Add/Spend, Amount, Apply).
  - FT-42 registers a fresh account, `qa.ft.<rand>@example.com`, for the billing cases.
- **S3 is Floci**, a real S3 emulator: the browser PUTs each part of a file straight to a presigned
  URL on the bucket (`http://localhost:4566/...?partNumber=N&uploadId=...`, with an
  `x-amz-checksum-sha256` header), and a download is a 302 from `/t/...` to a short-lived (15
  minutes) presigned GET URL on the same host, which serves the file as an attachment under its
  original name. The bucket is emptied on every server start. Background tasks run inline, so the
  "download all" zip is built during the request that asks for it.
- **Mailbox:** `/__e2e__/mail/` lists the emails the site sent in this run, newest first;
  `?to=<address>` filters by the address the site sent it to (case-insensitive). Each entry shows
  **To**, **Subject**, **Sent** and the text body, whose links are real, absolute
  (`http://localhost:8765/...`) and clickable; an HTML body is shown as source. Email goes over real
  SMTP, so an email takes a few seconds to arrive: **reload until it arrives, up to a minute**.
  Where a step says no email is sent, wait a full minute and reload before concluding so.
- **Shell steps** (marked "(shell step)") stand in for the daily jobs, which nothing in the UI or
  the admin can trigger. Run them from the repo root with the wrapper, which uses the running
  server's own database, bucket and mail:
  `python tests_e2e/ai/manage.py shell -c "..."` (add `--port <port>` before `shell` when your
  server is not on 8765). Without a shell, mark those steps (and what depends on them)
  **BLOCKED (needs-setup)**.

### Times

The pages show times with the browser's own time zone (`<time>` elements rewritten in the
browser) in the **account's date and time format** (issue #245; a seeded account is `mm/dd/yyyy` +
12-hour, ACC-46): e.g. "11/30/2026, 3:51 PM" or, in the dashboard's "sent" line and the download log,
`2026-11-30 3:51 PM`, without a "UTC" suffix (on `dd/mm/yyyy` + 24-hour: "30/11/2026, 15:51" and
`2026-11-30 15:51`). **Public pages** (`/t/<slug>/` and the manage page) are the fixed public wording
for everyone, a signed-in owner included: "Nov 30, 2026, 3:51 PM". Emails always write UTC in that
public wording (`Nov 30, 2026, 3:51 PM UTC`), whatever the recipient's or sender's format.
A "Set a date" expiry means the **end of that day in the account's time zone** (Account page >
time zone; the browser sets it on the first visit after sign-in), so on pages it reads as 11:59 PM
(23:59) of that day, and in an email it is that same instant converted to UTC -- exactly `23:59
UTC` only when the account's zone is UTC. Note the zone when you start.

### Browser windows

Use two independent browser contexts with separate cookies:

- **Main window** -- logged in (as `qa.user` unless a case says otherwise).
- **Visitor window** -- a private/incognito context (or a second browser profile, or another host
  alias of the same server such as `127.0.0.1:8765`) where nobody is logged in. Used for the public
  download page and anonymous sending. If the tool only has one context, log out of the main window
  before a visitor step and log back in afterwards; cookies must not carry over (clear them if
  possible). Some anonymous cases need a **clean** visitor context: close it and open a new private
  one, or clear its cookies.

Log out through the account menu in the header (logout is a POST form there, not a link).

### Values to record

Write these down as you go; later cases use them:

| Name | Where it comes from |
|---|---|
| `TRANSFER_A_ID`, `SLUG_A` | FT-07: the sent page URL `/transfer/sent/<TRANSFER_A_ID>/` and the link `http://localhost:8765/t/<SLUG_A>/` |
| `SLUG_B`, `URL_B` | FT-09; `URL_B` is the presigned URL of B's one download (FT-24) |
| `SLUG_C`, `URL_C` | FT-10; `URL_C` in FT-26 |
| `ANON_SLUG_1`, `ANON_MANAGE_URL` | FT-33 |
| Time A was sent | FT-07 (for the resend cooldown in FT-37) |
| `SLUG_BIG` | FT-39 |
| `SLUG_E` | FT-41 |
| `FT_USER`, `SLUG_M` | FT-42 (the fresh account and its transfer M); `URL_M` in FT-45 |
| `SLUG_M2` | FT-46 |
| `REQ_1_ID`, `REQ_1_SLUG` | FT-54 (the request `QA photos`); `REQ_2_SLUG` (`QA private`) in FT-55 |

A slug is 22 letters/digits.

## Test data

Test files are created in the page with JavaScript, so nothing has to exist on disk. If the
browser tool can attach real files to an `<input type="file">`, that is fine too: use files with
the same names, sizes and content.

**Add files through the "Choose files" input** (`#file-input`; for the anonymous page it is the
same id). Run in the page's console / JS tool, adjusting the list:

```js
((specs) => {
  const dt = new DataTransfer();
  for (const s of specs) {
    dt.items.add(new File([s.content], s.name, { type: 'text/plain', lastModified: s.lastModified ?? Date.now() }));
  }
  const input = document.getElementById('file-input');
  input.files = dt.files;
  input.dispatchEvent(new Event('change', { bubbles: true }));
})([
  { name: 'qa-report.txt', content: 'R'.repeat(2999) + '\n' },   // 3000 bytes
]);
```

Files used in this plan:

| Name | Content (bytes) | Used in |
|---|---|---|
| `qa-report.txt` | `'R'.repeat(2999) + '\n'` (3,000; SHA-256 `d47d8e2f87eb95aff0cf89b622f864252a78bbc73b4e9d2f3f3c54113620d5e6`) | Transfer A |
| `qa-notes.txt` | `'N'.repeat(1499) + '\n'` (1,500) | Transfer A |
| `qa-remove-me.txt` | `'X'.repeat(99) + '\n'` (100) | FT-04, removed |
| `empty.txt` | `''` (0) | FT-05, refused |
| `qa-limit.txt` | `'L'.repeat(499) + '\n'` (500) | Transfer B |
| `qa-paused.txt` | `'P'.repeat(1199) + '\n'` (1,200), `lastModified: 1700000000000` | Transfer C |
| `qa-broke.txt` | `'B'.repeat(99) + '\n'` (100) | FT-11 |
| `qa-anon.txt` | `'A'.repeat(799) + '\n'` (800) | Anonymous transfer 1 |
| `qa-anon-link.txt` | `'K'.repeat(899) + '\n'` (900) | Anonymous transfer 2 |
| `qa-net.txt`, `qa-net2.txt` | `'W'.repeat(2999) + '\n'` (3,000), `lastModified: 1700000000002`; `'V'.repeat(799) + '\n'` (800), `lastModified: 1700000000003` | FT-38 |
| `qa-big.bin` | 70 MiB built by the snippet below (73,400,320; two parts) | Transfer BIG |
| `qa-dup.txt` (twice) | `'1'.repeat(9) + '\n'` (10), then `'2'.repeat(19) + '\n'` (20) | Transfer BIG |
| `relatório café.txt` | `'Olá\n'` (5 bytes in UTF-8) | Transfer BIG |
| `qa-expiring.txt` | `'E'.repeat(299) + '\n'` (300) | Transfer E |
| `qa-meter.txt` | `'M'.repeat(2999) + '\n'` (3,000) | Transfer M |
| `qa-meter-2.txt` | `'D'.repeat(399) + '\n'` (400) | Transfer M2 |
| `qa-anon-3.txt`, `qa-anon-4.txt`, `qa-anon-5.txt` | `'3'.repeat(99) + '\n'` (100) and likewise with `4`, `5` | FT-47 to FT-49 |

**The large file.** The part size is 64 MiB (`PART_SIZE_BYTES`, 67,108,864 bytes), so a 70 MiB file
is uploaded in two parts (64 MiB + 6 MiB). Build it in the page (byte `i` is `i % 251`; it takes a
few seconds) and add it through the file input:

```js
(() => {
  const size = 70 * 1024 * 1024;
  const bytes = new Uint8Array(size);
  for (let i = 0; i < size; i++) bytes[i] = i % 251;
  const dt = new DataTransfer();
  dt.items.add(new File([bytes], 'qa-big.bin', { type: 'application/octet-stream', lastModified: 1700000000001 }));
  const input = document.getElementById('file-input');
  input.files = dt.files;
  input.dispatchEvent(new Event('change', { bubbles: true }));
})();
```

Its SHA-256 is `24f1c89f87a1ed78b333d3560219a9faa42c74da56497d5eb9275dbcb0eed34a`.

**Drop a folder** on the drop zone (`#drop-zone`), simulating what the browser reports for a
dragged folder `qa-folder/` holding `qa-folder-a.txt` and `inner/qa-folder-b.txt` (the same
technique as `tests_e2e/test_drop_zone.py`):

```js
(() => {
  const fileEntry = (name) => ({ isFile: true, isDirectory: false,
    file: (resolve) => resolve(new File([name + '\n'], name, { type: 'text/plain' })) });
  const dirEntry = (name, children) => ({ isFile: false, isDirectory: true, name,
    createReader: () => { let i = 0; return { readEntries: (resolve) => resolve(i < children.length ? [children[i++]] : []) }; } });
  const folder = dirEntry('qa-folder', [fileEntry('qa-folder-a.txt'), dirEntry('inner', [fileEntry('qa-folder-b.txt')])]);
  const dt = { types: ['Files'], files: [], items: [{ kind: 'file', webkitGetAsEntry: () => folder }] };
  const drop = new Event('drop', { bubbles: true, cancelable: true });
  Object.defineProperty(drop, 'dataTransfer', { value: dt });
  document.getElementById('drop-zone').dispatchEvent(drop);
})();
```

**Break the upload of one part.** To simulate a dropped connection for the bucket's part PUTs
(all parts, or only part 2), run in the page before adding the file, and restore with
`window.fetch = window.__ftFetch;` (a reload restores it too):

```js
window.__ftFetch = window.__ftFetch || window.fetch;
window.__ftBlock = /partNumber=2(&|$)/;   // only part 2; use /partNumber=/ to break every part
window.fetch = (u, o) => (o && o.method === 'PUT' && window.__ftBlock.test(String(u)))
  ? Promise.reject(new TypeError('Failed to fetch')) : window.__ftFetch(u, o);
```

**Downloads count.** Every request to `/t/<slug>/files/<id>/` or `/t/<slug>/zip/` counts one
download against the transfer's max downloads (and emails the sender a "was downloaded" notice
when that is on). It answers a 302 to a presigned URL on the bucket (`http://localhost:4566/...`),
valid 15 minutes; opening or fetching **that** URL again does not count. To check what a URL
serves, define this helper in the page (again after every navigation) and call it with a `/t/...`
link (counts a download) or with a presigned URL from the network log (doesn't):

```js
window.ftFetch = async (url) => {
  const r = await fetch(url);
  const buf = await r.arrayBuffer();
  const hash = await crypto.subtle.digest('SHA-256', buf);
  return { status: r.status, url: r.url, bytes: buf.byteLength,
           sha256: Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, '0')).join(''),
           text: buf.byteLength <= 4096 ? new TextDecoder().decode(buf) : null };
};
```

`r.url` is the presigned URL the download ended on (record it when a case asks for `URL_...`).
The file's *name* comes from the `Content-Disposition` the bucket answers, which a script can't
read: check it on a real click, where the browser saves the file under that name.

**Recipients:** `qa.recipient1@example.com`, `qa.recipient2@example.com`,
`qa.recipient3@example.com`, `qa.broke.recipient@example.com`, `qa.anon.recipient@example.com`,
`qa.anon.recipient2@example.com`, `qa.anon.recipient3@example.com`; the anonymous sender
`qa.anon.sender@example.com`.

---

## Logged-in sending

### FT-01 Logged-out visitors are sent to the login page

**Purpose:** every logged-in File transfer page requires a session.
**Preconditions:** visitor window (nobody logged in).

| # | Action | Expected result |
|---|---|---|
| 1 | Go to `/transfer/`. | Redirected to `/account/login/?next=/transfer/`; the login page is shown. |
| 2 | Go to `/transfer/send/`. | Redirected to `/account/login/?next=/transfer/send/`. |
| 3 | Go to `/transfer/transfers/?filter=ended`. | Redirected to the login page (`next=/transfer/transfers/...`). |
| 4 | In the main window, log in as `qa.user@example.com` via `/account/login/?next=/transfer/`. | After logging in you land on `/transfer/` ("Your transfers"). |

### FT-02 Send page layout

**Purpose:** the send page renders every control with the right labels and defaults.
**Preconditions:** main window, logged in as `qa.user`.

| # | Action | Expected result |
|---|---|---|
| 1 | On `/transfer/`, click **New transfer**. | `/transfer/send/` opens. Title "Send files - ZipTrigo", heading **Send files**. |
| 2 | Read the line under the heading. | "Your balance: 100 credits. Sending needs at least 1." -- no "Buy credits" link (the balance is enough). |
| 3 | Look at the **Files** card. | A dashed drop zone with a cloud icon, "Drag & drop files or folders here, or", and two buttons **Choose files** and **Add folder**. The file list below it is empty. |
| 4 | Look at the options form. | Fields in order: **Title (optional)** (a text box, help text "Optional. Shown on the download page and in your dashboard.", `maxlength` 100, not `required`), **Recipients** (textarea, help text "One email address per line (or separated by commas)."), **Message** (a textarea with a **Write / Preview** switch above it and the line "Markdown: **bold**, *italic*, [links](https://...), - lists, `code` and > quotes." below it), **Expiry** (select), **Max downloads** (number), **Password (optional)** (password input with an eye button), and a checkbox "Email me when a file is downloaded" that is **checked**. |
| 5 | Open the **Expiry** select. | Options: "1 day", "5 days", "15 days", "30 days", "Set a date", "No expiration"; "No expiration" is selected. No date picker is visible. |
| 6 | Choose "Set a date". | A date button reading "Select a date" with a calendar icon appears under the select. Click it: a calendar for the current month opens with "Previous month"/"Next month" arrows, weekday headers from `Su` to `Sa` (weekends muted), days before today greyed out and disabled, and **Clear** / **Today** at the bottom. Press Escape to close it, then set Expiry back to "No expiration" (the date button hides). |
| 7 | Type `abc` in the password field, click the eye button, then click it again. | The password becomes readable (`abc`, eye-slash icon, button label "Hide password"), then hidden again ("Show password"). Clear the field. |
| 8 | Look at the bottom of the form. | A **Send** button that is **disabled** (dimmed, not-allowed cursor) and the hint "Add at least one file that has finished uploading." |

### FT-03 Upload files: progress and completion

**Purpose:** files go straight to the bucket (Floci) in parts and the row reflects progress and completion.
**Preconditions:** FT-02, still on `/transfer/send/`.

| # | Action | Expected result |
|---|---|---|
| 1 | Add `qa-report.txt` (3,000 bytes) through the file input (see Test data). | A row appears: "qa-report.txt (2.9 KB)", a progress bar, then a green check (tooltip "Done") and a red trash icon. No alert is shown. |
| 2 | Look at the address bar. | The URL is now `/transfer/send/?resume=<uuid>` (added without a page reload). |
| 3 | Look at the **Send** button. | It is now enabled, and the hint "Add at least one file that has finished uploading." under it has disappeared (it reappears if every file is removed). |
| 4 | Add `qa-notes.txt` (1,500 bytes) the same way. | A second row "qa-notes.txt (1.5 KB)" appears below the first and reaches the green check. |
| 5 | Check the network log (or console). | For each file: one `POST .../files/` (201, answering `part_size_bytes` 67108864 and `part_count` 1), one `POST .../files/<id>/parts/`, one `PUT` to the presigned part URL on the bucket (`http://localhost:4566/...?partNumber=1&uploadId=...`, with an `x-amz-checksum-sha256` request header; 200 with an `ETag`) and one `POST .../files/<id>/complete/` (200). No console errors (in particular no CORS error). |

### FT-04 Remove a file; the list survives a reload

**Purpose:** a file can be removed from the draft, and the draft's files come back after a reload.
**Preconditions:** FT-03.

| # | Action | Expected result |
|---|---|---|
| 1 | Add `qa-remove-me.txt` (100 bytes). | Row "qa-remove-me.txt (100 bytes)" reaches the green check (sizes below 1 KB are shown in bytes, from 1 KB with one decimal, like the download page). |
| 2 | Click its trash icon (accessible name "Remove qa-remove-me.txt"). | The row disappears; the other two rows stay; **Send** stays enabled. |
| 3 | Reload the page (the URL still has `?resume=`). | The page lists exactly `qa-report.txt (2.9 KB)` and `qa-notes.txt (1.5 KB)`, both with green checks; `qa-remove-me.txt` is gone; **Send** is enabled. |

### FT-05 Add a folder; an empty file is refused

**Purpose:** a dropped folder is walked recursively and added flat; empty files are rejected.
**Preconditions:** FT-04, on the same draft.

| # | Action | Expected result |
|---|---|---|
| 1 | Run the "Drop a folder" snippet. | Two rows appear, "qa-folder-a.txt" and "qa-folder-b.txt" (names only, no folder path), both reaching the green check. |
| 2 | If the browser tool can pick a real folder, click **Add folder** and choose a folder with one small file. | A native folder picker opens; the folder's file is added as a row. (Skip this step if the tool cannot pick folders.) |
| 3 | Remove every row added in this case with its trash icon. | Only `qa-report.txt` and `qa-notes.txt` remain. |
| 4 | Add `empty.txt` (0 bytes) through the file input. | No browser alert. A red line with `role="alert"` appears above the file list: "Could not add empty.txt: File is empty." No row is added. Adding another file (or the next selection) clears the line. |

### FT-06 Options form validation

**Purpose:** invalid options are reported in the red box above the files without losing the files.
**Preconditions:** FT-05 (two uploaded files on the draft).

| # | Action | Expected result |
|---|---|---|
| 1 | Read the **Recipients** field. | The label is "Recipients (optional)" and the help text "One email address per line (or separated by commas). Leave it empty to just get a link to share yourself." The textarea has no `required` attribute (issue #310; FT-65 sends with it empty). |
| 2 | Set Recipients to three spaces and Expiry to "Set a date" without a date, then click **Send**. | The red box shows only "Expiry date: Provide a date for a custom expiry." -- no recipients error, nothing is sent. |
| 3 | Set Recipients to `,` and click **Send** again. | Still only the expiry message (an empty recipient list is fine). Set Expiry back to "No expiration" before the next step. |
| 4 | Enter `qa.recipient1@example.com, not-an-email` and click **Send**. | Red box: `Recipients: "not-an-email" is not a valid email address.` |
| 5 | Fill Recipients with 21 addresses: run `document.getElementById('id_recipients').value = Array.from({length: 21}, (_, i) => 'qa.many' + (i + 1) + '@example.com').join('\n')`, then click **Send**. | Red box: "A transfer can have at most 20 recipients." |
| 6 | Set Recipients to `qa.recipient1@example.com`, choose Expiry "Set a date" without picking a date, click **Send**. | Red box: "Expiry date: Provide a date for a custom expiry." |
| 7 | Check the page and the mailbox (`/__e2e__/mail/?to=qa.recipient1@example.com`). | The two file rows are still listed with green checks; the mailbox shows "No emails." (after waiting a minute) -- nothing was sent. |
| 8 | Set Expiry back to "No expiration", type `0` in **Max downloads** and click **Send**. | The browser's own bubble refuses a value below 1 (the input has `min="1"`). |
| 9 | Run `document.getElementById('send-form').noValidate = true` and click **Send** again. | Red box: "Max downloads: Ensure this value is greater than or equal to 1."; the same message under the Max downloads field. Clear Max downloads. |

### FT-07 Send transfer A

**Purpose:** a valid send activates the transfer and shows the link.
**Preconditions:** FT-06.

| # | Action | Expected result |
|---|---|---|
| 1 | Set Recipients to three lines: `qa.recipient1@example.com`, `qa.recipient2@example.com`, `QA.RECIPIENT1@example.com`. | -- |
| 2 | Message: `Hello from QA.` + new line + `Second line.`; Expiry "30 days"; Max downloads `10`; Password empty; leave "Email me when a file is downloaded" checked. Click **Send**. | The page navigates to `/transfer/sent/<uuid>/`. Record the uuid as `TRANSFER_A_ID` and the current time. |
| 3 | Look at the sent page. | Title "Transfer sent - ZipTrigo", a check icon, heading **Your transfer is on its way**, text "We emailed the recipients and sent you a copy. Here's the link too:", a read-only input holding `http://localhost:8765/t/<slug>/`, a **Copy** button and a link **Back to your transfers**. Record the slug as `SLUG_A`. |
| 4 | Click **Copy**. | The link is copied (if the tool can read the clipboard, it holds the same URL) and the button label changes to **Copied** for about two seconds, then back to **Copy**. |
| 5 | Go back to `/transfer/send/`. | A fresh, empty send page (no file rows, no `?resume=`); Transfer A's files are not listed. |

### FT-08 Emails for transfer A

**Purpose:** each distinct recipient and the sender get the right email.
**Preconditions:** FT-07.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/__e2e__/mail/?to=qa.recipient1@example.com`. | Exactly **one** email (the duplicate `QA.RECIPIENT1@...` line was merged). Subject: `qa-report.txt and 1 more file` (no title: the first file and a count of the others; a single-file transfer reads just `<name>`). |
| 2 | Read its body. | "Sent to you by someone using ZipTrigo.", a blank line, then "You have received 2 files:" followed by the lines "- qa-report.txt" and "- qa-notes.txt" (every uploaded file is named, however many; one file reads "You have received a file: <name>."), a blank line, "Hello from QA." / "Second line.", then "Download: http://localhost:8765/t/<SLUG_A>/", a blank line and "This link expires on Mon D, YYYY, h:mm AM/PM UTC." exactly 30 days from the send, in UTC. The HTML body lists both names as bullets in a monospace font, shows the "Download:" line larger than the rest and leaves a gap before the expiry line. |
| 3 | Open `/__e2e__/mail/?to=qa.recipient2@example.com`. | One email with the same subject, file list and download link. |
| 4 | Open `/__e2e__/mail/?to=qa.user@example.com`. | Newest email subject: `Your transfer "qa-report.txt" is on its way`. Body: `Your transfer "qa-report.txt" was sent to: qa.recipient1@example.com, qa.recipient2@example.com.`, then "Download link: http://localhost:8765/t/<SLUG_A>/" and "Manage this transfer: http://localhost:8765/transfer/". |
| 5 | Click the download link in the recipient email. | The public download page for `qa-report.txt` opens (it is fine that the main window is logged in; downloads are tested in FT-20). Don't click Download here. |
| 6 | In the sender's copy (step 4), click the "Download link", then the "Manage this transfer" link. | The first opens the same download page; the second opens `/transfer/` (the dashboard) in the logged-in main window. Opened in the visitor window (logged out), the manage link goes to `/account/login/?next=/transfer/`. |

### FT-09 Send transfer B: password, custom date, one download

**Purpose:** the custom expiry date, password and max downloads options are saved.
**Preconditions:** main window as `qa.user`.

| # | Action | Expected result |
|---|---|---|
| 1 | Go to `/transfer/send/` and add `qa-limit.txt` (500 bytes). | Row "qa-limit.txt (500 bytes)" reaches the green check. |
| 2 | Recipients `qa.recipient1@example.com`; Expiry "Set a date"; click the date button, click **Next month**, then click day `15`. | The date button now shows the 15th of next month (in the browser's date format) and the calendar closes. |
| 3 | Max downloads `1`; Password `Open-Sesame-42`; uncheck nothing. Click **Send**. | The sent page opens. Record the slug as `SLUG_B`. |
| 4 | Open `/__e2e__/mail/?to=qa.recipient1@example.com`. | The newest email's subject is `qa-limit.txt`, and its body says "This link expires on <date> <time> UTC." where that is the end of the 15th of next month in the account's zone, in UTC (see "Times": `<Mon 15>, <year>, 11:59 PM UTC` for a UTC account). There is no message paragraph (none was entered), and nothing in the email mentions the password. |

### FT-10 Paused upload: resume after a reload, and send transfer C

**Purpose:** a file whose upload never finished shows as Paused after a reload, sending with it
asks for confirmation, and re-selecting the same file resumes it.
**Preconditions:** main window as `qa.user`.

| # | Action | Expected result |
|---|---|---|
| 1 | Go to `/transfer/send/`. Register a file without uploading its bytes: `fetch('/transfer/send/' + document.getElementById('send-form').getAttribute('hx-post').split('/')[3] + '/files/', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': getCookie('csrftoken')}, body: JSON.stringify({name: 'qa-paused.txt', size: 1200, client_last_modified: 1700000000000})}).then(r => r.status)` | Returns `201`. |
| 2 | Note the draft id (the 4th path segment of the form's `hx-post`, as above) and open `/transfer/send/?resume=<draft id>`. | One row "qa-paused.txt (1.2 KB)" with the status text **Paused** (no check); hovering the row shows "Select the same file again to resume uploading it." **Send** is disabled. |
| 3 | Add `qa-report.txt` again (3,000 bytes) so the transfer has a finished file. Then set Recipients `qa.recipient2@example.com` and click **Send**. | A browser confirm dialog: "Some files haven't finished uploading and will be left out of this transfer. Send anyway?" Click **Cancel**: nothing is sent, you stay on the page. |
| 4 | Remove the `qa-report.txt` row. Add `qa-paused.txt` through the file input with **exactly** the content and `lastModified: 1700000000000` from Test data. | The existing Paused row is reused (no second row): it shows progress and then the green check. **Send** is enabled. |
| 5 | Click **Send**. | No confirm dialog this time; the sent page opens. Record the slug as `SLUG_C`. |

### FT-11 Not enough credits; resuming an unfinished upload from the dashboard

**Purpose:** a sender below the 1-credit minimum can upload but not send, and the dashboard
offers to resume the unfinished draft.
**Preconditions:** visitor window, log in there as `qa.broke@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | Go to `/transfer/send/`. | "Your balance: 0 credits. Sending needs at least 1. Buy credits." -- **Buy credits** links to `/billing/credits/`. |
| 2 | Add `qa-broke.txt`; Recipients `qa.broke.recipient@example.com`; click **Send**. | The upload succeeds (green check). The red box shows "You need at least 1 credit to send a transfer." You stay on the send page. |
| 3 | Open `/__e2e__/mail/?to=qa.broke.recipient@example.com`. | "No emails." |
| 4 | Go to `/transfer/`. | "Your transfers" with the empty state **No transfers yet**, "Send a file to anyone with a link that expires." and a **Send files** button (to `/transfer/send/`), and a banner above the tabs: "You have an unfinished upload." with a **Resume it** link. |
| 5 | Click **Resume it**. | `/transfer/send/?resume=<uuid>` opens with the `qa-broke.txt` row already listed with a green check and **Send** enabled. |

### FT-12 Another user's transfer is not reachable

**Purpose:** dashboard actions and pages on someone else's transfer answer 404 and change nothing.
**Preconditions:** visitor window still logged in as `qa.broke`; `TRANSFER_A_ID` from FT-07.

| # | Action | Expected result |
|---|---|---|
| 1 | Go to `/transfer/sent/<TRANSFER_A_ID>/`. | A 404 "Page not found" response; no link or recipient of Transfer A is shown. |
| 2 | On `/transfer/`, run: `(async () => { const t = document.cookie.match(/csrftoken=([^;]+)/)[1]; const id = '<TRANSFER_A_ID>'; const out = {}; for (const p of ['disable', 'reenable', 'delete', 'settings', 'recipients']) { const body = new URLSearchParams({expiry_choice: 'none', recipients: 'x@example.com'}); out[p] = (await fetch('/transfer/' + id + '/' + p + '/', {method: 'POST', headers: {'X-CSRFToken': t, 'HX-Request': 'true'}, body})).status; } return out; })()` | Every status is `404`. |
| 3 | Go to `/transfer/send/?resume=<TRANSFER_A_ID>`. | qa.broke's own send page (its `qa-broke.txt` draft or an empty one); nothing of Transfer A appears. |
| 4 | Log out of the visitor window. In the main window (qa.user) open `/transfer/`. | Transfer A is still **ACTIVE** with its 2 recipients and 10 max downloads. |

## Dashboard

### FT-13 Transfer list and Active/Ended filters

**Purpose:** the dashboard lists sent transfers with their details and filters them.
**Preconditions:** main window as `qa.user`; FT-07, FT-09, FT-10 done.

| # | Action | Expected result |
|---|---|---|
| 1 | Go to `/transfer/`. | Heading **Your transfers**, a **New transfer** button, tabs **Active** (highlighted) and **Ended**. No "You have an unfinished upload." banner. Three rows, newest first: `qa-paused.txt` (C), `qa-limit.txt` (B), `qa-report.txt` (A). No draft or "Untitled transfer" rows. |
| 2 | Read row A. | "2 files · sent YYYY-MM-DD h:mm AM/PM · ACTIVE" (local time; status rendered uppercase), then "Expires: <30 days ahead, local time> · Downloads: 0 / 10 (10 left) · Credits charged: 0". Buttons: **Copy link**, **Disable**, **Manage**, **Delete**, on their own line at the bottom of the card, right-aligned, below the details (in every row, however short or long its name, on the **Requests** tab too). Page title "File Transfer - ZipTrigo". |
| 3 | Read row B. | "1 file · sent ... · ACTIVE", "Expires: <MM/15/YYYY>, 11:59 PM (local, the account's format) · Downloads: 0 / 1 (1 left) · Credits charged: 0". |
| 4 | Read row C. | "1 file · ... · ACTIVE", "Expires: Never · Downloads: 0 · Credits charged: 0" (no "/ max" part). |
| 5 | Click **Ended**. | The list swaps without a full reload to the empty state **No ended transfers** with "Transfers that expire or are deleted appear here." (no button); the URL becomes `/transfer/?filter=ended`; the **Ended** tab is now the highlighted one (`aria-selected="true"`). |
| 6 | Click **Active**. | The three rows come back, URL `/transfer/?filter=active`, **Active** highlighted. |
| 7 | Open `/transfer/?filter=ended` directly, then `/transfer/?filter=active`. | Same results as steps 5 and 6, with the matching tab highlighted. |

### FT-14 Copy link on a row

**Purpose:** the row's Copy link button copies the public link.
**Preconditions:** FT-13.

| # | Action | Expected result |
|---|---|---|
| 1 | Click **Copy link** on row A. | The download link `http://localhost:8765/t/<SLUG_A>/` is copied to the clipboard (check with `navigator.clipboard.readText()` if allowed, or paste into the Recipients box of the send page) and the button label reads **Copied** for about two seconds before going back to **Copy link**. |
| 2 | Check the console. | No errors. |

### FT-15 Manage panel contents

**Purpose:** the Manage panel shows the current settings, recipients and actions.
**Preconditions:** FT-13.

| # | Action | Expected result |
|---|---|---|
| 1 | Click **Manage** on row A. | A panel opens below the row with two columns. Click again closes it; open it again. |
| 2 | Read the left column. | "Expiry & limits"; **Expiry** select with "Set a date" selected and a date button showing A's expiry date; "Max downloads (blank = uncapped)" holding `10`; "Password (none; leave blank to keep it unchanged)" (empty input); a "Remove password" checkbox; **Save**. |
| 3 | Read the right column. | "Recipients": `qa.recipient1@example.com` and `qa.recipient2@example.com`, each with a **Resend** link; "Add recipients" textarea with placeholder `one@example.com` and an **Add** button. No "Download log" section (nothing downloaded yet). |

### FT-16 Resend is refused during the cooldown

**Purpose:** a recipient can't be re-emailed within 10 minutes of the last email.
**Preconditions:** FT-15, less than 10 minutes since FT-07 (otherwise see FT-37).

| # | Action | Expected result |
|---|---|---|
| 1 | In row A's Manage panel click **Resend** next to `qa.recipient1@example.com`. | Row A re-renders (the panel closes) with a red message at its top: "This recipient was emailed recently; you can resend in N minutes." with N between 1 and 10. |
| 2 | Open `/__e2e__/mail/?to=qa.recipient1@example.com`. | Still no second `qa-report.txt and 1 more file` email (one for A; the other one in the mailbox is B's `qa-limit.txt`). |

### FT-17 Add recipients

**Purpose:** new recipients are validated, capped, de-duplicated against existing ones and emailed.
**Preconditions:** FT-16.

| # | Action | Expected result |
|---|---|---|
| 1 | Open Manage on row A, leave "Add recipients" empty and click **Add**. | Row A shows the red message "This field is required." |
| 2 | Open Manage, enter `bad@` and click **Add**. | Red message: `"bad@" is not a valid email address.` |
| 3 | Open Manage, enter `qa.recipient2@example.com, qa.recipient3@example.com` and click **Add**. | Row A re-renders without an error. Open Manage: the recipients are qa.recipient1, qa.recipient2 and qa.recipient3 (no duplicate of recipient2). |
| 4 | Open `/__e2e__/mail/?to=qa.recipient3@example.com` and `?to=qa.recipient2@example.com`. | recipient3 has one email `qa-report.txt and 1 more file` with the A link; recipient2 still has only its original one. |
| 5 | Open Manage, fill its "Add recipients" textarea with 18 new addresses (`document.querySelector('#transfer-row-<TRANSFER_A_ID> textarea[name=recipients]').value = Array.from({length: 18}, (_, i) => 'qa.extra' + (i + 1) + '@example.com').join('\n')`) and click **Add**. | Red message: "A transfer can have at most 20 recipients." (3 + 18 = 21). Manage still lists 3 recipients and no `qa.extra*` address got an email. |

### FT-18 Change expiry and max downloads

**Purpose:** the settings form updates the transfer and reports invalid input.
**Preconditions:** FT-17.

| # | Action | Expected result |
|---|---|---|
| 1 | Open Manage on row A; set Expiry "15 days" and Max downloads `5`; click **Save**. | Row A re-renders: "Expires: <now + 15 days, local time> · Downloads: 0 / 5 (5 left)". |
| 2 | Open Manage; set Expiry "Set a date", open the date button, click **Clear**, click **Save**. | Red message "Provide a date for a custom expiry."; the row's expiry is unchanged. |
| 3 | Open Manage; set Expiry "No expiration"; Save. | "Expires: Never". |
| 4 | Open Manage; set Expiry "Set a date" and pick the 20th of next month; Save. | "Expires: <MM/20/YYYY>, 11:59 PM" (local). |
| 5 | Open Manage; clear Max downloads (blank) and Save; then set it back to `5` and Save. | First "Downloads: 0" with no cap shown, then "Downloads: 0 / 5 (5 left)". |
| 6 | Open Manage; set Expiry "1 day"; Save. | "Expires: <exactly 24 hours from now>" (shortening works the same way as extending). |
| 7 | Open Manage; set Expiry "30 days"; Save. Then set it back to "Set a date", the 20th of next month, and Save (FT-20 expects that date). | First "Expires: <30 days from now>", then the 20th of next month, 11:59 PM again. |
| 8 | Open Manage; type `0` in Max downloads and click **Save**; if the browser's bubble blocks it, run `document.querySelector('#transfer-row-<TRANSFER_A_ID> form[hx-post$="/settings/"]').noValidate = true` and Save again. | Row A re-renders with the red message "Ensure this value is greater than or equal to 1."; the row still reads "Downloads: 0 / 5 (5 left)" and the expiry is unchanged. |

### FT-19 Set and remove the download password

**Purpose:** a password can be added and removed from the dashboard and gates the public page.
**Preconditions:** FT-18; visitor window logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Main window: open Manage on row A, type `Row-Pass-7` in the password field, Save. Open Manage again. | The label reads "Password (set; leave blank to keep it unchanged)". |
| 2 | Visitor window: open `/t/<SLUG_A>/`. | The file list is visible with a **Locked** badge on each file instead of Download, no "Download all (.zip)" button, and the text "This transfer is password protected. Enter the password to download." with a password input and **Unlock**. Don't unlock. |
| 3 | Main window: open Manage, leave the password blank, change Max downloads to `6`, Save; open Manage again. | Still "Password (set; ...)" (blank kept it), "Downloads: 0 / 6 (6 left)". Set Max downloads back to `5` and Save. |
| 4 | Main window: open Manage, tick **Remove password**, Save; open Manage. | "Password (none; leave blank to keep it unchanged)". |
| 5 | Visitor window: reload `/t/<SLUG_A>/`. | Each file has a **Download** button and there is a **Download all (.zip)** button; no password form. |

## Public download page

### FT-20 Download page and a single-file download

**Purpose:** the public page shows the transfer and serves a file, and the sender is notified.
**Preconditions:** FT-19; visitor window logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: `/t/<SLUG_A>/`. | Title "qa-report.txt - ZipTrigo". Heading **qa-report.txt**, the message on two lines ("Hello from QA." / "Second line."), "Available until <Mon 20, YYYY>, 11:59 PM" (the public wording, local time). |
| 2 | Read the file list. | Sorted by name: `qa-notes.txt` "1.5 KB" and `qa-report.txt` "2.9 KB", each with **Download**. Below: **Download all (.zip)** and, under a divider, a small "Report this transfer" link. Under the "Available until" line (on the same row from `sm` up, at the right) a subtle **QR code** button (FT-53). |
| 3 | Click **Download** for `qa-report.txt`. | The browser saves a file named `qa-report.txt` (3,000 bytes, 2,999 `R` characters and a newline). In the network log the request went to `/t/<SLUG_A>/files/<id>/` and was redirected (302) to a presigned URL on `http://localhost:4566/` (the bucket). Run `ftFetch('<that presigned URL>')` (see Test data; it doesn't count a download): status 200, `bytes` 3000, `sha256` `d47d8e2f...20d5e6` as in Test data. |
| 4 | Open `/__e2e__/mail/?to=qa.user@example.com`. | Newest email subject `"qa-report.txt" was downloaded`, body `Someone just downloaded "qa-report.txt" from your transfer "qa-report.txt".` and "Manage this transfer: http://localhost:8765/transfer/". Click that link in the main window: the dashboard opens. |
| 5 | Visitor window: devtools, Network: the response headers of `/t/<SLUG_A>/`; View source. Also check a made-up `/t/nope/` (the neutral page). | Both answer with `X-Robots-Tag: noindex, nofollow` and carry `<meta name="robots" content="noindex">` in the head (every `/t/` answer carries the header, set by a middleware: JSON endpoints, redirects, a 404, a missing-slash redirect and errors included, while the meta is on the HTML pages; the website's robots.txt leaves `/t/` crawlable so crawlers see it). |

### FT-21 Download all as a zip

**Purpose:** "Download all" builds the zip, then serves it as one download.
**Preconditions:** FT-20.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: click **Download all (.zip)**. | The button is replaced by "Preparing the zip..." with a spinner, which polls every 2 s and turns into a **Download all (.zip)** link. (On this server the zip is built during the first request, so the link may appear at once.) No "Could not prepare the zip." message. |
| 2 | Click the **Download all (.zip)** link. | A file `all.zip` downloads (from a presigned URL on the bucket). If you can inspect it (`unzip -l`, `python3 -m zipfile -l`): it contains exactly `qa-notes.txt` (1,500 bytes) and `qa-report.txt` (3,000 bytes), stored uncompressed, with their original content and today's date. Otherwise run FT-40 step 6's name-check snippet on the presigned zip URL from the network log, with the names `qa-notes.txt` and `qa-report.txt`: a little over 4,500 bytes and both names `true`. |
| 3 | Open `/__e2e__/mail/?to=qa.user@example.com`. | Newest email subject `"all files" was downloaded`. |

### FT-22 Download log on the dashboard

**Purpose:** downloads are counted and listed on the sender's dashboard.
**Preconditions:** FT-21 (exactly two downloads of A so far).

| # | Action | Expected result |
|---|---|---|
| 1 | Main window: reload `/transfer/`. | Row A: "Downloads: 2 / 5 (3 left)". |
| 2 | Open Manage on row A. | A **Download log** section lists two entries, newest first: "All files (zip)" then "qa-report.txt", each with a `YYYY-MM-DD h:mm AM/PM` time and the IP (`127.0.0.1` or `::1`). |

### FT-23 Password gate

**Purpose:** a protected transfer refuses a wrong password, accepts the right one, and the direct
file URL is gated too.
**Preconditions:** FT-09 (`SLUG_B`, password `Open-Sesame-42`); visitor window logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: `/t/<SLUG_B>/`. | Heading **qa-limit.txt**, "Available until <Mon 15, YYYY>, 11:59 PM" (public wording, local), the file `qa-limit.txt` "500 bytes" with **Locked**, the password prompt and **Unlock**. No "Download all" (single file). |
| 2 | Enter `wrong-password` and click **Unlock**. | The page re-renders (URL `/t/<SLUG_B>/unlock/`) with "Incorrect password." under the input; files still **Locked**. |
| 3 | Enter `Open-Sesame-42` and click **Unlock**. | Redirected to `/t/<SLUG_B>/`; the file now has a **Download** button; no password form. |
| 4 | Copy the Download link's `href` (do **not** click it). Open that href in a third clean context (or clear the visitor window's cookies and open it there). | Redirected to `/t/<SLUG_B>/` with the file **Locked** -- the direct URL doesn't bypass the password, and nothing downloads. If you cleared the visitor window's cookies, unlock B again with `Open-Sesame-42` before FT-24. |
| 5 | In that clean (locked) context, click **Report this transfer**. | The report form opens without asking for the password (reporting works for anyone with the link). Don't submit it. |

### FT-53 QR code on the download page

**Purpose:** the public download page offers a **QR code** button that pops up a code of the page's
own link (issue #267), and a transfer with no expiry says nothing about expiry.
**Preconditions:** FT-23 (B still available, with 0 downloads: this case runs before FT-24 ends it),
FT-20 (A, with an expiry) and FT-10 (`SLUG_C`, no expiry, still available: FT-26 ends it); visitor
window logged out. A phone, or a QR reader in the browser tool, helps; without one
check the image and the link text.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: `/t/<SLUG_A>/`. | A subtle **QR code** button with a small QR icon next to the "Available until ..." line. No popup is visible. |
| 2 | Click **QR code**. | A popup fades in over a dimmed, slightly blurred page: title "QR code", "Scan it with a phone to open this download page.", a black-on-white QR image about 240 px square, the full link `http://localhost:8765/t/<SLUG_A>/` (the site's configured base URL, in a monospace line that wraps rather than overflowing) and a **Close** button. Keyboard focus is on **Close** (visible ring). |
| 3 | If you can decode the image (a QR reader, `zbarimg`, or save it from the page: right-click > save image) read it. | It decodes to exactly `http://localhost:8765/t/<SLUG_A>/`. The image has the alt text "QR code of the link to this download page". |
| 4 | Press Tab and Shift+Tab. | Focus stays on **Close** (the popup is the only thing reachable). |
| 5 | Press Escape. | The popup fades out; focus is back on the **QR code** button. |
| 6 | Open it again and click on the dimmed backdrop outside the panel; open it again and click **Close**. | Both close it and return focus to the button. Clicking inside the panel (on the image or the text) does not close it. |
| 7 | Open `/t/<SLUG_B>/` (password protected, locked) and click **QR code**. | The popup works the same and shows `http://localhost:8765/t/<SLUG_B>/`: the code is the page's link, which still asks for the password; the file stays **Locked**. |
| 8 | Open `/t/<SLUG_C>/` (no expiry). | There is **no** "No expiration" or "Available until" text anywhere on the page. The **QR code** button sits on its own under the title, left-aligned, with normal spacing before the file list. Its popup works. |
| 9 | Emulate dark mode, then a 375 px wide viewport, and open the popup on `/t/<SLUG_A>/`. | Dark mode: a dark panel with readable text and Close button, and the QR image still black on white (it must scan). At 375 px: the panel fits with a margin on both sides, the image and the link line do not overflow, the page behind does not scroll sideways. On the page itself the button wraps under the expiry line rather than overflowing. |
| 10 | Open `/t/AAAAAAAAAAAAAAAAAAAAAA/` (unknown slug). | The neutral "This transfer is no longer available" page (404): no QR code, no button. |
| 11 | Main window: `/transfer/`. | Dashboard rows still say "Expires: Never" for a transfer with no expiry and the Expiry select still offers "No expiration" (only the public page lost the wording). |

### FT-24 Max downloads reached: the neutral page

**Purpose:** the download that reaches the limit works, and the link is unavailable afterwards.
**Preconditions:** FT-23 (B unlocked in the visitor window, 0 downloads so far).

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: on `/t/<SLUG_B>/` (unlocked), click **Download**. | `qa-limit.txt` downloads (500 bytes). Record the presigned URL it was redirected to (network log) as `URL_B`. |
| 2 | Define `ftFetch` (Test data) and run `ftFetch('<URL_B>')`. | 200, 500 bytes: the files of a transfer that just reached its limit stay in the bucket for a while (deferred deletion, so this very download can finish); FT-41 checks that they go later. |
| 3 | Reload `/t/<SLUG_B>/`. | Title "Transfer unavailable - ZipTrigo": heading **This transfer is no longer available** and "The link may have expired, reached its download limit, or been removed." It does not say which. |
| 4 | Main window: `/transfer/`, then the **Ended** tab. | B is no longer under Active. Under Ended: "1 file · sent ... · EXPIRED", "Ended: <date and time>" (not "Expires:"), "Downloads: 1 / 1 (0 left)", and **no buttons at all** (no Copy link, Disable, Manage or Delete: an ended transfer has no working link). |
| 5 | Open `/__e2e__/mail/?to=qa.user@example.com`. | An email `"qa-limit.txt" was downloaded`. |

### FT-25 Disable and re-enable

**Purpose:** disabling makes the link unavailable; re-enabling restores it.
**Preconditions:** main window on `/transfer/` (Active tab); visitor window logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Main window: click **Disable** on row A. | Row A re-renders in place: status **DISABLED**, a **Re-enable** button instead of Disable, **Manage** and **Delete** still there. Reloading keeps A in the Active tab. |
| 2 | Visitor window: open `/t/<SLUG_A>/`. | The same neutral "This transfer is no longer available" page as in FT-24. |
| 3 | Main window: click **Re-enable** on row A. | Row A shows **ACTIVE** again with **Disable**; no error. |
| 4 | Visitor window: reload `/t/<SLUG_A>/`. | The download page with both files is back. |

### FT-26 Delete now

**Purpose:** delete now asks for confirmation, ends the transfer and removes the link.
**Preconditions:** main window on `/transfer/`; visitor window logged out; `SLUG_C` from FT-10.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: open `/t/<SLUG_C>/`, define `ftFetch` and run `ftFetch(document.querySelector('a[href*="/files/"]').href)` (one download of C). | 200, 1,200 bytes, `text` is 1,199 `P`s and a newline (the resumed upload of FT-10 stored the right bytes). Record the returned `url` as `URL_C`. |
| 2 | Main window: click **Delete** on row C (`qa-paused.txt`). | A browser confirm dialog: "Delete this transfer now? Its files will be removed immediately." Click **Cancel**: nothing changes. |
| 3 | Click **Delete** again and confirm with **OK**. | Row C re-renders in place with status **DELETED**, "Ended: <date and time>" and no buttons. |
| 4 | Reload `/transfer/`; open **Ended**. | C is gone from Active and listed under Ended as **DELETED** next to B (**EXPIRED**). |
| 5 | Visitor window: open `/t/<SLUG_C>/`. | The neutral "This transfer is no longer available" page. |
| 6 | Open `/__e2e__/mail/?to=qa.user@example.com`. | No email about C's files being deleted (`Files for "qa-paused.txt" have been deleted` must **not** appear: delete-now doesn't notify). There is a `"qa-paused.txt" was downloaded` from step 1. |
| 7 | Open `URL_C` in a new tab (it is still within its 15 minutes). | The bucket answers an S3 error (`NoSuchKey`, HTTP 404) instead of the file: delete now really removed the object. (If more than 15 minutes passed the URL itself has expired -- `AccessDenied`/403 -- which proves nothing; note it.) |

### FT-27 Unknown slug and the neutral page

**Purpose:** every unavailable case looks identical and answers 404.
**Preconditions:** visitor window; FT-24 and FT-26 done.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/t/AAAAAAAAAAAAAAAAAAAAAA/`. | The neutral "This transfer is no longer available" page. |
| 2 | In the console run `Promise.all(['/t/AAAAAAAAAAAAAAAAAAAAAA/', '/t/<SLUG_B>/', '/t/<SLUG_C>/'].map(u => fetch(u).then(r => r.status)))`. | `[404, 404, 404]`. |
| 3 | Compare the three pages visually (unknown, expired B, deleted C). | Identical heading and text; nothing reveals why. |

### FT-28 Report this transfer: validation and success

**Purpose:** anyone with the link can report a transfer; bad input is refused.
**Preconditions:** visitor window logged out; A is active and unlocked (FT-25).

| # | Action | Expected result |
|---|---|---|
| 1 | On `/t/<SLUG_A>/` click **Report this transfer**. | A form expands: **Reason** select (Malware, Copyright infringement, Illegal content, Phishing or spam, Other; "Malware" preselected), **Details (optional)** textarea, **Your email (optional)** with "In case we need to follow up. We won't share it with the sender.", and **Submit report**. No password is asked for. |
| 2 | Type `not-an-email` in Your email and click **Submit report**. | The browser's own email-format bubble blocks the submit. |
| 3 | Run `document.querySelector('#report-box form').noValidate = true`, then click **Submit report** again. | The form re-renders with "Enter a valid email address." under Your email. |
| 4 | Clear the email. Run `document.querySelector('#report-box select[name=reason]').add(new Option('Bogus', 'bogus', true, true))`, then **Submit report**. | "Select a valid choice. bogus is not one of the available choices." under Reason. |
| 5 | Reload the page, open the form, choose "Phishing or spam", Details `QA test report, please ignore.`, email `qa.reporter@example.com`, **Submit report**. | The form is replaced by a green "Thank you, your report has been submitted." |
| 6 | Reload `/t/<SLUG_A>/`. | The download page still works (a report alone doesn't hide a transfer). |
| 7 | Main window: reload `/transfer/`. | Row A shows no hold / takedown message and nothing about the reporter. |

### FT-29 A repeat report within 10 minutes is refused

**Purpose:** the same visitor can't report the same transfer twice in a row.
**Preconditions:** FT-28 step 5 less than 10 minutes ago.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: on `/t/<SLUG_A>/` open the report form, choose "Other", **Submit report**. | A red box at the top of the form: "You already reported this transfer recently. Thank you." No green confirmation. |

## Anonymous sending

### FT-30 Anonymous sending is off by default

**Purpose:** with the default settings the anonymous page is unavailable, and a logged-in visitor
is sent to the normal page.
**Preconditions:** fresh-database default settings; visitor window logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: open `/transfer/send/anon/`. | Title "Send files - ZipTrigo", heading **Sending without an account isn't available right now**, and "Log in to send files." where **Log in** links to `/account/login/?next=/transfer/send/`. `fetch('/transfer/send/anon/').then(r => r.status)` returns `404`. |
| 2 | Main window (logged in as qa.user): open `/transfer/send/anon/`. | Redirected to `/transfer/send/` (the normal send page). |

### FT-31 Switch anonymous sending on in the admin

**Purpose:** the superuser can enable anonymous sending.
**Preconditions:** main window.

| # | Action | Expected result |
|---|---|---|
| 1 | Main window: log out, then log in as `qa.admin@example.com` (site login, or `/admin/login/`). Open `/admin/file_transfer/filetransfersettings/`. | Redirected straight to the change form `/admin/file_transfer/filetransfersettings/1/change/` ("File transfer settings"). |
| 2 | Check the anonymous fields. | **Anonymous enabled** is unchecked; anonymous max files `20`, max recipients `10`, max transfers per IP per day `5`, and allowed expiry days `1,5,15,30`. |
| 3 | Tick **Anonymous enabled** and click **Save**. | A success message saying the file transfer settings were changed successfully; reopening the page shows the box ticked. |

### FT-32 Anonymous send page and validation

**Purpose:** the anonymous page has its own limits and fields and validates like the logged-in one.
**Preconditions:** FT-31; visitor window logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: open `/transfer/send/anon/`. | Heading **Send files**; "Sending without an account is free, within limits: up to 20 files, 5.0 GB total, 10 recipients. Log in for higher limits and a dashboard." (**Log in** -> `/account/login/?next=/transfer/send/`). The same drop zone, **Choose files** and **Add folder** buttons. |
| 2 | Read the form. | **Your email** (help "We'll email you a code to confirm before anything is sent."), **Recipients** with the same help text, **Message**, **Expiry** with only "1 day", "5 days", "15 days", "30 days" (no "Set a date", no "No expiration"), **Max downloads**, "Password (optional, cannot be changed later)". There is **no** "Email me when a file is downloaded" checkbox. **Send** is disabled. |
| 3 | Add `qa-anon.txt` (800 bytes). | Row "qa-anon.txt (800 bytes)" reaches the green check; **Send** is enabled; the URL does **not** gain `?resume=`. |
| 4 | Reload the page. | The same draft comes back: the `qa-anon.txt` row with a green check. |
| 5 | Your email `qa.anon.sender@example.com`; Recipients: 11 addresses (`Array.from({length: 11}, (_, i) => 'qa.anon' + (i + 1) + '@example.com').join('\n')`); **Send**. | Red box: "A transfer can have at most 10 recipients." |
| 6 | Recipients `qa.anon.recipient@example.com, oops`; **Send**. | Red box: `Recipients: "oops" is not a valid email address.` |
| 7 | Change Your email to `not-an-email` and click **Send**. | The browser's email-format bubble blocks the submit. Set it back to `qa.anon.sender@example.com`. |

### FT-33 Anonymous confirmation by code

**Purpose:** nothing is sent until the sender's email is confirmed; the code works, a wrong code
and an early resend are refused.
**Preconditions:** FT-32 (visitor window, `qa-anon.txt` uploaded).

| # | Action | Expected result |
|---|---|---|
| 1 | Recipients `qa.anon.recipient@example.com`, Expiry "5 days", click **Send**. | The page reloads to `/transfer/send/anon/` (title "Confirm your transfer - ZipTrigo") showing **Confirm your email**: "We've sent a code and a confirmation link to qa.anon.sender@example.com. Enter the code below, or click the link in the email -- either confirms the transfer." A box with "Enter the 6-digit code we emailed to qa.anon.sender@example.com", a code input, **Confirm** and **Resend code**. |
| 2 | Open `/__e2e__/mail/?to=qa.anon.recipient@example.com`. | "No emails." (nothing sent before confirmation). |
| 3 | Open `/__e2e__/mail/?to=qa.anon.sender@example.com`. | Subject "Confirm your ZipTrigo file transfer". Body: "Someone (hopefully you) is sending files through ZipTrigo.", "Enter this code on the page you were sending from: NNNNNN" (6 digits), "Or click this link to confirm instead: http://localhost:8765/transfer/send/anon/<uuid>/confirm/link/<token>/" and "This code expires in 30 minutes. ...". The HTML body (source) has the code in `<strong>` and the link as an `<a href>` to the same URL. Note the code. |
| 4 | Back on the confirm page click **Resend code** right away. | A red message in the box: "Please wait Ns before requesting another code." (N up to 60). The mailbox still has only one confirmation email. |
| 5 | Enter a wrong 6-digit code (e.g. `000000`, or `111111` if that is the real one) and click **Confirm**. | Under the input: "That code is not right. 4 attempts left." Still on the confirm page. |
| 6 | Enter the real code and click **Confirm**. | Navigates to `/transfer/sent/anon/<uuid>/`: heading **Your transfer is on its way**, "We emailed the recipients and sent you a copy, with a link to manage this transfer. Here's the download link too:", the link `http://localhost:8765/t/<slug>/` with **Copy** (the label turns into **Copied** for two seconds after a click), and "Create an account and this transfer -- and any others sent from qa.anon.sender@example.com -- will show up in your dashboard next time you log in." (**Create an account** -> `/account/register/`). Record the slug as `ANON_SLUG_1`. |
| 7 | Mailbox `?to=qa.anon.recipient@example.com`. | One email `qa-anon.txt` with "This link expires on ..." about 5 days ahead. |
| 8 | Mailbox `?to=qa.anon.sender@example.com`. | Newest email `Your transfer "qa-anon.txt" is on its way`: sent to `qa.anon.recipient@example.com`, the download link, and "Manage this transfer (disable it, or see how many times it was downloaded) -- keep this link, it's the only way to manage this transfer: http://localhost:8765/t/<ANON_SLUG_1>/manage/<token>/". Record that URL as `ANON_MANAGE_URL`. |
| 9 | Visitor window: open `/transfer/send/anon/` again. | Redirected to the same `/transfer/sent/anon/<uuid>/` page (this session's transfer is active; a new anonymous send isn't offered until it is disabled or ends -- note this as a UX observation). |
| 10 | Main window (logged in, a different session): open the visitor's `/transfer/sent/anon/<uuid>/` URL. | 404 -- only the sending (or confirming) browser may see this page. |

### FT-34 Anonymous manage link

**Purpose:** the emailed manage link shows the transfer and can disable it; a wrong token can't.
**Preconditions:** FT-33.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: open `ANON_MANAGE_URL` with the last character of the token changed. | The neutral "This transfer is no longer available" page. |
| 2 | Open the real `ANON_MANAGE_URL`. | Title "Manage your transfer - ZipTrigo", heading **qa-anon.txt**, "Status: ACTIVE", "Downloaded 0 times." (no stray space before the full stop), "Expires: <5 days ahead, local time>.", and a red **Disable this transfer** button. |
| 3 | Click **Disable this transfer**. | A confirmation dialog opens (the shared modal, not a browser dialog): title "Disable this transfer?", text "The download link stops working for everyone, and it can't be turned back on.", buttons **Cancel** and **Disable**. Press **Cancel** (or Escape): nothing changes and the status stays ACTIVE. Click **Disable this transfer** again and **Disable**. Back on the same manage URL: "Status: DISABLED", and "This transfer is disabled -- the link no longer works." instead of the button. |
| 4 | Open `/t/<ANON_SLUG_1>/`. | The neutral "This transfer is no longer available" page. |
| 5 | Open `/transfer/send/anon/`. | A fresh, empty anonymous send page (the disabled transfer no longer holds the session). |

### FT-35 Anonymous confirmation by link, from another browser

**Purpose:** the emailed link only shows a button on GET, confirms on POST, works from a different
browser session, and a bad token is refused.
**Preconditions:** FT-34 (visitor window on an empty anonymous send page); main window logged in
(as qa.admin after FT-31 -- that's fine, it just needs to be a different session).

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: add `qa-anon-link.txt`; Your email `qa.user@example.com`; Recipients `qa.anon.recipient2@example.com`; Expiry "1 day"; **Send**. | The **Confirm your email** page for `qa.user@example.com`. |
| 2 | Open `/__e2e__/mail/?to=qa.user@example.com` and copy the link from the newest "Confirm your ZipTrigo file transfer" email. | -- |
| 3 | Main window: open the link with its token's last character changed. | Title "Confirm your transfer - ZipTrigo", heading **Confirm your transfer**, "Press the button below to confirm this transfer was sent by you. Nothing is sent to your recipients until you do." and a **Confirm this transfer** button. (A GET never checks or uses the token.) |
| 4 | Click **Confirm this transfer**. | The page shows a red box "This confirmation link is invalid or has expired." and no button. Mailbox `?to=qa.anon.recipient2@example.com` is still empty. |
| 5 | Main window: open the real link. | The same **Confirm your transfer** page with the button. Mailbox `?to=qa.anon.recipient2@example.com` is still empty (opening the link alone confirms nothing). |
| 6 | Click **Confirm this transfer**. | Redirected to `/transfer/sent/anon/<uuid>/` ("Your transfer is on its way") in the main window. |
| 7 | Mailbox `?to=qa.anon.recipient2@example.com`. | One email `qa-anon-link.txt`. |
| 8 | Visitor window: reload `/transfer/send/anon/`. | Redirected to the same anonymous sent page (the confirm-code page is gone). |
| 9 | Main window: open the real confirmation link again. | Redirected straight to the sent page (already confirmed); no second confirmation, no second recipient email. |

### FT-36 Logged-in visitors and claim on login

**Purpose:** a logged-in user never gets the free anonymous page, and an anonymous transfer sent
from a confirmed account's address joins that account's dashboard at login.
**Preconditions:** FT-35 (anonymous transfer from `qa.user@example.com`).

| # | Action | Expected result |
|---|---|---|
| 1 | Main window: log out, then log in as `qa.user@example.com`. | Logged in. |
| 2 | Open `/transfer/send/anon/`. | Redirected to `/transfer/send/` (anonymous sending is on, but not for a logged-in user). |
| 3 | Open `/transfer/`. | A new row `qa-anon-link.txt`: "1 file · sent ... · ACTIVE", "Expires: <1 day ahead, local time> · Downloads: 0 · Credits charged: 0", with Copy link / Disable / Manage / Delete. |
| 4 | Open Manage on that row. | Recipients: `qa.anon.recipient2@example.com` with Resend. |

### FT-37 Resend after the cooldown

**Purpose:** a resend works once 10 minutes have passed, and a second one is refused again.
**Preconditions:** main window as qa.user; at least **10 minutes** since Transfer A was sent
(FT-07) -- wait if needed (compare with the time in row A's "sent" line).

| # | Action | Expected result |
|---|---|---|
| 1 | On `/transfer/` open Manage on row A and click **Resend** next to `qa.recipient1@example.com`. | Row A re-renders with a green status line at its top (`role="status"`): "Sent the email to qa.recipient1@example.com again." and no error. |
| 2 | Mailbox `?to=qa.recipient1@example.com`. | A new email `qa-report.txt and 1 more file` on top, with the same A link. |
| 3 | Open Manage again and click **Resend** for `qa.recipient1@example.com` once more. | Red message: "This recipient was emailed recently; you can resend in 10 minutes." No further email. |

### FT-38 A network error during an upload is shown on the file's row

**Purpose:** a dropped connection no longer opens a blocking alert; the row says what happened and
offers to resume.
**Preconditions:** the main window as `qa.user`, on a fresh `/transfer/send/`. Run the "Break the
upload of one part" snippet (Test data) with `window.__ftBlock = /partNumber=/` so every part PUT
to the bucket fails (mark the case BLOCKED if the tool cannot run JavaScript or block requests).

| # | Action | Expected result |
|---|---|---|
| 1 | Add `qa-net.txt` (3,000 bytes, with the `lastModified` from Test data) through the file input. | No browser dialog at any point. The row's status text becomes **Paused** (not a percentage) and under the row a red line with `role="alert"` reads "Upload interrupted by a network error. Select the same file again to resume." followed by an underlined button **Choose the file**. The row wraps so the line sits on its own line below the name and bar. |
| 2 | Click **Choose the file**. | The file picker opens (the same one as **Choose files**). Cancel it. |
| 3 | Restore the network: `window.fetch = window.__ftFetch;`. Add `qa-net.txt` again with the same size and `lastModified`. | The existing row is reused (no second row): the red line disappears, the progress runs and the row ends with the green check. |
| 4 | Break the network again, add a different file `qa-net2.txt` (800 bytes), then restore it. | Its row shows the same interrupted line; the first row is unaffected. Re-adding `qa-net2.txt` finishes it. |
| 5 | Remove both rows with their trash icons. | The list is empty and **Send** is disabled. |

## Large files on the real bucket

### FT-39 A 70 MiB file in two parts, interrupted after part 1 and resumed after a reload

**Purpose:** a multipart upload of several parts goes to the real bucket with a checksum per part;
after a reload, re-selecting the file uploads only the part that is missing, and the checksum of
the part already there round-trips into the completion.
**Preconditions:** main window as `qa.user`; open `/transfer/send/` without `?resume=` (an empty
draft). The browser must be able to hold a 70 MiB file in memory (mark BLOCKED otherwise).

| # | Action | Expected result |
|---|---|---|
| 1 | Run the "Break the upload of one part" snippet as it is (part 2 only), then "The large file" snippet. | A row "qa-big.bin (70.0 MB)" at 0% while the page hashes both parts (a few seconds). Network: `POST .../files/` 201 with `part_size_bytes` 67108864 and `part_count` 2; one `POST .../files/<id>/parts/` whose body lists parts 1 and 2 with a `checksum_sha256` each, answering two URLs; a `PUT` of 67,108,864 bytes to the bucket's `...partNumber=1...` URL, 200; the row reaches **50%**. Then the row turns **Paused** with the red line "Upload interrupted by a network error. Select the same file again to resume." and **Choose the file**. The URL now has `?resume=<draft id>`; **Send** is disabled. |
| 2 | Reload the page. | The URL keeps `?resume=`. One row "qa-big.bin (70.0 MB)" with **Paused** (tooltip "Select the same file again to resume uploading it."); **Send** disabled with its hint. The reload also dropped the fetch override. |
| 3 | Run "The large file" snippet again (same name, size, content and `lastModified`). | No second row. Network: `POST .../files/<id>/resume/` 200 with `restarted: false`, `part_count: 2` and `uploaded_parts` holding exactly part 1 (`size` 67108864, an `etag`, a non-empty `checksum_sha256`); the row starts at 50%; exactly **one** `PUT`, to `...partNumber=2...` (6,291,456 bytes), 200; then `POST .../complete/` 200 whose body lists both parts with their ETags and checksums. The row ends with the green check; **Send** is enabled. No console or CORS errors. |
| 4 | Add three files in one run of the add snippet: `qa-dup.txt` (10 bytes), `qa-dup.txt` (20 bytes) and `relatório café.txt` (`'Olá\n'`), see Test data. | Three more rows, all reaching the green check: "qa-dup.txt (10 bytes)", "qa-dup.txt (20 bytes)" (two files of the same name are allowed) and "relatório café.txt (5 bytes)", the name shown with its accents. |
| 5 | Recipients `qa.recipient3@example.com`; Expiry "No expiration"; **uncheck** "Email me when a file is downloaded"; **Send**. | The sent page. Record the slug as `SLUG_BIG`. |
| 6 | Mailbox `?to=qa.recipient3@example.com`. | Newest: `qa-big.bin and 3 more files`; body "Sent to you by someone using ZipTrigo.", a blank line, "You have received 4 files:" with "- qa-big.bin", "- qa-dup.txt", "- qa-dup.txt", "- relatório café.txt" (`qa-big.bin` first, the other three in the order the server received them; accents intact), then "Download: http://localhost:8765/t/<SLUG_BIG>/" and **no** "This link expires" line. |

### FT-40 Download the large transfer: bytes, names, and a zip of several parts

**Purpose:** a file assembled from two parts downloads byte for byte, a non-ASCII name survives
the presigned URL, and "Download all" streams every file from the bucket into a zip that is
itself written in parts.
**Preconditions:** FT-39; visitor window logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: `/t/<SLUG_BIG>/`. | Heading **qa-big.bin**, **no** expiry line at all (no "No expiration", no "Available until"; the **QR code** button stands alone, left-aligned, with no empty gap or stray separator), the files sorted by name: `qa-big.bin` "70.0 MB", `qa-dup.txt` "10 bytes" and `qa-dup.txt` "20 bytes" (either order), `relatório café.txt` "5 bytes", each with **Download**, and **Download all (.zip)**. |
| 2 | Define `ftFetch` and run `ftFetch(<the href of qa-big.bin's Download link>)` (counts one download). | `status` 200, `url` a presigned URL on `http://localhost:4566/`, `bytes` 73400320 and `sha256` `24f1c89f87a1ed78b333d3560219a9faa42c74da56497d5eb9275dbcb0eed34a`: the two parts were joined in order. |
| 3 | Click **Download** for `relatório café.txt`. | The browser saves a file named exactly `relatório café.txt` (accents and space kept: not `relat_rio`, not percent-encoded), containing `Olá` and a newline (5 bytes). |
| 4 | Open `/t/<SLUG_BIG>/zip/` directly (before asking for the zip). | Redirected back to `/t/<SLUG_BIG>/`; nothing downloads (no zip yet, so no download is counted). |
| 5 | Click **Download all (.zip)**. | "Preparing the zip..." with a spinner (the request builds a ~70 MiB zip from the bucket: a few seconds), then a **Download all (.zip)** link. No "Could not prepare the zip." |
| 6 | Click the link. | A file named `all.zip` downloads, a little over 73,400,355 bytes (the four files stored uncompressed, 73,400,320 + 10 + 20 + 5, plus headers; more than one 64 MiB part, so the zip was written to the bucket in two parts). If you can inspect it (`unzip -l`, `python3 -m zipfile -l`): exactly the entries `qa-big.bin` (SHA-256 as in step 2), `qa-dup.txt`, `qa-dup (1).txt` (the second file of the same name, renamed; one holds the 10-byte content and the other the 20-byte one) and `relatório café.txt`, dated today. Otherwise run `(async (url) => { const b = new Uint8Array(await (await fetch(url)).arrayBuffer()); const tail = new TextDecoder().decode(b.slice(b.length - 4096)); return { bytes: b.length, names: ['qa-big.bin', 'qa-dup.txt', 'qa-dup (1).txt', 'relatório café.txt'].map((n) => [n, tail.includes(n)]) }; })('<the presigned zip URL from the network log>')`: the size as above and all four names `true`. |
| 7 | Main window: `/transfer/`; open **Manage** on the `qa-big.bin` row. | "4 files · sent ... · ACTIVE", "Expires: Never · Downloads: 3 · Credits charged: 0". Download log, newest first: "All files (zip)", "relatório café.txt", "qa-big.bin". |
| 8 | Mailbox `?to=qa.user@example.com` (wait a minute). | No `"qa-big.bin" was downloaded`, `"relatório café.txt" was downloaded` or `"all files" was downloaded` email: notifications were switched off for this transfer. |

## Scheduled jobs (shell steps)

### FT-41 Expiry reminder, natural expiry, and deleting the files after the last download

**Purpose:** the five-minute expiry job sends the "expires tomorrow" reminder once, ends an expired
transfer with the "files deleted" email, and removes the objects of a transfer that reached its
download limit once that download's URL has had time to expire.
**Preconditions:** main window as `qa.user`; FT-24 (B ended by its one download, `URL_B`); a shell.

| # | Action | Expected result |
|---|---|---|
| 1 | Main window: send transfer E: `qa-expiring.txt`, Recipients `qa.recipient2@example.com`, Expiry "5 days". | The sent page. Record the slug as `SLUG_E`. On `/transfer/` row E reads "Expires: <5 days from now>". |
| 2 | (shell step) Make E due for its reminder (sent 4 days ago, expiring in 12 hours) and B's deferred deletion due (ended 16 minutes ago), then run the job: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.file_transfer.models import Transfer; from apps.file_transfer.jobs import expire_transfers; now = timezone.now(); print(Transfer.objects.filter(slug='<SLUG_E>').update(completed_at=now - timedelta(days=4), expires_at=now + timedelta(hours=12))); print(Transfer.objects.filter(slug='<SLUG_B>').update(ended_at=now - timedelta(minutes=16))); expire_transfers()"` | Prints `1` and `1`, no traceback. |
| 3 | Mailbox `?to=qa.user@example.com`. | Two new emails. `Your transfer is about to expire` (E has no title, so neither the subject nor the first line names it), body `Your transfer expires tomorrow (Mon D, YYYY, h:mm AM/PM UTC).` (about 12 hours from now, in UTC), then `Files:` and `- qa-expiring.txt`, then "Manage this transfer: http://localhost:8765/transfer/". And `Files for "qa-limit.txt" have been deleted`, body `The files for your transfer "qa-limit.txt" have been deleted and are no longer available.` (no link). |
| 4 | Click the reminder's "Manage this transfer" link. | `/transfer/`: row E is still **ACTIVE**, "Expires: <about 12 hours from now>". |
| 5 | Open `URL_B` in a new tab. | An S3 `NoSuchKey` error (404) instead of `qa-limit.txt`: the deferred deletion removed the object. (`AccessDenied`/403 means the URL itself expired: inconclusive, note it.) |
| 6 | (shell step) Run the job again after moving E's expiry into the past: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.file_transfer.models import Transfer; from apps.file_transfer.jobs import expire_transfers; print(Transfer.objects.filter(slug='<SLUG_E>').update(expires_at=timezone.now() - timedelta(minutes=1))); expire_transfers()"` | Prints `1`. |
| 7 | Mailbox `?to=qa.user@example.com` (wait a minute). | One new email, `Files for "qa-expiring.txt" have been deleted` (same body shape as step 3). No second "expires tomorrow" for E and no second `Files for "qa-limit.txt" ...`: each is sent once. |
| 8 | Main window: `/transfer/`, then **Ended**. | E is no longer under Active. Under Ended: `qa-expiring.txt` "**EXPIRED**", "Ended: <just now>", no buttons. |
| 9 | Visitor window: `/t/<SLUG_E>/`. | The neutral "This transfer is no longer available" page (404). |

## Credits: metering and suspension

### FT-42 Set-up: a fresh account with a transfer

**Purpose:** an account whose balance the billing cases can change without touching the seeded
ones.
**Preconditions:** main window; log out of `qa.user`.

| # | Action | Expected result |
|---|---|---|
| 1 | Main window: register at `/account/register/` with Name `QA FT <rand>`, Email `qa.ft.<rand>@example.com` (record as `FT_USER`), Password `FtMeter-4821`. | "Check your email". |
| 2 | Mailbox `?to=<FT_USER>`: open the `Confirm your ZipTrigo account email` link and press **Confirm my email**. | "Email Confirmed!". |
| 3 | Log in as `FT_USER`; open `/billing/credits/`. | "Current balance: 1000 credits" (the welcome credits, line "A gift for your new account"). |
| 4 | Send transfer M from `/transfer/send/`: `qa-meter.txt`, Recipients `qa.recipient1@example.com`, Expiry "No expiration", notifications left on. | The sent page. Record the slug as `SLUG_M`. On `/transfer/` row M: "ACTIVE ... Expires: Never · Downloads: 0 · Credits charged: 0". |

### FT-43 Daily metering charges whole credits (shell step)

**Purpose:** the daily job charges a transfer's storage once per 24 hours, in whole credits, with a
ledger line, and a second run the same day charges nothing.
**Preconditions:** FT-42 (main window as `FT_USER`); a shell.

| # | Action | Expected result |
|---|---|---|
| 1 | (shell step) Make M's day due with one whole credit accrued (3,000 bytes at the default 0.1 credit per GB per day would take millions of days to reach one), then run the job: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from decimal import Decimal; from django.utils import timezone; from apps.file_transfer.models import Transfer; from apps.file_transfer.jobs import meter_transfers; print(Transfer.objects.filter(slug='<SLUG_M>').update(last_billed_at=timezone.now() - timedelta(hours=25), accrued=Decimal('1'))); meter_transfers()"` | Prints `1`, no traceback. |
| 2 | Reload `/transfer/`. | Row M: still **ACTIVE**, "Credits charged: 1". |
| 3 | Open `/billing/credits/`. | "Current balance: 999 credits"; the history's newest line is `Transfer "qa-meter.txt", day 1`, -1. |
| 4 | (shell step) Run the job again without changing anything: `python tests_e2e/ai/manage.py shell -c "from apps.file_transfer.jobs import meter_transfers; meter_transfers()"`. Reload both pages. | Nothing changes: "Credits charged: 1", balance 999, no new ledger line (the next day isn't due for 24 hours). |

### FT-44 Out of credits: suspension, its email and notification, and a top-up re-enables it

**Purpose:** a transfer its owner can't pay for is suspended (link off, email, in-app notice), its
manual re-enable is refused below a day's cost, and a top-up re-enables it at once and removes the
notice.
**Preconditions:** FT-43. Visitor window: log in there as `qa.admin@example.com` (the public page
works the same for a signed-in visitor); a shell.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: `/admin/billing/credittransaction/adjust/`, User email `<FT_USER>`, Direction "Spend", Amount `999`; **Apply**. | "Adjusted credits for <FT_USER>. New balance: 0." |
| 2 | (shell step) The same command as FT-43 step 1. | Prints `1`, no traceback. |
| 3 | Main window: reload `/transfer/`. | Row M: status **SUSPENDED**, buttons **Copy link**, **Re-enable**, **Manage**, **Delete**; "Credits charged: 1". |
| 4 | Visitor window: `/t/<SLUG_M>/`. | The neutral "This transfer is no longer available" page. |
| 5 | Mailbox `?to=<FT_USER>`. | Subject `Your transfer "qa-meter.txt" was suspended (out of credits)`. Body: `Your transfer "qa-meter.txt" ran out of credits and has been suspended: the download link is no longer working.`, then `Top up your credits within 7 day(s) to automatically resume it, or its files will be deleted. You need a balance of at least 1 credit (one day of storage for this transfer); a smaller top-up will not resume it.`, then "Manage this transfer: http://localhost:8765/transfer/". Click that link: the dashboard opens with M suspended. |
| 6 | Main window: look at the header bell, then open `/notifications/`. | The bell counts a new notification. The page lists `Transfer suspended: qa-meter.txt` with the body "It ran out of credits and its download link no longer works. Add at least 1 credit (one day of storage for this transfer; a smaller top-up will not resume it) within 7 day(s) to resume it, or its files will be deleted." Clicking it opens `/transfer/`. |
| 7 | On `/transfer/` click **Re-enable** on row M. | The row re-renders with the red message "You need at least 1 credit to re-enable this transfer (one day of storage)."; still **SUSPENDED**. |
| 8 | Visitor window: adjust credits for `<FT_USER>`, Direction "Add", Amount `1`; **Apply**. | "Adjusted credits for <FT_USER>. New balance: 1." |
| 9 | Main window: reload `/transfer/`, then `/notifications/`. | Row M is **ACTIVE** with **Disable** (the top-up itself re-enabled it; no click needed). `Transfer suspended: qa-meter.txt` is no longer listed (the notice is removed when the transfer resumes). |
| 10 | Visitor window: reload `/t/<SLUG_M>/`. | The download page with `qa-meter.txt` is back. |

### FT-45 The suspension grace period deletes the files (shell step)

**Purpose:** a suspended transfer not topped up within the grace period is deleted with its
objects, and the owner is told.
**Preconditions:** FT-44 (M active, `FT_USER` holds 1 credit); visitor window (still as
`qa.admin`); a shell.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: on `/t/<SLUG_M>/` define `ftFetch` and run `ftFetch(document.querySelector('a[href*="/files/"]').href)` (one download). | 200, 3,000 bytes. Record the returned `url` as `URL_M`. |
| 2 | (shell step) Charge two credits (more than the 1 held, so M is suspended again), then age the suspension past the 7-day grace period and run the grace-period step: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from decimal import Decimal; from django.utils import timezone; from apps.file_transfer.models import Transfer; from apps.file_transfer.jobs import meter_transfers; from apps.file_transfer.services.metering import delete_files_past_grace_period; qs = Transfer.objects.filter(slug='<SLUG_M>'); qs.update(last_billed_at=timezone.now() - timedelta(hours=25), accrued=Decimal('2')); meter_transfers(); print(qs.get().status); qs.update(suspended_at=timezone.now() - timedelta(days=8)); print(delete_files_past_grace_period())"` | Prints `suspended`, then `1`. |
| 3 | Mailbox `?to=<FT_USER>`. | A `"qa-meter.txt" was downloaded` (step 1), a second `Your transfer "qa-meter.txt" was suspended (out of credits)`, and `Files for "qa-meter.txt" have been deleted` with the body `The files for your transfer "qa-meter.txt" have been deleted and are no longer available.` |
| 4 | Main window: `/transfer/`, then **Ended**; then `/billing/credits/`. | M is gone from Active; under Ended: **DELETED**, "Ended: <just now>", "Credits charged: 1", no buttons. Balance still 1 (the refused 2-credit charge spent nothing). |
| 5 | `/notifications/`. | A new `Transfer suspended: qa-meter.txt` from step 2 is listed and stays (a deleted transfer's notice is kept as a record). |
| 6 | Visitor window: open `URL_M` in a new tab, then `/t/<SLUG_M>/`. | `URL_M`: an S3 `NoSuchKey` error (404) -- the object is gone (403 `AccessDenied` if 15 minutes passed: inconclusive). `/t/<SLUG_M>/`: the neutral page. |

### FT-46 Re-enabling a disabled transfer needs a day of credits; a top-up doesn't do it for you

**Purpose:** re-enabling something the owner disabled is refused below a day's cost, and unlike a
suspension, a top-up leaves it disabled until the owner re-enables it.
**Preconditions:** FT-45 (`FT_USER` holds 1 credit); visitor window as `qa.admin`.

| # | Action | Expected result |
|---|---|---|
| 1 | Main window: send transfer M2: `qa-meter-2.txt`, Recipients `qa.recipient2@example.com`. | The sent page. Record `SLUG_M2`. |
| 2 | On `/transfer/` click **Disable** on row M2. | **DISABLED**, with **Re-enable**. |
| 3 | Visitor window: adjust credits for `<FT_USER>`, "Spend", `1`; **Apply**. | "... New balance: 0." |
| 4 | Main window: click **Re-enable** on M2. | Red message in the row: "You need at least 1 credit to re-enable this transfer (one day of storage)."; still **DISABLED**. |
| 5 | Open `/transfer/send/`. | "Your balance: 0 credits. Sending needs at least 1. Buy credits." |
| 6 | Visitor window: adjust credits for `<FT_USER>`, "Add", `1`; **Apply**. | "... New balance: 1." |
| 7 | Main window: reload `/transfer/`. | M2 is still **DISABLED** (a top-up re-enables only suspended transfers). Click **Re-enable**: **ACTIVE** with **Disable**, no error; `/t/<SLUG_M2>/` works again in the visitor window. |
| 8 | Log out of both windows. Main window: log in as `qa.user@example.com`. | Logged in. |

## Anonymous sending: more

### FT-47 Resending the code; superseded code and link; too many wrong codes

**Purpose:** "Resend code" sends a new code and link that replace the old ones, and the code box
stops accepting guesses after five wrong ones.
**Preconditions:** anonymous sending on (FT-31); a **clean** visitor context (the old one holds an
active anonymous transfer and would be redirected to its sent page).

| # | Action | Expected result |
|---|---|---|
| 1 | Clean visitor context: `/transfer/send/anon/`; add `qa-anon-3.txt`; Your email `qa.anon.sender@example.com`; Recipients `qa.anon.recipient3@example.com`; Expiry "15 days"; **Send**. | **Confirm your email** for `qa.anon.sender@example.com`. |
| 2 | Mailbox `?to=qa.anon.sender@example.com`. | A new "Confirm your ZipTrigo file transfer". Note its code as `CODE1` and its link as `LINK1`. |
| 3 | Wait until 60 seconds have passed since step 1, then click **Resend code**. | The box re-renders with no red message. (Nothing on the page says a new code was sent: note it as a UX observation.) A second confirmation email arrives with a different code (`CODE2`) and link (`LINK2`). |
| 4 | Enter `CODE1` and click **Confirm**. | "That code is not right. 4 attempts left." under the input: the resend replaced it. |
| 5 | Main window: open `LINK1` and click **Confirm this transfer**. | "This confirmation link is invalid or has expired." and no button. Mailbox `?to=qa.anon.recipient3@example.com` stays empty (wait a minute). |
| 6 | Visitor: enter four more wrong codes (e.g. `000001` to `000004`, none of them `CODE2`), one at a time. | The first three answer "That code is not right. 3 attempts left.", "That code is not right. 2 attempts left." and "That code is not right. 1 attempt left." The fourth (the fifth wrong code in all) answers "Too many wrong codes. Use "Resend code" to get a new one." under the input. An empty error (a red border with no text) is a FAIL. |
| 7 | Enter `CODE2`. | Refused the same way: after five wrong guesses even the right code no longer confirms. |
| 8 | Wait 60 seconds after step 3, click **Resend code**; enter the new code (`CODE3`) from the newest email. | Navigates to the anonymous sent page. Mailbox `?to=qa.anon.recipient3@example.com`: one `qa-anon-3.txt`, expiring about 15 days ahead. |

### FT-48 The anonymous limits come from the admin

**Purpose:** the anonymous page reads its file cap and expiry choices from the settings, and the
per-connection daily cap refuses a send before any code is emailed.
**Preconditions:** FT-47; main window: log out and log in as `qa.admin@example.com`; a **clean**
visitor context.

| # | Action | Expected result |
|---|---|---|
| 1 | Main window: `/admin/file_transfer/filetransfersettings/`; set **Anonymous max files** `2` and **Anonymous allowed expiry days** `2,7`; **Save**. | The success message; the values are kept. |
| 2 | Clean visitor context: `/transfer/send/anon/`. | "Sending without an account is free, within limits: up to 2 files, 5.0 GB total, 10 recipients. ..." The **Expiry** select offers only "2 days" and "7 days". |
| 3 | Add `qa-anon-4.txt`; when it has its green check, add `qa-anon-5.txt`; when that one has finished, add `qa-anon-3.txt`. | Two rows with green checks. No third row: a red line above the list, "Could not add qa-anon-3.txt: A transfer can have at most 2 files." |
| 4 | Your email `qa.anon.sender@example.com`, Recipients `qa.anon.recipient3@example.com`, Expiry "7 days". Don't send yet. Main window: set **Anonymous max transfers per ip per day** to `1`; **Save**. | Saved. |
| 5 | Visitor: **Send**. | Red box: "Daily limit reached for anonymous transfers from this connection. Try again tomorrow, or sign in to send without a limit." The page stays on the form (no **Confirm your email**), and no new confirmation email reaches `qa.anon.sender@example.com` (wait a minute): the confirmed anonymous transfers of FT-34 and FT-47 came from this same connection. (Counted per client IP and per browser cookie: if your visitor contexts reach the server over different loopback addresses, `::1` and `127.0.0.1`, the count may differ -- note it.) |
| 6 | Main window: put the settings back: max transfers per ip per day `5`, max files `20`, allowed expiry days `1,5,15,30`; **Save**. | Saved. |
| 7 | Visitor: reload; Expiry "5 days"; **Send**. | The expiry list is 1/5/15/30 days again, and the send goes through to **Confirm your email** (leave it unconfirmed). |

### FT-49 Claim on login waits until the account has a credit

**Purpose:** an anonymous transfer sent from a confirmed account's address is not claimed while that
account's balance is below 1 credit (it would be suspended at once), and is claimed at the first
login after a top-up.
**Preconditions:** FT-48 (main window as `qa.admin`); `qa.broke@example.com` still at 0 credits; a
**clean** visitor context.

| # | Action | Expected result |
|---|---|---|
| 1 | Clean visitor context: anonymous send of `qa-anon-5.txt`, Your email `qa.broke@example.com`, Recipients `qa.anon.recipient3@example.com`, Expiry "1 day"; confirm with the code from `/__e2e__/mail/?to=qa.broke@example.com`. | The anonymous sent page. |
| 2 | In the same visitor window log in as `qa.broke@example.com` and open `/transfer/`. | No `qa-anon-5.txt` row (only FT-11's "You have an unfinished upload." banner and the empty state). |
| 3 | Main window: adjust credits for `qa.broke@example.com`, "Add", `1`. | "... New balance: 1." |
| 4 | Visitor: log out, log in again as `qa.broke@example.com`, open `/transfer/`. | A `qa-anon-5.txt` row: "1 file · ... · ACTIVE", "Credits charged: 0", with Copy link / Disable / Manage / Delete; **Manage** lists `qa.anon.recipient3@example.com`. Log out. |

### FT-50 "Create an account" from the anonymous sent page claims the earlier transfers

**Purpose:** what the anonymous sent page promises happens: an account created with the sender's
address picks up its anonymous transfers at login, a disabled one included, which can then be
re-enabled from the dashboard.
**Preconditions:** FT-34 (`ANON_SLUG_1` disabled), FT-47 (`qa-anon-3.txt` active), FT-48 (a pending,
unconfirmed one), all from `qa.anon.sender@example.com`; visitor window logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor window: `/account/register/` (where the sent page's **Create an account** link goes): Name `QA Anon Sender`, Email `qa.anon.sender@example.com`, Password `AnonSender-4821`. | "Check your email". |
| 2 | Mailbox `?to=qa.anon.sender@example.com`: open the newest `Confirm your ZipTrigo account email` link, press **Confirm my email**. | "Email Confirmed!". |
| 3 | Log in as `qa.anon.sender@example.com`; open `/transfer/`. | Two rows: `qa-anon-3.txt` **ACTIVE** and `qa-anon.txt` **DISABLED** with **Re-enable**, **Manage** and **Delete**. The FT-48 transfer is not listed (never confirmed). |
| 4 | Click **Re-enable** on `qa-anon.txt`. | **ACTIVE** (the account's 1,000 welcome credits cover a day). `/t/<ANON_SLUG_1>/` shows the download page again. |
| 5 | Open `ANON_MANAGE_URL`. | The neutral "This transfer is no longer available" page: the one-time manage link only serves a transfer nobody owns. Log out. |

## Layout and access

### FT-51 Phone width, dark mode and keyboard

**Purpose:** the File transfer pages work at phone width and in dark mode, and the dashboard can be
driven from the keyboard.
**Preconditions:** main window as `qa.user` (log in again if needed); visitor window logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Set the viewport to 375 x 812. Open `/transfer/send/` and add `qa-report.txt`. | No horizontal scrolling. The drop zone and its two buttons fit; the row (name, bar, status, trash) fits, the name truncating rather than pushing the trash icon off screen; the Expiry / Max downloads and Password / checkbox pairs fit side by side or wrap without overflow. |
| 2 | Open `/transfer/` and click **Manage** on row A. | No horizontal scrolling; each row's buttons wrap onto new lines; the Manage panel is one column (expiry form above recipients and download log); long addresses truncate. |
| 3 | Visitor window at 375 wide: `/t/<SLUG_A>/` and `/t/<SLUG_BIG>/`; then `/t/AAAAAAAAAAAAAAAAAAAAAA/`. | File names truncate and every **Download** button stays visible; **Report this transfer** is reachable and its form fits. The neutral page is centred and fits. |
| 4 | Main window: on the account page's **Appearance** choose **Dark**. Open `/transfer/send/`, `/transfer/` (Manage open on row A, and the Ended tab), a sent page (`/transfer/sent/<TRANSFER_A_ID>/`). Visitor window (emulate `prefers-color-scheme: dark`): `/t/<SLUG_A>/` with the report form open, `/transfer/send/anon/` (or the anonymous sent page it redirects to). | Dark backgrounds, readable text and borders everywhere; no white card left over; the red error box, the green report confirmation and the status lines stay legible; the date picker's calendar is dark too. |
| 5 | Main window, `/transfer/` at desktop width: press Tab from the top of the page. | The first stop is "Skip to content". Tab reaches **New transfer**, the **Active**/**Ended** tabs (Enter switches the list), then each row's **Copy link**, **Disable**, **Manage**, **Delete**, each with a visible focus ring. |
| 6 | Focus **Manage** on row A and press Enter. | The panel opens. Tab moves through Expiry, the date button (when "Set a date"), Max downloads, Password, Remove password, **Save**, each **Resend**, the Add recipients box and **Add**. Enter on **Manage** again closes the panel. |
| 7 | On `/transfer/send/`, Tab to **Choose files** and press Enter; Tab to the password field's eye button and press Space. | Enter opens the file picker (cancel it). Space shows the password and the button's name becomes "Hide password". |
| 8 | Reset: Appearance back to **System**, viewport back to normal. | -- |

### FT-52 Dates in both formats and the public pages

**Purpose:** the owner's dashboard follows the account's date and time format; the public download page and every
email are the same for everyone (issue #245).
**Preconditions:** FT-07 to FT-09 (transfer A, with a 30-day expiry, and B with a custom date, active) as `qa.user@example.com`;
the Appearance settings of ACC-46.

| # | Action | Expected result |
|---|---|---|
| 1 | Signed in as the owner with `mm/dd/yyyy` + `12-hour`: `/transfer/` and the Manage panel of A. | The row reads "Expires: MM/DD/YYYY, h:mm AM/PM", the date picker of the expiry form shows `MM/DD/YYYY` in a text box with a calendar button (you can type it or pick it; the saved value is the same). |
| 2 | Set `dd/mm/yyyy` + `24-hour`; reload. | "Expires: DD/MM/YYYY, HH:MM"; the expiry box reads `DD/MM/YYYY` and its placeholder is `dd/mm/yyyy`; the download log times read `YYYY-MM-DD HH:MM`. |
| 3 | With that setting still saved, open A's public page `/t/<SLUG_A>/` in the same window, then in a private window. | Both read "Available until Mon D, YYYY, h:mm AM/PM" (the public wording, 12-hour, in each browser's own zone); `<html>` has `data-date-format="public"`. |
| 4 | Open the one-time manage link of an anonymous transfer (FT-34), if you have one. | Its expiry and download count use the same public wording. |
| 5 | Read the recipient email of A (FT-08) and the "expires tomorrow" email (FT-41). | "This link expires on Mon D, YYYY, h:mm AM/PM UTC." and "(Mon D, YYYY, h:mm AM/PM UTC)": never in the owner's format. |
| 6 | Restore `mm/dd/yyyy` + `12-hour`. | - |

## File requests

A request is a link the owner sends so that *other people* upload files to them. While it is **Open**,
anyone the link lets in uploads and removes their own files; once it is **Done** the link shows the
download view to the same people. Seeded accounts: `qa.user@example.com` owns the requests,
`qa.broke@example.com` is a signed-in uploader (confirmed, 0 credits, which is fine: uploaders never
pay). Use the **Visitor window** for the anonymous uploader and a second private context ("Visitor
2") for a second anonymous person. Test files are added through `#file-input` as in "Test data".

### FT-54 Create a request: the form, its refusals and the created page

**Purpose:** the Request files page validates every field and creates an open request (issue #306).
**Preconditions:** logged in as `qa.user@example.com`; no requests yet (`/transfer/?kind=request` is empty).

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/transfer/`. | Next to **Send files** (green) a grey **Request files** button. Under the heading two tabs, **Sent** (current) and **Requests**. |
| 2 | Click **Requests**. | `/transfer/?kind=request`: the **Active | Ended** control, and the empty state "No requests yet" ("Ask anyone to upload files to you with a link.") with a **Request files** button. **Ended** says "No ended requests". |
| 3 | Click **Request files**. | `/transfer/request/new/`: heading **Request files**, "It is free to create; what they upload is stored on your account and billed to you per day like a transfer's storage." and "Your balance: N credits. A request needs at least 1." Fields: **Title (optional)** ("Optional. Shown to the people you ask, on the upload page."), **Message (optional)**, **Who can upload** (radios **Anyone with the link** selected, **Anyone signed in to ZipTrigo**, **Only these people**), **Max files** ("Up to 100. Blank: the site maximum."), **Max total size (GB)** ("Blank: the site maximum."), **Expiry** (No expiration selected), **Password (optional)** with a show/hide eye, and **Create the request**. The email box is hidden. |
| 4 | Pick **Only these people**. | A **Their email addresses** box appears ("One email address per line (or separated by commas). They are emailed the link, and need an account with that address to upload."). Back to **Anyone with the link**: it hides again. |
| 5 | Pick **Only these people** and **Create the request** with everything else empty. | Red box "Their email addresses: Add at least one email address." and the same message under the box. No title error: the title is optional (issue #318; FT-70 creates one without). Nothing is created. Pick **Anyone with the link** again. |
| 6 | Title of 101 characters (`'T'.repeat(101)` typed or pasted into the box, whose `maxlength` is 100: remove it first with `document.getElementById('id_title').removeAttribute('maxlength')`). | "Title: Keep the title to 100 characters or fewer." |
| 7 | Title `QA photos`, Max files `0`. | "Max files: Ensure this value is greater than or equal to 1." With `101`: "Max files: Max files must be between 1 and 100." |
| 8 | Max files empty, Max total size `0`, then `21`. | "Max total size (GB): Ensure this value is greater than or equal to 0.01." then "Max total size (GB): Max total size must be at most 20.0 GB." |
| 9 | Max total size empty. Expiry **Set a date** with no date. | "Expiry date: Provide a date for a custom expiry." |
| 10 | Expiry back to **No expiration**. Pick **Only these people**, leave the emails empty. | "Their email addresses: Add at least one email address." With `not-an-address`: `Their email addresses: "not-an-address" is not a valid email address.` |
| 11 | Pick **Anyone with the link**; Title `QA photos`, Message `Please send yours <b>today</b>`, Max files `3`, Max total size `0.5`, Expiry **30 days**, Password `sekret1`. **Create the request**. | Redirected to `/transfer/requests/<REQ_1_ID>/created/`: heading **Your request is ready**, "Share this link with the people you want files from: QA photos.", a readonly box with `http://localhost:8765/t/<REQ_1_SLUG>/`, **Copy link** (the label becomes "Copied" for two seconds) and a **QR code** button. No "We emailed ..." line. Record `REQ_1_ID` and `REQ_1_SLUG` (22 letters/digits). |
| 12 | Click **QR code**. | A dialog "QR code" with a black-on-white image of 240 px, "Scan it with a phone to open this link." and the link in mono type; **Close** is focused; Tab stays on it; Escape closes it and focus returns to the button. |
| 13 | Click **Back to your requests**. | `/transfer/?kind=request`: one row, **QA photos**, "OPEN", "ACTIVE", "0 files, 0 bytes", "0 uploaders"; "Created <time>", "Expires: <date in 30 days>", "Anyone with the link", "Credits charged: 0"; buttons **Copy link**, **Mark as done**, **Disable**, **Manage**, **Delete**. |
| 14 | Open the account page `/account/` > Credits. | The balance is unchanged: creating a request costs nothing. |
| 15 | Log in as `qa.broke@example.com`, open `/transfer/request/new/`, create a request titled `QA broke`. | Allowed only with at least 1 credit: "You need at least 1 credit to request files." in the red box (the balance is 0). Nothing is created. Log back in as `qa.user`. |

### FT-55 Only these people: invitees, their email, and who may enter

**Purpose:** the audience "Only these people" lets in only the owner and accounts whose confirmed email matches an invite.
**Preconditions:** FT-54; `qa.broke@example.com` has 0 credits (it must be able to sign in).

| # | Action | Expected result |
|---|---|---|
| 1 | As `qa.user`: `/transfer/request/new/`, Title `QA private`, **Only these people**, emails `qa.broke@example.com` and `someone.else@example.com` on two lines, **Create the request**. Record the slug as `REQ_2_SLUG`. | The created page says "We emailed 2 people the link." |
| 2 | `/__e2e__/mail/?to=qa.broke@example.com`. | One email, subject exactly `You've been asked to upload files` (no title in it); `emails.md` MAIL-27 has its body. |
| 3 | Visitor window (logged out): open `/t/<REQ_2_SLUG>/`. | Redirected to `/account/login/?next=/t/<REQ_2_SLUG>/`. After signing in as `qa.broke` it returns to the upload page. |
| 4 | (Shell step) Un-confirm `qa.broke` while it has a session: `python tests_e2e/ai/manage.py shell -c "from apps.accounts.models import User; User.objects.filter(email='qa.broke@example.com').update(email_confirmed=False)"`, then reload `/t/<REQ_2_SLUG>/` in its window. | 403 page "Confirm your email address to use this link." with a button **Send the confirmation email again** (to `/account/resend-confirmation/`). No title, no upload form. Re-confirm it with `.update(email_confirmed=True)` and reload: the upload page. |
| 5 | Sign in as `qa.admin@example.com` (not invited), open `/t/<REQ_2_SLUG>/`. | 403 page "This link is for specific people." / "Sign in with the address it was sent to." and a **Sign out** button. It says nothing about who is invited and does not show the title. **Sign out** signs out and goes to the home page. |
| 6 | As `qa.user` (the owner), open the link. | The upload page itself (the owner always passes, no password asked). |
| 7 | As `qa.broke`, open `/t/<REQ_2_SLUG>/`. | The upload page: "<owner name> is asking for files", **QA private**, and "The owner will see your name and email next to your files." (no name field). |
| 8 | As `qa.user`: Requests tab > QA private > **Manage** > "Invited people" lists both addresses with **Resend**. **Resend** `qa.broke@example.com` at once. | A red "This person was emailed recently; you can resend in N minutes." (cooldown 10 minutes from the creation email). After 10 minutes, **Resend** shows "Sent the email to qa.broke@example.com again." and a second email arrives. |
| 9 | Remove `someone.else@example.com` from the emails box, **Save**. | The row reloads without that address; no email is sent. Replace the box with nothing and **Save**: "Add at least one email address." |
| 10 | Remove `qa.broke@example.com` from the list (keep another address), **Save**; then, as `qa.broke`, reload the link. | The 403 "This link is for specific people." page: removing an invitee stops their access. |

### FT-56 Anyone with the link: upload, remove, and only your own files

**Purpose:** an anonymous uploader types an optional name, uploads, sees only their own files and can remove them.
**Preconditions:** FT-54 (`REQ_1_SLUG` is password protected: unlock it with `sekret1` where asked); Visitor and Visitor 2 contexts logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: open `/t/<REQ_1_SLUG>/`. | The password page: title **QA photos**, "This link is password protected. Enter the password to continue." and **Unlock**. No files, no form, no message. |
| 2 | Type `wrong`, **Unlock**. | "Incorrect password." under the box (status 422). |
| 3 | Type `sekret1`, **Unlock**. | The upload page: "<owner name> is asking for files", heading **QA photos**, the message `Please send yours <b>today</b>` as text, "Up to 3 files, 512.0 MB in total, 5.0 GB per file. Available until <date in 30 days>." (the owner's own email is nowhere on the page). **Your name (optional)** with "Shown to <owner name> next to your files.", **Your files** with the drop zone ("Drag & drop files or folders here, or" **Choose files** / **Add folder**), an empty list, a **Mark as done** section and a small **Report this link** at the bottom. |
| 4 | Type `Jane <i>Doe</i>` in the name, add `qa-report.txt`. | The row shows `qa-report.txt (2.9 KB)`, a progress bar and a green check. No dialog. |
| 5 | Reload the page. | The same row is listed with its check (the file is remembered for this browser), and the name box still reads `Jane <i>Doe</i>`. |
| 6 | Visitor 2: unlock and open the link; add `qa-notes.txt`. | Visitor 2's list shows only `qa-notes.txt`; Visitor's `qa-report.txt` is not listed, counted or mentioned. Reloading Visitor still shows only `qa-report.txt`. |
| 7 | Visitor: click the trash button on `qa-report.txt`. | A dialog "Remove this file?" with the file name and **Cancel** / **Remove** (red); Cancel is focused. **Cancel** or Escape closes it and keeps the file. |
| 8 | Click the trash button again, **Remove**. | The row disappears. Visitor 2's file is untouched. |
| 9 | (Shell step) Check the stored uploader: `python tests_e2e/ai/manage.py shell -c "from apps.file_transfer.models import TransferFile; print([(f.name, f.uploader_name, f.uploader_email, f.uploader_ip) for f in TransferFile.objects.filter(transfer__title='QA photos')])"` | One file, `qa-notes.txt`, an empty name (Visitor 2 gave none), no email, and the IP `127.0.0.1`. |
| 10 | As `qa.user`: Requests tab. | The row says "1 file, 1.5 KB" and "1 uploader". |
| 11 | Visitor: `fetch('/t/<REQ_1_SLUG>/upload/files/<id of Visitor 2's file>/remove/', {method: 'POST', headers: {'X-CSRFToken': document.cookie.match(/csrftoken=([^;]+)/)[1]}}).then(r => r.status)` (the id is in the owner's dashboard download link). | `404`: another uploader's file is never reachable. |

### FT-57 The limits and their messages

**Purpose:** the request's own limits count every uploader's files, finished or not, and name the request in the message.
**Preconditions:** FT-56 (QA photos allows 3 files and 512 MB in total; `qa-notes.txt` is in it); Visitor unlocked.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: add `qa-report.txt` and `qa-limit.txt`. | Both upload (3 files in the request now). |
| 2 | Add `qa-remove-me.txt`. | A red line above the list: "Could not add qa-remove-me.txt: This request accepts at most 3 files." |
| 3 | Remove `qa-limit.txt` (dialog **Remove**), then add a file of 600 MB (`new File([new ArrayBuffer(600*1024*1024)], 'big.bin')`, or any file over 512 MB). | "Could not add big.bin: This request accepts at most 512.0 MB in total." (nothing is stored). |
| 4 | Add an empty file `empty.txt`. | "Could not add empty.txt: File is empty." |
| 5 | As `qa.user`: Manage > Max files `2`, **Save**. | A red "Already 3 files uploaded; choose at least 3." in the row (nothing saved); with `3` it saves. Max total size `0.01` saves (the files are a few KB); blank clears the limit ("the site maximum"). The smallest the form takes is `0.01` GB; below what is stored the row says "Already <size> uploaded; choose at least <size>." |
| 6 | Create a request with Max files `1` and add two files from one browser at once (select both). | One is added, the other shows "This request accepts at most 1 file." (the limit is checked under the request's lock, so two parallel adds cannot both pass). |
| 7 | (Shell) Register an unfinished file on the request without uploading a byte (a caller who only asks for room): `python tests_e2e/ai/manage.py shell -c "from apps.file_transfer.models import Transfer; from apps.file_transfer.services import request_upload; from apps.file_transfer.services.request_uploader import Uploader; t = Transfer.objects.get(title='QA photos'); request_upload.add_file(t, Uploader(user=None, token_hash='f'*64, name='Ghost', email=''), 'ghost.bin', 1000)"`. As `qa.user`, open `/transfer/?kind=request` > Manage on **QA photos**. | The Files list has a row `ghost.bin` with "Upload in progress (counts toward the limits; removed automatically if it stalls)" and a trash button, but **no Download** button; the file count in the row's header does not include it. The file counts toward Max files and Max total size. |
| 8 | Click the trash button of `ghost.bin` and confirm ("Its upload will be cancelled."). | "File removed."; the row is gone and the limits are free again. |
| 9 | (Shell) Add a `ghost.bin` again, set its `created_at` to 3 hours ago and run `from apps.file_transfer.jobs import cleanup_drafts; cleanup_drafts()`. | The unfinished file with no parts uploaded is gone from the Manage list after a reload (an unfinished upload that has parts is only removed after 24 hours). |

### FT-58 Mark as done by an uploader

**Purpose:** an uploader closes the request; the owner is told; nothing can be added afterwards; the link switches to the download view.
**Preconditions:** FT-56 and FT-57 (QA photos has files from Visitor and Visitor 2); the owner's bell is empty of QA photos notices.

| # | Action | Expected result |
|---|---|---|
| 1 | Create a request `QA empty` (anyone, no password) and, in Visitor, open it and click **Mark as done**, then **Mark as done** in the dialog. | The dialog "Mark these uploads as done?" says "No one will be able to add files after this." After confirming: a red box "Upload at least one file first." and the page stays in upload mode. |
| 2 | On QA photos in Visitor 2: start adding a large file (or add one and, before it finishes, continue), then click **Mark as done**. | The dialog adds "Files that have not finished uploading will be left out." |
| 3 | Confirm. | The page reloads as the download view with a green "Thanks, <owner name> has been told." The list shows every uploaded file of the request (all uploaders') with name and size only, **Download** buttons, **Download all (.zip)** (more than one file), the **QR code** button and **Report this transfer**. No "Mark as done", no drop zone, no uploader names. |
| 4 | Visitor (the first uploader): reload the link. | The same download view (this visitor is let in the same way), not the upload page. |
| 5 | Visitor: `fetch('/t/<REQ_1_SLUG>/upload/files/', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': document.cookie.match(/csrftoken=([^;]+)/)[1]}, body: JSON.stringify({name: 'late.txt', size: 5})}).then(r => r.json())` | `{error: "This link is not accepting files right now."}` (status 422). |
| 6 | As `qa.user`: the bell and `/transfer/?kind=request`. | `NOTIF-31`/`NOTIF-32` have the notice; the QA photos row says "DONE", "Done <time> by Jane <i>Doe</i> ..." (or "by someone" when Visitor 2 marked it), and shows **Reopen** instead of **Mark as done**. |
| 7 | `/__e2e__/mail/?to=qa.user@example.com`. | The "Your file request is done" email (`emails.md` MAIL-28). |
| 8 | Click **Download** on a file in Visitor. | A 302 to a presigned URL; the saved file has the original name and bytes. The download is logged: the owner's Manage panel > **Download log** lists it with the IP. |
| 9 | Click **Download all (.zip)** in Visitor. | "Preparing the zip..." then **Download all (.zip)**; the zip has every file once (duplicate names become `name (1).ext`). |
| 10 | Mark a request done yourself as the owner (`QA empty`: Requests tab > **Mark as done**, confirm the browser's question). | The row says "DONE" and "by <your name>"; **no** notification and **no** email for it (the owner's own action). With no files it is allowed. |

### FT-59 The owner's dashboard row and actions

**Purpose:** everything the owner can do to a request from the Requests tab.
**Preconditions:** FT-58 (QA photos is Done with files); logged in as `qa.user`.

| # | Action | Expected result |
|---|---|---|
| 1 | `/transfer/?kind=request` > QA photos > **Manage**. | The panel shows the link with a **QR code** button; **Files** (with **Download all (.zip)** when there is more than one) listing each uploaded file with size, **uploader** (`Jane <i>Doe</i>` as text; a signed-in uploader as `Name (email)`; an unnamed anonymous one as "Someone") and the upload time `YYYY-MM-DD h:mm AM/PM`, a **Download** button and a trash button each; a **Settings** form; and the **Download log** (if anything was downloaded). |
| 2 | Click **Download** on a file. | The file downloads (the owner downloads at any time). Click **Download all (.zip)**: it shows "Preparing the zip..." in place, then the link. |
| 3 | Click a file's trash button, confirm the browser's question. | The row reloads with "File removed." and one file fewer; the row's file count and size drop. The request stays Done. |
| 4 | Click **Reopen**. | The row says "OPEN" and shows **Mark as done** again. In Visitor, reload the link: the upload page is back; Visitor sees their own files (same browser) and can add and remove again. Nothing was emailed. |
| 5 | **Disable**. | "DISABLED"; Visitor's link is the neutral "This transfer is no longer available" page (the same page as an expired or deleted one). **Re-enable** (needs at least a day's cost of credits) restores it. |
| 6 | Settings: Title `QA photos 2`, Message empty, **Save**. | The row title changes; the upload page shows it. |
| 7 | Settings: choose **Only these people** with no addresses, **Save**. | "Add at least one email address." in the row. With one address it saves and emails it. Set it back to **Anyone with the link**. |
| 8 | Settings: Expiry **Set a date**. | The date picker refuses a past date (greyed days). A future date saves: "Expires: <that day, end of day>"; today is allowed (the end of today). |
| 9 | Settings: Password `new-pass`, **Save**; reload the link in Visitor 2 (previously unlocked). | The password page again (a changed password locks every session). **Remove password**, **Save**: no password asked. |
| 10 | **Delete**, confirm. | The row disappears from Active and appears under **Ended** with "DELETED" and an "Ended:" time; the link is the neutral page; the files are gone from S3. |
| 11 | Open the **Sent** tab. | The request is not listed there; the Sent list never shows requests. |
| 12 | `/api/ft/transfers/` (with a token) and the dashboard Sent tab. | Only sends; requests are at `/api/ft/requests` (unit tests cover the API and CLI). |

### FT-60 Signed in and password, before and after done

**Purpose:** the access order is password first, then the audience, and it applies to downloading too.
**Preconditions:** `qa.user` creates a request `QA signed in` with **Anyone signed in to ZipTrigo** and Password `pw-1234`; Visitor logged out; `qa.broke` signed in in a third context.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: open the link. | The **password** page first (before sign-in). Enter `pw-1234`: redirected to `/account/login/?next=/t/<slug>/`. |
| 2 | Sign in as `qa.broke` in the same window. | Back on the upload page (the password is remembered for the session). |
| 3 | Upload a file and **Mark as done**. | Download view. In a context that has not unlocked: the password page, never the file list. |
| 4 | Visitor 2 (logged out, password entered): open the link after done. | Redirected to sign in again (the audience applies to downloading too); after signing in as `qa.admin` the file list shows and **Download** works. |
| 5 | In Visitor 2 before signing in: `fetch('/t/<slug>/files/<file id>/').then(r => r.url)`. | A URL containing `/account/login/` (the download is redirected to the page, which redirects to sign-in): no download without access. |
| 6 | As the owner, open the link and click Download on the list of the Manage panel. | Works without the password (the owner is never asked). |

### FT-61 Expiry, storage billing and suspension (shell steps)

**Purpose:** a request is metered, expires and is suspended exactly like a transfer; "the files" are the owner's storage.
**Preconditions:** a fresh account `FT_REQ_USER` registered on `/account/register/` with 3 credits is plenty (welcome credits apply: note the balance); it has a request `QA metered` with one uploaded file (use another context to upload `qa-report.txt`); shell available.

| # | Action | Expected result |
|---|---|---|
| 1 | The Costs page `/billing/costs/` > File Transfer. | A line **Request files from others** with cost "Free" and the note "Free to create; what they upload is billed to you per day like a transfer's storage."; the usage says "You have 1 active transfer or request (<size>): <rate>." (requests and transfers count together). |
| 2 | (Shell) Make the request's billing due and run the job: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.file_transfer.models import Transfer; from apps.file_transfer.jobs import meter_transfers; Transfer.objects.filter(title='QA metered').update(last_billed_at=timezone.now()-timedelta(days=2)); meter_transfers()"` | No traceback. The Credits history may show nothing (a tiny file costs a fraction of a credit per day) -- the row's "Credits charged" stays 0 until a whole credit accrues. |
| 3 | (Shell) Give it a big size and no credits so a day costs at least 1: set `size_bytes` to 5 GB and the balance to 0 (spend it with the admin adjustment tool), then run `meter_transfers()` again with `last_billed_at` two days ago. | The request is **SUSPENDED**: the owner's bell has "Transfer suspended: QA metered" (the title is the name), the email `Your transfer "QA metered" was suspended (out of credits)` arrives, and the public link is the neutral page (uploads and downloads refused). |
| 4 | Add credits (admin tool) enough for a day's cost. | The request goes back to **ACTIVE** and its notice is removed; the link works again. |
| 5 | (Shell) Set its `expires_at` to 10 minutes ago and run `from apps.file_transfer.jobs import expire_transfers; expire_transfers()`. | The request is **EXPIRED**: under **Ended**, the link is the neutral page, its files are deleted, and the email `Files for "QA metered" have been deleted` arrives. |
| 6 | (Shell) A request created three days ago that expires in 20 hours: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.file_transfer.models import Transfer; from apps.file_transfer.jobs import expire_transfers; Transfer.objects.filter(title='QA signed in').update(completed_at=timezone.now()-timedelta(days=3), expires_at=timezone.now()+timedelta(hours=20), expiry_notified_at=None, status='active'); expire_transfers()"` | The email `Your transfer "QA signed in" expires tomorrow` is sent to the owner once. Its text has `Files:` with one `- <name>` line per uploaded file (no `Files:` part when nobody has uploaded one). |

### FT-62 Abuse: report, takedown and the block list

**Purpose:** the transfer abuse tools apply to a request.
**Preconditions:** an open request `QA abuse` and an active one done (`QA photos 2` or any); Visitor logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: on the upload page of an open request click **Report this link**. | The same report form as FT-28 (Reason, Details, Your email). Submit with "Phishing or spam": "Thank you, your report has been submitted." The report link on a Done request's page reads **Report this transfer**. |
| 2 | Admin (ADM-64): take the request down with a reason. | The link is the neutral page for everyone, the owner's Ended list shows "TAKEN DOWN" and "This request was taken down: <reason>"; an upload attempt fails with "This link is not accepting files right now." |
| 3 | Admin: add the visitor's IP (`127.0.0.1`) to the block list and, in another window, try to upload. | The add-file call answers 403 with "Sorry, you can't send transfers at this time." and the row shows that message; remove the entry afterwards. Signing in as an account whose email is on the block list does the same. |
| 4 | Owner whose email is blocked: open `/transfer/request/new/`. | The 403 "Sending isn't available" page. |

### FT-63 Request pages: phone width, dark mode and keyboard

**Purpose:** the new pages follow the site's layout rules.
**Preconditions:** FT-54 to FT-58 (an open request and a done one).

| # | Action | Expected result |
|---|---|---|
| 1 | At 375 px wide: the create page, the created page, the upload page, the download view and a request row's **Manage** panel. | No horizontal scroll (the long link wraps), buttons wrap, the radios and the two-column limit boxes stay usable, the upload list rows wrap. |
| 2 | Dark mode for the same pages. | Readable text, the dialogs (Remove, Mark as done, QR) dark with the QR image still black on white. |
| 3 | Keyboard only on the upload page: Tab to the buttons and the trash button, Enter on trash. | The "Remove this file?" dialog takes focus on **Cancel**; Escape closes it; Enter on **Remove** removes. **Mark as done** is reachable and its dialog behaves the same. |
| 4 | The upload and request pages' title (browser tab). | `<request title> - ZipTrigo` and `Request files - ZipTrigo`; the dashboard tab's links have `aria-current="page"` on the chosen tab. |

## Previews and optional recipients

### FT-64 Previewing files before downloading them

**Purpose:** the download page says previews exist, opens nothing by itself, and shows each kind of file safely and as a sample.
**Preconditions:** sign in as `qa.user@example.com` and send one transfer `PREV`
with these files (create them with the browser tool's file input; names matter, contents are given):
`pic.png` (a real PNG at least 2400 px wide), `doc.pdf` (a real PDF of 3 or more pages), `clip.mp4` or `clip.webm` (a real tiny video, if you can
make one; skip the video steps otherwise), `tone.wav` (a real tiny WAV), `a.txt` (`line 1` + newline + `<b>x</b>`),
`photo.png` (the **text** `<html><body><script>document.title='PWNED'</script></body></html>`, not an image: a
renamed HTML file), `blob.bin` (a few KB of random bytes) and `fake.png` (2 KB of zero bytes). No recipients. Open the link
`/t/<slug>/` in the Visitor window.

| # | Action | Expected result |
|---|---|---|
| 1 | Read the top of the file list. | A line with an eye icon: "N of 8 files can be previewed before you download them." where N counts `pic.png`, `doc.pdf`, `a.txt` and `photo.png` only (**not** `blob.bin`, `fake.png`, the video or the audio: video and audio have **no preview**, playing them would be downloading them). Nothing is open. |
| 2 | Look at the rows. | Each row has a file-type icon. Previewable rows: the name is a button, a **Preview** button (eye icon, accessible name "Preview <name>") sits left of **Download**. `blob.bin`, `fake.png`, the video and the audio read "<size> - no preview" and have only **Download**. |
| 3 | Reload and wait. | No dialog opens by itself. |
| 4 | Click **Preview** on `pic.png`. | A dialog opens (focus on **Close**): header with the icon, "pic.png", the size and "k of N" with Previous and Next file buttons. The first time, "Preparing preview..." may flash; then a **smaller version** of the image shows (its width at most 1600 px: right-click > open image in a new tab to read it, or the footer note "A smaller version of the image."). Footer: **View full image**, **Download**, **Close**. The page behind does not scroll. There is no text claiming the preview is not a download, and no "This counted as a download." yet. |
| 5 | Click **Next file** until `doc.pdf`, then `a.txt`. | The PDF shows its first page as a downsized image with a bar "Previous page / Page 1 of N / Next page" (distinct from the round file buttons) and the note "Smaller versions of the pages."; **View full document** is offered. `a.txt` shows the text `line 1` and `<b>x</b>` **literally** (the tags are visible, nothing bold); it is not cut, so no "Showing the first 64 KB." and no **View full document**. |
| 6 | Click the name `photo.png` in the list (close the dialog first). | The dialog opens on `photo.png` and shows the **source text** `<html><body><script>...` -- as text. The tab title does not become `PWNED`, no alert. No Formatted / Raw switch. |
| 7 | Press ArrowRight and ArrowLeft with the dialog open. | The dialog moves among the previewable **files** only (never `blob.bin` / `fake.png`) and wraps around; the position text updates. With a PDF shown, Page Down / Page Up move among its **pages**, not files. |
| 8 | Press Tab repeatedly; press Shift+Tab. | Focus stays inside the dialog (Close, Previous, Next, View full, Download...). |
| 9 | Press Escape. | The dialog closes and focus returns to the button that opened it. Open it again and click the backdrop: it closes. |
| 10 | The sender's dashboard row of `PREV`: look at the download log. | No download was recorded by all this previewing. Then click a **Download** link in the dialog: the log now has exactly that download. |
| 11 | Visit `/t/<slug>/preview/<id of fake.png>/` and of `blob.bin` (read the ids from the Download links). | Both 404 -- the type comes from the bytes, not the name. |
| 12 | Visit `/t/<slug>/preview/<id of photo.png>/`. | The browser shows the HTML **as plain text** (response `text/plain; charset=utf-8`), not a page. |
| 13 | Visit `/t/<slug>/preview/<id of pic.png>/` and of `doc.pdf`. | Both 404: a preview of an image or a PDF is never the file itself (its downsized pages are under `.../status/` and `.../page/<n>/`). |
| 14 | Send a second transfer `PREV2` with `pic.png`, password `pw1`, no recipients, and open its link in a clean window. | The hint reads "You can preview this file once you enter the password.", the row shows **Locked** with no Preview button, and `/t/<slug2>/preview/<id>/status/` answers 403. After entering `pw1` the hint reads "You can preview this file before you download it." and the Preview button works. |
| 15 | Send a third transfer with only `blob.bin`. | No hint line and no "no preview" text; only **Download**. |
| 16 | Phone width (375 px) and dark mode with the dialog open. | The dialog fits the screen with the footer wrapping; readable in dark mode; Previous / Next and the page bar stay reachable. |
| 17 | Open the dialog on `pic.png` in the browser's network panel while the page's `fetch` calls are visible, and block its page image (devtools > block request URL for `*/previews/*`). | The dialog shows "This file can't be previewed here. You can still download it." with Download working: never a blank dialog. Same when the status answers an error (switch the network to offline and click another file). |

### FT-65 Markdown files: Formatted and Raw

**Purpose:** Markdown is shown formatted with a switch to the raw text, never trusting what is in the file.
**Preconditions:** FT-64's sender. Send a transfer `MD` with `notes.md` containing:
```
# Title

Some **bold** text, a [link](https://example.com) and <script>document.title='PWNED'</script>

![pic](https://example.com/x.png)

| a | b |
|---|---|
| 1 | 2 |
```
`page.html` (`<h1>Hi</h1><script>document.title='PWNED'</script>`) and `blob.md` (a few KB of random bytes named `.md`).

| # | Action | Expected result |
|---|---|---|
| 1 | Open the link and **Preview** `notes.md`. | Shown **Formatted**: a heading "Title", "bold" in bold, a link, a table. The `<script>` text appears as visible literal text (escaped), the tab title does not become `PWNED`, and there is no image (the Markdown image shows only as its link text). In the footer a segmented control **Formatted | Raw** with Formatted pressed (`aria-pressed="true"`). |
| 2 | Click **Raw** (or Tab to it and press Enter/Space). | The exact Markdown source is shown as text; Raw is pressed, Formatted not; the footer says nothing about a cut (the file is small). Click **Formatted**: back to the rendering. |
| 3 | Close, open `notes.md` again. | Formatted is the default again. |
| 4 | Preview `page.html`. | The raw source `<h1>Hi</h1><script>...` as text; **no** Formatted / Raw switch; no `PWNED`. |
| 5 | `blob.md` in the list. | "no preview" (random bytes are not text, whatever the name). |
| 6 | Visit `/t/<slug>/preview/<notes.md id>/`. | JSON (`application/json`) with `text` and a sanitised `html` (the `<script>` is `&lt;script&gt;`); `/t/<slug>/preview/<page.html id>/` is `text/plain`. |

### FT-66 Sending without recipients

**Purpose:** recipients are optional: the sender gets a link to share.
**Preconditions:** signed in as `qa.user@example.com` (100 credits) on `/transfer/send/` with a fresh draft and one uploaded file `solo.txt`.

| # | Action | Expected result |
|---|---|---|
| 1 | Leave Recipients empty and click **Send**. | The page goes to the sent page: heading **Your files are ready**, "Share this link with anyone you like. We also emailed it to you.", the link in a read-only input and **Copy** (which turns **Copied**). It does **not** say "We emailed the recipients". |
| 2 | `/__e2e__/mail/` (reload until it arrives). | Exactly one email, to `qa.user@example.com`, subject `Your transfer "solo.txt" is ready to share`; text "Your transfer "solo.txt" is ready. Nobody was emailed: share the link below." with `Download link: <BASE>/t/<slug>/` and the manage link. No email to anyone else. |
| 3 | Open the link in the Visitor window and download the file. | It works like any transfer; the sender gets the "was downloaded" email if notify was checked. |
| 4 | Open `/transfer/`, **Manage** on the new row. | The Recipients list reads "No recipients: nobody was emailed. Share the link yourself, or add recipients below to email it." |
| 5 | Add `qa.late@example.com` with **Add**. | The recipient is listed with **Resend**, and an email "solo.txt" arrives for it. |
| 6 | Anonymous sending (`/transfer/send/anon/`, if enabled in FT-31). | Its Recipients field is still required ("Add at least one recipient."): unchanged. |

### FT-67 Downsized previews, "View full" and the download count

**Purpose:** a preview is a sample, never the file; "View full image / document" counts as exactly one download, and the Download after it does not count again.
**Preconditions:** sign in as `qa.user@example.com` and send a transfer `SAMP` with **Max downloads = 3**, no recipients, and the files `big.png` (a real PNG about 3000 x 2000), `doc.pdf` (a real PDF of 25 pages) and `tiny.png` (a real 40 x 30 PNG). Open its link in the Visitor window. On the sender's dashboard row **Manage** shows the download log and "x of 3 downloads" (reload it between steps).

| # | Action | Expected result |
|---|---|---|
| 1 | **Preview** `big.png`. | After "Preparing preview..." (only the first time), a smaller image: open it in a new tab and read its size: the longer side is **1600 px** at most (3000 x 2000 shows as 1600 x 1067) and the file type is WebP. The footer says "A smaller version of the image." and offers **View full image**. The dashboard log still shows **0 downloads**, and "3 downloads left" (or the equivalent). |
| 2 | Close and **Preview** `big.png` again. | The sample shows at once (no "Preparing preview..."): it was built once and reused. |
| 3 | **Preview** `tiny.png`. | Shown at its own size (40 x 30): a small image is **never enlarged**. |
| 4 | **Preview** `doc.pdf`. | After "Preparing preview...", page 1 as an image, "Page 1 of 20" in a bar with **Previous page** (disabled) and **Next page**, and the note "Smaller versions of the first 20 of 25 pages." Click **Next page** to page 20: **Next page** is then disabled. **Previous page**, Page Up and Page Down work; the round Previous / Next buttons over the viewer and the arrow keys move between *files* (so the page bar is a different control). |
| 5 | The dashboard row. | Still **0 downloads**. The sender's "was downloaded" email has not arrived (`/__e2e__/mail/`). |
| 6 | With `big.png` in the dialog click **View full image**. | The full image shows (open it: 3000 px wide), **View full image** is gone and the footer says "This counted as a download." The dashboard now logs **1 download** of `big.png` ("2 downloads left") and the sender's "was downloaded" email arrives. An **Open in new tab** button is now in the footer: it opens the full image in a new tab (a `blob:` address, no new request in the network panel) and the log still shows **1** download. A text file's full view has no such button. |
| 7 | Click **Download** in the dialog, and then **Download** on the row of `big.png`. | The file saves with the name `big.png`. In the browser's network panel the dialog's Download makes **no request** (the browser saves what it already has). The log still shows **1** download after the dialog's Download. The row's Download link, on the other hand, goes to the server: because this session's View full counted that file, it is the one free repeat and the log still says 1 (a link opened in a **new tab** of this session behaves the same, once). Click the row's Download **again**: now it is a real download and the log shows 2. |
| 8 | Click **View full document** on `doc.pdf`. | The whole PDF shows in the browser's PDF viewer inside the dialog, "This counted as a download.", the log has the download of `doc.pdf` (one more). The footer's Download saves `doc.pdf` and adds nothing. **Open in new tab** opens the same PDF in a tab of its own (a `blob:` address); the log still has one download of `doc.pdf`. |
| 9 | **Max downloads edge.** On the dashboard set Max downloads of `SAMP` to the number of downloads used plus 1, then in the Visitor window **View full image** on `tiny.png`. | It works and shows the file; the transfer has now reached its limit. Reload the page in a clean window: the neutral "no longer available" page. In the first window the dialog is still open: click **Download** in it: it saves `tiny.png` (the blob). Now close and try the row's **Download** link: it saves `tiny.png` once (the guard), and the log still counts that one download only. A second click on it is the neutral "no longer available" page. |
| 10 | In a clean window (another visitor) with the link of a fresh transfer `SAMP2` (Max downloads 1, `big.png`): **View full image**. | Counts as the last download: the page is "no longer available" for everyone else straight away; this visitor's dialog keeps showing the image and its Download works (once). |
| 11 | The **fallback** when the browser may not read the bucket: in devtools block every request to the bucket's host for `fetch`/XHR (or run the visitor window with the bucket's CORS rule removed) and **View full image** on another file of a fresh transfer. | The full image is still shown (from the bucket's URL directly); "This counted as a download."; the **Download** that follows is served from the server and the log shows **one** download for that file. |
| 12 | Sender's dashboard, **Manage** on `SAMP`, look at "Size" / the storage line, and the Costs page. | The stored size is the files' own: the preview pages are **not** part of it and not billed. |

### FT-68 Text and Markdown are a 64 KB sample

**Purpose:** a text preview shows only the start of a long file, and the whole file is one click (and one download) away.
**Preconditions:** sign in as `qa.user@example.com` and send a transfer `TXT` (Max downloads 5, no recipients) with `short.txt` (`hello`), `long.txt` (a file of the line `line N` repeated up to about 200 KB), `huge.txt` (the line `x` repeated to about 6 MB) and `long.md` (a Markdown file with a `# Title` and then about 100 KB of paragraphs). Open the link in the Visitor window.

| # | Action | Expected result |
|---|---|---|
| 1 | **Preview** `short.txt`. | The text; no cut note, no **View full document**. |
| 2 | **Preview** `long.txt`. | The first lines; the footer says "Showing the first 64 KB." and offers **View full document**. Scroll to the end of the text: it ends near 64 KB (about 5,500 lines), not at 200 KB. Press ArrowLeft / ArrowRight with the focus **inside** the text (click in it): the text scrolls, the dialog does **not** switch file; with the focus on the dialog's buttons the arrows switch files. |
| 3 | **Preview** `huge.txt`. | The first 64 KB and the note "Showing the first 64 KB. Download the file to read all of it." There is **no** View full document (the file is over 5 MB). |
| 4 | **Preview** `long.md`. | Formatted by default with the switch; the formatted note about the start of the file may show; **View full document** is offered. |
| 5 | Click **View full document** on `long.txt`. | The whole file shows (scroll to the end: line 40,000-ish), the footer says "Showing the whole file as plain text." and "This counted as a download."; the dashboard log shows 1 download of `long.txt` (and the downloads-left count went down by one). Click it again after closing and reopening: no extra download is logged. |
| 6 | **View full document** on `long.md`. | The whole Markdown source as text (the formatted view belongs to the sample), counted once. |
| 7 | Visit `/t/<slug>/preview/<long.txt id>/` twice. | Both answer `text/plain; charset=utf-8`, at most 65,536 bytes, and no download is logged. Visit `/t/<slug>/preview/<short.txt id>/full/`: 404 (nothing more to show). |

### FT-69 Preview pages are kept, reused and cleaned up

**Purpose:** the downsized pages live with the transfer and are deleted with it, with the file, and by the daily job when nobody uses them.
**Preconditions:** FT-67's sender and transfer `SAMP` with `big.png` and `doc.pdf` previewed at least once. Shell steps use `python tests_e2e/ai/manage.py` (see the README).

| # | Action | Expected result |
|---|---|---|
| 1 | Shell: list the bucket's objects under `transfers/<transfer id>/` (e.g. with the Floci CLI or `S3Storage.list_keys`). | Besides one object per file there are `previews/<file id>/1.webp` for `big.png` and `previews/<file id>/1.webp` ... `20.webp` for `doc.pdf`. |
| 2 | Shell: `from apps.file_transfer.models import TransferFile; print(list(TransferFile.objects.values_list('name', 'preview_status', 'preview_pages', 'preview_total_pages')))`. | `big.png` ready 1 1; `doc.pdf` ready 20 25. |
| 3 | Shell: set `preview_last_used_at` of `big.png` to 15 days ago, then run `python tests_e2e/ai/manage.py shell -c "from apps.file_transfer import jobs; jobs.purge_previews()"`. | `big.png`'s `previews/` object is gone and its status is `none`; `doc.pdf`'s pages are still there. The `/admin/core/scheduledjob/` page lists `file_transfer.purge_previews` with a description. |
| 4 | **Preview** `big.png` again in the Visitor window. | "Preparing preview..." again, then the image: it was built again. |
| 5 | Sender's dashboard row of a transfer: **Delete now** (a transfer with previews built). | The files **and** the `previews/` objects under the transfer's prefix are gone. |
| 6 | In a request (FT-54 onwards) that has an image uploaded by a visitor and previewed after it was marked done (**Preview** shows after Done), the owner **Remove** the file in the dashboard. | The file's `previews/<file id>/` objects are deleted with it. |
| 7 | Take down a transfer that has previews (admin, ADM-21). | The previews are deleted with the files; the public page is the neutral one. |
| 8 | Upload a corrupt "PNG" (the PNG signature followed by garbage, 2 KB) and **Preview** it. | The dialog says "Preview not available for this file." (no retry button) and still offers **View full image** and **Download**. A second click gives the same without "Preparing preview...". |
| 9 | Upload a PDF over 50 MB and an image over 100 megapixels (a 12000 x 9000 PNG), **Preview** each. | Both say "Preview not available for this file." (they are never read for a preview / refused before decoding) and offer View full and Download. |

### FT-70 Pasting an image from the clipboard

**Purpose:** an image in the clipboard is one more way to add a file (issue #313): named after the time, converted to WebP, text ignored.
**Preconditions:** signed in as `qa.user@example.com` on `/transfer/send/` with a fresh draft. A real browser can paste a real screenshot with Ctrl+V / Cmd+V (copy one first, e.g. Cmd+Shift+Ctrl+4 on a Mac); when the clipboard cannot be filled, run this in the page's console where a step says "paste" (the `selector` and `what` arguments are the last line):

```js
// Paste an image (or `what` = 'text' | 'pdf' | 'image+text') into `selector` (empty = the page).
(async (selector, what) => {
  const dt = new DataTransfer();
  if (what.startsWith('image')) {
    const c = Object.assign(document.createElement('canvas'), { width: 60, height: 40 });
    c.getContext('2d').fillRect(0, 0, 60, 40);
    dt.items.add(new File([await new Promise(r => c.toBlob(r, 'image/png'))], 'image.png', { type: 'image/png' }));
  }
  if (what === 'pdf') dt.items.add(new File(['%PDF-1.4 x'], 'doc.pdf', { type: 'application/pdf' }));
  if (what === 'text' || what === 'image+text') dt.setData('text/plain', 'just some text');
  const e = new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true });
  (selector ? document.querySelector(selector) : document.body).dispatchEvent(e);
  return e.defaultPrevented;   // true = the page took it
})('', 'image')
```

| # | Action | Expected result |
|---|---|---|
| 1 | Look under the drop zone's buttons. | The small line "You can also paste an image: Ctrl+V" (**⌘V** on a Mac) is visible. It is not shown on a phone or tablet with no mouse. |
| 2 | Copy some text, click on the page background and paste (Ctrl+V). | Nothing happens: no row is added, no error. |
| 3 | Paste an image (a screenshot). | A row appears named like `2026-11-15-21-03-07.webp` (the local time of the paste; `.webp` in Chrome and Firefox), with a size and a progress bar, and ends with the green check. A screen reader hears "Pasted ... from the clipboard." |
| 4 | Paste two images within the same second (the console snippet with `'image'` twice in one call, or paste, paste quickly). | The names differ: the second ends `-2` before the extension. |
| 5 | Focus the Message field of the send form, copy some text and paste. | The text goes into the field as usual; no file is added. |
| 6 | Paste a PDF file copied in the file manager. | Nothing is added (only images are taken); the Choose files button is the way. |
| 7 | **Send** the transfer with the pasted images and open the link in the Visitor window. | The files are listed and download with their timestamp names; the downloaded `.webp` opens as the image that was pasted. |
| 5b | Focus the Message (or recipients) box and paste an image alone (a screenshot). | Nothing is added and nothing is uploaded: the browser does what it does with an image in a text box. |
| 5c | In the file manager copy a real image file (`diagram.png`, then a `.jpg`) and paste on the page background. | Rows named `<time>.png` and `<time>.jpg`: the original format and bytes are kept (compare the size with the file's). A screenshot, in contrast, ends in `.webp`. |
| 5d | Cut the network (DevTools > Offline) in the middle of a pasted image's upload, then go online. | The row is **Paused** with "Upload interrupted by a network error." and a **Retry** button (not "Choose the file"); Retry finishes the upload. |
| 8 | Open the anonymous send page (`/transfer/send/anon/`, if enabled) and a file request link (FT-54) in the Visitor window and paste an image on each. | Both take it the same way (hint, row, check). On a request that is **Done** (the download page) there is no hint and a paste does nothing. |

### FT-71 Titles: optional on a send and on a request

**Purpose:** a send and a request can have a title; without one the dashboard names a send by its first file and a request "Untitled request", and a title is in no email subject but the expiry reminder's (issue #318).
**Preconditions:** signed in as `qa.user@example.com` with credits; the mail page `/__e2e__/mail/` works (emails.md MAIL-01). Uses fresh drafts; each send needs one uploaded file (`titled.txt`, `plain.txt`).

| # | Action | Expected result |
|---|---|---|
| 1 | `/transfer/send/`, upload `titled.txt`. Title `Q3 <b>report</b>`, Recipients `qa.title@example.com`, **Send**. | The sent page shows "Q3 <b>report</b>" as plain text above the heading (no bold) and "Your transfer is on its way". |
| 2 | `/transfer/` > Sent. | The row is named **Q3 <b>report</b>** (not `titled.txt`), with "1 file". |
| 3 | Open the transfer's download link in the Visitor window. | The page heading is **Q3 <b>report</b>** (escaped text), the browser title "Q3 <b>report</b> - ZipTrigo", and the file `titled.txt` is listed below. |
| 4 | `/__e2e__/mail/?to=qa.title@example.com` and `?to=qa.user@example.com`. | Recipient: subject `Q3 <b>report</b>` (the title, as typed), body starting "Sent to you by someone using ZipTrigo.", a blank line, then "You have received a file: titled.txt." (the title is nowhere in the body). The sender's copy: subject `Your transfer "titled.txt" is on its way`, body `Your transfer "Q3 <b>report</b>" was sent to: ...`. |
| 5 | New send with `plain.txt` and **no** title. | The row is named `plain.txt`; the download page heading is `plain.txt`; the recipient email's subject is `plain.txt`; the sent page has no title line. |
| 6 | New send: Title of 101 characters (remove the `maxlength` first, as FT-54 step 6), **Send**. | Red box "Title: Ensure this value has at most 100 characters (it has 101)."; nothing is sent, the file stays listed. |
| 7 | `/transfer/request/new/`: leave **Title (optional)** empty, **Create the request**. | The created page says "Share this link with the people you want files from." (no title after the colon). The Requests tab names the row **Untitled request**; its Manage > Settings **Title** box is empty and not required. |
| 8 | Open that request's link in the Visitor window. | The heading is **Upload files** (and the browser title "Upload files - ZipTrigo"); "Untitled request" appears nowhere on the public page. |
| 9 | Settings of a titled request: clear **Title**, **Save**. | The row becomes **Untitled request**; saving works with an empty title. |
| 10 | Anonymous sending (`/transfer/send/anon/`, if enabled in FT-31): the form has **Title (optional)** after Recipients; a title typed there shows on the anonymous sent page and the download page after confirmation. | As the logged-in send; the confirmation email subject has no title. |
| 11 | (API / CLI, shell) With a token from `inv filetransfer login`, `inv filetransfer send local <file> --title "CLI title"` then `inv filetransfer list local`; `inv filetransfer request-create local --signed-in`; `inv filetransfer requests local`. | The send is listed as `CLI title`; the request is created with no title and listed as `(untitled)`. |

### FT-72 Renaming a file before sending

**Purpose:** on the send pages a finished file can be renamed before **Send**, so recipients see the new name; the extension is kept (a pasted image is named after the time).
**Preconditions:** signed in as `qa.user@example.com` with credits on `/transfer/send/` with a fresh draft.

| # | Action | Expected result |
|---|---|---|
| 1 | Paste an image (FT-70) and wait for the green check. | The row has a pencil (**Rename**) before the bin. A row still uploading or **Paused** has no pencil. |
| 2 | Click the pencil. | The name becomes a box holding `2026-...-..` (without `.webp`, which is shown beside it), with **Save** and **Cancel**; the box is focused. |
| 3 | Type `Diagram` and press Enter. | The row reads `Diagram.webp (<size>)` with the check; the send form was **not** submitted. |
| 4 | Rename it again with only spaces and press **Save**; then press Escape. | A red line `Give the file a name.` under the row; Escape puts the row back as `Diagram.webp`. Signed out in another tab, a rename says "Your session has ended. Sign in again to rename the file." |
| 5 | Reload the page (the URL has `?resume=`). | The row is still `Diagram.webp`. |
| 6 | Add a recipient and **Send**; open the link in the Visitor window. | The file is listed and downloads as `Diagram.webp`; the recipient's email names `Diagram.webp`. |
| 7 | Do steps 1 to 3 on the anonymous send page (`/transfer/send/anon/`, if enabled). | The same. A file request's upload page (FT-54) has **no** pencil. |

### FT-73 Markdown message: preview and formatted page

**Purpose:** the message of a send or a request is Markdown; the sender previews it, the recipient sees it formatted (never as raw text) and nothing in it can run (issue #356).
**Preconditions:** signed in as `qa.user@example.com` with credits; a Visitor window with no session.

| # | Action | Expected result |
|---|---|---|
| 1 | `/transfer/send/`, upload any small file (FT-03). Look at **Message**. | Above the box a **Write / Preview** switch (Write pressed); below it "Markdown: ..." help. |
| 2 | Type `# Hello`, a blank line, `Some **bold** and *italic* text, a [link](https://example.com), and `code`.`, a blank line, `- one` and `- two` on two lines, a blank line, a table (`\| a \| b \|` / `\|---\|---\|` / `\| 1 \| 2 \|`) and a fenced block of three backticks + `python` with `x = 1`. Click **Preview**. | The box is replaced by a rendered block: a heading **Hello** (an `<h3>`, never an `<h1>`: check in the page inspector that the page still has one `<h1>`), bold and italic words, a link followed by its host in small muted text (`(example.com)`), inline code, a bulleted list, a table with borders and the code block with colours. **Write** is no longer pressed. |
| 3 | Click **Write**. | The textarea is back with the text as typed and has the focus. |
| 4 | Add `<script>alert(1)</script>`, `<img src=x onerror=alert(2)>` and `[x](javascript:alert(3))` on new lines, then **Preview**. | The three show as literal text (the script and image tags are visible as text, no alert, the last is not a link). |
| 5 | Fill the **Password** field with `secret`, then **Preview** again. | Still renders; the browser's network log shows the preview request (`POST /transfer/message/preview/`) carrying only `message` and the CSRF token, not the password or recipients. |
| 6 | Clear the box and **Preview**. | "Nothing to preview yet." The box stops accepting text at 2,000 characters (`maxlength`); the same holds for the Message box of `/transfer/request/new/` and of a request's Settings on the dashboard. |
| 6b | Type `[Upload files](https://evil.example/x)`, `[write](mailto:a@b.example)` and the bare address `https://plain.example/` on separate lines, **Preview**. | The first reads `Upload files (evil.example)`, the second `write (a@b.example)`; the bare URL shows no second copy of the host. |
| 6c | In another tab sign out, then back in the first tab click **Preview**. | The pane says "Your session has ended. Sign in again to preview."; the page is not navigated away and the typed text is still there under **Write**. |
| 7 | Put the formatted text of step 2 back (without the script lines), add a recipient `qa.mail.md.<r>@example.com`, **Send**, open the download link in the Visitor window. | The message under the heading is formatted exactly as the preview: heading, bold, list, table, coloured code, working link (opens in a new tab) followed by its host, e.g. `(example.com)`. There is **no** "Raw", "Plain text" or other switch. Dark mode (account Appearance) keeps it readable. |
| 8 | `/__e2e__/mail/?to=qa.mail.md.<r>@example.com`. | The recipient's email carries the message **as typed** (the Markdown source) in its text body; its subject has nothing of the message. |
| 9 | Sign out. `/transfer/send/anon/` (if enabled in FT-31): upload a file, type `**hi**`, **Preview**. | Renders bold **hi** with no account (the anonymous preview). With anonymous sending off the preview URL `/transfer/send/anon/message/preview/` is a 404. |
| 10 | `/transfer/request/new/`: Message `Please send the **signed** contract.`, **Preview**, then create the request (anyone). Open its link in the Visitor window. | The preview and the upload page both show "signed" in bold, no raw asterisks. |
| 11 | Dashboard > Requests tab > the request > **Manage** > Settings: the **Message** box has the same Write / Preview switch; change it to `*updated*`, **Preview**, **Save**. | The preview shows *updated* in italics; after saving, the upload page in the Visitor window shows it in italics. |
| 12 | Open the invite email of a request for "Only these people" with Message `**Bold** & <b>x</b>` (MAIL-27). | Neither part is formatted: the HTML part shows `**Bold** & <b>x</b>` as escaped text (no `<strong>`, `&lt;b&gt;`), the text part is the source as typed. |
| 13 | Request Message `# Big` and `[Upload files](https://evil.example)`; open the upload page in the Visitor window. | "Big" is a smaller heading than the page title and is not an `<h1>`; the link reads `Upload files (evil.example)`. |

### FT-74 Download your data: transfers, requests and the download log, with no files and no IPs

**Purpose:** the export lists what was sent and requested, who it went to and the download log, without a single file, IP address, password hash or storage key (issue #416, PR 3; metadata only, as decided on the issue).
**Preconditions:** FT-07 and FT-09 (a send with a password, a download limit and recipients), FT-20 to FT-22 (opened and downloaded at least twice by a visitor, once with **Download all**, so the download log has entries with IPs), FT-55 to FT-58 (a request, "Only these people", with an invitee, uploads by a signed-in person and by an anonymous one, one marked done), a transfer you deleted (FT-26), and, if ADM-21 was run, a taken-down one; a balance of at least 100 credits. Start an export with JSON and XLSX (ACC-57) and read entries with the shell step of ACC-61.

| # | Action | Expected result |
|---|---|---|
| 1 | Open the dialog, tick **Also download files**. | **File Transfer** is **not** in the list of apps ("From which apps"): it has no files, only its data. |
| 2 | Read `file_transfer/transfers.json`. | One object per send you made, the deleted and ended ones included (flagged by `status` and `deleted_at` / `ended_at`), never a draft (nor one `cleanup_drafts` abandoned: `deleted` and never sent) or another user's. `id`, `status`, `title`, `display_name`, `message` (Markdown **as typed**), `recipients` (`id`, `email`, `last_sent_at`), `files` (`id`, `name`, `size`, `uploaded_at`: **names and sizes only**), `expires_at`, `max_downloads`, `downloads_remaining`, `download_count` (the dashboard's number), `has_password: true` (**never the password or a hash**), `notify_on_download`, `size_bytes`, `credits_charged`, `download_url` (`<site>/t/<slug>/`, the whole address) and `slug`, `held_for_review`, `taken_down` and `takedown_reason` (the reason the row on the dashboard shows; nothing else staff wrote), `created_at`, `sent_at`, `ended_at`, `deleted_at`. |
| 3 | Read `file_transfer/requests.json`. | One object per file request: the settings of FT-54 (`upload_audience`, `max_files`, `max_total_size_bytes`, the effective limits), `is_open`, `done_at` and `done_by` (the name of the person who marked it done), `invites` (`id`, `email`, `last_sent_at`), `url` and `slug`, and `files`: the **uploaded** files only (not one still in progress) with `uploader_name` and `uploader_email` as the dashboard row shows them (the signed-in uploader's account name and email, an anonymous one's typed name and an empty email). `file_count`, `uploader_count` and `download_count` match the row. |
| 4 | Read `file_transfer/downloads.json`. | One object per entry of the dashboard's download logs (and the older ones, beyond the 20 the page shows): `transfer_id`, `file_id`, `file_name` (`null` when there is no file), `kind` (`file`, or `zip_or_removed_file` for "Download all" **and** for a file the owner removed from a request afterwards: the log can't tell them apart) and `created_at`. **No `ip`, no visitor identity.** |
| 5 | Search the three files for the visitor's IP address (the `Download log` of the dashboard shows it), for the password you set, for `pbkdf2`, for the storage bucket's key (`transfers/<id>/`) and for a checksum. | Nowhere. |
| 6 | Look at the zip's entries. | `file_transfer/` has the three `.json` files, `schemas/` and (XLSX ticked) `file_transfer.xlsx` with the sheets `transfers`, `requests` and `downloads`; no `files/` folder, no stored file. `manifest.json`'s `apps.file_transfer` has no `files` entry and the `files` list has none of kind `current` or `original` for it. |
| 7 | Read `README.txt`. | Under "HELD BUT NOT EXPORTED": `- File Transfer: the files themselves: File transfer deletes them when a transfer ends, ... Download live files from the dashboard while the transfer is available.`, `- File Transfer: reports other people made ...`, `- File Transfer: the IP addresses of the people who downloaded your transfers or uploaded to your requests ...` and the line about password hashes and storage locations. |
| 8 | As a user who never used file transfer, start an export and read the three files. | `[]` each; no `Transfer` row was made for them. |

### FT-75 Viewing the recipients' page as the sender

**Purpose:** the sender can open the page their recipients get, without using up a download, notifying anyone or being asked for the password; a recipient still sees the normal page (issue #437).
**Preconditions:** signed in as `qa.user@example.com` with credits; a Visitor window with no session; a send with **two small files** (one a text or image file, so it can be previewed), a password and **Max downloads = 1** (FT-09), not yet downloaded by anyone.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/transfer/`. Look at the row of the send, next to **Copy link**. | A **View page** button (eye icon). An ended transfer's row has none. |
| 2 | Click **View page**. | It opens in a **new tab** at `/t/<slug>/`. A sage banner at the top: "This is the page your recipients see. Downloads you make here aren't counted and nobody is notified." and "Recipients are asked for the password first; you aren't.", with **Back to your transfers**. No password form: each file has a **Download** button. No **Report this transfer** at the bottom. |
| 3 | Click **Download** on one file, then **Download all** (and its link). If a file can be previewed: **Preview** it, click **View full** and read the line under the preview. | The files download. The dialog says "Not counted: you sent this transfer." (never "This counted as a download."). Back on the dashboard (reload) the row still says **Downloads: 0 / 1 (1 left)**, status **ACTIVE**, and the **Download log** has no entry. No "file downloaded" email arrives (`/__e2e__/mail/`). |
| 4 | In the Visitor window open the same link. | The normal page, **no banner**, the password form and **Report this transfer**. After the password the visitor can download once; the transfer then ends (FT-20 to FT-22). |
| 5 | In the owner's window **Disable** a (new) transfer from the dashboard and reload its page `/t/<slug>/`. | The "This transfer is no longer available" page, status 404, with the banner "This transfer is disabled, so the link shows this page to everyone. Only you see this note." and **Back to your transfers**. The Visitor window shows the same page **without** the banner and without any reason. |
| 6 | Send a new file (FT-03 to FT-05) and look at the **Your transfer is on its way** page. | Under the link box: **View the page your recipients see** (new tab, same page as step 2). |
| 7 | **Request files** (FT-54): look at the request's row. | It has **View page** too; opening it shows the request's own page as before (no banner). |

### FT-76 Editing a sent transfer's title and message, and showing a typed password

**Purpose:** the sender can change the title and message of a transfer already sent, and can check a password as they type it, both under **Manage** on the dashboard.
**Preconditions:** signed in as `qa.user@example.com` with credits; a Visitor window with no session; an active send with a title, a message, one recipient and no password.

| # | Action | Expected result |
|---|---|---|
| 1 | `/transfer/` > **Manage** on the row. Type `secret1` in **Password**, then click the eye at the right of the box, then click it again. | The box shows dots, then `secret1` (the button reads "Hide password" and shows a crossed eye), then dots again. Nothing is saved. A transfer that already has a password shows an **empty** box: the saved one can't be shown. |
| 2 | On the Requests tab, **Manage** a request > **Settings**: do step 1 on its **Password** box. | The same eye and behaviour. |
| 3 | Back on the send, click **Edit title & message**. | A form with **Title (optional)** (focused, holding the current title) and **Message (optional)** with the Write / Preview switch (FT-73), "The download page shows the change at once. Nobody is emailed again.", **Save changes** and **Cancel**. |
| 4 | Change both, click **Cancel**, then **Edit title & message** again. Change the title and press Escape, then open it again. | Both times the form holds the saved values; nothing changed. |
| 5 | Title `Renamed <b>x</b>`, message `Now **updated**`, **Save changes**. | The row returns with "Title and message saved.", named **Renamed <b>x</b>** (plain text), with **Manage** still open, the focus on **Edit title & message** and the download log (if any) still listed. |
| 6 | Open the download link in the Visitor window. | The heading is **Renamed <b>x</b>** and the message shows "updated" in bold. |
| 7 | `/__e2e__/mail/?to=<the recipient>`. | No new email since the send. |
| 8 | Clear both boxes and **Save changes**. | The row is named by its first file again; the download page has no message. |
| 9 | Remove the title box's `maxlength` in the page inspector, type 101 characters and some message, **Save changes**. | The form stays open with what was typed, a red box "Title: Keep the title to 100 characters or fewer." and the same message under **Title**; nothing changed. **Cancel** and open again: the saved values, no red box. |
| 10 | Disable the transfer, then edit its title. | Saved (a disabled transfer can be edited). A transfer on hold for abuse review, or ended, has no **Manage** button. |
| 11 | With the form open, hold the transfer from another window (ADM-24), then **Save changes**. | The row is redrawn with "This transfer is on hold pending review and cannot be changed right now." and no **Manage**; nothing changed. |
| 12 | With the sender on the block list (ADM-25), edit the title of an active send, and the title of a request in its **Settings**. | "Sorry, you can't send transfers at this time" both times; nothing changed. Saving the request's settings with its title and message untouched works. |

### FT-77 Photo albums on the send page

**Purpose:** a sender can make a send a photo album, arrange it and send it (issue #491). What recipients see is FT-79.
**Preconditions:** Session A (`qa.admin`), Session B (`qa.user`, with credits); three small JPEG photos named `b.jpg`, `a.jpg`,
`c.jpg` with no date taken, and a text file `notes.txt`, on the testing machine. At the end, untick "Albums enabled" again.

| # | Action | Expected result |
|---|---|---|
| 1 | Session B: `/transfer/send/`. | No **Photo album** box anywhere (the setting is off). |
| 2 | Session A: `/admin/file_transfer/filetransfersettings/1/change/`, tick "Albums enabled", Save. Session B: reload, add the three photos. | A **Photo album** box, unticked. A line: "All 3 files are photos. Send them as a photo album?" with **Make it an album** and **No, thanks**. |
| 3 | Click **Make it an album**. | The box is ticked and focused, the file list closes to "3 files". Below: "3 photos", **Order** (Date taken selected), thumbnails `a`, `b`, `c` each with a handle and a star, `a` marked **Cover**; "Recipients can download" (Low and high res selected). The button reads **Send album**; under Max downloads: "Only high res downloads count. A zip counts as one." |
| 4 | Add `notes.txt`. | An amber box: "1 file is not a photo and won't be shown in the album." "It is only included when someone downloads all the originals.", `notes.txt`, **Remove these files**. |
| 5 | Pick **Low res only**. | The box now says "With low res only, it won't be sent to recipients." Max downloads is disabled, "Low res downloads are not counted, so there is nothing to limit." |
| 6 | Tab to the handle of `a.jpg` and press the Right arrow. | `a` moves after `b`, the handle keeps the focus, **Manual** is selected. |
| 7 | Click the star of `c.jpg`, then reload the page. | Ticked, Manual, order `b`, `a`, `c`, `c` marked Cover, Low res only: all kept. |
| 8 | Drag `c`'s thumbnail onto `b`'s. | `c` moves first; still Manual. |
| 9 | Click **Remove these files**, then add `notes.txt` again. | The box goes and comes back. |
| 10 | In a second tab open the same address (`?resume=...`), pick **Low and high res** there, then click **Send album** in the first tab. | A red box: "The photo album choices changed in another tab. Reload the page and try again." Nothing is sent. |
| 11 | Reload the first tab, pick **Low res only**, click **Send album**. | The sent page shows "Photo album · 3 photos · 1 other file · Recipients can download low res only", "Files: ... · Photo copies: ...". |
| 12 | `/transfer/`, **Manage** on the row. | The row shows the same summary. Instead of the Max downloads box: "Max downloads: low res downloads are not counted, so there is nothing to limit." **Save** still changes the expiry. |
| 13 | New send: add only `notes.txt`, tick **Photo album**, click **Send album**. | "There are no photos to show. Add some, or untick Photo album." and, in the red box, "There are no photos in this album. Add some, or untick Photo album to send these files." Nothing is sent. |
| 14 | New send: add two photos, click **No, thanks**, reload. | The suggestion stays away; the box still works. |
| 15 | Tick **Photo album**, set DevTools to Offline, pick **Low res only**, go online, click **Send album**. | Under the radios: "Your choice of what recipients can download wasn't saved. Choose again before sending." Nothing is sent. Click the radio shown: the message goes and **Send album** works. |

### FT-78 Many files at once, and sending before they finish

**Purpose:** a large selection uploads a few files at a time, and nothing unfinished is left out without asking.
**Preconditions:** Session B (`qa.user`); ten files of a few MB each; DevTools network throttling (slow) available.

| # | Action | Expected result |
|---|---|---|
| 1 | `/transfer/send/`, throttle the network, add all ten files. | Three rows show progress, the other seven **Waiting**. A waiting row can be removed (bin) and never appears on the server. |
| 2 | When one file has finished, click **Send**, then **Cancel** in the dialog. | "Some files haven't finished uploading and will be left out of this transfer. Send anyway?" Nothing is sent. |
| 3 | Remove the throttle and wait. | Every row ends with a green check; no row says **Failed**, and no name appears twice. |

### FT-79 The photo album page

**Purpose:** recipients browse an album's photos, full screen too, and see nothing before the password (issue #491). The page has no
downloads yet.
**Preconditions:** albums switched on (FT-77, step 2; switch them off at the end). Session B sends an album titled `Algarve` with four photos of
different shapes, one of them from a phone or camera, plus `notes.txt`; and a second one with the password `sesame` and **no title**. A signed-out
window for the recipient; a real phone, or DevTools' phone mode, for step 8.

| # | Action | Expected result |
|---|---|---|
| 1 | Signed out: open the first link. | A large cover with "Algarve" and "4 photos", the message, **Sort** (Sender's order), **QR code**, and the photos in rows that keep their shapes. `notes.txt` is nowhere. **Report this transfer** at the end. |
| 2 | Sort by **File name**, then reload. | The photos change order; after the reload it is the sender's order again. |
| 3 | Click a photo. | A black full-screen view, "1 of 4" and the file name; the address ends in `?photo=...`. The left and right arrow keys and the round buttons change the photo and the address, and go round at the ends. |
| 4 | Click **Photo info** on the phone or camera photo. | Taken, Camera, Lens, Exposure, Size and File, as far as the photo has them; no place anywhere. |
| 5 | Double-click the photo, drag it, double-click again. | It zooms in, moves with the pointer, and goes back. |
| 6 | Click **Play slideshow**; wait; click **Pause slideshow**. | The photo changes every 5 seconds, then stops. Zooming in while it plays stops it too. |
| 7 | Click **Copy link to this photo**, press Escape, then paste the address in a new tab. | "Link to this photo copied"; Escape returns to the grid with the focus on that photo; the new tab opens the same photo. The browser's Back button also closes the full-screen view. |
| 8 | On the phone: open a photo, swipe, pinch, double-tap, then press Back. | The photo changes with a swipe, zooms with a pinch or a double tap, and Back returns to the grid. No sideways scrolling. |
| 9 | Open the second link; view the page's source. | "Photo album", "This photo album is password protected. Enter the password to see the photos." No photo, no file name, no number of photos, in the page or its source. |
| 10 | Add `?photo=<a file id from the album>` to that link (from Session B's own view of it), enter a wrong password, then `sesame`. | "Incorrect password.", then the album opens on that photo. |
| 11 | Session B: click **View page** on the dashboard row of the second album. | The banner "This is the page your recipients see.", no password asked, no **Report this transfer**. |

## Out of scope

- **Rate limits** (`FT_UPLOAD_USER`, `FT_DOWNLOAD_IP`, `FT_PREVIEW_IP`, `FT_PREVIEW_USER`, `FT_PREVIEW_ANON_IP`, `FT_UNLOCK_*`, `FT_REPORT_*`,
  `FT_RECIPIENT_EMAIL_USER`, the anonymous ones): switched off on this server. Unit tests cover
  them.
- **Admin moderation** (takedown, the block list and its "Sending isn't available" page, the
  auto-hold and its release): `admin.md` (ADM-21 to ADM-26), which drives them from the admin.
- **Upload expiry**: an incomplete multipart upload the bucket aborted (after a day) and the
  `resume` endpoint restarting it (`restarted: true`), and `cleanup_drafts` deleting a draft idle
  for 24 hours. Both need a day or the job, and the visible result is only "the upload starts
  again from 0%"; unit tests cover them.
- **`purge_download_ips`** (nulls a download's IP after 90 days): nothing visible in a run.
- **Files of several GB**, the per-file and total size limits (5 GB / 20 GB): impractical in a
  browser test; the 70 MiB file of FT-39 exercises the multipart path the same way.
- **The JWT API `/api/ft/` (requests included, `/api/ft/requests`) and the `inv filetransfer` CLI (`request-*`)**: unit tests.
- **Rate limits of requests** (`FT_REQUEST_CREATE_USER`, `FT_REQUEST_UPLOAD_IP`, `FT_REQUEST_UPLOAD_TRANSFER`): unit tests.
- **The debounced "new files" job**: NOTIF-31 runs it with a shell step. The cleanup of abandoned request uploads
  (2 hours for an upload with no part in S3, 24 hours otherwise) is covered by a shell step in FT-57 for the
  2-hour rule; the 24-hour rule and S3 listing failures are unit tested.
