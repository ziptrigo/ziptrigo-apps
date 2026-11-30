# Vendors

## Scope

The shared **Vendors** pages (`apps/vendors`, issue #360): `/vendors/` (one row per vendor, one column per app that
uses vendors, tabs, search, the bulk bar and the row menu), a vendor's own page `/vendors/<id>/` (the names it is known by
and a card per app), the dialogs behind them (rename, merge, mark as vetted, delete), the `?from=` back link, and the
account menu's **Vendors** item. Two apps use vendors: Receipts (its column, its card and its "No receipts" delete rule are
what VEND-01 to VEND-13 see) and, since phase 3 of issue #360, W-9 Tracker (its **W-9** column, the **No W-9** tab and
its card: VEND-14 to VEND-16, on the W-9s `w9.md` creates; the earlier cases' W-9 column shows "Missing" or a dash and is
only noted in VEND-01). Vendors are **not a product**: they
are not in the top menu, on the home page or in Settings > Apps, and cannot be switched off.

VEND-01 to VEND-07 are the Vendors-page cases that were RCPT-30 to RCPT-35 and RCPT-37 in `receipts.md`
(their IDs are not reused there). **They are part of the Receipts chain**: run them at the place `receipts.md` marks, between
RCPT-29 and RCPT-36, because the cases after them build on the vendors and receipts they leave. VEND-08 to VEND-13 follow, on the
data that chain leaves (or on `F` from RCPT-46 on, as each says). The vendor field on a receipt's page (suggestions, rename
dialog, Mark as vetted) stays in `receipts.md` (RCPT-14 to RCPT-18, RCPT-60); the dashboard's vendor filter is RCPT-36.

The shared JWT API (`/api/vendors/`) and the `inv vendors` CLI (phase 5e) are VEND-19 and VEND-20 near the end. Adding and removing the
other names a vendor is known by (aliases, issue #381) is VEND-21 (the page) and VEND-22 (API and CLI); W-9 Tracker's "W-9 not needed"
mark on the vendor pages is VEND-23. The older
`/api/receipts/vendors` is unchanged and covered by the unit tests.

## Preconditions

- The test server from [`README.md`](README.md) is running at `http://localhost:8765`, freshly started, with the seeded
  accounts (password for all: `QaE2e-Passw0rd!`) and Context A signed in as `qa.user@example.com` after RCPT-29 (see
  the "Accounts and names used" table of [`receipts.md`](receipts.md)). Cases run in order.
- Rate limiting is off; vendor actions have no rate limit anyway.
- Flash messages appear as a coloured strip at the top of the page content (red for errors).
- Sign in at `/account/login/`; log out from the account menu (user icon, aria-label "Account menu") > **Logout**.

---

### VEND-01 Vendors page overview

**Purpose:** the shared Vendors page lists vendors with one column per app, chips and the names they were read as.
**Preconditions:** RCPT-29. Vendors now: Staples (vetted), ODP (vetted).

| # | Action | Expected result |
|---|---|---|
| 1 | From `/receipts/` click **Vendors**. | `/vendors/?from=receipts`, a back link "<- Receipts", heading **Vendors**, intro text beginning "Everyone you buy from, shared by the apps that use vendors." Tabs **All** (badge 2), **To vet** (no badge), **Vetted** (badge 2). Search box placeholder "Search vendors, including the names they were read as". The page uses the site header (no Receipts sidebar or banner). |
| 2 | Read the list (desktop width). | Column headers **Vendor**, **Receipts** (a receipt icon) and **W-9** (a file-signature icon): one column per app that shows one, in the account's app order. Rows sorted by name: **ODP** with a green "Vetted" chip, "Also read as “Office Depot”", receipts **1**, "last 10/09/2026"; **Staples** with "Vetted", receipts **25**, "last 10/09/2026". Each W-9 cell is **Missing** (amber link) while the vendor has a processed receipt dated this year and no W-9, otherwise a dash (VEND-14 has the other states). |
| 3 | Inspect ODP's name and receipt-count link. | The name is a link to `/vendors/<id>/?from=receipts` (VEND-08). The count's aria-label is "1 receipt from ODP", `href` `/receipts/?vendor=<id>`. **Record** ODP's id as `ODP_ID` and Staples' as `STAPLES_ID`. |
| 4 | Open ODP's row menu (aria-label "Actions for ODP"). | Items: Open vendor, Rename…, Mark as not vetted, Merge into…, and a grayed **Delete** that does nothing when clicked but can be reached with Tab (it is `aria-disabled`, not removed) and, in the menu, has the line "Only a vendor with no receipts can be deleted. Merge it into another vendor instead." right under it (a screen reader reads it as the item's description). Escape closes the menu. |

### VEND-02 Mark a vendor as not vetted (row menu) and the To vet tab

**Purpose:** un-vetting from the menu refreshes the list and the counts.
**Preconditions:** VEND-01.

| # | Action | Expected result |
|---|---|---|
| 1 | ODP's menu > **Mark as not vetted**. | The list refreshes in place with the notice "Marked 1 vendor as not vetted."; ODP's chip is now gray "New". Tabs: All 2, **To vet 1** (amber), Vetted 1. |
| 2 | Click **To vet**. | Only ODP. URL `?status=to_vet`. Click **Vetted**: only Staples. Click **All**. |
| 3 | Go to `/receipts/`. | The **Vendors** link shows "1 to vet". Open R4: chip "New vendor" and the box "First receipt from this vendor. …" with **Mark as vetted**. Don't click it. |

### VEND-03 Vendor search, including names they were read as

