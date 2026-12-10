{% comment %} The Privacy Policy (issue #96), Markdown rendered by `apps.core.views.legal`. A single newline is a line break, so every paragraph and list item is one line. Tables are not supported. When this text materially changes, bump `TERMS_VERSION` and `EFFECTIVE_DATE` in `apps/core/legal.py`. Retention periods and cookie names here mirror the code: change them together. {% endcomment %}# Privacy Policy

**Effective date:** {{ effective_date }}

This Privacy Policy explains what personal information ZipTrigo ("**ZipTrigo**", "**we**", "**us**") collects when you use the website and services at `ziptrigo.com` and its subdomains, and the ZipTrigo mobile app (together, the "**Service**"), why we collect it, and the choices you have. The Service includes QR codes, file transfer, receipts, a W-9 tracker, short links, to-do lists, notes and a world clock.

ZipTrigo is operated by **{{ operator_name }}**, an individual based in the {{ operator_country }}. It is not operated by a company. For any privacy question or request, write to {{ contact_email }}.

## 1. Information we collect

### 1.1 Information you give us

- **Account information:** your email address, your name and your password. We store only a one-way hash of your password, never the password itself. We also store the preferences you set, such as your time zone, theme, and date and time format, and the date and version of the Terms of Use you accepted.
- **QR codes:** the content each code encodes (such as a URL or text) and its settings. If you share a QR code with a link, we also keep the link (with the label and expiry you set), and anyone who has the link can see the QR code, what it encodes and download it without signing in. If you email the link to people, we also keep the email addresses you sent it to, and when each was last emailed, with the link, and the email says that you shared the code, with your name and your optional message. The message is also kept with the email's background task for up to 14 days.
- **File transfers:** the files you upload with their names and sizes, the recipient email addresses, the optional message, the expiry and download-limit settings, and an optional download password (stored as a hash). If you send a transfer without an account, we collect the email address you give us so we can confirm it before the transfer is sent.
- **File requests:** if you ask other people for files with a request link, the title, message and settings of the request, an optional password (stored as a hash), and the email addresses of the people you invite. When someone uploads to your request, we store the files and the name they give or, if they are signed in, their account name and email address, and show them to you next to each file. We also store the IP address the upload came from; only our staff can see it, and it is removed after 90 days. If you upload to someone else's request, that person (and our staff, for abuse and support) can see this information.
- **Receipts:** the receipts and invoices you upload or send by email, the details read from them (vendor, amount, date, category and, where present, the last 4 digits of a payment method), and your notes. For receipts sent by email we also keep the sender's address, the subject, and a copy of the message with its attachments removed. Unless you turn it off, a receipt's photo or PDF is **shrunk** to save storage once it has been read (black and white where the text stays legible, with your crop built in): the smaller file then replaces it, and the file as you uploaded it is kept for the period shown in your Receipts settings (normally 30 days; when it is 0 days, it is deleted at once) so you can undo the shrink, then deleted.
- **W-9 Tracker:** the W-9 forms you upload, as files. A W-9 contains the taxpayer identification number (a Social Security or employer identification number) of the person or business that signed it, and we store the file as it is. From what you type in, or what the AI model reads from the form (see section 2), we keep the names on the form, the tax classification, the address, the kind of taxpayer number and **only its last 4 digits** (the whole number is never entered into a field and is kept only inside the file), the signing date and form revision, your notes, whether and when you marked it as sent to accounting, and your 1099 decisions for each vendor and tax year. The W-9 is filed under one of your vendors; its legal and business names are added to the names that vendor is known by, which Receipts then also uses. You can keep a list of **accounting contacts** (a name and an email address each) to send W-9s to. When you **send W-9s to accounting**, we keep that share: its link, your message, the W-9s in it, the email addresses it was emailed to and when, and a **download log** (which of those addresses downloaded what, and when, with the IP address it came from). The email carries a link, not the files; it lists the vendor and legal name of each W-9 (for a sole proprietor, a person's name), your account name and your message, and the address it is sent to is also kept with the email's background task for up to 14 days. Anyone who has the link can see, before proving anything, the name of your account and the number of W-9s in it. To open the files a person must first receive a one-time code at one of those addresses; the code goes only to the addresses the W-9s were sent to, and we send nothing to any other address a visitor types (it is not stored). You can remove a person from a share at any time. A zip of the W-9s in a share (a second copy of them) is built when someone asks for it. You can also receive W-9s **by email**: each account has a private address, and anyone you give it to (a vendor, say) can email you a W-9. For each email sent to it we keep the sender's address as written on the message (and whether it was verified), the envelope sender address (the one the sending mail server reported, which can differ), the subject, when it arrived and what we did with it; each attached PDF or image is stored as a W-9, as if you had uploaded it. **The text of the email and its other attachments are not kept**, and the email itself is deleted from our intake storage once it has been processed. An email we could not process is kept, as received, for up to 30 days so that it can be retried and the problem diagnosed, and then deleted. You can also **ask a vendor for a W-9**: a request is a link you can email to the vendor or copy. We keep the request: the vendor's name as you wrote it, the vendor's email address (if you gave one, also remembered for that vendor so the next request is prefilled), your message, whether and when it was sent, revoked or answered, and the W-9 it produced. The email carries your account name, the vendor's name, your message and the link. Anyone who has the link can see your account name, the vendor's name and your message, and can upload **one** file; the file becomes a W-9 in your W-9 Tracker, **read by the AI model and billed to you exactly as if you had uploaded it yourself** (see section 2). The vendor needs no account and sees nothing else about you. Anyone who has the link can also **report the request**: the report stores the reason, any details, the reporter's IP address (removed after 90 days) and, if given, their email address, and you are not told that a report was made or who made it; our staff can revoke a reported request.
- **Short links:** the destination address, title, tags and settings of each link, and an optional password (stored as a hash).
- **To-do:** your tasks, the projects you put them in (their names and descriptions), descriptions, comments (including earlier versions of a comment you edited), labels, reminders, blockers, saved filters, the files you attach, and a history of the changes made to each task (what changed, when, and through which route: the website, the app, email or an automatic update). For tasks added by email we keep the sender's address and the subject. Unless you turn it off, an image you attach to a task or a comment, or that arrives by email, is **shrunk** to save storage: a smaller WebP picture (at most 2000 pixels on its long side) replaces it, and the camera and location data stored in the photo are not copied into it. The image as you uploaded it is kept for the period shown in your To-do settings (normally 30 days; when it is 0 days, it is deleted at once) so you can download it or undo the shrink, then deleted.
- **Notes:** the title and Markdown content of your notes, their tags, and the earlier versions that edits of a note keep (a limited number per note). If you share a note with a link, we also keep the link (with the label and expiry you set), and anyone who has the link can see the note without signing in. If someone changes a note through an editable link, we keep the earlier versions as for any edit; when that person was signed in, the version records their account, and the note's owner can see which account made it (a visitor who was not signed in appears only as someone using the link). You can add **images** to a note: we store them as files, and anyone who has a share link of the note can see the images it shows. Someone who copies a shared note gets their own copy of those images. When you upload an image to a note, we **remove the data stored inside the file about where, when and with what it was taken** (such as its location, camera details, captions and other embedded text) before we keep it, whether or not it is shrunk; the picture itself is not changed, and an image we cannot clean this way is not accepted. Unless you turn it off, an image is also **shrunk** to save storage once uploaded: a smaller WebP picture (at most 2000 pixels on its long side) replaces it (a HEIC photo is always converted to WebP this way, because browsers cannot show HEIC). The image as it was before it was shrunk, also without that data, is kept for the period shown in your Notes settings (normally 30 days; when it is 0 days, it is deleted at once) so you can download it, then deleted. An image is deleted when you delete it or when its note is deleted for good.
- **World Time:** the tabs you create and the places you add to them (a city or a time zone, and the name you give it). We do not use your device's location: the first row comes from the time zone saved on your account. If you share a time as an event, we keep its title, its start and end, a copy of the places of the tab it was made from (with the names you gave them), and its link; anyone who has the link can see them without signing in.
- **Feedback and reports:** messages you send through the Feedback page, and abuse reports about a transfer, a short link, a shared note, a shared QR code or a W-9 request, which include the reason, any details you write and, optionally, your email address.

### 1.2 Information from Google and Microsoft

If you choose **Sign in with Google**, on the website or in the mobile app, Google shares with us your name, email address, profile picture and a unique Google account identifier, and tells us whether your email address is verified. We store only your name, your email address and the identifier. We use them only to create your account, to sign you in, and to link Google sign-in to an existing ZipTrigo account with the same email address. We do not receive your Google password, and we do not access your Gmail, contacts, files or any other Google data.

If you choose **Sign in with Microsoft**, Microsoft shares with us your name, your email address and identifiers of your Microsoft account and its organization. We use them only for the same purposes. We do not receive your Microsoft password and do not access any other Microsoft data.

### 1.3 Information collected automatically

- **Download records:** we record the IP address and time of each download of a transfer, so the sender can see download activity and we can investigate abuse. We keep the same record when files are downloaded from a file request.
- **Shared notes:** when someone opens a shared note we do not record who they are; the page is not stored by search engines and is not cached. If a shared note is edited through an editable link, we record the time of the edit.
- **Shared QR codes:** when someone opens a shared QR code we do not record who they are; the page is not stored by search engines and is not cached. A scan of the code itself is counted as for any tracked code. Anyone who has the link can report the QR code: the report stores the reason, any details, the reporter's IP address (removed after 90 days) and, if given, their email address, and the owner is not told who reported it.
- **Shared events:** when someone opens a shared World Time event we do not record who they are; the page is not stored by search engines and is not cached. The time in the visitor's own time zone is worked out in their browser.
- **Short link clicks:** when someone follows a short link we record the time, the website they came from (its host name only), their country, their type of device, browser and operating system, and whether the visit looks automated. We do not store the visitor's IP address. We store a keyed, one-way hash of it that changes every day, used only to count unique visitors per day.
- **QR code scans:** for tracked QR codes we count how many times a code was scanned. We do not record who scanned it.
- **Abuse prevention:** we use IP addresses to enforce rate limits and usage caps. For rate limiting we store only a keyed, one-way hash, never the address itself. An abuse report stores the reporter's IP address, which is removed after 90 days.
- **Credit activity:** a record of the credits added to and spent from your account, and of promo codes you redeemed.
- **Notifications:** the notices the Service shows you and, if you turn on notifications on a device, that browser's push subscription (an address at the browser maker's push service, and encryption keys).
- **Sign-in records:** identifiers of the sign-in tokens issued to the mobile app and other API clients, so they can be renewed and revoked. We do not store the tokens themselves.
- **Server logs:** like most websites, our servers keep technical logs (IP address, browser user agent, requested page, time) for security and troubleshooting.

## 2. How we use your information

We use your information to:

- provide the Service: create and secure your account, sign you in, and run each of the features described above;
- send the emails and notifications the Service depends on, such as account confirmation, password reset, transfer notifications to you and your recipients, expiry notices, reminders you set, and receipts for feedback;
- meter usage and keep track of your credit balance;
- prevent and investigate fraud, spam and abuse, including handling abuse reports, taking down content and blocking senders or domains;
- keep the Service secure and working, and fix problems;
- respond to your feedback and requests;
- comply with legal obligations.

We do **not** sell your personal information, we do not use it for advertising, and we do not use your content to train AI models.

### Automated reading of your content

Three features use an AI model to read content for you. **Receipts** sends each receipt or invoice you add to an AI model to read its vendor, amount, date and category; a photo is also sent to find the receipt's edges so it can be cropped to it (auto-crop), and that crop is stored with the receipt (the crop itself does not change the file you uploaded). **W-9 Tracker** sends each W-9 you upload (its pages as images and its text) to an AI model to read the names, tax classification, address, the kind of taxpayer number, the last 4 digits of that number, the signing date and the form revision; the form itself contains the whole taxpayer number and is sent as it is, so the model sees it, but we ask for only the last 4 digits, we keep only those, and we do not keep the model's reply, only the fields that pass our checks. **To-do** sends the title of a task (or the subject of an emailed task) to an AI model to find a date in it. The model is run by third-party AI providers, reached through a model-routing service; see section 4. Do not add documents to Receipts or W-9 Tracker that you do not want processed this way.

### Legal bases (EEA and UK users)

We process your information to perform our contract with you (providing the Service you signed up for), for our legitimate interests (security, preventing abuse, statistics for link owners, improving the Service), to comply with legal obligations and, where we ask for it, on the basis of your consent.

## 3. Google user data

ZipTrigo's use of information received from Google APIs adheres to the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including the Limited Use requirements. We use the data described in section 1.2 only to provide sign-in and account features. We do not transfer it to others except as needed to provide the Service, to comply with the law, or as part of a transfer of the Service to a new operator. We do not use it for advertising or to train AI models, and no human reads it except with your permission, for security purposes, or to comply with the law.

## 4. How we share information

We share personal information only:

- **With the people you choose:** the recipients of a transfer receive an email with your name or email address, your message and a download link. Anyone who has the address of a short link, a tracked QR code, a transfer, a file request, a shared note, a shared QR code or a shared World Time event can open it (the link to W-9s sent to accounting opens only for the people it was emailed to, after a code sent to their address; the link to a W-9 request lets its holder upload one W-9 to you, and see only your account name, the vendor's name and your message); a file request's owner chooses who may upload to it (anyone with the link, anyone signed in, or only the people invited).
- **With service providers** that process data for us:
    - Amazon Web Services (file storage, and sending and receiving email);
    - a server hosting provider in the United States;
    - Cloudflare (network security, content delivery, and the check that a sign-up is made by a person);
    - AI model providers, reached through a model-routing service (reading receipts, W-9s and task titles, as described in section 2);
    - Google Safe Browsing (the destination addresses of short links are sent to Google to check them against lists of unsafe sites);
    - Google and Microsoft (sign-in, if you choose it);
    - the push services of browser makers such as Google, Mozilla, Apple and Microsoft (delivering notifications to a device where you turned them on; the content is encrypted for your browser).
- **When required by law,** or to protect the rights, safety and property of our users, the public or ZipTrigo, including responding to valid legal requests and abuse reports.
- **If the Service changes hands,** for example if it is transferred to a company formed to operate it, or as part of a merger or acquisition, subject to this Policy.

## 5. How long we keep information

- **Account information:** for as long as your account exists.
- **Transferred files:** deleted when the transfer ends, whether it expires, reaches its download limit, or is disabled or deleted by you, or by us after an abuse takedown. If a transfer is suspended because the account ran out of credits, its files are deleted after the grace period shown in the Service (7 days) unless credits are added. Unfinished uploads are deleted after about 24 hours.
- **Transfer records:** the record of a transfer (file names, sizes, recipients, download history) is kept with your account after its files are deleted, so you can see your history. IP addresses are removed from download records, and from the uploads to a file request, after 90 days.
- **W-9s:** kept until you delete them. A W-9 in the Trash is deleted for good after the period shown in the Service (30 days unless stated otherwise), and its file with it. Your 1099 decisions are kept until you delete the vendor they are about. Storage of your W-9 files is billed like the other files you store. A W-9 share stops working when it expires (14 days after you send it, unless stated otherwise) or you revoke it; its zip is then deleted, and the share, its recipients and its download log are deleted about 90 days after it expired. The IP address in the download log is removed after 90 days. A request for a W-9 stops working when it expires (30 days after you make it, unless stated otherwise) or you revoke it; one that never received a W-9 is deleted about 90 days after that, and one that did is kept with its link to the W-9 until that W-9 is deleted for good (it is then deleted at once if it was answered more than 90 days ago, and otherwise when it reaches that age). A request is kept after its vendor is deleted, with the vendor's name as you wrote it.
- **Receipts, to-do items and notes:** kept until you delete them. When a receipt's file, an image attached to a task or an image in a note has been shrunk, the file as you uploaded it is kept for the period shown in your Receipts, To-do or Notes settings (normally 30 days; when it is 0 days, it is deleted at once) and then deleted. Items in the Trash are deleted for good after the period shown in the Service (30 days unless stated otherwise). Emails sent to your Receipts, To-do or W-9 Tracker address are deleted from our intake storage once processed (a W-9 Tracker email we could not process is kept for up to 30 days, then deleted). The sender, envelope sender, subject and time of the emails sent to your W-9 address are kept in the list on your W-9 Tracker settings page until you delete your account.
- **Receipts, To-do and W-9 downloads:** if you use Download files in Receipts, To-do or W-9 Tracker, the zip files made from your receipts, from the files attached to your tasks, or from your W-9s (which contain the taxpayer identification numbers written on them, with two CSV files of your W-9s and 1099 decisions that hold only the last 4 digits of each number), are a second copy of them, kept for the period shown in the Service (30 days unless stated otherwise) or until you delete them, and then deleted. The list you download as a CSV is made when you ask and is not kept.
- **World Time:** tabs and places are kept until you delete them. A shared event is kept until you delete it, and is deleted automatically some time after it ends (30 days unless stated otherwise); its link then stops working.
- **Short links:** kept until you delete them. The address of a deleted link is retired and never reused. Individual click records are deleted after about 90 days; daily totals without any visitor identifier are kept with the link.
- **Notifications:** deleted after 90 days.
- **Email confirmation codes:** deleted after about 30 days.
- **Credit history, feedback and abuse reports:** kept as long as needed for their purpose and to handle abuse. The IP address an abuse report of a short link, a shared note, a shared QR code or a W-9 request was sent from is removed after 90 days.
- **Server logs:** kept for a limited time.

When an account is deleted, we delete its personal information and content, except what we must keep for legal reasons or to handle abuse. One thing is kept on purpose: a keyed, one-way fingerprint of each email address that was confirmed on the Service. It contains no readable address and is used only to grant the free welcome credits once per address.

## 6. Cookies and browser storage

We use only the cookies the Service needs to work:

- `sessionid` keeps you signed in. It lasts until you sign out, or 2 weeks.
- `csrftoken` protects forms against cross-site request forgery. It lasts 1 year.
- `ft_anon_id` enforces the daily limits for transfers sent without an account. It lasts about 2 years.

We also keep a few values in your browser's own storage, such as whether notifications are on for this device. We do not use advertising or third-party tracking cookies, and we do not run third-party analytics. Cloudflare may set strictly necessary security cookies.

## 7. Security

We protect your information with encryption in transit (HTTPS), hashed passwords, private file storage reachable only through short-lived signed links, and access controls on our systems. No method of transmission or storage is completely secure. We will notify you of a breach as required by law.

## 8. Your rights and choices

Depending on where you live, you may have the right to access, correct, delete or export your personal information, to object to or restrict certain processing, and to withdraw consent at any time. You can:

- update your name, time zone and preferences on the **Account** page;
- delete your transfers, receipts, W-9s, short links, tasks, notes, world clock tabs and files in the Service at any time;
- request a copy of your data, or the deletion of your account and its data, by writing to {{ contact_email }} from the email address of your account. We act on a deletion request within 30 days.

If you are in the EEA or the UK, you can also lodge a complaint with your local data protection authority.

## 9. Children

The Service is not directed to children. You must be at least **16 years old** to create an account. If you believe a child has given us personal information, contact us and we will delete it.

## 10. Where information is processed

We store and process information in the **United States**. If you use the Service from another country, your information will be transferred there, where data protection laws may differ from those of your country.

## 11. Changes to this Policy

We may update this Policy from time to time. If we make material changes, we will update the effective date above and ask you to review and accept the updated documents the next time you sign in.

## 12. Contact

{{ operator_name }}, {{ operator_country }}
Email: {{ contact_email }}
