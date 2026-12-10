# Notifications: the bell, its dropdown, the notifications page, and what creates them

**Scope.** The in-app notification system of `apps.core` (issue #169): the bell in the header of
every page for a signed-in user (`core/partials/notification_bell.html`: the badge, its count and
`99+`, the 60-second polling that only runs while the tab is visible, the accessible name), the
dropdown (`POST /notifications/dropdown/`: the latest 10 neither opened nor dismissed, marked read
by opening it, the highlight of the new ones, **Mark all as read**, dismiss, Escape and outside
click, keyboard focus kept after an action), the page `/notifications/` (20 per page, htmx
pagination, read and new rows, **Mark as read**, **Mark all as read**, dismiss, the empty state),
following a notification (`GET /notifications/<id>/open/`: marked read and opened, redirect to its
link), scoping (another user's notification is a 404), the logged-out behaviour of the background
endpoints, escaping, phone width and dark mode; and **every product event that creates a
notification**, each in its own case: welcome credits, a promo code granted at signup, a file
transfer suspended (and the notice removed when it is re-enabled), Receipts storage paused (and
removed on unfreeze), a To-do reminder delivered in-app, To-do storage paused (and removed), a
To-do repeating task whose next occurrence could not be created, and To-do "emailed tasks were not
created", the two blocker notices (a task no longer blocked, a blocker reopened) the three Notes renewal notices (a note locked, the renewal warning, and the locked notice going when credits arrive), the two file request notices (new files, debounced; and Done: NOTIF-31, NOTIF-32) and the Notes "edited through a shared link" notice (NOTIF-30), and the W-9 Tracker export notices (a finished export is one notice; a failed one says the credits came back: NOTIF-40, NOTIF-41). Also **Web Push** (issue #239): the service worker and manifest at the root, the account
page's **Notifications on this device** section, the answer endpoint and sign-out (NOTIF-19 to
NOTIF-22). The read-only admin of notifications is in `admin.md` (ADM-32), push in ADM-54. The emails these events
send are checked here only for arrival, subject and links; `emails.md` has them in full.

## Preconditions

- The test server is running (`python tests_e2e/ai/serve.py`, fresh database), `preflight.md`
  passed. All URLs are relative to `http://localhost:8765`.
- Seeded accounts (password `QaE2e-Passw0rd!`): `qa.user@example.com`, `qa.admin@example.com`
  (superuser), `qa.broke@example.com` (0 credits). None of them has a notification.
- This file registers two fresh accounts (password `NotifBell-4821` for both; pick one random
  suffix `<r>`, e.g. 5 digits, and use it throughout):
  - `NOTIF_A` = `qa.notif.a.<r>@example.com`, name `Notif A`: the bell, dropdown and page cases.
  - `NOTIF_B` = `qa.notif.b.<r>@example.com`, name `Notif B`: the product events.
- Log in on `/account/login/` (**Email**, **Password**, **Sign in**); log out from the account menu
  (person icon, "Account menu") > **Logout**.
- Emails: open `/__e2e__/mail/?to=<address>` and reload until the email is there (up to a minute).
- **(shell step)** rows run a command from the repo root with the wrapper that uses the running
  server's own database, bucket and mail:
  `python tests_e2e/ai/manage.py [--port <port>] <manage.py arguments>` (add `--port` when your
  server is not on 8765). Each command below is one line; replace `<NOTIF_A>` / `<NOTIF_B>` with
  the address. An agent without a shell marks those steps, and the steps that need them,
  **BLOCKED (needs-shell)**. The scheduler does not run on this server, so the metering and
  reminder jobs only run this way.
- The source line under a notification is the product's name (`QR Codes`, `File Transfer`,
  `Receipts`, `Short URLs`, `To-do`, with its icon) or, for anything else, the source label made
  readable (`billing` -> `Billing`, `qa` -> `Qa`, with a generic bell icon), then ` · ` and a
  relative time (`just now`, `2 minutes ago`, one unit) whose tooltip is the exact local time
  (`2026-11-01 3:21 PM` style: ISO date, then the time on the account's clock; `15:21` on a 24-hour account).

## Reference strings (from the code)

| Where | Text |
|---|---|
| Bell button accessible name | `Notifications` + the badge's sentence, e.g. `Notifications 3 new notifications` (`1 new notification` for one) |
| Badge digits | the count, `99+` above 99 (the digits are `aria-hidden`) |
| Dropdown heading / footer link | **Notifications** / **View all notifications** |
| Dropdown, nothing to show | `No new notifications.` |
| While loading | `Loading…` |
| Header action (dropdown and page, only while something is new) | **Mark all as read** |
| Row buttons | `Dismiss: <title>` (an "x", tooltip "Dismiss"); on the page, new rows only: `Mark as read: <title>` (a check, tooltip "Mark as read") |
| New-row marker | a dot with the screen-reader text `New: ` |
| Page title / heading | `Notifications - ZipTrigo` / **Notifications** |
| Page summary line | `<n> new` or `You're all caught up.` |
| Page, nothing at all | `No notifications yet.` |
| Pagination | `Page <n> of <m>`, links **Previous** / **Next** |

---

### NOTIF-01 Setup: a promo code for the signup case

**Purpose:** a promo code exists for NOTIF-03.
**Preconditions:** logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Sign in as `qa.admin@example.com`, open `/admin/billing/promocode/add/`. | The add form: **Code**, **Effect**, **Credits**, **Campaign**, **Active**, then the Validity, Eligibility and Origin sections. |
| 2 | Code `NOTIF25`, Effect **Credits**, Credits `25`, Campaign `qa-notif`, **Active** ticked; **Save**. | Back on the list with a success message; `NOTIF25` is listed. |
| 3 | Log out. | - |

### NOTIF-02 Welcome credits create the first notification

**Purpose:** confirming a new account leaves the welcome notification, and the page shows a new one
without marking it read.
**Preconditions:** logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | On `/account/register/` enter **Name** `Notif A`, **Email** `<NOTIF_A>`, **Password** `NotifBell-4821`, no promo code; **Create account**. | **Check your email**. |
| 2 | Open `/__e2e__/mail/?to=<NOTIF_A>`, open the "Confirm your ZipTrigo account email" email's link and press **Confirm my email**. | **Email Confirmed!**. |
| 3 | Sign in as `<NOTIF_A>` / `NotifBell-4821`. On `/` look at the bell, left of the person icon. | An amber badge `1` on the bell. The bell button's accessible name is `Notifications 1 new notification`; it has **no** `aria-label` attribute, has `aria-controls="notification-dropdown"` and `aria-expanded="false"`. |
| 4 | Open `/notifications/`. | Title `Notifications - ZipTrigo`, heading **Notifications**, the line `1 new` and a **Mark all as read** button. One row, highlighted (bold title, the dot with "New:"): the title `Welcome! We added 1000 credits to your account` (a link), the body "Use them in any ZipTrigo app. Your credits history shows where they go.", and `Billing · just now` (hover the time: the exact local time). At the right a check button `Mark as read: Welcome! ...` and an "x" `Dismiss: Welcome! ...`. |
| 5 | Reload the page and look at the bell. | Still `1`: looking at the page marks nothing read. |
| 6 | Click the notification's title. | `/billing/credits/` (heading **Credits History**) with the `+1000` line "A gift for your new account". The badge is gone (hidden at 0). |
| 7 | Back on `/notifications/`. | `You're all caught up.`, no **Mark all as read**; the row is read: lighter text, no dot, no **Mark as read** button (the dismiss "x" is still there). |
| 8 | Click the bell. | The panel opens (`aria-expanded="true"`), briefly `Loading…`, then the heading **Notifications**, `No new notifications.` (an opened notification leaves the dropdown; it stays on the page) and **View all notifications**. |
| 9 | Click outside the panel. | It closes. |

### NOTIF-03 A promo code given at signup is granted, with a notification

**Purpose:** a code typed on the register page is granted at confirmation and announced in the bell
(the user is not on a page that could show a flash).
**Preconditions:** NOTIF-01; logged out.

| # | Action | Expected result |
|---|---|---|
| 1 | Register **Name** `Notif B`, **Email** `<NOTIF_B>`, **Password** `NotifBell-4821`, **Promo code** `notif25` (lower case; it is upper-cased as you type). | **Check your email**. |
| 2 | Confirm it from the email as in NOTIF-02 step 2, and sign in as `<NOTIF_B>`. | The badge reads `2`. |
| 3 | Open `/notifications/`. | `2 new`; two highlighted rows (in either order, both `Billing · just now`): `Your promo code added 25 credits` with the body `Promo code NOTIF25 was applied to your account.`, and `Welcome! We added 1000 credits to your account`. Both link to `/billing/credits/`. |
| 4 | Open `/billing/credits/`. | Balance **1025**; a `+25` line naming `Promo code NOTIF25 (qa-notif)` and the `+1000` welcome line. |
| 5 | On `/notifications/` press **Mark all as read**. | Without a reload: `You're all caught up.`, both rows lose the dot and their **Mark as read** buttons, the badge disappears. |

### NOTIF-04 Signed out: no bell, and the background endpoints never show the login page

**Purpose:** an anonymous visitor gets nothing, the page needs a login, and a session that ends while
a page is open never puts the login page inside the header.
**Preconditions:** logged out, on `/account/login/` (so the page has a CSRF cookie).

| # | Action | Expected result |
|---|---|---|
| 1 | Look at the header. | No bell; a **Login** link. |
| 2 | Go to `/notifications/` and to `/notifications/?page=2`. | Redirected to `/account/login/?next=/notifications/` (and `...next=/notifications/%3Fpage%3D2`). |
| 3 | In the console run `fetch('/notifications/bell/', {headers: {'HX-Request': 'true'}}).then(r => r.status)`. | `204` (an empty answer: htmx swaps nothing). |
| 4 | Run `fetch('/notifications/dropdown/', {method: 'POST', headers: {'HX-Request': 'true', 'X-CSRFToken': getCookie('csrftoken')}}).then(r => r.status)`. | `204`. |
| 5 | Run `fetch('/notifications/bell/').then(r => [r.redirected, r.url])`. | `[true, ".../account/login/?next=/notifications/bell/"]` (a plain request is sent to the login page). |
| 6 | Sign in as `<NOTIF_A>` in tab A (on `/`). Open tab B on the same site and log out there. In tab A, without reloading, click the bell. | The panel opens and keeps `Loading…` (or what it showed before); the header is unchanged: no login form, header or footer appears inside it. |
| 7 | Still in tab A, switch to another tab for a few seconds and back (the badge refreshes when the tab becomes visible). | Nothing visible changes and no error appears. |
| 8 | Reload tab A. | The header shows **Login** (signed out). |

### NOTIF-05 The badge: count, accessible name, hidden at 0

**Purpose:** the badge counts what is new and not dismissed, and says it to screen readers.
**Preconditions:** NOTIF-02. Signed in as `<NOTIF_A>`.

| # | Action | Expected result |
|---|---|---|
| 1 | **(shell step)** `python tests_e2e/ai/manage.py shell -c "from apps.accounts.models import User; from apps.core.services import notifications as n; u = User.objects.get(email='<NOTIF_A>'); n.notify(u, source='qa', title='Second notice', url='/qr/'); n.notify(u, source='qa', title='Escaped <b>bold</b> <script>alert(1)</script>', url='/billing/credits/'); n.notify(u, source='qa', title='Third notice', body='No link on this one.'); n.notify(u, source='qa', title='Long ' + 'x' * 200, url='/todo/')"` | No output, no traceback. |
| 2 | Reload `/`. | The badge reads `4`. The bell's accessible name is `Notifications 4 new notifications` (read the accessibility tree); the `4` itself is `aria-hidden`. |
| 3 | Check the badge element (`#notification-badge`). | It carries `data-count="4"` and is not hidden. No alert dialog has opened anywhere. |

### NOTIF-06 The dropdown

**Purpose:** opening the dropdown lists and reads the latest notifications, highlights the ones that
were new, and keeps the keyboard user's place.
**Preconditions:** NOTIF-05, signed in as `<NOTIF_A>`, on `/`, desktop width.

| # | Action | Expected result |
|---|---|---|
| 1 | Click the bell. | A panel under the bell, right-aligned (about 24 rem wide). Newest first: `Long xxx...` (one line, cut with an ellipsis by the layout), `Third notice` (body `No link on this one.`, at most two lines), `Escaped <b>bold</b> <script>alert(1)</script>` shown **literally** (no bold text, no alert), `Second notice`. All four highlighted (light sage background, bold, the "New:" dot). The welcome notification is not listed (opened). There is **no** **Mark all as read** (opening has already read them all). **View all notifications** at the bottom. |
| 2 | Look at the badge. | It is gone at once (hidden), while the four rows stay highlighted. |
| 3 | Hover `Third notice`'s title. | It is plain text, not a link (no URL); the other rows are links over their whole width (the cursor is a pointer anywhere on the row). |
| 4 | Click the panel heading text **Notifications** (focus drops to the page), then press `Escape`. | The panel closes and keyboard focus is on the bell (a focus ring around it). Escape works wherever the focus is. |
| 5 | Press `Enter` on the focused bell. | The panel opens again: the same four rows, no longer highlighted (they were read by the first opening). |
| 6 | With the keyboard, `Tab` to `Dismiss: Third notice` and press `Enter`. | The row disappears, the other three stay. Focus does **not** fall to the page body: it lands on the control now at that place (the next row's link or dismiss button). Press `Tab` once: focus moves on from there inside the panel. |
| 7 | Click `Second notice`. | `/qr/` (heading **QR codes**). |
| 8 | Open the panel again. | `Second notice` is gone (opened); `Long xxx...` and `Escaped ...` remain. |
| 9 | Click **View all notifications**. | `/notifications/`: the list `Long ...`, `Escaped ...`, `Second notice`, `Welcome! ...` (all read); `Third notice` is absent (dismissed). On the page the long title shows in full, wrapped: 140 characters ending in `…`. |

### NOTIF-07 The page: mark as read, mark all, dismiss, empty state

**Purpose:** the page's actions work in place, keep the badge in step and keep focus.
**Preconditions:** NOTIF-06, signed in as `<NOTIF_A>`, on `/notifications/`.

| # | Action | Expected result |
|---|---|---|
| 1 | **(shell step)** `python tests_e2e/ai/manage.py shell -c "from apps.accounts.models import User; from apps.core.services import notifications as n; u = User.objects.get(email='<NOTIF_A>'); n.notify(u, source='todo', title='Unread one', url='/todo/'); n.notify(u, source='file_transfer', title='Unread two', url='/transfer/')"` then reload the page. | `2 new` and **Mark all as read**; the top rows are `Unread two` (source `File Transfer`, paper-plane icon) and `Unread one` (source `To-do`, check-square icon), both highlighted with **Mark as read** buttons. The badge reads `2`. |
| 2 | Press **Mark as read: Unread two**. | Without a reload: the row stays but loses its highlight, dot and check button; the line reads `1 new`; the badge reads `1`. Focus is on a control in the list (not on `<body>`). |
| 3 | Press **Mark all as read**. | `You're all caught up.`, the button is gone, `Unread one` is read, the badge disappears. |
| 4 | With the keyboard focus `Dismiss: Unread two` and press `Enter`. | The row is removed in place; focus stays inside the list on the control now at that place. |
| 5 | Dismiss every remaining row (`Unread one`, `Long ...`, `Escaped ...`, `Second notice`, `Welcome! ...`). | After the last one the list reads `No notifications yet.` and focus is on the list container itself (no ring is drawn for it after a mouse click). |
| 6 | Open the bell. | `No new notifications.` |
| 7 | Reload `/notifications/`. | Still `No notifications yet.` (dismissed notifications never come back). |

### NOTIF-08 The badge follows new notifications while the tab is visible

**Purpose:** the badge polls every 60 seconds only while the tab is visible, and refreshes when the
tab comes back.
**Preconditions:** NOTIF-07, signed in as `<NOTIF_A>`, on `/`, the network log open.

| # | Action | Expected result |
|---|---|---|
| 1 | Stay on the page for about 2 minutes, watching the network log. | One `GET /notifications/bell/` (200) about every 60 seconds; no other requests. The badge stays hidden. |
| 2 | **(shell step)** `python tests_e2e/ai/manage.py shell -c "from apps.accounts.models import User; from apps.core.services import notifications as n; n.notify(User.objects.get(email='<NOTIF_A>'), source='qa', title='Polled notice', url='/links/')"`. Then wait, without reloading. | Within 60 seconds the badge appears with `1` and pops once (a short scale animation; none with reduced motion). |
| 3 | Open another browser tab and stay there for 2 minutes, then return to this tab. | While the tab was hidden there were **no** `GET /notifications/bell/` requests; one is made right when the tab becomes visible again. |
| 4 | Open the bell, then close it. | `Polled notice` is listed, highlighted; the badge clears. |

### NOTIF-09 Many notifications: 99+, the dropdown's 10, and pagination

**Purpose:** the badge caps at 99+, the dropdown shows the latest 10, and the page pages by 20.
**Preconditions:** NOTIF-08, signed in as `<NOTIF_A>`.

| # | Action | Expected result |
|---|---|---|
| 1 | **(shell step)** `python tests_e2e/ai/manage.py shell -c "from apps.accounts.models import User; from apps.core.services import notifications as n; u = User.objects.get(email='<NOTIF_A>'); [n.notify(u, source='qa', title=f'Bulk notice {i:03d}', url='/') for i in range(1, 106)]"` then reload `/`. | The badge reads `99+`; the bell's accessible name is `Notifications 105 new notifications`. |
| 2 | Open the bell. | Exactly 10 rows, `Bulk notice 105` down to `Bulk notice 096`, all highlighted. This time **Mark all as read** **is** in the panel's header (95 are still new) and the badge reads `95`. The list scrolls inside the panel if it is taller than the panel. |
| 3 | Press **Mark all as read** in the panel. | The panel's list re-renders: the button is gone, the rows are no longer highlighted, the badge disappears. |
| 4 | Close the panel and open `/notifications/`. | `You're all caught up.`; 20 rows, `Bulk notice 105` to `Bulk notice 086`; under the list `Page 1 of 6` and a **Next** link (no **Previous**). |
| 5 | Click **Next**. | The list is replaced in place (no full page load: the header does not flash) by `Bulk notice 085` to `066`; the address bar reads `/notifications/?page=2`; `Page 2 of 6`, **Previous** and **Next**. |
| 6 | Reload. | The same page 2 renders as a full page. Press the browser Back button: the address goes back to `/notifications/`. |
| 7 | Open `/notifications/?page=6`. | `Page 6 of 6`, 6 rows: `Bulk notice 005` to `001` and `Polled notice`; **Previous** only. |
| 8 | Open `/notifications/?page=99` and `/notifications/?page=abc`. | The last page (6 of 6) and the first page (1 of 6) respectively; never an error. |
| 9 | Open `/notifications/list/?page=3` directly. | Redirected to `/notifications/?page=3` (the list fragment alone is only for htmx). |
| 10 | On page 2 dismiss `Bulk notice 085`. | The list stays on page 2 (now starting at `Bulk notice 084`); the summary line and the badge are unchanged. |

### NOTIF-10 Opening a notification

**Purpose:** a notification's link marks it read and opened and goes to its URL; a middle-click
works.
**Preconditions:** NOTIF-09, signed in as `<NOTIF_A>`, on `/notifications/` page 1.

| # | Action | Expected result |
|---|---|---|
| 1 | Read the `href` of `Bulk notice 105`'s title. | `/notifications/<uuid>/open/` (not the target URL itself). Record the uuid as `N_ID`. |
| 2 | Open it in a new tab (middle-click, or Ctrl/Cmd+click). | The new tab lands on `/` (its URL). |
| 3 | Open the bell in the first tab. | `Bulk notice 105` is no longer in the dropdown (opened); `Bulk notice 104` is the first row. On the page it is still listed, read. |
| 4 | Open `/notifications/<N_ID>/open/` again. | Redirected to `/` again (opening twice is fine). |

### NOTIF-11 Another user's notification is a 404

**Purpose:** ids can't be used across accounts, and the answer never confirms the id exists.
**Preconditions:** NOTIF-10 (`N_ID`). Log out and sign in as `qa.user@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/notifications/<N_ID>/open/`. | HTTP 404 (not 403, not a redirect to `/`). |
| 2 | In the console run `fetch('/notifications/<N_ID>/dismiss/', {method: 'POST', headers: {'X-CSRFToken': getCookie('csrftoken')}}).then(r => r.status)` and the same for `/notifications/<N_ID>/read/`. | `404` for both. |
| 3 | Open `/notifications/00000000-0000-0000-0000-000000000000/open/` and `/notifications/not-a-uuid/open/`. | 404 for both. |
| 4 | Open `/notifications/`. | `No notifications yet.` (qa.user has none; nothing of `<NOTIF_A>`'s shows). |
| 5 | Log out, sign in as `<NOTIF_A>`, open `/notifications/`. | `Bulk notice 105` is still listed (step 2 dismissed nothing). |

### NOTIF-12 Phone width and dark mode

**Purpose:** the bell, dropdown and page work on a phone and in dark mode.
**Preconditions:** NOTIF-11, signed in as `<NOTIF_A>`. Add one new notification first:
**(shell step)** `python tests_e2e/ai/manage.py shell -c "from apps.accounts.models import User; from apps.core.services import notifications as n; n.notify(User.objects.get(email='<NOTIF_A>'), source='receipts', title='A notification with a fairly long title to see how it wraps on a phone', body='And a body that is long enough to need more than two lines in the dropdown, so the dropdown clamps it while the page shows it whole.', url='/receipts/')"`.

| # | Action | Expected result |
|---|---|---|
| 1 | Resize to 375 x 812 and reload `/`. | The header is one line: product icons, the bell with its badge `1`, the person icon. No horizontal page scroll. |
| 2 | Tap the bell. | The panel spans the header's width (16 px from each edge), fully inside the viewport; the long title is one line cut with an ellipsis and the body is clamped to two lines; the dismiss "x" buttons are tappable. Take a screenshot. |
| 3 | Tap **View all notifications**. | The page fits the width: titles and bodies wrap, the buttons stay at the right of each row, **Previous**/**Next** and `Page 1 of 6` fit. No horizontal scroll. |
| 4 | Resize back to desktop. On `/account/` choose **Dark** under Appearance. Open the bell. | The panel is dark grey with light text; the read rows, the highlighted new row (if any), the source line and the buttons are all readable; the badge (amber, dark digits) is readable on the dark header. |
| 5 | Open `/notifications/` in dark mode. | The list card, the summary line, **Mark all as read** (if shown), the rows and the pagination are readable; nothing white-on-white. Choose **System** again on `/account/`. |

### NOTIF-13 File transfer: suspended, and the notice removed when it is re-enabled

**Purpose:** a transfer suspended for lack of credits notifies its owner (with an email), and the
notice is deleted when the transfer works again, by the dashboard's **Re-enable** or by a top-up.
**Preconditions:** NOTIF-03 (`<NOTIF_B>` has 1025 credits); signed in as `<NOTIF_B>`. In production
the daily metering job suspends a transfer whose day can't be paid; here the shell step calls the
same `suspend_transfer` that job calls.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/transfer/send/` and add a file `notif-ft.txt` (100 bytes) with the console snippet of `file_transfer.md` ("Test data", content `'N'.repeat(99) + '\n'`). Recipients `qa.notif.rcpt@example.com`, leave the rest; **Send**. | The sent page with the link `http://localhost:8765/t/<slug>/`. Record the slug. |
| 2 | **(shell step)** `python tests_e2e/ai/manage.py shell -c "from apps.file_transfer.models import Transfer; from apps.file_transfer.services.metering import suspend_transfer; t = Transfer.objects.filter(owner__email='<NOTIF_B>', status='active').latest('created_at'); suspend_transfer(t); print(t.status)"` | Prints `suspended`. |
| 3 | Reload any page and open the bell. | A new notification `Transfer suspended: notif-ft.txt`, source `File Transfer`, body "It ran out of credits and its download link no longer works. Add at least 1 credit (one day of storage for this transfer; a smaller top-up will not resume it) within 7 day(s) to resume it, or its files will be deleted." |
| 4 | Open `/__e2e__/mail/?to=<NOTIF_B>`. | An email `Your transfer "notif-ft.txt" was suspended (out of credits)` saying the link no longer works, "Top up your credits within 7 day(s)", "a balance of at least 1 credit", and `Manage this transfer: http://localhost:8765/transfer/`. Open that link: the transfers dashboard. |
| 5 | Click the notification. | `/transfer/`: the transfer's row says `SUSPENDED` and has a **Re-enable** button. Open `/t/<slug>/` in another tab: the neutral "This transfer is no longer available" page. |
| 6 | Press **Re-enable** on the row. | The row is active again (a **Disable** button instead). Open `/notifications/`: `Transfer suspended: notif-ft.txt` is **gone** (deleted, not just read). `/t/<slug>/` lists the file again. |
| 7 | Repeat step 2 (suspend it again). | Prints `suspended`; the bell shows the suspended notification again (new, badge `1`). |
| 8 | In another session sign in as `qa.admin@example.com`, open `/admin/billing/credittransaction/adjust/`, **User email** `<NOTIF_B>`, **Direction** Add, **Amount** `1`, **Description** `QA notif top-up`, **Apply**. | "Adjusted credits for <NOTIF_B>. New balance: <n>." |
| 9 | As `<NOTIF_B>` reload `/transfer/` and `/notifications/`. | The transfer is active again (the top-up re-enabled it) and its suspended notification is gone; the bell has no badge for it. |

### NOTIF-14 Receipts: storage paused, and the notice removed on unfreeze

**Purpose:** a Receipts account frozen for unpaid storage notifies its owner, and unfreezing deletes
the notice.
**Preconditions:** NOTIF-13; signed in as `<NOTIF_B>`. The shell step calls `freeze_account`, which
the daily storage metering calls when the balance can't pay a day.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/receipts/` once (the first visit creates the Receipts account). | The Receipts dashboard, empty. |
| 2 | **(shell step)** `python tests_e2e/ai/manage.py shell -c "from apps.receipts.models import ReceiptsAccount; from apps.receipts.services.metering import freeze_account; a = ReceiptsAccount.objects.get(user__email='<NOTIF_B>'); freeze_account(a); print(a.frozen_at)"` | Prints a timestamp. |
| 3 | Reload `/receipts/` and open the bell. | The amber "Storage is paused." banner with **Top up** on the page. In the bell: `Receipts storage is paused`, source `Receipts`, body "Your credit balance couldn't cover your receipts' storage. Nothing was deleted; previews, downloads and processing are paused until you add credits." Clicking it opens `/receipts/`. |
| 4 | Open `/__e2e__/mail/?to=<NOTIF_B>`. | `Your receipts storage is paused`: "Your credit balance couldn't cover the storage for your receipts.", that nothing was deleted, and the links `Add credits: http://localhost:8765/billing/credits/` and `Your receipts: http://localhost:8765/receipts/`. Open both: the credits history and the Receipts dashboard (still with the banner). |
| 5 | As `qa.admin`, add 1 credit to `<NOTIF_B>` with the adjustment tool (NOTIF-13 step 8). | Success message. |
| 6 | As `<NOTIF_B>` reload `/receipts/` and `/notifications/`. | The banner is gone; `Receipts storage is paused` is gone from the page and the bell. |

### NOTIF-15 To-do: a reminder delivered in the app

**Purpose:** a due in-app reminder becomes a notification that opens the task; an email-only one
does not.
**Preconditions:** NOTIF-14; signed in as `<NOTIF_B>`. The scheduler does not run here, so the shell
step makes the reminders due and runs the job (`apps.todo.jobs.send_reminders`).

| # | Action | Expected result |
|---|---|---|
| 1 | On `/todo/` add ``Notif **call**`` with **Date** tomorrow and **Time** `9am` (quick add; the box shows `9:00 AM`; the row reads "Notif call" with "call" bold). Open its page and record its number as `T_CALL`. | **Reminders** lists "5 minutes before (in-app)" (the default). |
| 2 | In the Reminders add row choose **1 hour before**, channel **Email**, **Add**. | "1 hour before (email)" is listed too. |
| 3 | **(shell step)** `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.todo.models import Reminder; print(Reminder.objects.filter(task__user__email='<NOTIF_B>', task__number=<T_CALL>).update(fire_at=timezone.now() - timedelta(minutes=1), sent_at=None)); from apps.todo.jobs import send_reminders; send_reminders()"` | Prints `2`. |
| 4 | Reload any page and open the bell. | **One** new notification: `Notif call` (no asterisks: a notice carries the title without its Markdown marks), source `To-do`, body `Due <tomorrow as "Nov 2, 2026">, 9:00 AM` (always the public wording, whatever the account's date and time format, issue #245). Not two: the email-only reminder made no notification. |
| 5 | Click it. | `/todo/<T_CALL>/`; its **History** lists the in-app delivery. |
| 6 | Open `/__e2e__/mail/?to=<NOTIF_B>`. | One email `Reminder: Notif call` (from the email-only reminder; `todo.md` / `emails.md` check its content). |
| 7 | Run step 3's `send_reminders()` part again: **(shell step)** `python tests_e2e/ai/manage.py shell -c "from apps.todo.jobs import send_reminders; send_reminders()"`. | Nothing new in the bell (a reminder is delivered once). |
| 8 | Trash `Notif call` (its trash button, confirm). | It leaves the lists (it would otherwise count toward NOTIF-17's open-task numbers). |

### NOTIF-16 To-do: storage paused, and the notice removed

**Purpose:** a frozen To-do account (unpaid attachment storage) notifies its owner, and a top-up
removes the notice.
**Preconditions:** NOTIF-15; signed in as `<NOTIF_B>` (the To-do account exists since NOTIF-15).

| # | Action | Expected result |
|---|---|---|
| 1 | **(shell step)** `python tests_e2e/ai/manage.py shell -c "from apps.todo.models import TodoAccount; from apps.todo.services.metering import freeze_account; a = TodoAccount.objects.get(user__email='<NOTIF_B>'); freeze_account(a); print(a.frozen_at)"` | Prints a timestamp. |
| 2 | Reload `/todo/` and open the bell. | The amber banner "**Storage is paused.** Your credits couldn't cover the storage for your attachments. Nothing was deleted; uploads and downloads resume when you add credits." with **Top up**. In the bell: `Your to-do file storage is paused`, source `To-do`, body "Your credit balance couldn't cover the storage for your attachments. Nothing was deleted; uploads and downloads are paused until you add credits." Clicking it opens `/todo/settings/`. |
| 3 | Open `/__e2e__/mail/?to=<NOTIF_B>`. | `Your to-do file storage is paused`: the storage of "the files attached to your tasks (0 bytes, about 1 credit a day)", nothing deleted, and the links `Add credits: http://localhost:8765/billing/credits/` and `Your to-do settings: http://localhost:8765/todo/settings/`; both open the right page. |
| 4 | As `qa.admin`, add 1 credit to `<NOTIF_B>` (NOTIF-13 step 8). | Success message. |
| 5 | As `<NOTIF_B>` reload `/todo/` and `/notifications/`. | The banner is gone, and so is `Your to-do file storage is paused`. |

### NOTIF-17 To-do: the next occurrence of a repeating task could not be created

**Purpose:** a repeating task whose next occurrence (or its subtasks) can't be created because of the
open-task cap says so in the bell, one notice per repeating task, cleared once it works again.
**Preconditions:** NOTIF-16; signed in as `<NOTIF_B>` with no other open To-do task (NOTIF-15 trashed
`Notif call`). Uses a second session as `qa.admin` to change **To-do settings** > **Max open tasks
per user** (default `10000`); step 9 puts it back.

| # | Action | Expected result |
|---|---|---|
| 1 | On `/todo/` type `Water ferns`, set **Date** today, open **Repeat**, choose **Day**, **Done**, **Add task**. Open its page (record the number as `T_W1`) and add the subtask `Mist the leaves` (**Subtask title**, **Add**). | The chip "Every day (fixed schedule)"; one subtask. |
| 2 | Add a plain task `Buy soil` (no date). | Open tasks: `Water ferns`, `Mist the leaves`, `Buy soil` (3). |
| 3 | As `qa.admin`, open `/admin/todo/todosettings/`, set **Max open tasks per user** to `3`, **Save**. | Saved. |
| 4 | As `<NOTIF_B>` complete `Water ferns` (from Today; confirm completing its open subtask too). | It is completed; a new `Water ferns` due tomorrow exists (in **All**) **without** a subtask. The bell shows `The next “Water ferns” has no subtasks`, source `To-do`, body "The next occurrence of this repeating task was created, but its subtasks were not copied because you have reached the open-task limit. Add them yourself once you have freed some space." It links to `/todo/<T_W1>/`. Record the new task's number as `T_W2`. |
| 5 | As `qa.admin` set **Max open tasks per user** to `1`, **Save**. | Saved. |
| 6 | As `<NOTIF_B>` open `/todo/<T_W2>/` and press **Complete**. | The task is completed (completing never fails), but no next `Water ferns` is created. The bell shows `Couldn’t create the next “Water ferns”` with the body "The next occurrence of this repeating task was not created, usually because you have reached the open-task limit. Free some space by completing or deleting tasks, then uncomplete and complete this task again, or set the date manually." linking to `/todo/<T_W2>/`. |
| 7 | Open `/notifications/`. | Only one notice for this repeating task: `Couldn’t create ...` replaced `... has no subtasks` (which is gone). |
| 8 | As `qa.admin` set **Max open tasks per user** back to `10000`, **Save**. | Saved. |
| 9 | As `<NOTIF_B>`, on `/todo/<T_W2>/` press **Reopen**, then **Complete**. | A new `Water ferns` is created (due the day after `T_W2`'s date). The `Couldn’t create ...` notice is gone from the bell and the page. |

### NOTIF-18 To-do: emailed tasks not created for lack of credits

**Purpose:** an email to a user's To-do address that can't be paid for creates no task and leaves one
coalesced notice.
**Preconditions:** NOTIF-17. Needs the real-services server (the shell command uploads the message to
the Floci bucket the server reads; in `--fakes` mode the bucket lives inside the server process, so
mark this case **BLOCKED (fakes mode)**). Inbound mail through SES itself is out of scope; the
command runs the real ingest on a local file. Uses `qa.broke@example.com` (0 credits) and, as
`qa.admin`, **To-do settings** > **Free tasks per month** set to `0` for the duration (step 7 puts
it back to `10`).

| # | Action | Expected result |
|---|---|---|
| 1 | Sign in as `qa.broke@example.com`, open `/todo/settings/`. | Section **Add tasks by email** with an address `todo+<code>@<domain>`. Record it as `INBOX`. |
| 2 | As `qa.admin`, open `/admin/todo/todosettings/`, set **Free tasks per month** to `0`, **Save**. | Saved. |
| 3 | **(shell step)** `python -c "open('notif-task.eml', 'w').write('From: Sender <sender@example.com>\nTo: <INBOX>\nSubject: Buy milk\nMessage-ID: <notif-1@example.com>\nContent-Type: text/plain; charset=utf-8\n\nTwo litres.\n')"` then `python tests_e2e/ai/manage.py todo_ingest_eml notif-task.eml --to <INBOX>` | Prints `<INBOX>: rejected_credits (...)` and `Done (todo/inbound/local-<uuid>).` |
| 4 | As `qa.broke` reload `/todo/` and open the bell. | No `Buy milk` task anywhere. The bell: `Emailed tasks were not created: not enough credits`, source `To-do`, body "Tasks sent to your To-do address couldn't be created because you don't have enough credits. Top up, then send them again." (nothing from the email, not even its subject). Clicking it opens `/billing/credits/`. |
| 5 | **(shell step)** Send a second one: the same two commands with `Subject: Buy bread` and `Message-ID: <notif-2@example.com>`. Then reload. | The badge reads `1`, not `2`: the earlier notice was replaced by a fresh one (`/notifications/` lists exactly one `Emailed tasks were not created ...`, new again). |
| 6 | Open `/todo/settings/` > **Recent emails**. | Two rows, `Buy bread` and `Buy milk`, from `sender@example.com`, each "Rejected: not enough credits". |
| 7 | As `qa.admin` set **Free tasks per month** back to `10`, **Save**. Delete `notif-task.eml`. | Saved. |

### NOTIF-19 Web Push: the service worker and the manifest

**Purpose:** both are served from the site root, uncached, whether or not push is configured.
**Preconditions:** none (signed out is fine).

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/sw.js`. | JavaScript source starting with `// The site's service worker (issue #239)`. Response headers (devtools, or **(shell step)** `curl -sI http://localhost:8765/sw.js`): `Content-Type: text/javascript`, `Cache-Control: no-cache`, `Service-Worker-Allowed: /`. |
| 2 | Open `/manifest.webmanifest`. | JSON with `"name": "ZipTrigo"`, `"start_url": "/"`, `"display": "standalone"`, `"theme_color": "#8fa89e"`, three icons (192, 512, and a 512 with `"purpose": "maskable"`); each icon URL opens a PNG of the wheat logo. `Content-Type: application/manifest+json`. |
| 3 | View the source of `/`. | The head has `<link rel="manifest" href="/manifest.webmanifest">`, an `apple-touch-icon` and `<meta name="theme-color" content="#8fa89e">`. |
| 4 | Open `/static/core/images/push_badge_96.png`. | A white wheat-ear outline on a transparent background (the Android status-bar badge). |

### NOTIF-20 Web Push: the account page section

**Purpose:** the section shows what this browser can do and turns push on and off; nothing is
shown while push is not configured.
**Preconditions:** signed in as `<NOTIF_A>`. Push is configured only when the server was started
with `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT` (generate the keys with
**(shell step)** `python tests_e2e/ai/manage.py generate_vapid_keys`, put the two lines plus
`VAPID_SUBJECT=mailto:qa@example.com` in `.env.local`, restart `serve.py`). Steps 2 to 6 need it;
without it mark them **BLOCKED (push-not-configured)**. Turning push on needs the browser to reach
its push service (Google's for Chromium) and to allow notifications for `localhost`; a headless or
automated browser often denies the permission, which step 4 covers.

| # | Action | Expected result |
|---|---|---|
| 1 | Server **without** the VAPID settings: open `/account/`. | No **Notifications on this device** section; the page source has no `core/js/push.js`. |
| 2 | Server with them: open `/account/`. | A section **Notifications on this device** between **Credits**/**Appearance** and the password section, saying "Get ZipTrigo notifications on this device, even when the site isn't open. Your browser will ask for permission." with **Turn on notifications** (no permission prompt yet: only the click asks). |
| 3 | Click **Turn on notifications** and allow notifications when the browser asks. | The section says "Notifications are on for this device. Signing out turns them off here." with **Turn off**; the status line reads "Notifications are on for this device." `/admin/core/pushsubscription/` (as `qa.admin`) lists a row for `<NOTIF_A>` with Push service `fcm.googleapis.com` (Chromium) and the browser's user agent. If the browser can't reach the push service the status line reads "Something went wrong. Try again." and no row is created: record it as an environment limit, not a bug. |
| 4 | In a browser profile where notifications are blocked for the site (or the prompt is denied): reload `/account/`. | "Notifications are blocked for this site. Allow them in your browser's site settings, then reload this page." and no button. |
| 5 | Back in the profile of step 3: reload `/account/`, then click **Turn off**. | After the reload it is still on (**Turn off** shown). After the click: "Notifications are off for this device." and **Turn on notifications** again; the admin row is gone. |
| 6 | Phone width (375 px) and dark mode. | The section reads well: text wraps, the button fits, colours follow the theme. Keyboard: Tab reaches the button, Enter/Space presses it. |

### NOTIF-21 Web Push: signing out turns push off on this device

**Purpose:** a shared device stops getting the previous user's notifications, and the next sign-in
re-saves the subscription without asking.
**Preconditions:** NOTIF-20 step 3 done (push on for `<NOTIF_A>` in this browser); push configured.
Otherwise **BLOCKED (push-not-configured)**.

| # | Action | Expected result |
|---|---|---|
| 1 | Turn push on again on `/account/` if NOTIF-20 turned it off. As `qa.admin` (another browser or a private window) open `/admin/core/pushsubscription/`. | One row for `<NOTIF_A>`. |
| 2 | In the first browser log out (account menu > **Logout**). Reload the admin list. | The row is gone. |
| 3 | In the first browser sign in as `<NOTIF_B>` and open any page (`/`). Reload the admin list. | Still no row: another account never takes over this browser's notifications on its own. `/account/` shows the section *off* (**Turn on notifications**). |
| 4 | Log out, sign in as `<NOTIF_A>` again, open `/`. Reload the admin list. | One row for `<NOTIF_A>` (no permission prompt appeared: the account that turned push on here gets it back on sign-in). |
| 5 | As `<NOTIF_A>` on `/account/` change the password (**Change Password**), then reload the admin list in the other browser. | The row is still there (this device stays signed in and keeps push). Push on any *other* device of `<NOTIF_A>` stops: its row is deleted the next time something is sent to the account. |

### NOTIF-22 Web Push: the answer endpoint

**Purpose:** the endpoint the service worker posts a button's answer to accepts only a valid token,
keeps the first answer, and needs no session or CSRF token. The token is made in a shell, not by a
real push.
**Preconditions:** a shell, otherwise **BLOCKED (needs-shell)**; push configured (NOTIF-20's
preconditions: without it the endpoint answers `404` to everything, which is step 8).

| # | Action | Expected result |
|---|---|---|
| 1 | **(shell step)** `python tests_e2e/ai/manage.py shell -c "import uuid; from apps.accounts.models import User; from apps.core.services import push; u = User.objects.get(email='<NOTIF_A>'); print(push.make_action_token(u.pk, uuid.uuid4(), 'qa.test', ['yes', 'no'], push.password_fingerprint(u)))"` | Prints a token; record it as `TOKEN`. |
| 2 | **(shell step)** `curl -s -o /dev/null -w '%{http_code}' -X POST http://localhost:8765/push/action/ -H 'Content-Type: application/json' -d '{"token": "<TOKEN>", "action": "yes"}'` | `204` (no cookie, no CSRF token). |
| 3 | The same with `"action": "no"`. | `204`; nothing changes. |
| 4 | As `qa.admin` open `/admin/core/pushaction/`. | One row: `<NOTIF_A>`, kind `qa.test`, action `yes` (the first answer kept). |
| 5 | Step 2 with `"action": "maybe"`, then with `"token": "nope"`, then with a body of `x`. | `400` each time, body `{"detail": "Invalid answer."}`; no new row. |
| 6 | **(shell step)** `curl -s -o /dev/null -w '%{http_code}' http://localhost:8765/push/action/` | `405` (POST only). |
| 7 | Signed out: open `/push/key/`. | Redirected to the sign-in page (`/push/subscribe/` and `/push/unsubscribe/` likewise need a session). |
| 8 | On a server started **without** the VAPID settings, step 2 with a fresh token from step 1. | `404`, `{"detail": "Push notifications are not available."}`. |
| 9 | Make a new `TOKEN` (step 1), change `<NOTIF_A>`'s password on `/account/`, then step 2 with it. | `400` `{"detail": "Invalid answer."}`: answers stop working after a password change. |

### NOTIF-23 Notification times and texts follow one wording

**Purpose:** a notification's text is the same for everyone (issue #245), while the exact time in its tooltip follows
the account's format; pushes use the same public wording.
**Preconditions:** NOTIF-15 done (the `Notif call` reminder notification); the Appearance settings of ACC-46.

| # | Action | Expected result |
|---|---|---|
| 1 | With `dd/mm/yyyy` + `24-hour` saved, open the bell and `/notifications/`. | The reminder's body still reads `Due Nov 2, 2026, 9:00 AM` (public wording, 12-hour), not `02/11/2026`/`09:00`. |
| 2 | Hover the relative time (`2 minutes ago`) of any notification. | The tooltip reads `YYYY-MM-DD HH:MM` (24-hour, the account's clock, browser zone) without "UTC"; with `12-hour` it reads `YYYY-MM-DD h:mm AM/PM`. |
| 3 | (Push, NOTIF-22's shell steps) read a pushed reminder's payload body and a snooze answer. | `Due Nov 2, 2026, 9:00 AM`; `Snoozed until 9:15 AM.` / `Snoozed until Thu Oct 29, 9:15 AM.` in the public wording whatever the account's format. |
| 4 | Restore `mm/dd/yyyy` + `12-hour`. | - |

### NOTIF-24 To-do: a reminder held while the task is on hold

**Purpose:** a reminder that comes due while a task is On hold makes no notification; leaving the state makes **one**
(issue #272). The full case, with channels and the history, is `todo.md` TODO-44.
**Preconditions:** NOTIF-15 done (`<NOTIF_B>` signed in, a shell).

| # | Action | Expected result |
|---|---|---|
| 1 | On `/todo/` add `Notif held` for tomorrow at `9am` (default in-app reminder), open its page (`T_HELD`) and set the state chip to **On hold**. **(shell step)** make its reminder due as in NOTIF-15 step 3 (filter on `task__number=<T_HELD>`) and run `send_reminders()`. | Prints `1`. Reload and open the bell: **no** new notification, and the reminder still says "Fires ...". |
| 2 | Set the state back to **To do** on the page. | One new notification `Notif held` with the body `Due <tomorrow as "Nov 2, 2026">, 9:00 AM`; the reminder says "Skipped ...". Run `send_reminders()` again: nothing more. |

### NOTIF-25 To-do: a task is no longer blocked

**Purpose:** when the last open blocker of a task ends, the owner gets one in-app notice, whatever state the task has
(issue #273). The full case is `todo.md` TODO-51.
**Preconditions:** NOTIF-15 done (`<NOTIF_B>` signed in).

| # | Action | Expected result |
|---|---|---|
| 1 | On `/todo/` add `Notif blocker`, then `Notif waits` with **Blocked by** its number. Complete `Notif blocker`. | The bell shows one new notification `#<number> Notif waits is no longer blocked` with the body "Everything that was blocking it is closed."; clicking it opens `Notif waits`, whose chip reads "To do". |
| 2 | Block `Notif waits` again with another new task, set it **On hold**, complete that task. | Still **On hold**, and the notification is replaced (one entry for `Notif waits`, now new again), not duplicated. |
| 3 | Open `/notifications/`. | The entry is listed with its task link; dismissing it works like any other. |

### NOTIF-26 To-do: a blocker was reopened

**Purpose:** a blocker that comes back (reopened, or restored from the Trash) tells the open tasks it blocks and does
**not** block them again (issue #273; `todo.md` TODO-52).
**Preconditions:** NOTIF-25 done.

| # | Action | Expected result |
|---|---|---|
| 1 | Reopen `Notif blocker` (it is closed and still linked to `Notif waits`). | One new notification `#<blocker number> was reopened and blocks #<waits number>`, body naming both tasks and saying `Notif waits` keeps its state. `Notif waits` is still To do. |
| 2 | Trash `Notif blocker`, restore it. | The notification is replaced by a new one (same key). |
| 3 | Complete `Notif waits`, reopen `Notif blocker`. | No notification (only open tasks are told). |

### NOTIF-27 Notes: a note is locked, and the notice removed when it is unlocked

**Purpose:** a renewal the balance can't cover locks the note and tells the owner (issue #260); topping up unlocks it and
deletes that notice. The full case is `notes.md` NOTES-17 / NOTES-18; the email is MAIL-24.
**Preconditions:** a fresh account `NOTIF_C` = `qa.notif.c.<r>@example.com` (1,000 welcome credits) with five free notes
and two paid notes `Notif lock A` and `Notif lock B`; a shell; the admin has spent the balance down to 0.

| # | Action | Expected result |
|---|---|---|
| 1 | (shell step) Make both due and run the job: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.notes.models import Note; from apps.notes.jobs import renew; Note.objects.filter(user__email='<NOTIF_C>', is_free=False).update(paid_through=timezone.now()-timedelta(hours=1)); renew()"` | No traceback. |
| 2 | Sign in as `<NOTIF_C>`; the bell. | Badge `2`; two notifications `Your note "Notif lock A" is locked` and `Your note "Notif lock B" is locked`, source `Notes`, body "Its renewal of 5 credits (every 365 days) could not be paid. Top up to unlock it." |
| 3 | Click the first. | The note's page `/notes/<id>/` with the amber locked banner. |
| 4 | (shell step) Run `renew()` again. | No new notification and the count is unchanged (a locked note is not locked again). |
| 5 | Admin: add 5 credits to `<NOTIF_C>`. Reload `/notifications/`. | Exactly one note is unlocked (the older lock) and **its** notification is gone (deleted, not only read); the other stays. Add 5 more: both gone. |
| 6 | Re-lock a note, move it to the Trash, and restore it after topping up (`notes.md` NOTES-19 step 3 to 4). | The locked notification is gone after the restore (the restore paid the renewal). |
| 7 | Lock a note, move it to the Trash and delete it for good (or purge it, `notes.md` NOTES-17 step 10). | Its locked notification is gone too: the bell never keeps a link to a deleted note. |
| 8 | Lock a note of a deactivated account (`notes.md` NOTES-17 step 11). | The note locks but that account has no notification. |

### NOTIF-28 Notes: the renewal warning is one notice, replaced

**Purpose:** a balance short of the renewals due within 7 days makes one notification per window, which a later warning
replaces (same key `notes_renewal_warning`). The full case is `notes.md` NOTES-20; the email is MAIL-25.
**Preconditions:** NOTIF-27 done for `<NOTIF_C>` (two paid notes, balance 0 and no locked notes: unlock them first).

| # | Action | Expected result |
|---|---|---|
| 1 | Admin: add 7 credits. (shell step) Make both paid notes due in 3 and 5 days and run `renew()` as in `notes.md` NOTES-20 step 1 with `<NOTIF_C>`. | The bell has a new notification `Notes renewal: not enough credits`, body "2 notes renew in the next 7 days for 10 credits and your balance is 7."; clicking it opens `/billing/credits/`. |
| 2 | Run `renew()` again. | Nothing new (once per window). |
| 3 | Reset the stamp 8 days back (`NotesAccount.objects.filter(user__email='<NOTIF_C>').update(renewal_warned_at=timezone.now()-timedelta(days=8))`) and run `renew()`. | `/notifications/` still lists **one** such notification, new again (the old one was replaced, not added to). |

### NOTIF-29 Notes: notice texts follow no account setting

**Purpose:** the Notes notices carry the public wording and no dates that depend on the account's format; a note title
with markup is shown as text.
**Preconditions:** NOTIF-27 done.

| # | Action | Expected result |
|---|---|---|
| 1 | Create a paid note titled `<i>Notif</i> & more`, make it due, run `renew()` with no credits. | The notification title is `Your note "<i>Notif</i> & more" is locked`, shown as text on the dropdown and `/notifications/` (no italics, no raw tag). |
| 2 | Set the account to `dd/mm/yyyy` and 24-hour (ACC-46). | The body and title are unchanged (no date in them); only times shown by `{% local_time %}` elsewhere follow the setting. |

### NOTIF-30 Notes: an edit through a shared link is one notice, replaced

**Purpose:** when someone other than the owner changes a note through an editable link, the owner gets one notice
(key `note_edited:<note id>`), replaced by the next; the owner's own edits and edits that change nothing make none; no
email. The full flow is `notes.md` NOTES-24.
**Preconditions:** `qa.user@example.com` has `Shared note` with an editable link `LINK_E`; Visitor (no session) and the
owner's session in another context; the bell empty of `Shared note` notices.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: open `LINK_E`, **Edit**, change the content, **Save**. | The owner's bell badge counts one more (within a minute, or on a reload). |
| 2 | The bell. | A new notification **Your note "Shared note" was edited through a shared link** with no body; clicking it opens the note's page (and marks it read). |
| 3 | Visitor: edit again and tick a checklist box. | `/notifications/` still lists **one** such notification (new again): the earlier one was replaced, not added to. |
| 4 | Visitor: save without changing anything (open **Edit**, **Save**). | No new notification. |
| 5 | The owner edits through `LINK_E` themselves. | No notification (an owner's edit through their own link is not "someone else"). |
| 6 | Another note with a 100-character title is edited through a link. | The notification's title carries the title cut to 60 characters: `Your note "<60 characters>" was edited through a shared link`. A title with markup (`<i>x</i>`) shows as text. |
| 7 | `/__e2e__/mail/?to=qa.user@example.com`. | No email about the edits (there is no email channel for this notice). |
| 8 | Deactivate the owner (`User.objects.filter(email=...).update(status='INACTIVE')`) and edit through the link. | The edit is saved; no notification is written for the account (and nothing fails). Reactivate it. |

### NOTIF-31 File request: new files arrive as one debounced notice

**Purpose:** uploads to a request tell the owner, in the app only, once the last upload of a batch is 15 minutes old: one notice per batch, replaced by the next (issue #306). The full flow is `file_transfer.md` FT-56 to FT-58.
**Preconditions:** `qa.user@example.com` has an open request `QA notice` (anyone with the link; no password); a visitor context; a shell; the bell empty of `QA notice` notices.

| # | Action | Expected result |
|---|---|---|
| 1 | Visitor: type the name `Jane`, upload `qa-report.txt` and `qa-notes.txt`. | Nothing in the owner's bell yet (the notice waits for 15 minutes of quiet). |
| 2 | (Shell step) Run the job at once: `python tests_e2e/ai/manage.py shell -c "from datetime import timedelta; from django.utils import timezone; from apps.file_transfer.services.request_notices import send_due_notices; print(send_due_notices(now=timezone.now() + timedelta(minutes=16)))"` | Prints `1`. |
| 3 | The owner's bell and `/notifications/`. | One notification **2 new files in "QA notice"**, body **From Jane**, linking to `/transfer/?kind=request` (the Requests tab); clicking it opens that tab and marks it read. No email arrives. |
| 4 | Run the same command again. | Prints `0`; still one notification (the batch is claimed once). |
| 5 | Visitor: upload one more file; run the command with `minutes=16` again. | The earlier notice is **replaced**: one notification **1 new file in "QA notice"** (singular), new again. |
| 6 | Visitor: upload two files, then remove both before running the job; run the job. | No notification for that batch (removed files are not counted). |
| 7 | A signed-in uploader (`qa.broke`) and an unnamed anonymous one upload to the request, then run the job. | Body "From <qa.broke's name or email> and 1 other" (an anonymous uploader with no name only counts as "other"). |
| 8 | The owner uploads a file to their own request. | No notification (an owner's own upload is not "someone else"). |
| 9 | Upload a file, then run the shell step with `minutes=10` (inside the 15). | Nothing is sent yet; with `minutes=16` it is. |
| 10 | A request titled with 100 characters and one upload; run the job. | The notification title stays within 140 characters: `1 new file in "<title>"`, the request title cut with an ellipsis only if needed; a title with markup shows as text. |
| 11 | Deactivate the owner (`User.objects.filter(email=...).update(status='INACTIVE')`), upload, run the job. | No notification is written (and nothing fails). Reactivate. |
| 12 | `/__e2e__/mail/?to=qa.user@example.com` after a minute. | No email about new files at all. |

### NOTIF-32 File request: Done is one notice, with an email, and folds in the new-files notice

**Purpose:** when an uploader marks the request done, the owner gets a Done notice (and an email, MAIL-28); the pending "new files" notice is removed; the owner's own Done sends nothing (issue #306).
**Preconditions:** NOTIF-31 step 5 state (a `1 new file in "QA notice"` notice exists); `qa.user@example.com` signed in.

| # | Action | Expected result |
|---|---|---|
| 1 | The visitor (who uploaded) marks the request done. | Within a minute the bell has **"QA notice" is done**, body **<n> files, <size>. Marked done by Jane.** (**by someone** when the visitor typed no name; the account's name or email for a signed-in uploader), linking to `/transfer/?kind=request`. |
| 2 | `/notifications/`. | The `new file(s) in "QA notice"` notice is **gone** (folded into Done); only the Done notice remains. |
| 3 | Reopen the request (row > **Reopen**) and mark it done again from the owner's row. | No new notification and no email: the owner's own action. |
| 4 | Reopen; the visitor marks it done again. | The Done notice is **replaced** (one `"QA notice" is done` notification, new again). |
| 5 | Run the NOTIF-31 job command while the request is Done. | Nothing is sent for it (a done request is skipped). |
| 6 | Escaping: a request titled `<b>x</b>` marked done. | The notification title shows `"<b>x</b>" is done` as text. |

### NOTIF-33 Receipts: a finished export is one notice, replaced, never a direct file link

**Purpose:** a ready export notifies the owner once and links to its page (issue #315).
**Preconditions:** `qa.user@example.com` with receipts, signed in.

| # | Action | Expected result |
|---|---|---|
| 1 | Make an export (RCPT-64 step 1). | The page opens **Ready**; the bell badge counts a new notification. |
| 2 | Open the dropdown. | "Your receipts export is ready", body "N receipt files in 1 zip file. Available until <date>." (the public wording, e.g. `Dec 16, 2026`). Click it: it opens `/receipts/exports/<id>/` (not a file). |
| 3 | `/notifications/`. | The notice is listed, read. |
| 4 | Make a second export. | A second notice (one per export, each linking to its own page). |
| 5 | Run RCPT-68 (a file is gone). | The notice counts only the files that went in ("N-1 receipt files"). |
| 6 | Escaping: nothing the owner typed is in the notice. | The title and body are fixed text and numbers. |

### NOTIF-34 Receipts: a failed export notifies that the credits were refunded

**Purpose:** a failed build says so and says the credits came back (issue #315).
**Preconditions:** RCPT-69 done (a failed export).

| # | Action | Expected result |
|---|---|---|
| 1 | The bell. | "Your receipts export could not be prepared", body "Something went wrong, so we couldn't make your zip files. The 3N credits you paid were refunded." It opens the failed export's page. |
| 2 | Delete the failed export from its page, then reopen the notice. | The notice stays (a record); its link is now a 404 page. |
| 3 | A free export (price 0) that fails. | The body has no refund sentence. |

### NOTIF-35 To-do: a finished export is one notice, replaced, never a direct file link

**Purpose:** a ready To-do export notifies the owner once and links to its page (issue #326).
**Preconditions:** `qa.user@example.com` with files on tasks, signed in.

| # | Action | Expected result |
|---|---|---|
| 1 | Make an export (TODO-71 step 1). | The page opens **Ready**; the bell badge counts a new notification. |
| 2 | Open the dropdown. | "Your to-do export is ready", body "N files in 1 zip file. Available until <date>." (the public wording, e.g. `Dec 16, 2026`). Click it: it opens `/todo/exports/<id>/` (not a file). |
| 3 | `/notifications/`. | The notice is listed, read. |
| 4 | Make a second export. | A second notice (one per export, each linking to its own page). |
| 5 | Run TODO-73 step 2 (a file is gone). | The notice counts only the files that went in ("N-1 files in 1 zip file"). |
| 6 | Escaping: nothing the owner typed (a task title, a file name) is in the notice. | The title and body are fixed text and numbers. |

### NOTIF-36 To-do: a failed export notifies that the credits were refunded

**Purpose:** a failed build says so and says the credits came back (issue #326).
**Preconditions:** TODO-73 step 3 done (a failed export).

| # | Action | Expected result |
|---|---|---|
| 1 | The bell. | "Your to-do export could not be prepared", body "Something went wrong, so we couldn't make your zip files. The 3N credits you paid were refunded." It opens the failed export's page. |
| 2 | Delete the failed export from its page, then reopen the notice. | The notice stays (a record); its link is now a 404 page. |
| 3 | A free export (price 0) that fails. | The body has no refund sentence. |

### NOTIF-37 W-9 Tracker: storage paused, and the notice removed on unfreeze

**Purpose:** a W-9 Tracker account frozen for unpaid storage notifies its owner once, and unfreezing deletes the notice (issue #360).
**Preconditions:** NOTIF-14 done; signed in as `<NOTIF_B>`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/w9/` once (the first visit creates the account). | The W-9 Tracker dashboard, empty. |
| 2 | **(shell step)** `python tests_e2e/ai/manage.py shell -c "from apps.w9.models import W9Account; from apps.w9.services.metering import freeze_account; a = W9Account.objects.get(user__email='<NOTIF_B>'); freeze_account(a); freeze_account(a); print(a.frozen_at)"` | Prints a timestamp (the second call changes nothing). |
| 3 | Reload `/w9/` and open the bell. | The amber "Storage is paused." banner with **Top up**. In the bell **one** notice: `W-9 Tracker storage is paused`, source `w9`, body "Your credit balance couldn't cover your W-9s' storage. Nothing was deleted; uploads and downloads are paused until you add credits." Clicking it opens `/w9/`. |
| 4 | `/__e2e__/mail/?to=<NOTIF_B>`. | `Your W-9 Tracker storage is paused` (MAIL-32). |
| 5 | As `qa.admin`, add 1 credit to `<NOTIF_B>` (NOTIF-13 step 8). | Success message. |
| 6 | As `<NOTIF_B>` reload `/w9/` and `/notifications/`. | The banner is gone; the notice is gone from the page and the bell. |

### NOTIF-38 W-9 Tracker: the first download of a shared W-9 tells the owner

**Purpose:** when a recipient downloads shared W-9s for the first time the owner gets one in-app notice (no email), replaced by the next recipient's (issue #360, phase 4).
**Preconditions:** `w9.md` W9-27 and W9-35: a share to `ACCT_A` and `Zed@example.com`; `qa.user` signed in.

| # | Action | Expected result |
|---|---|---|
| 1 | `ACCT_A` verifies on the public page (a private window) and downloads one W-9. | The bell shows 1 new notice: `books@example.com downloaded W-9s you shared` (the address as stored: `Books@example.com`), source `w9`, body "Open the share to see who downloaded what."; a click opens `/w9/shares/<id>/`. |
| 2 | The same reader downloads two more files and the zip. | No new notice. |
| 3 | `Zed@example.com` verifies in another window and downloads. | Still **one** notice for this share, now naming Zed's address (the earlier one is replaced). |
| 4 | Another share's first download. | A second notice (the key is per share). |
| 5 | **(shell step)** deactivate the owner (`is_active=False`) and download with a verified session. | The page is the neutral "This link isn't available" (the share doesn't work), so no download and no notice. Reactivate. |
| 6 | `/__e2e__/mail/?to=qa.user@example.com`. | No email about downloads. |

### NOTIF-39 W-9 Tracker: a vendor's W-9 through a request is one notice, no email

**Purpose:** when a vendor sends a W-9 through a request the owner gets one in-app notice and no email (issue #360, phase 5b).
**Preconditions:** `w9.md` W9-61 done (a request answered by an upload); `qa.user` signed in.

| # | Action | Expected result |
|---|---|---|
| 1 | After the vendor's upload completes, look at the bell. | 1 new notice `Zephyr Traders sent a W-9` (the vendor's name as the owner typed it, cut to 140 characters), source `w9`, body "It is being read now: open it to check the details." (or "Open it to fill in the details." with reading off); a click opens that W-9's page. |
| 2 | `/__e2e__/mail/?to=qa.user@example.com`. | No email about it. |
| 3 | Another request answered for the same vendor later. | A second notice (the key is per request: `w9_request_fulfilled:<request id>`); a retried completion of the same upload makes no second one. |
| 4 | **(shell step)** deactivate the owner and complete an upload through the vendor's link. | The link is the neutral "This link isn't available" page (the request does not work), so no upload and no notice. Reactivate. |

### NOTIF-40 W-9 Tracker: a finished export is one notice, replaced, never a direct file link

**Purpose:** a ready W-9 export notifies the owner once and links to its page (issue #360, phase 5c).
**Preconditions:** `qa.user@example.com` with W-9s, signed in.

| # | Action | Expected result |
|---|---|---|
| 1 | Make an export (W9-71 step 1). | The page opens **Ready**; the bell badge counts a new notification. |
| 2 | Open the dropdown. | "Your W-9 export is ready", body "N W-9s in 1 zip file. Available until <date>." (the public wording, e.g. `Dec 16, 2026`). Click it: it opens `/w9/exports/<id>/` (not a file). |
| 3 | `/notifications/`. | The notice is listed, read. |
| 4 | Make a second export. | A second notice (one per export, each linking to its own page). |
| 5 | Run W9-75 step 1 (a file is gone). | The notice counts only the files that went in ("N-1 W-9s in 1 zip file"). |
| 6 | Escaping: nothing the owner typed (a vendor, a legal name) is in the notice. | The title and body are fixed text and numbers. |

### NOTIF-41 W-9 Tracker: a failed export notifies that the credits were refunded

**Purpose:** a failed build says so and says the credits came back (issue #360, phase 5c).
**Preconditions:** W9-75 step 2 done (a failed export).

| # | Action | Expected result |
|---|---|---|
| 1 | The bell. | "Your W-9 export could not be prepared", body "Something went wrong, so we couldn't make your zip files. The 9 credits you paid were refunded." It opens the failed export's page. |
| 2 | Delete the failed export from its page, then reopen the notice. | The notice stays (a record); its link is now a 404 page. |
| 3 | A free export (price 0) that fails. | The body has no refund sentence. |

### NOTIF-42 Notes: image storage paused

**Purpose:** one in-app notice while the note images are paused, gone once they resume (issue #407).
**Preconditions:** `qa.user` with a note that has an image (`notes.md` NOTES-35); the shell step of NOTES-39.

| # | Action | Expected result |
|---|---|---|
| 1 | Run the shell step of NOTES-39, open the bell. | "Your note images are paused", body "Your credit balance couldn't cover the storage for the images in your notes. Nothing was deleted; the images are hidden until you add credits." It opens `/notes/settings/`. |
| 2 | Add credits (admin: 100 credits to `qa.user`), open the bell again. | The notice is gone. |
| 3 | Run NOTES-39 step 6. | No new notice. |

## Out of scope

- Real inbound email to `todo+` addresses through SES (NOTIF-18 runs the same ingest on a local
  file); the To-do "storage paused" and Receipts "storage paused" *triggers* in their real form (the
  daily metering only freezes when a day's charge reaches a whole credit, which takes gigabytes of
  storage; the shell steps call the very function it calls).
- An email channel, per-user preferences and a JWT API for notifications: not built (v1). Web Push
  is not wired to the bell (`notify` doesn't push); To-do reminders push on their own, with
  Complete and Snooze (`todo.md`, TODO-40).
- A push reaching a real phone and tapping its buttons: that needs a phone and HTTPS (staging); the
  manual steps are in README, "Push notifications". The send itself (`send_push`) is covered by unit
  tests with pywebpush mocked.
- The 90-day retention job (`core.purge_old_notifications`) and the notification admin (`admin.md`).