**Purpose:** search matches vendor names and alias names, and combines with the tab.
**Preconditions:** `/vendors/?from=receipts`.

| # | Action | Expected result |
|---|---|---|
| 1 | Type `office`. | Only ODP (matches its alias "Office Depot"). URL `?q=office`. |
| 2 | Click **To vet** with the search still typed. | ODP still listed; URL has `status=to_vet` and `q=office`. |
| 3 | Search `zzz`. | The shared empty state (a magnifier icon in a round tint): "No vendors found" and "Try other filters or a different search." |
| 4 | Clear the search (x) and click **All**. | Both vendors; URL `/vendors/?from=receipts`. (The `from` stays in the URL and in the search form all along; it is not a filter.) |

### VEND-04 Bulk "Mark as vetted"

**Purpose:** the bulk bar appears with a selection and vets only those not yet vetted.
**Preconditions:** `/vendors/`, ODP not vetted.

| # | Action | Expected result |
|---|---|---|
| 1 | Check the bar is absent; tick "Select ODP". | A bar (region "Actions for the selected vendors") appears: "1 selected", **Mark as vetted**, **Merge…** (disabled: fewer than two), **Clear**. The ticked row is tinted. |
| 2 | Tick "Select Staples". | "2 selected"; **Merge…** enabled. |
| 3 | Click **Clear**. | Both unticked; the bar hides. |
| 4 | Tick both again, click **Mark as vetted**. | The list refreshes: "Marked 1 vendor as vetted." (Staples already was); ODP chip "Vetted"; To vet tab without badge. |

### VEND-05 Merge two vendors

