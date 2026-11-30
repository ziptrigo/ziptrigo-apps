"""Constants for accounting contacts and the links that send W-9s to accounting (issue #360,
phase 4). In their own module so the models and the services can both import them."""

from datetime import timedelta

#: A contact's name and email (the email column is the usual 254).
CONTACT_NAME_MAX = 100
CONTACT_EMAIL_MAX = 254
#: Accounting contacts one user can keep.
MAX_CONTACTS_PER_USER = 20

#: W-9s one share holds, and people one share is emailed to.
MAX_FORMS_PER_SHARE = 200
MAX_RECIPIENTS_PER_SHARE = 20
#: The owner's message, after cleaning.
SHARE_MESSAGE_MAX = 2000
#: How long before the same person can be emailed the same link again.
RESEND_COOLDOWN = timedelta(minutes=10)
#: The text kept on a W-9 that was shared: `W9Form.sent_note` holds 255 characters.
SENT_NOTE_MAX = 255

#: How long a recipient's verified session lasts, at most (the share's own expiry may come first).
VERIFIED_SESSION_MAX = timedelta(hours=12)
#: How long a code emailed to a recipient is valid.
CODE_VALIDITY = timedelta(minutes=30)
#: Shares one session remembers a verification for.
MAX_VERIFIED_SHARES = 20

#: An expired share is deleted (its download log with it) this long after it expired.
SHARE_RETENTION_AFTER_EXPIRY = timedelta(days=90)

#: How long the presigned URL of a file or zip a recipient downloads works (seconds). The redirect
#: to it is followed at once, so two minutes is plenty; a short life keeps one that was issued
#: before a revoke or a trash (and sits in a browser's history) from working for long.
SHARE_DOWNLOAD_URL_SECONDS = 120

#: An image referenced from an email's HTML by `cid:` with both sides under this many pixels is a
#: logo or a signature, not a W-9 (the email intake skips it). Receipts' and To-do's 150.
INLINE_IMAGE_MIN_PX = 150

# -- Requesting a W-9 from a vendor (issue #360, phase 5b) --

#: The owner's message to the vendor, after cleaning; and what the request calls the vendor.
REQUEST_MESSAGE_MAX = 2000
REQUEST_VENDOR_NAME_MAX = 200
#: Requests one user can have open at once (not revoked, not fulfilled, not expired).
MAX_OPEN_REQUESTS = 100
#: A request revoked or expired this long ago (and never fulfilled) is deleted.
REQUEST_RETENTION_AFTER_END = timedelta(days=90)
#: Where a vendor gets a blank W-9 (the IRS's own form), linked from the page and the email.
IRS_W9_URL = 'https://www.irs.gov/pub/irs-pdf/fw9.pdf'
#: Uploads one request link can start in all (a start that replaces an unfinished upload counts):
#: past it the link is "used too many times" and the owner makes a new one. Each start takes one of
#: the owner's daily slots, so this bounds what one link, from any number of addresses, can use up.
MAX_STARTS_PER_REQUEST = 5
#: The details of a report about a request, and how long before the same address may report the
#: same request again (a double click, a reload).
MAX_REPORT_DETAILS_LENGTH = 2000
REPORT_DEDUPE_WINDOW = timedelta(minutes=10)
