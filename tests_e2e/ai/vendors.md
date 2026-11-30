# Vendors

## Scope

The shared **Vendors** pages (`apps/vendors`, issue #360): `/vendors/` (one row per vendor, one column per app that
uses vendors, tabs, search, the bulk bar and the row menu), a vendor's own page `/vendors/<id>/` (the names it is known by
and a card per app), the dialogs behind them (rename, merge, mark as vetted, delete), the `?from=` back link, and the
account menu's **Vendors** item. Today Receipts is the only app that uses vendors, so its column, its card and its
"No receipts" delete rule are what these cases see; W-9 Tracker adds its own later. Vendors are **not a product**: they
are not in the top menu, on the home page or in Settings > Apps, and cannot be switched off.

VEND-01 to VEND-07 are the Vendors-page cases that were RCPT-30 to RCPT-35 and RCPT-37 in `receipts.md`
(their IDs are not reused there). **They are part of the Receipts chain**: run them at the place `receipts.md` marks, between
RCPT-29 and RCPT-36, because the cases after them build on the vendors and receipts they leave. VEND-08 to VEND-13 follow, on the
data that chain leaves (or on `F` from RCPT-46 on, as each says). The vendor field on a receipt's page (suggestions, rename
dialog, Mark as vetted) stays in `receipts.md` (RCPT-14 to RCPT-18, RCPT-60); the dashboard's vendor filter is RCPT-36.

Out of scope: the JWT API for vendors (`/api/receipts/vendors`, covered by the unit tests) and the CLI; W-9 Tracker's
column, tab and card.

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
| 2 | Read the list (desktop width). | Column headers **Vendor** and **Receipts** (a receipt icon; one column per app that shows one, here only Receipts). Rows sorted by name: **ODP** with a green "Vetted" chip, "Also read as “Office Depot”", receipts **1**, "last 10/09/2026"; **Staples** with "Vetted", receipts **25**, "last 10/09/2026". |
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
| 2 | Read the line under the heading. | "Also known as “Office Depot” (set by you), “ODP” (…)" and so on: every name this vendor is known by **except its own**, each with where it came from in brackets: "read on a receipt", "set by you" or "merged". (The names come from RCPT-17, VEND-05 and VEND-07.) |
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
