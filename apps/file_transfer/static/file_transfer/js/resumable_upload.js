/**
 * Resumable multipart-upload driver for the file_transfer send pages (spec section 2: direct-to-S3
 * multipart uploads with per-part SHA-256 checksums; issue #55 phase 3: resumable after a page
 * reload). Shared by the logged-in send page (`send.html`) and the anonymous one
 * (`anon_send.html`): both render an identical file-list/submit-button shape and talk to the same
 * JSON endpoint shape (`apps.file_transfer.views.uploads` / `views.anonymous`), just under a
 * different URL prefix -- see each template's own `<script>` block for how it wires this up.
 *
 * How resuming works: the server already knows a draft's files (`TransferFile` rows) across a
 * reload -- what it can't do on its own is get the *bytes* back, since browsers never let a page
 * reopen a `File` a user picked in an earlier load. So each template renders the draft's existing
 * files into the page (`existingFiles`, `{id, name, size, uploaded, client_last_modified}`) for
 * `handleFileSelection` to match a re-selected file against by name + size (+ `lastModified` when
 * the row has one) -- a match resumes that row (asking the server which parts of its multipart
 * upload S3 already has, via `.../resume/`, then PUTting only the rest) instead of adding a
 * duplicate new file. A row that failed or was interrupted in this page load matches the same way.
 *
 * At most `MAX_PARALLEL` files upload at once; the rest are listed as "Waiting" and are not on the
 * server until their turn. A 429 is waited out (`Retry-After`, at most `MAX_RATE_LIMIT_RETRIES`
 * times a request); a file that still fails keeps its `File` in memory, so its row's "Retry" takes
 * it up again where it stopped.
 *
 * Sending: only finished files are sent, so the form's submit asks first while any file is waiting,
 * uploading, failed or paused. It also waits for removals still on their way, and isn't sent if one
 * of them fails.
 *
 * File requests (issue #306, `request_upload.html`) use the same driver against
 * `/t/<slug>/upload/...` with these optional `options`: `formId` (the form whose submit is held
 * back for `confirmSubmit`, default `send-form`), `confirmSubmit(unfinishedCount)` (a promise of
 * whether to go on; replaces the "left out" prompt), `confirmRemove(name)` (a promise of
 * whether to remove a file) and `extraAddBody()` (fields added to the add-file JSON body, such as
 * the uploader's typed name). `submitBtn` may be null (nothing to enable).
 *
 * Renaming: with `canRename` (the two send pages, not a file request), a finished row has a Rename
 * button that turns its name into a box holding the name *without* the extension (which is kept,
 * shown beside the box: `apps.core.services.filenames`), saved with `.../files/<id>/rename/`. The
 * box has no `name` and Enter is caught, so it is never sent with the send form it sits in. A paused
 * upload can't be renamed: resuming matches the re-picked file by name and size.
 *
 * Photo albums (issue #491, `send.html`): `onChange(files)` hears every change to the list
 * (`[{id, name, size, uploaded, active, isPhoto}]`; `active` is waiting or uploading, `isPhoto`
 * what the server read from the file's bytes), `beforeSubmit()` is a promise of whether the send
 * form may go, `onWaiting(true|false)` marks the time the form is held back, and the returned
 * `removeFiles(ids)` removes files as their bin buttons do.
 */
function getCookie(name) {
    const value = `; ${document.cookie}`;
    const parts = value.split(`; ${name}=`);
    if (parts.length === 2) return parts.pop().split(';').shift();
}

// How many parts' presigned PUT URLs to request at once, rather than every part of the whole file
// up front: a presigned URL is only valid for `PUT_URL_EXPIRES_SECONDS` (1h,
// `services.storage.PUT_URL_EXPIRES_SECONDS`), so on a slow connection a large file's later parts
// could easily still be waiting when their URL expires if every URL were requested at time zero.
const PART_URL_BATCH_SIZE = 8;
// Files uploading at once, and how often one request that is rate limited is tried again. Each
// wait is what the server asks for, up to a minute (the upload limits' window).
const MAX_PARALLEL = 3;
const MAX_RATE_LIMIT_RETRIES = 3;
const MAX_RATE_LIMIT_WAIT_S = 60;