**Purpose:** the merge dialog lets you choose the name to keep and moves the receipts.
**Preconditions:** VEND-04.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/receipts/<R3_ID>/`, set **Vendor** to `Corner Cafe`, **Save**. | "Saved."; heading "Corner Cafe · 10/09/2026", chip Vetted. |
| 2 | On `/vendors/`, tick "Select Corner Cafe" and "Select ODP", click **Merge…**. | Dialog "Merge 2 vendors", "Which name should the 2 receipts show?", two radio cards: "Corner Cafe ✓ vetted · 1 receipt" (selected by default: equal counts, alphabetical) and "ODP ✓ vetted · 1 receipt". Note "This changes the vendor shown on everything already filed under these vendors, in every app. It can't be undone, but each item can still be moved to another vendor from its own page.". Buttons **Cancel** and **Merge into Corner Cafe**. |
| 3 | Select **ODP**. | The button text changes to **Merge into ODP**. |
| 4 | Press Escape. | Dialog closes; nothing merged. |
| 5 | Click **Merge…** again (both still ticked), choose **ODP**, click **Merge into ODP**. | Page reloads with "Merged 1 vendor into ODP. 2 receipts now show ODP." Corner Cafe is gone; ODP shows 2 receipts and "Also read as “Office Depot”, “Corner Cafe”". R3's page now shows vendor ODP. |

### VEND-06 Deleting a vendor: refused with receipts, allowed when empty

**Purpose:** only a vendor without receipts can be deleted, after a confirmation.
**Preconditions:** VEND-05.

| # | Action | Expected result |
|---|---|---|
| 1 | Open the menus of Staples and ODP. | **Delete** is grayed out (`aria-disabled="true"`) in both, with the "Only a vendor with no receipts…" tooltip. |
| 2 | Open `/receipts/<R3_ID>/`, set **Vendor** `Temp Vendor`, **Save**; then set it back to `ODP` (pick it from the suggestions or type it), **Save**. | Both saves succeed; R3 ends under ODP. |
| 3 | On `/vendors/`. | A row **Temp Vendor**, Vetted, 0 receipts, last receipt "—" (a vetted vendor is kept even when empty). |
| 4 | Its menu > **Delete** (red). | Modal "Delete vendor": "Are you sure you want to delete Temp Vendor? No receipts are filed under it." **Cancel** / **Delete**. |
| 5 | Click **Delete**. | "Deleted Temp Vendor."; the row is gone. |
| 6 | (Optional, devtools) As a forged request, POST to ODP's delete URL: `fetch('/vendors/<ODP_ID>/delete/', {method: 'POST', redirect: 'manual', headers: {'X-CSRFToken': document.cookie.match(/csrftoken=([^;]+)/)[1]}}).then(r => location.reload())`. (`redirect: 'manual'` matters: without it `fetch` follows the redirect itself, and that hidden page load consumes the flash message.) | The reloaded page shows the red flash "ODP still has receipts. Merge it into another vendor instead of deleting it." and ODP is still listed. |

### VEND-07 A rename that clashes can be accepted as a merge

**Purpose:** accepting the merge offer from the rename dialog on the Vendors page.
**Preconditions:** RCPT-36 (the dashboard filter; it changes nothing).

| # | Action | Expected result |
|---|---|---|
| 1 | On `/vendors/`, ODP's menu > **Rename…**, set **Name** `staples`, **Rename**. | The dialog shows "You already have a vendor called **Staples** (24 receipts)." and "Merge **ODP** into it? Its 2 receipts will show “Staples”." (Staples lost R3 in VEND-05.) |
| 2 | Click **Merge into Staples**. | Page reloads with "Merged 1 vendor into Staples. 26 receipts now show Staples." Only Staples remains (26 receipts); its "Also read as" lists the merged names (e.g. "Office Depot", "ODP", "Corner Cafe", possibly "and N more"). |
| 3 | On `/receipts/`. | R3 and R4 now show "Staples". |

### VEND-08 A vendor's own page

**Purpose:** `/vendors/<id>/` shows a vendor's names, its actions and Receipts' card.
**Preconditions:** VEND-07 (it was RCPT-37): only **Staples** remains, with 26 receipts, merged names in its aliases. `STAPLES_ID` recorded.

| # | Action | Expected result |
|---|---|---|
| 1 | On `/vendors/?from=receipts` click the name **Staples**. | `/vendors/<STAPLES_ID>/?from=receipts`, `<title>` "Staples - Vendors - ZipTrigo", heading **Staples** with the green **Vetted** chip; the buttons **Rename…**, **Merge into…**, **Mark as not vetted** and **Delete** (grayed out, focusable, with the visible line "Only a vendor with no receipts can be deleted. Merge it into another vendor instead." under the heading buttons). A back link "<- Vendors". |
| 2 | Read the **Also known as** section under the heading buttons. | A row of rounded chips, “Office Depot” (set by you), “ODP” (…) and so on: every name this vendor is known by **except its own**, each with where it came from in brackets ("read on a receipt", "set by you", "merged" or "from a W-9") and a small **x** button (VEND-21 uses them); below, an **Add name** box. (The names come from RCPT-17, VEND-05 and VEND-07.) |
| 3 | Read the cards below. | One card, headed with a receipt icon and **Receipts**: a table Year / Receipts / Total with a row per year and currency (**2026**, 25 or more receipts, total shown with **USD**, never mixed with another currency), "last receipt 10/09/2026"-style text ("Last receipt 10/09/2026. Processed receipts only, in the same way as the reports; currencies are never added together."), and a **View receipts** link in the card's header, on the right of the title, to `/receipts/?vendor=<STAPLES_ID>`. The card has a border and a light shadow. |
| 4 | Click **View receipts**. | The dashboard with the chip "Vendor: **Staples**". Press Back. |
| 5 | Put one of Staples' receipts in the Trash (from its page, **Move to trash**), then reload the vendor page. | The card's note ends "1 more in the Trash." and the total no longer counts that receipt. Restore it afterwards. |

### VEND-09 Actions on a vendor's page

**Purpose:** rename, vet, merge into another vendor and delete from the vendor's own page.
**Preconditions:** VEND-08. Create two vendors first: on `/receipts/<R4_ID>/` (any receipt) type **Vendor** `Page Alpha`, **Save**; on another receipt type `Page Beta`, **Save** (each is a new vetted vendor). Record their ids as `ALPHA_ID` and `BETA_ID`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/vendors/<ALPHA_ID>/?from=receipts`. Click **Rename…**, set **Name** `Page Alpha Ltd`, **Rename**. | The page reloads **on the same vendor's page** with "Renamed to Page Alpha Ltd."; the heading and title show the new name; "Also known as" now lists “Page Alpha”. The `from=receipts` is still in the URL. |
| 2 | Click **Mark as not vetted**. | The page reloads with "Marked 1 vendor as not vetted."; the chip reads **New vendor**; the button now says **Mark as vetted**. Click it: "Marked 1 vendor as vetted.", chip **Vetted**. |
| 3 | Click **Merge into…**. | A dialog "Merge Page Alpha Ltd into another vendor" with a **Merge into** select; the note "Its 1 receipt will show the name of the vendor you choose, and its name becomes a name that vendor is also known by." |
| 4 | Choose **Page Beta**, click **Merge**. | You land on **Page Beta's page** (`/vendors/<BETA_ID>/?from=receipts`, not the page of the vendor that no longer exists), with "Merged 1 vendor into Page Beta. 1 receipt now show Page Beta.". "Also known as" lists “Page Alpha Ltd” and “Page Alpha”. Opening `/vendors/<ALPHA_ID>/` is a 404. |
| 5 | Open `/vendors/<BETA_ID>/`: its **Delete** is grayed out (it has a receipt). Now make an empty vendor: open a receipt of Staples, set **Vendor** to `Page Empty`, **Save**, then set it back to `Staples`, **Save** (a vetted vendor is kept even when it has no receipts). Search `Page Empty` on `/vendors/` and open it. | 0 receipts in the card ("No processed receipts from this vendor yet."); its **Delete** is enabled (red). Click it: a modal "Delete vendor": "Are you sure you want to delete Page Empty? No receipts are filed under it." **Cancel** / **Delete**. |
| 6 | Click **Delete**. | You land on `/vendors/` with "Deleted Page Empty."; the vendor is gone. |
| 7 | Open `/vendors/<BETA_ID>/` in two browser tabs. In tab 2 click **Merge into…** and choose **Staples** but do not submit. In tab 1 do the same and click **Merge**. Back in tab 2 click **Merge**. | Tab 1 lands on Staples' page. Tab 2 stays on Beta's page with the dialog open and the red line "Unknown vendor." under the heading (the page's message line, `#vendor-msg`, a polite status region); nothing is merged twice and the page is not blank. |

### VEND-10 `?from=` and the back link

**Purpose:** the page says where you came from and carries that through every link.
**Preconditions:** VEND-07 done (any vendors).

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/vendors/?from=receipts`. | The back link reads "<- Receipts" and goes to `/receipts/`. |
| 2 | Click a tab, type in the search box, open page 2 if there is one (more than 50 vendors; otherwise skip), then open a vendor and use the browser's Back. | Every URL keeps `from=receipts`; the search works; the vendor link is `/vendors/<id>/?from=receipts`. |
| 3 | Rename a vendor from its row menu. | After "Renamed to …" you are back on the same list page, still with `from=receipts`. |
| 4 | Open `/vendors/` (no `from`). | The back link is "<- Receipts" too: the first app that uses vendors and is switched on. |
| 5 | Open `/vendors/?from=nonsense`. | The same back link; the page works; `from=nonsense` is not carried into the links. |
| 6 | On `/account/` > **Apps** switch **Receipts** off, then open `/vendors/`. | **No back link** at all, and the page still lists the vendors and **Receipts' column is still shown** (a switched-off app's data is still there). Switch Receipts on again. |

### VEND-11 The account menu's Vendors item

**Purpose:** Vendors is reached from the account menu while an app that uses vendors is switched on.
**Preconditions:** signed in as `qa.user@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open the account menu (person icon). | Lines: your name, **Settings**, **Vendors** (store icon), **Logout**, in that order. |
| 2 | Click **Vendors**. | `/vendors/`; open the menu again: **Vendors** is highlighted and has `aria-current="page"` (check in devtools); on `/account/` it is not. The page has a back link to Receipts. |
| 3 | On `/account/` > **Apps** switch **Receipts** off and open the account menu. | **Vendors** is **gone** (no other app uses vendors today). The top menu has no Receipts link. `/vendors/` still opens if typed in. Switch Receipts on again: the item is back. |
| 4 | Log out and look at the header on `/account/login/`. | No account menu, so no Vendors item. |
| 5 | Check the top menu and `/` cards and **Settings > Apps**. | Vendors appears in none of them: it is not a product. |

### VEND-12 Access control: login, another user's vendors, the old addresses

**Purpose:** every vendor page needs a login; ids can't be probed; the old Receipts addresses are gone.
**Preconditions:** `STAPLES_ID` recorded for `qa.user`; a second browser context (or log out) for `qa.broke@example.com`.

| # | Action | Expected result |
|---|---|---|
| 1 | Logged out, open `/vendors/`, `/vendors/list/` and `/vendors/<STAPLES_ID>/`. | Each redirects to `/account/login/?next=<that path>`. |
| 2 | Sign in as `qa.broke@example.com` and open `/vendors/`. | The page works, and lists none of `qa.user`'s vendors. |
| 3 | Open `/vendors/<STAPLES_ID>/`. | A 404 page (not 403, nothing about the vendor). |
| 4 | In the console, `fetch('/vendors/<STAPLES_ID>/rename/', {headers: {'HX-Request': 'true'}}).then(r => r.status)`, then the same for `/vendors/<STAPLES_ID>/delete/` with `method: 'POST'` and the CSRF header. | `404` for both; nothing changed. |
| 5 | Open `/vendors/suggest/?q=sta`. | An empty list with only "Use “sta” as a new vendor": no `qa.user` vendor is offered. |
| 6 | Open `/receipts/vendors/` and `/receipts/vendors/suggest/`. | A 404 for both: the old addresses are gone, with no redirect. |

### VEND-13 Phone width, dark mode and keyboard

**Purpose:** the Vendors pages work on a phone, in dark mode and with the keyboard.
**Preconditions:** `qa.user@example.com` with at least two vendors (a fresh one is fine: add receipts as in RCPT-17).

| # | Action | Expected result |
|---|---|---|
| 1 | Set the window to 375x812 and open `/vendors/`. | No horizontal scroll. Each row shows the name, its chip and, under it, the Receipts cell ("N receipts", "last 10/09/2026"); the column headers are hidden; the row menu opens fully on screen; ticking a vendor shows a bulk bar that fits. |
| 2 | Open a vendor's page. | The buttons wrap; the Receipts card fits the width and its table does not overflow. |
| 3 | Back to desktop width. On `/account/` > **Appearance** choose **Dark**; open `/vendors/` (a row menu, then the rename dialog) and a vendor's page. | Every surface has a dark twin: readable chips, cards, the amber **To vet** badge, red errors and dialogs; no white boxes. |
| 4 | Set **Appearance** back to **System**. On `/vendors/` press Tab from the top. | Skip link, header, the back link, the tabs, the search box, then each row's name link and menu button, all with a visible focus ring. Enter on "Actions for Staples" opens the menu; Escape closes it. |
| 5 | On a vendor's page Tab through the buttons and press Enter on **Rename…**. | The dialog opens with focus in **Name**; Escape closes it and focus returns to **Rename…**. |

### VEND-14 The W-9 column

**Purpose:** each vendor's W-9 state is one cell, from one query for the page, and links where the user can act.
**Preconditions:** `w9.md` W9-03 to W9-07 (vendors **Northwind Design** with a W-9 that is sent, **Staples** with one to send, **Peak Courier** with one needing review...). Adjust to what you have; the states below each need one vendor.

| # | Action | Expected result |
|---|---|---|
| 1 | `/vendors/` (desktop). | A **W-9** column (file-signature icon) after **Receipts**. |
| 2 | Read the cells. | A vendor whose newest W-9 is marked sent: a green check and "On file, sent" (a link to that W-9). One whose W-9 is filled in and not sent: a blue plane and "On file, to send". One whose W-9 still **Needs review**: an amber triangle and "On file, needs review". A vendor with no W-9 but a processed receipt dated this year: **Missing** (amber; clicking it opens `/w9/upload/?vendor=<id>`, with the "This W-9 is for <vendor>" box). A vendor with neither: a dash. |
| 3 | Look at a vendor with two W-9s. | The cell follows the one **signed last** (a W-9 with no signing date counts as the oldest). |
| 4 | Trash a vendor's only W-9 (`w9.md` W9-11) and reload. | The cell is now **Missing** or a dash, as a vendor with no W-9. |
| 5 | On `/account/` > **Apps** switch **W-9 Tracker** off, open `/vendors/`. | The **W-9** column is still there (its data is still there), and so is the account menu's **Vendors** item. Switch it on again. |
| 6 | Switch **Receipts** off and **W-9 Tracker** on: open `/vendors/?from=w9`. | The back link says "W-9 Tracker" and goes to `/w9/`; the **Vendors** item is still in the account menu. Switch both off: the item is gone from the menu (the page still opens by its address). |

### VEND-15 The No W-9 tab and a vendor's W-9 card

**Purpose:** vendors without a W-9 are one click away, and a vendor's page has W-9 Tracker's card with the 1099 decisions.
**Preconditions:** VEND-14.

| # | Action | Expected result |
|---|---|---|
| 1 | Look at the tabs of `/vendors/`. | **All**, **To vet**, **Vetted**, **No W-9** and **W-9 not needed**, each with a badge: **No W-9** counts the vendors with no W-9 on file (a trashed or unfinished upload does not count as one) **that are not marked "W-9 not needed"** (VEND-23). |
| 2 | Click **No W-9**. | URL `?status=no_w9`; only those vendors, the search still works inside the tab (search `sta` keeps the tab), and the tab survives paging and a bulk action (**Mark as vetted** refreshes the tab, not All). |
| 3 | Open a vendor's page that has a W-9. | A card headed with the W-9 icon and **W-9 Tracker**, with a link **Upload a new one** (to `/w9/upload/?vendor=<id>`): the current W-9 (legal name linking to it, "LLC (S corp) · EIN ••4417", "Signed 11/18/2026 · <status pill>"), **1099 decisions** for this year and the four before (each year three radios), and **Earlier W-9s** when there are more. |
| 4 | Click **1099 needed** on this year's row. | The card refreshes in place with it checked; the **W-9** page of that vendor shows the amber pill. |
| 5 | Open a vendor without a W-9. | The card says "No W-9 on file for this vendor. Upload one." and its header link reads **Upload a W-9**. The decisions can still be set. |
| 6 | Open a vendor with three W-9s (upload two more for it, `w9.md` W9-10). | The card shows the one signed last as current and the other two under **Earlier W-9s**, each with its signing date and, when sent, "sent <date>". |

### VEND-16 Merge and delete with W-9s

**Purpose:** merging moves W-9s and decisions, and a vendor with a W-9 or a decision cannot be deleted.
**Preconditions:** two vendors **A** and **B** with a W-9 each (`w9.md`), and a decision for the same year on both: A "1099 needed" with the note `contractor`, B "No 1099" with the note `under the limit`; another year decided only on B.

| # | Action | Expected result |
|---|---|---|
| 1 | On `/vendors/` open B's row menu. | **Delete** is grayed (it has W-9 records) with "Only a vendor with no receipts or W-9 records can be deleted. Merge it into another vendor instead." |
| 2 | Open the page of a vendor whose only W-9 is in the Trash, click **Delete** and confirm. | A red flash "<name> still has W-9 records. Merge it into another vendor instead of deleting it." (a trashed W-9 still blocks the delete: the page cannot tell, since it counts only W-9s outside the Trash; delete the W-9 forever first). |
| 3 | Merge B into A (B's menu > **Merge into…** > A). | The dialog's vendor list shows each vendor's usage ("· 1 W-9 record") and the merge succeeds with the usual flash. |
| 4 | Open A's page. | Both W-9s are in the card (the newest signed is current, the other under **Earlier W-9s**). The year both had decided shows A's decision (**1099 needed**); the year only B had decided now shows B's decision. The shared year's note reads `contractor`, a blank line, then `under the limit` (the dropped decision's note is kept, not lost). |
| 5 | Open the W-9 that was B's. | It is filed under A. |
| 6 | Rename A on its page. | The W-9 pages, the W-9 list rows and the card show the new name; the legal names on the forms are unchanged. |

### VEND-17 Requests for a W-9 on the vendor pages

**Purpose:** an **open** request is a use of its vendor (it blocks deleting and follows a merge; an ended one does not block, see VEND-18), and the vendor's card offers the request (issue #360, phase 5b; the flows are in `w9.md` W9-59 and W9-65).
**Preconditions:** two vendors **A** and **B** with no W-9; `qa.user` signed in.

| # | Action | Expected result |
|---|---|---|
| 1 | Open A's page. | The W-9 card has a **Request a W-9** button (above **1099 decisions**); pressing it opens the dialog over the page for A, with A fixed. |
| 2 | Send it (no address). | A's page now says "A W-9 was requested <date>, and the vendor hasn't sent it yet. Open the request" in place of the button. |
| 3 | Row menu of A on `/vendors/`. | **Delete** is grayed: it has W-9 records, and the refusal reads "still has W-9 records" even though no W-9 exists. |
| 4 | Merge A into B. | The dialog counts "1 W-9 record" for A; after the merge the request is under B (B's page shows it) and A is gone. |
| 5 | Revoke the request and open B. | The button is back, and B can be deleted at once (see VEND-18). Run `w9.jobs.purge_requests` after setting `revoked_at` 91 days ago: the old request is gone. |

### VEND-18 Deleting a vendor after its request ended

**Purpose:** a request that has ended (revoked, expired) no longer holds its vendor; it keeps the name it was made with (review of #372; the full flow is `w9.md` W9-69).
**Preconditions:** a vendor **C** with no W-9 and no decisions; `qa.user` signed in.

| # | Action | Expected result |
|---|---|---|
| 1 | Request a W-9 from C, open C's row menu on `/vendors/`. | **Delete** is grayed: the open request holds it. |
| 2 | Revoke the request; reload `/vendors/`. | **Delete** is enabled and the vendor can be deleted ("Deleted C." flash). |
| 3 | `/w9/requests/`. | The request is still listed under C's name, revoked, with no vendor link; its page opens. |

### VEND-19 The shared vendors JWT API

**Purpose:** the vendor list over HTTP, the same rules as the pages, with every app's usage app-neutral (issue #360, phase 5e).
**Preconditions:** a JWT for `qa.user@example.com` (`POST /api/auth/login`); vendors `V1` with receipts and a W-9 (a vendor from the Receipts chain with a W-9 from `w9.md`), `V2` unused and unvetted, `V3` unused, and a vendor `V4` of `qa.other@example.com`; the test server of the README. Base `/api/vendors`.

| # | Action | Expected result |
|---|---|---|
| 1 | `GET /api/vendors/` and `GET /api/vendors` (no slash), then `?status=to_vet`, `?status=vetted`, `?q=<an alias>`, `?limit=1&offset=1`, `?status=bogus`. | `{count, limit, offset, results}` by name, each vendor `{id, name, vetted, vetted_at, aliases: [{name, source}], usage: [{app, noun, count}], usage_text, created_at}` (`V1` lists `receipts` **and** `w9`, `usage_text` like `25 receipts and 1 W-9 record`; unused ones `[]`; **no `deletable` in the list**); both paths answer the same; the filters narrow like the page's tabs and search; `V4` is never listed; `bogus` is a 400 `Unknown status: bogus.`. |
| 2 | `GET /api/vendors/<V1>`, a vendor whose **only** W-9 is in the W-9 Trash, a vendor with **only** a 1099 decision, `<V2>`, `<V4>`, `999999`. | 200 with the aliases (not the vendor's own name), the usage and `deletable: false`; 200 `deletable: false` although `usage` is empty or leaves the trashed W-9 out (W-9 Tracker's number excludes its Trash; Receipts' includes its own); `deletable: false` for the decision-only one; `deletable: true` for `<V2>`; **404**; 404. |
| 3 | `PATCH /api/vendors/<V2>` with `{"name": "Renamed Co"}`, then `{"vetted": false}`, then `{"name": "Renamed Co", "vetted": false}`, `{"name": null}`, `{"color": "red"}`. | Renamed **and vetted** (its old name is now an alias; a receipt filed under it shows the new name); un-vetted; stays unvetted; unchanged; 422. |
| 4 | `PATCH` `<V2>` with a name `<V1>` already has (or `ACME LLC` when `ACME` exists). | **409** `{detail, conflicting_vendor_id, conflicting_vendor_name}` naming the other vendor; nothing changed. |
| 5 | `DELETE /api/vendors/<V1>`, then `<V2>`, then `<V4>`. | 400 `<V1> still has receipts and W-9 records. Merge it into another vendor instead of deleting it.` (the nouns of every app that uses it, no counts; also for a vendor with only a 1099 decision or a W-9 in the Trash); 204 and `<V2>` is gone; 404. |
| 6 | `POST /api/vendors/merge` with `{"keep": <V3>, "merge": [<V1>]}`, then with `<V4>` in either place, then `{"keep": <V3>, "merge": []}`. | 200 (with `deletable`) with `<V3>` vetted, carrying `<V1>`'s usage and names (the receipts show `<V3>`'s name, the W-9 and its decisions follow; `/vendors/` agrees); 404 and nothing merged; 400 `Choose at least two vendors to merge.` |
| 7 | `GET /api/vendors/suggest?q=<two letters of a name>`, `?q=a`, no `q`. | At most 10 `{id, name, vetted}`: vetted first, then the most used, then by name; `[]` for under two characters (which spends none of the rate limit, see step 10). |
| 8 | `GET /api/vendors/lookup?name=<the exact name>`, `?name=<name with ", LLC">`, `?name=<a name it is known by>`, `?name=<a one-letter typo of a vetted vendor's long name>`, `?name=Nobody`, `?name=%20`. | `match` `exact`, `alias`, `alias`, `near` and then `{"vendor": null, "match": "none"}` twice; **nothing is created or changed** (`/vendors/` shows the same vendors, `updated_at` unchanged). |
| 9 | `GET /api/vendors/<V1>/activity?year=<this year>`, another year, `?year=1999`, `?year=abc`, and of `<V4>`. | `{vendor_id, year, count, totals: [{currency, amount}], last_date}` with the receipts' totals **per currency** and never added together, as `/receipts/reports/` and the vendor's card say, receipts with no currency in a last entry with `currency` `""`; zeros for a vendor with none; 400; 422; 404. |
| 10 | Every request above without the token, with a made-up one, and as a deactivated account (shell); then, with a valid token, 121 `GET /api/vendors/lookup?name=Acme` within a minute (a loop in the shell), and one `GET /api/vendors/` straight after. | 401 each time; the 121st lookup is a **429** with `Retry-After` (`VENDORS_LOOKUP_USER`, 120 a minute, shared with `suggest`); the list, a vendor and its activity still answer 200 (no rule of their own). |

### VEND-20 The `inv vendors` CLI

**Purpose:** the command line over the same API (issue #360, phase 5e).
**Preconditions:** a shell in the repo root; `VENDORS_PASSWORD='QaE2e-Passw0rd!'` exported; the test server of the README (`API_BASE_URL=http://localhost:8765`); `inv vendors <command> local ...`; the vendors of VEND-19.

| # | Action | Expected result |
|---|---|---|
| 1 | `inv vendors list local` before logging in; `inv vendors login local qa.user@example.com`; then with a third argument. | Exit 1 `Not authenticated on local. Please login first.`; `Successfully authenticated!` and `~/.vendors_token.local` readable by you only; a usage error (exit 2): the password is never an argument. |
| 2 | `inv vendors list local`, `--to-vet`, `--vetted`, `--q <alias>`, `--limit 1`, `--to-vet --vetted`; `inv vendors get --help`. | A table (id, name, `yes`/`to vet`, what is in use: `25 receipts and 1 W-9 record`); a hint `Use --offset N to see more.` when there is more; the last exits 1 before any request; a name with `[bold]` in it is printed as typed; the help says an argument of only digits is always read as the id. |
| 3 | `inv vendors get local <id>`, `get local "<name>"`, `get local "<an alias>"`, `get local nobody`. | The vendor with its other names (and where each came from) and the usage per app; a name is found ignoring case and also by an alias; the last exits 1 `No vendor called "nobody". Use its id (see `list`).`; a name two vendors share exits 1 naming both ids. |
| 4 | `inv vendors rename local <id> "Renamed Co"`, `--not-vetted`, then a name another vendor has. | `Renamed: Renamed Co (id N, vetted, ...)`; the clash exits 1 `Not renamed: you already have a vendor called "..." (id M).` and prints the `vendors merge local M N` command and the rename that gives the merged vendor the new spelling. |
| 5 | `inv vendors vet local <id> "<name>" 999999`, `vet local <id> --unvet`. | One line per vendor; the failing one doesn't stop the rest (exit 1). |
| 6 | `inv vendors merge local <keep> <id> <id2>`, answer `n`, then `y`; again with a wrong id; with only the vendor to keep. | `Keep: ...` and `Merge away: ...` for each (with their usage) before `Merge them? This cannot be undone. [y/N]`; `n` exits 1 `Cancelled; nothing was changed.`; `y` merges (`Merged 2 into ...`); a wrong id exits 1 **before** the question; nothing besides the one to keep exits 1 `Give at least one vendor besides the one to keep.` |
| 7 | `inv vendors delete local <used>`, `delete local <decision-only or W-9-in-the-Trash vendor>`, `delete local <unused>` (answer `n`, then `y`). | The used one exits 1 `<name> still has 3 receipts, so it can't be deleted. Merge it into another vendor with ...` **without asking**; the other exits 1 `<name> is still used by an app (for example a W-9 in the Trash or a 1099 decision), so it can't be deleted. Merge it ...` **also without asking** (the guard, not the shown usage); the unused one asks `Delete the vendor ...? This cannot be undone.`, `n` exits 1, `y` prints `Deleted ...`. |
| 8 | `inv vendors lookup local "Acme, LLC"`, `lookup local Nobody Co`. | `"Acme, LLC" would be filed under ACME (id N, vetted): ...` with the reason (a vendor with that name, the same name ignoring case, punctuation and endings, or a close spelling of a vetted vendor's name); `No vendor matches "Nobody Co".`; nothing is created. |
| 9 | `inv w9 list local --vendor "<a vendor name>"` and `--vendor Nobody`. | The W-9 CLI finds the vendor through `/api/vendors/` (names and the other names it is known by) with its own token; unknown or ambiguous names exit 1 before anything is sent. `inv receipts vendors local` still works, unchanged. |

### VEND-21 Adding and removing the names a vendor is known by

**Purpose:** a vendor can be known by several names (`Ross`, `Ross, Inc`, `Ross Dress For Less`), added and removed by hand on its page, so anything read under one of them is filed under the vendor (issue #381).
**Preconditions:** VEND-08 (a vendor `V` with at least one other name and a receipt); a second vendor `W` (any, with a name no alias of `V` shares), and a third vendor `X` with a name such as `Acme Supply`.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/vendors/<V>/`. | The **Also known as** section lists the other names as chips, each with a remove (x) button named "Remove the name ..."; the **Add name** box has the placeholder "Add a name, such as “Ross, Inc”" and the line "Anything read under one of these names is filed under V from now on. What is already filed doesn't move." |
| 2 | Type `Ross Dress For Less` and press **Add name** (or Enter). | The section is replaced in place (no reload) with the new chip "(set by you)" and the green line `Added "Ross Dress For Less".`; the box is empty again. |
| 3 | Type `ross dress for less, inc.` and **Add name**. | No second chip; the green line `V is already known as "Ross Dress For Less".` |
| 4 | Type `Acme Supply LLC` (the name of `X`, ending differs) and **Add name**. | A red line under the box, `"Acme Supply LLC" already belongs to your vendor Acme Supply.`; the typed text stays in the box; an amber box says "If **Acme Supply** and **V** are the same vendor, merge them." with a button **Merge V into Acme Supply…**; nothing was added. |
| 5 | Click that button. | The merge dialog opens with **Merge into** already set to `Acme Supply`; **Cancel** closes it without merging. (Merging is VEND-05.) |
| 6 | Add the name of one of `X`'s other aliases the same way (or `x` ending in a different case). | The same refusal naming `X`. |
| 7 | Try an empty box (clear the text, press the button), a name of 256 letters, and a name holding only spaces. | `Name: Enter a name.` (the browser may stop the empty one first: remove `required` in the inspector to see it); `The name can be at most 255 characters.`; `Name: Enter a name.`; nothing added. |
| 8 | In Receipts, process (or edit) a receipt whose vendor the AI reads as `Ross Dress For Less` (RCPT-15 / `tests_e2e` fake AI, or use `./manage.py shell` to call `match_vendor(user, "Ross Dress For Less")`). | It is filed under **V**, not under a new vendor. Receipts already filed before step 2 did not move. |
| 9 | Click the x of `Ross Dress For Less`. | The chip goes at once with the green line `Removed "Ross Dress For Less".`; a receipt read under that name afterwards is no longer matched to V (a new unvetted vendor appears). |
| 10 | Reload the page and look for a way to remove V's own name. | None: its own name is never listed. (A hand-made POST to `/vendors/<V>/aliases/<id of V's own alias>/remove/` answers 422 "A vendor's own name can't be removed. Rename the vendor to change it.") |
| 11 | Add names until V has 50 other names (a loop in the shell is fine), then look at the box. | At 50 the box is replaced by "A vendor can have at most 50 other names. Remove one to add another." |
| 12 | Sign in as another user and POST to `/vendors/<V>/aliases/` or `.../aliases/<id>/remove/` (copy the request from the first user's browser). | 404 for both; with an alias id of another user on your own vendor the removal answers 200 and changes nothing. |
| 13 | Turn JavaScript off (or use `curl` with the session and CSRF token) and post the add form. | A redirect back to `/vendors/<V>/` with a flash message `Added "..."` (or the refusal in red). |

### VEND-22 Aliases through the API and the CLI

**Purpose:** the same over HTTP and the command line (issue #381).
**Preconditions:** VEND-19 and VEND-20 (a token; `inv vendors login local ...`); vendors `V` and `X` as in VEND-21.

| # | Action | Expected result |
|---|---|---|
| 1 | `GET /api/vendors/<V>`. | Each alias is `{id, name, source}`; the vendor's own name is not listed. |
| 2 | `POST /api/vendors/<V>/aliases` with `{"name": "Ross Dress For Less"}`, again with `{"name": "ross dress for less, Inc."}`, then `{"name": ""}`, `{"name": "x", "y": 1}`. | 200 with the vendor (the alias listed with `"source": "user"`); 200 and unchanged; 400 `Enter a name.`; 422. |
| 3 | `POST` `{"name": "Acme Supply LLC"}` (a name of `X`). | **409** `{detail: "\"Acme Supply LLC\" already belongs to your vendor Acme Supply.", conflicting_vendor_id: <X>, conflicting_vendor_name: "Acme Supply"}`; nothing added. |
| 4 | `DELETE /api/vendors/<V>/aliases/<alias id>` twice, then with the id of V's own alias (not listed: find it in the database), then with an alias id of `X`. | 204 and the alias is gone; 204 again; 400 `A vendor's own name can't be removed. Rename the vendor to change it.`; **404**. |
| 5 | The same calls for a vendor of another user, and with no token. | 404; 401. |
| 6 | `inv vendors get local <V>`, then `inv vendors alias-add local <V> "Ross, Inc"`, `alias-add local "<V's name>" "Ross Stores"`. | `get` shows each other name with `(source, id N)`; `Known as: V (id N, ...)`; the vendor can be named. |
| 7 | `inv vendors alias-add local <V> "Acme Supply"`. | Exit 1 `Not added: "Acme Supply" already belongs to your vendor "Acme Supply" (id X).` and the line `To combine them, run: vendors merge local X V (keeps vendor X).` |
| 8 | `inv vendors alias-remove local <V> "Ross Stores"` (answer `n`, then `y`), `alias-remove local <V> <alias id> --yes`, `alias-remove local <V> "No such name" --yes`. | `Remove "Ross Stores"? ...` (`n` exits 1 `Cancelled; nothing was changed.`); `Removed "Ross Stores".`; `Removed name <id>.`; the last exits 1 `"V" has no other name called "No such name".` before anything is deleted. |

### VEND-23 "W-9 not needed" on the vendor pages

**Purpose:** a vendor marked "W-9 not needed" (issue #381, W-9 Tracker's mark; the flows on the W-9 side are `w9.md` W9-83) is shown so on the Vendors pages, and follows a merge.
**Preconditions:** VEND-14 (a vendor `M` with a receipt this year and no W-9, so its W-9 cell says **Missing**), VEND-15.

| # | Action | Expected result |
|---|---|---|
| 1 | Open `/vendors/<M>/`. The **W-9 Tracker** card has a button **Mark as W-9 not needed**; click it. | The card refreshes in place: "W-9 not needed for this vendor." with a button **W-9 needed after all**. |
| 2 | Open `/vendors/`. | `M`'s W-9 cell says **Not needed** (gray text, no link) instead of **Missing**; the tab **No W-9** no longer counts `M`; the tab **W-9 not needed** has a badge and lists it. |
| 3 | A marked vendor that already has a W-9 on file. | Its cell still says **On file, ...** (the W-9 wins). |
| 4 | Merge another vendor (with no mark) into `M`, then merge `M` into a vendor with no mark. | After the first `M` is still marked; after the second the kept vendor is marked (the mark of a merged vendor is taken when the kept vendor has none; the kept vendor's own mark wins). |
| 5 | Delete a marked vendor that nothing uses. | Allowed (the mark is a preference, not a use): the delete button is enabled, no "W-9 records" in the refusal. |
| 6 | Click **W-9 needed after all** on a marked vendor's card. | The card reverts to **Mark as W-9 not needed**; the cell is **Missing** again while it has receipts this year. |