function initFileTransferUpload(options) {
    const base = options.base;
    const fileListEl = options.fileListEl;
    const submitBtn = options.submitBtn;
    const csrftoken = options.csrftoken;
    const onFirstFileAdded = options.onFirstFileAdded;
    // key -> { key, serverId, name, size, uploaded, isPhoto, progress, clientLastModified, file,
    // retained, queued, running, waiting, resumable, error, action, renaming, removed, abort }.
    // `key` names the row; `serverId` is the file's id on the server, null until it is added.
    // `file` is the `File` chosen in this page load. `retained`: a pasted image (issue #313), which
    // has no file on disk to choose again, so its paused row offers "Retry".
    const files = new Map();
    const queue = [];
    let running = 0;
    let newCount = 0;
    // Removals on their way to the server, and how many have failed.
    const removals = new Set();
    let removalFailures = 0;
    // The send form's request has gone: the draft is no longer there to remove files from.
    let sent = false;

    function changed() {
        if (typeof options.onChange !== 'function') return;
        options.onChange(Array.from(files.values(), function (f) {
            return {
                id: f.serverId || f.key, name: f.name, size: f.size, uploaded: f.uploaded,
                active: f.queued || f.running, isPhoto: !!f.isPhoto,
            };
        }));
    }

    function unfinishedCount() {
        return Array.from(files.values()).filter(function (f) { return !f.uploaded; }).length;
    }

    // The hint under Send (`options.hintEl`) explains why it is disabled, so it goes with it.
    function updateSubmitState() {
        const anyUploaded = Array.from(files.values()).some(function (f) { return f.uploaded; });
        if (submitBtn) submitBtn.disabled = !anyUploaded;
        if (options.hintEl) options.hintEl.hidden = anyUploaded;
    }

    // Base64-encode a SHA-256 digest of `blob`, for the S3 per-part integrity check (spec section
    // 11): the multipart upload was created with `ChecksumAlgorithm='SHA256'`
    // (`services.storage.S3Storage.create_multipart_upload`), so S3 requires every part to carry
    // its own checksum. Computed here, client-side, *before* asking Django for that part's
    // presigned URL -- the checksum has to be known before the URL is signed, since it becomes
    // part of the signature (`ChecksumSHA256` in `services.uploads.presign_parts`).
    async function sha256Base64(blob) {
        const buffer = await blob.arrayBuffer();
        const digest = await crypto.subtle.digest('SHA-256', buffer);
        let binary = '';
        new Uint8Array(digest).forEach(function (byte) { binary += String.fromCharCode(byte); });
        return btoa(binary);
    }

    // The same as Django's `filesizeformat`, which the download page uses: bytes below 1 KB, then
    // KB, MB and GB with one decimal (binary units).
    function formatSize(bytes) {
        const KB = 1024;
        const MB = KB * 1024;
        const GB = MB * 1024;
        if (bytes >= GB) return (bytes / GB).toFixed(1) + ' GB';
        if (bytes >= MB) return (bytes / MB).toFixed(1) + ' MB';
        if (bytes >= KB) return (bytes / KB).toFixed(1) + ' KB';
        return bytes + (bytes === 1 ? ' byte' : ' bytes');
    }

    // A network error (connection dropped, offline) makes `fetch` reject rather than answer, so
    // without this the row stayed at its last percentage with no message. The row becomes paused:
    // selecting the same file again resumes it from the parts S3 already has.
    function interrupted(entry) {
        entry.resumable = true;
        fail(
            entry,
            entry.retained
                ? 'Upload interrupted by a network error.'
                : 'Upload interrupted by a network error. Select the same file again to resume.',
            entry.retained ? 'retry' : 'choose'
        );
    }

    // A problem with one file is shown on its own row (a `role="alert"` line, so it is announced
    // without a blocking dialog, like the Receipts upload page's rows), with a button: `retry`
    // takes the file up again with the `File` in memory, `choose` opens the file picker.
    function fail(entry, message, action) {
        entry.error = message;
        entry.action = action || 'retry';
        renderRow(entry);
    }

    // Errors with no row to show them on (the file could not even be added) go in one live
    // region above the list, created on first use so the two pages' templates need nothing.
    function showPageError(message) {
        let region = document.getElementById('upload-error');
        if (!region) {
            region = document.createElement('p');
            region.id = 'upload-error';
            region.setAttribute('role', 'alert');
            region.className = 'mt-3 text-sm text-red-600 dark:text-red-400';
            fileListEl.parentNode.insertBefore(region, fileListEl);
        }
        region.textContent = message;
    }

    function renderRow(entry) {
        if (entry.removed) return;
        changed();
        let li = document.getElementById('file-row-' + entry.key);
        if (!li) {
            li = document.createElement('li');
            li.id = 'file-row-' + entry.key;
            li.className = 'flex flex-wrap items-center justify-between text-sm gap-2';
            fileListEl.appendChild(li);
        }
        // Built with DOM APIs (not `innerHTML`) so a file name is never parsed as markup -- it
        // comes straight from the browser's own File objects, but a folder upload can carry names
        // the user didn't type themselves.
        li.textContent = '';
        const pct = entry.progress || 0;
        li.title = entry.resumable && !entry.uploaded
            ? 'Select the same file again to resume uploading it.'
            : '';

        if (entry.renaming) {
            renderRenameRow(li, entry);
            return;
        }

        const nameSpan = document.createElement('span');
        nameSpan.className = 'truncate flex-1';
        nameSpan.textContent = entry.name + ' (' + formatSize(entry.size) + ')';

        const barOuter = document.createElement('span');
        barOuter.className = 'w-32 bg-gray-200 dark:bg-gray-700 rounded-full h-2 overflow-hidden';
        const barInner = document.createElement('span');
        barInner.className = 'block h-2 bg-brand-primary';
        barInner.style.width = pct + '%';
        barOuter.appendChild(barInner);

        const statusSpan = document.createElement('span');
        statusSpan.className = 'w-20 text-right';
        if (entry.uploaded) {
            statusSpan.innerHTML = '<i class="fa-solid fa-check text-green-600" title="Done"></i>';
        } else {
            statusSpan.textContent = entry.queued || entry.waiting ? 'Waiting'
                : entry.resumable ? 'Paused' : (entry.error ? 'Failed' : pct + '%');
        }

        const removeBtn = document.createElement('button');
        removeBtn.type = 'button';
        removeBtn.setAttribute('data-remove', entry.key);
        removeBtn.className = 'text-red-500 hover:text-red-600';
        removeBtn.title = 'Remove';
        removeBtn.setAttribute('aria-label', 'Remove ' + entry.name);
        removeBtn.innerHTML = '<i class="fa-solid fa-trash-can"></i>';

        li.append(nameSpan, barOuter, statusSpan);
        if (options.canRename && entry.uploaded) {
            const renameBtn = document.createElement('button');
            renameBtn.type = 'button';
            renameBtn.setAttribute('data-rename', entry.key);
            renameBtn.className = 'text-gray-500 hover:text-gray-700 dark:text-gray-400 dark:hover:text-gray-200';
            renameBtn.title = 'Rename';
            renameBtn.setAttribute('aria-label', 'Rename ' + entry.name);
            renameBtn.innerHTML = '<i class="fa-solid fa-pen" aria-hidden="true"></i>';
            li.appendChild(renameBtn);
        }
        li.appendChild(removeBtn);

        if (entry.error && !entry.uploaded) {
            const message = document.createElement('p');
            message.setAttribute('role', 'alert');
            message.setAttribute('data-row-error', '');
            message.className = 'basis-full text-xs text-red-600 dark:text-red-400';
            message.append(entry.error + ' ');
            const pick = document.createElement('button');
            pick.type = 'button';
            pick.className = 'underline font-medium';
            pick.textContent = entry.action === 'retry' ? 'Retry' : 'Choose the file';
            pick.addEventListener('click', function () {
                if (entry.action === 'retry') {
                    enqueue(entry);
                    return;
                }
                const input = document.getElementById('file-input');
                if (input) input.click();
            });
            message.appendChild(pick);
            li.appendChild(message);
        }
    }

    // `apps.core.services.filenames.split_extension`: a final `.` and 1 to 10 letters or digits,
    // after at least one other character.
    function splitExtension(name) {
        const match = /\.[A-Za-z0-9]{1,10}$/.exec(name);
        if (!match || match.index === 0) return [name, ''];
        return [name.slice(0, match.index), match[0]];
    }

    // The row while it is being renamed: a box with the name (no extension), the extension, Save
    // and Cancel. Not a <form>: the row sits inside the send form.
    function renderRenameRow(li, entry) {
        const parts = splitExtension(entry.name);
        const box = document.createElement('input');
        box.type = 'text';
        box.value = parts[0];
        box.maxLength = 255;
        box.autocomplete = 'off';
        box.setAttribute('aria-label', 'New name for ' + entry.name);
        box.className = 'min-w-0 flex-1 rounded-md border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-2 py-1 text-sm';
        const wrap = document.createElement('span');
        wrap.className = 'flex min-w-0 flex-1 items-center gap-1';
        wrap.appendChild(box);
        if (parts[1]) {
            const ext = document.createElement('span');
            ext.className = 'text-gray-500 dark:text-gray-400 whitespace-nowrap';
            ext.textContent = parts[1];
            wrap.appendChild(ext);
        }
        const save = document.createElement('button');
        save.type = 'button';
        save.className = 'text-sage-600 dark:text-sage-300 hover:underline font-medium';
        save.textContent = 'Save';
        const cancel = document.createElement('button');
        cancel.type = 'button';
        cancel.className = 'text-gray-500 dark:text-gray-400 hover:underline';
        cancel.textContent = 'Cancel';

        function close() {
            entry.renaming = false;
            renderRow(entry);
            const again = li.querySelector('button[data-rename]');
            if (again) again.focus();
        }
        async function submit() {
            save.disabled = true;
            const response = await fetch(base + '/files/' + entry.serverId + '/rename/', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrftoken },
                body: JSON.stringify({ name: box.value }),
            }).catch(function () { return null; });
            // A session that ended is answered by the login page (a redirect followed to an HTML 200),
            // which must not read as a success.
            const signedOut = !!response && (response.redirected || (response.ok
                && (response.headers.get('Content-Type') || '').indexOf('application/json') === -1));
            const data = response && !signedOut ? await response.json().catch(function () { return {}; }) : {};
            if (signedOut) {
                save.disabled = false;
                error.textContent = 'Your session has ended. Sign in again to rename the file.';
                error.hidden = false;
                return;
            }
            if (response && response.ok) {
                entry.name = data.name || entry.name;
                close();
                return;
            }
            save.disabled = false;
            error.textContent = (data && data.error)
                || (response && response.status === 429 ? 'Too many requests. Try again in a moment.' : 'Could not rename the file. Try again.');
            error.hidden = false;
            box.focus();
        }
        box.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); submit(); }
            if (e.key === 'Escape') { e.preventDefault(); close(); }
        });
        save.addEventListener('click', submit);
        cancel.addEventListener('click', close);

        const error = document.createElement('p');
        error.setAttribute('role', 'alert');
        error.className = 'basis-full text-xs text-red-600 dark:text-red-400';
        error.hidden = true;

        li.append(wrap, save, cancel, error);
        box.focus();
        box.select();
    }

    // A row this file can take up again: paused (from an earlier load or a dropped connection) or
    // failed. One already waiting or uploading is not, so two files of one name stay two.
    function findResumeMatch(file) {
        return Array.from(files.values()).find(function (f) {
            return !f.uploaded && !f.queued && !f.running && (f.resumable || f.error)
                && f.name === file.name && f.size === file.size
                && (f.clientLastModified == null || f.clientLastModified === file.lastModified);
        });
    }

    function enqueue(entry) {
        entry.queued = true;
        entry.resumable = false;
        entry.error = '';
        entry.abort = new AbortController();
        queue.push(entry);
        renderRow(entry);
        pump();
    }

    function pump() {
        while (running < MAX_PARALLEL && queue.length) {
            const entry = queue.shift();
            if (entry.removed) continue;
            entry.queued = false;
            entry.running = true;
            running += 1;
            run(entry).finally(function () {
                running -= 1;
                entry.running = false;
                renderRow(entry);
                pump();
            });
        }
    }

    // Ends early, quietly, once the file has been removed.
    async function run(entry) {
        renderRow(entry);
        try {
            if (entry.serverId) await resumeUpload(entry);
            else await addAndUpload(entry);
        } catch (error) {
            if (entry.removed) return;
            if (entry.serverId) {
                interrupted(entry);
                return;
            }
            // `fetch` rejects with a TypeError when the network fails; anything else (the file
            // couldn't be read or hashed) gets a neutral message.
            const why = error instanceof TypeError ? 'network error' : 'something went wrong';
            fail(entry, 'Could not add ' + entry.name + ' (' + why + ').');
        }
    }

    // Rejects as soon as the file is removed, which frees its place in the queue.
    function sleep(ms, signal) {
        return new Promise(function (resolve, reject) {
            if (signal.aborted) {
                reject(new DOMException('Removed', 'AbortError'));
                return;
            }
            const timer = setTimeout(resolve, ms);
            signal.addEventListener('abort', function () {
                clearTimeout(timer);
                reject(new DOMException('Removed', 'AbortError'));
            }, { once: true });
        });
    }

    // A POST for one file, waiting out a 429 a few times before handing it back. The request
    // itself is never aborted: an add whose answer was dropped would leave a file nobody knows.
    async function post(entry, url, body) {
        for (let attempt = 0; ; attempt++) {
            const response = await fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrftoken },
                body: body === undefined ? undefined : JSON.stringify(body),
            });
            // A session that ended is answered by the login page, a success that isn't JSON.
            if (response.redirected) {
                return new Response(JSON.stringify({
                    error: 'your session has ended. Sign in again, then reload this page.',
                }), { status: 401 });
            }
            if (response.status !== 429 || attempt >= MAX_RATE_LIMIT_RETRIES) return response;
            const asked = parseInt(response.headers.get('Retry-After'), 10) || 5;
            entry.waiting = true;
            renderRow(entry);
            try {
                await sleep(Math.min(asked, MAX_RATE_LIMIT_WAIT_S) * 1000, entry.abort.signal);
            } finally {
                entry.waiting = false;
            }
            renderRow(entry);
        }
    }

    // Why a request was refused, for a row's message.
    async function refusal(response) {
        if (response.status === 429) return 'Too many uploads at once. Try again in a minute.';
        const data = await response.json().catch(function () { return {}; });
        return data.error || response.status;
    }

    async function addAndUpload(entry) {
        const response = await post(entry, base + '/files/', Object.assign({
            name: entry.name,
            size: entry.size,
            client_last_modified: entry.clientLastModified,
        }, typeof options.extraAddBody === 'function' ? options.extraAddBody() : {}));
        if (!response.ok) {
            const why = await refusal(response);
            if (entry.removed) return;
            if ([401, 429].includes(response.status) || response.status >= 500) {
                fail(entry, 'Could not add ' + entry.name + ': ' + why);
                return;
            }
            // Refused for what it is (a limit, say): trying again would not help.
            drop(entry);
            showPageError('Could not add ' + entry.name + ': ' + why);
            return;
        }
        const added = await response.json();
        if (entry.removed) {
            // Removed while it was being added.
            await post(entry, base + '/files/' + added.file_id + '/remove/').catch(function () {});
            return;
        }
        entry.serverId = added.file_id;
        renderRow(entry);
        if (typeof onFirstFileAdded === 'function') onFirstFileAdded();
        await sendParts(entry, added.part_size_bytes, added.part_count, new Map());
    }

    async function resumeUpload(entry) {
        const response = await post(entry, base + '/files/' + entry.serverId + '/resume/');
        if (entry.removed) return;
        if (!response.ok) {
            fail(entry, 'Could not resume ' + entry.name + ': ' + (await refusal(response)));
            return;
        }
        const data = await response.json();
        if (data.uploaded) {
            // It had finished: only the answer to its completion was lost.
            finished(entry, data.is_photo);
            return;
        }
        // Empty when the upload had expired and the server restarted it from scratch
        // (`data.restarted`) -- handled the same way as a resume with nothing done yet. Each
        // already-uploaded part's checksum (`checksum_sha256`) must be carried through to the
        // eventual `.../complete/` call: S3 requires it for every part once the upload was created
        // with a checksum algorithm, including ones this resume isn't re-uploading (issue #55
        // phase 3 review).
        const alreadyUploaded = new Map();
        data.uploaded_parts.forEach(function (part) {
            alreadyUploaded.set(part.part_number, { etag: part.etag, checksum: part.checksum_sha256 });
        });
        await sendParts(entry, data.part_size_bytes, data.part_count, alreadyUploaded);
    }

    // Shared by a from-scratch upload and a resumed one: PUTs every part not already in
    // `alreadyUploaded` (part number -> {etag, checksum}), in order, then completes the file.
    // Presigned URLs are asked for (and used) a batch at a time -- see `PART_URL_BATCH_SIZE`.
    async function sendParts(entry, partSize, partCount, alreadyUploaded) {
        const url = base + '/files/' + entry.serverId;
        const finalParts = new Array(partCount);
        const blobs = [];
        const requestParts = [];
        let completedCount = alreadyUploaded.size;
        entry.progress = Math.round((completedCount / partCount) * 100);
        renderRow(entry);
        // Slice and hash every missing part first (`Blob.slice` is a cheap view, it copies
        // nothing), so each request for a URL can carry that part's checksum.
        for (let i = 0; i < partCount; i++) {
            const partNumber = i + 1;
            const done = alreadyUploaded.get(partNumber);
            if (done) {
                finalParts[i] = { PartNumber: partNumber, ETag: done.etag, ChecksumSHA256: done.checksum };
                continue;
            }
            const blob = entry.file.slice(i * partSize, Math.min((i + 1) * partSize, entry.size));
            blobs[i] = blob;
            requestParts.push({ part_number: partNumber, checksum_sha256: await sha256Base64(blob) });
        }

        for (let start = 0; start < requestParts.length; start += PART_URL_BATCH_SIZE) {
            const batch = requestParts.slice(start, start + PART_URL_BATCH_SIZE);
            if (entry.removed) return;
            const urlsResp = await post(entry, url + '/parts/', { parts: batch });
            if (entry.removed) return;
            if (!urlsResp.ok) {
                fail(entry, 'Could not upload ' + entry.name + ': ' + (await refusal(urlsResp)));
                return;
            }
            const urlsData = await urlsResp.json();

            for (const requestPart of batch) {
                const partNumber = requestPart.part_number;
                const putResp = await fetch(urlsData.urls[String(partNumber)], {
                    method: 'PUT',
                    headers: { 'x-amz-checksum-sha256': requestPart.checksum_sha256 },
                    body: blobs[partNumber - 1],
                    signal: entry.abort.signal,
                });
                if (!putResp.ok) {
                    fail(entry, 'Uploading part ' + partNumber + ' of ' + entry.name + ' failed: '
                        + putResp.status);
                    return;
                }
                finalParts[partNumber - 1] = {
                    PartNumber: partNumber,
                    ETag: putResp.headers.get('ETag'),
                    ChecksumSHA256: requestPart.checksum_sha256,
                };
                completedCount += 1;
                entry.progress = Math.round((completedCount / partCount) * 100);
                renderRow(entry);
            }
        }

        if (entry.removed) return;
        const completeResp = await post(entry, url + '/complete/', { parts: finalParts });
        if (entry.removed) return;
        if (!completeResp.ok) {
            fail(entry, 'Upload of ' + entry.name + ' failed: ' + (await refusal(completeResp)));
            return;
        }
        const done = await completeResp.json().catch(function () { return {}; });
        finished(entry, done.is_photo);
    }

    function finished(entry, isPhoto) {
        entry.isPhoto = !!isPhoto;
        entry.uploaded = true;
        entry.error = '';
        entry.progress = 100;
        renderRow(entry);
        updateSubmitState();
    }

    // `opts.retain`: a pasted image, whose paused row offers "Retry".
    function handleFileSelection(fileList, opts) {
        const retain = !!(opts && opts.retain);
        const pageError = document.getElementById('upload-error');
        if (pageError) pageError.textContent = '';
        Array.from(fileList).forEach(function (file) {
            let entry = findResumeMatch(file);
            if (!entry) {
                newCount += 1;
                entry = {
                    key: 'new-' + newCount,
                    serverId: null,
                    name: file.name,
                    size: file.size,
                    uploaded: false,
                    progress: 0,
                    clientLastModified: file.lastModified,
                };
                files.set(entry.key, entry);
            }
            entry.file = file;
            entry.retained = entry.retained || retain;
            enqueue(entry);
        });
    }

    // Hydrate the file list from the draft's existing files (spec: resumable across a reload).
    (options.existingFiles || []).forEach(function (existing) {
        const entry = {
            key: existing.id,
            serverId: existing.id,
            name: existing.name,
            size: existing.size,
            uploaded: existing.uploaded,
            isPhoto: existing.is_photo,
            progress: existing.uploaded ? 100 : 0,
            clientLastModified: existing.client_last_modified,
            resumable: !existing.uploaded,
        };
        files.set(entry.key, entry);
        renderRow(entry);
    });
    updateSubmitState();

    fileListEl.addEventListener('click', function (e) {
        const btn = e.target.closest('button[data-rename]');
        if (!btn) return;
        const entry = files.get(btn.getAttribute('data-rename'));
        if (!entry || !entry.uploaded) return;
        entry.renaming = true;
        renderRow(entry);
    });

    // Take a file off the list, stopping what is being done for it.
    function drop(entry) {
        entry.removed = true;
        if (entry.abort) entry.abort.abort();
        files.delete(entry.key);
        const row = document.getElementById('file-row-' + entry.key);
        if (row) row.remove();
        updateSubmitState();
        changed();
    }

    function removalFailed(why) {
        removalFailures += 1;
        showPageError('Could not remove the file: ' + why);
        return false;
    }

    // Whether the file was removed. `id` is its key or its id on the server.
    async function removeOne(id) {
        const entry = Array.from(files.values()).find(function (f) {
            return f.key === id || f.serverId === id;
        });
        if (!entry) return true;
        if (sent) return removalFailed('the files are already being sent.');
        if (!entry.serverId) {
            drop(entry);
            return true;
        }
        let response;
        try {
            response = await fetch(base + '/files/' + entry.serverId + '/remove/', {
                method: 'POST',
                headers: { 'X-CSRFToken': csrftoken },
            });
        } catch (error) {
            return removalFailed('no connection. Try again.');
        }
        // A session that ended is answered by the login page. A 404 is a file already gone,
        // unless the draft itself went with a send.
        if (response.redirected) return removalFailed('your session has ended. Sign in again.');
        if (!response.ok && (response.status !== 404 || sent)) {
            const err = await response.json().catch(function () { return {}; });
            return removalFailed(err.error || response.status);
        }
        drop(entry);
        return true;
    }

    // Remove several files, one after the other, stopping at the first that fails. The whole run
    // is one removal the send form waits for.
    function removeFiles(ids) {
        const job = (async function () {
            for (const id of ids) {
                if (!await removeOne(id)) return false;
            }
            return true;
        })();
        removals.add(job);
        job.finally(function () { removals.delete(job); });
        return job;
    }

    fileListEl.addEventListener('click', async function (e) {
        const btn = e.target.closest('button[data-remove]');
        if (!btn) return;
        const key = btn.getAttribute('data-remove');
        const entry = files.get(key);
        if (typeof options.confirmRemove === 'function') {
            const ok = await options.confirmRemove(entry ? entry.name : '');
            if (!ok) return;
        }
        await removeFiles([key]);
    });

    async function removalsSettled() {
        while (removals.size) await Promise.allSettled(Array.from(removals));
    }

    // Both send pages' options form posts through htmx (`#send-form`, `hx-post`). Only finished
    // files are sent (`services.send.finalize_send`/`start_confirmation` count `uploaded=True`
    // files), so `htmx:confirm`, htmx's own extensibility point for exactly this, holds the
    // request back while a removal is on its way or a file hasn't finished.
    const formEl = document.getElementById(options.formId || 'send-form');
    let holding = false;
    // The form's request has gone, so leaving the page is what comes next.
    let submitted = false;

    // Files still waiting are only known to this page: a reload would forget them.
    window.addEventListener('beforeunload', function (e) {
        const active = Array.from(files.values()).some(function (f) { return f.queued || f.running; });
        if (active && !submitted) e.preventDefault();
    });

    // Whether the form may go: after the page's own `beforeSubmit` and the removals on their way.
    async function ready() {
        const before = removalFailures;
        if (options.beforeSubmit && !await options.beforeSubmit()) return false;
        await removalsSettled();
        if (removalFailures === before) return true;
        showPageError('A file could not be removed, so nothing was sent. Check the list and try again.');
        document.getElementById('upload-error').scrollIntoView({ block: 'center' });
        return false;
    }

    async function hold(e) {
        if (holding) return;
        holding = true;
        let ok = false;
        if (options.onWaiting) options.onWaiting(true);
        try {
            if (typeof options.confirmSubmit === 'function') {
                // A file request's "Mark as done": always asks, saying when files haven't
                // finished (the server deletes them when it is done).
                ok = await options.confirmSubmit(unfinishedCount()) && await ready();
            } else {
                ok = await ready() && (!unfinishedCount() || window.confirm(
                    "Some files haven't finished uploading and will be left out of this transfer. "
                    + 'Send anyway?'
                ));
            }
        } finally {
            holding = false;
            if (options.onWaiting) options.onWaiting(false);
        }
        if (!ok) return;
        if (!options.confirmSubmit) sent = true;
        submitted = true;
        e.detail.issueRequest(true);
    }

    if (formEl) {
        formEl.addEventListener('htmx:confirm', function (e) {
            // Only the form's own request: the message preview inside it isn't a send.
            if (e.detail.elt !== formEl) return;
            const asks = options.confirmSubmit || options.beforeSubmit || removals.size
                || unfinishedCount();
            if (!asks) {
                sent = true;
                return;
            }
            e.preventDefault();
            hold(e);
        });
        formEl.addEventListener('htmx:afterRequest', function (e) {
            // A send that goes through leaves the page; any other answer (a refusal, which htmx
            // counts as a success, or none) leaves the draft as it was.
            if (e.detail.elt !== formEl || e.detail.xhr.getResponseHeader('HX-Redirect')) return;
            sent = false;
            submitted = false;
        });
    }

    return {
        handleFileSelection: handleFileSelection,
        removeFiles: removeFiles,
    };
}
