/*
 * Adding images in the note editor (issue #407), loaded by notes/editor.html and wired from
 * `htmx.onLoad` to every `[data-note-images]` block (the conflict panel re-renders the form). Images
 * come from the "Add image" button, from files dropped on the editor (core/js/drop_zone.js) and from
 * the clipboard (core/js/clipboard_paste.js, `within` the editor form). Each goes through three
 * steps, like To-do's attachments (notes can't share its script):
 *
 *   1. POST <startUrl>      -> a presigned PUT URL (and the headers its signature binds), for the
 *                              file's size and SHA-256, with the "Shrink images" box as `shrink`
 *   2. PUT the file there   -> straight to S3, never through Django
 *   3. POST <completeUrl>   -> the server checks it; the answer carries the Markdown `reference`
 *
 * The reference is then inserted at the cursor of the content (at the end if the cursor was never
 * put there), on a line of its own, and an `input` event makes the live preview and the unsaved
 * changes warning follow. While anything is uploading the form can't be saved, so the text never
 * misses an image on its way.
 */
(function () {
    'use strict';

    const MAX_PARALLEL = 3;
    const MAX_RATE_LIMIT_RETRIES = 3;
    // What a copied image file is uploaded as it is; any other image is converted to WebP first.
    const ACCEPTED = ['image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/heic', 'image/heif'];
    const WAIT_MESSAGE = 'Wait for the images to finish uploading, then save.';

    function csrfToken() {
        const match = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
        return match ? decodeURIComponent(match[1]) : '';
    }

    function formatSize(bytes) {
        const KB = 1024;
        const MB = KB * 1024;
        if (bytes >= MB) return (bytes / MB).toFixed(1).replace(/\.0$/, '') + ' MB';
        return Math.max(Math.round(bytes / KB), bytes ? 1 : 0).toLocaleString() + ' KB';
    }

    async function sha256Base64(file) {
        const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
        let binary = '';
        new Uint8Array(digest).forEach(function (byte) { binary += String.fromCharCode(byte); });
        return btoa(binary);
    }

    function sleep(ms) {
        return new Promise(function (resolve) { setTimeout(resolve, ms); });
    }

    function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    async function postJson(url, body) {
        const response = await fetch(url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
            body: JSON.stringify(body || {}),
        });
        let data = {};
        try { data = await response.json(); } catch (_) { /* not JSON */ }
        return { response: response, data: data };
    }

    function insertReference(reference) {
        const area = document.getElementById('note-content');
        if (!area) return;
        const touched = area.dataset.touched === '1';
        const start = touched ? area.selectionStart : area.value.length;
        const end = touched ? area.selectionEnd : area.value.length;
        const before = area.value.slice(0, start);
        const after = area.value.slice(end);
        const text = (before && !before.endsWith('\n') ? '\n' : '') + reference + (after.startsWith('\n') ? '' : '\n');
        area.setRangeText(text, start, end, 'end');
        area.dataset.touched = '1';
        area.dispatchEvent(new Event('input', { bubbles: true }));
    }

    function wire(box) {
        if (box.dataset.imagesReady) return;
        box.dataset.imagesReady = '1';
        const form = box.closest('form');
        const area = form.querySelector('textarea[name="content"]');
        const input = box.querySelector('[data-image-input]');
        const shrinkBox = box.querySelector('[data-image-shrink]');
        const list = box.querySelector('[data-image-uploads]');
        const maxBytes = parseInt(box.dataset.maxBytes, 10);
        const items = [];
        const pending = [];
        let active = 0;

        area.addEventListener('focus', function () { area.dataset.touched = '1'; });
        if (document.activeElement === area) area.dataset.touched = '1';

        function busy() {
            return items.some(function (item) { return !item.done && !item.cancelled; });
        }

        function changed() {
            const uploading = busy();
            form.dataset.uploading = uploading ? '1' : '';
            form.querySelectorAll('button[type="submit"]').forEach(function (button) { button.disabled = uploading; });
        }

        function urlFor(template, id) {
            return template.replace(box.dataset.placeholder, id);
        }

        function createRow(file) {
            const li = el('li', 'rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2');
            const top = el('div', 'flex items-center gap-3');
            const name = el('span', 'min-w-0 flex-1 truncate text-sm text-gray-900 dark:text-gray-100', file.name);
            const size = el('span', 'text-xs text-gray-500 dark:text-gray-400 whitespace-nowrap', formatSize(file.size));
            const cancel = el('button', 'btn p-1 rounded-full text-gray-400 hover:text-gray-600 dark:hover:text-gray-300');
            cancel.type = 'button';
            cancel.setAttribute('aria-label', 'Cancel upload of ' + file.name);
            const icon = el('i', 'fas fa-times');
            icon.setAttribute('aria-hidden', 'true');
            cancel.appendChild(icon);
            top.append(name, size, cancel);
            const bar = el('div', 'mt-1 h-1.5 rounded-full bg-gray-200 dark:bg-gray-700 overflow-hidden');
            bar.setAttribute('role', 'progressbar');
            bar.setAttribute('aria-valuemin', '0');
            bar.setAttribute('aria-valuemax', '100');
            bar.setAttribute('aria-valuenow', '0');
            bar.setAttribute('aria-label', 'Upload progress of ' + file.name);
            const fill = el('div', 'h-full bg-brand-primary transition-all duration-150 ease-out');
            fill.style.width = '0%';
            bar.appendChild(fill);
            const status = el('p', 'mt-1 text-xs text-gray-500 dark:text-gray-400', 'Waiting…');
            status.setAttribute('role', 'status');
            li.append(top, bar, status);
            list.appendChild(li);
            return { li: li, cancel: cancel, bar: bar, fill: fill, status: status };
        }

        function setProgress(item, percent) {
            item.row.fill.style.width = percent + '%';
            item.row.bar.setAttribute('aria-valuenow', String(Math.round(percent)));
        }

        function showError(item, message, topUpUrl) {
            item.done = true;
            item.row.bar.classList.add('hidden');
            item.row.cancel.classList.remove('hidden');
            item.row.cancel.setAttribute('aria-label', 'Dismiss the message about ' + item.file.name);
            item.row.status.className = 'mt-1 text-xs text-red-600 dark:text-red-400';
            item.row.status.setAttribute('role', 'alert');
            item.row.status.textContent = '✕ ' + message;
            if (topUpUrl) {
                const link = el('a', 'ml-2 underline', 'Top up');
                link.href = topUpUrl;
                item.row.status.appendChild(link);
            }
            changed();
        }

        // POSTs, waiting out a 429 (a burst of files) a few times before giving up.
        async function postWithRetry(item, url, body) {
            for (let attempt = 0; ; attempt++) {
                const result = await postJson(url, body);
                if (result.response.status !== 429 || attempt >= MAX_RATE_LIMIT_RETRIES || item.cancelled) return result;
                item.row.status.textContent = 'Waiting a moment…';
                await sleep(Math.min(parseInt(result.response.headers.get('Retry-After') || '5', 10), 30) * 1000);
            }
        }

        // Tells the server to drop a pending upload. Fire and forget: it is cleaned up after a day anyway.
        function cancelOnServer(item) {
            if (!item.imageId || item.done) return;
            const id = item.imageId;
            item.imageId = null;
            postJson(urlFor(box.dataset.cancelUrl, id), {}).catch(function () { /* cleaned up later */ });
        }

        function putFile(item, ticket) {
            return new Promise(function (resolve, reject) {
                const xhr = new XMLHttpRequest();
                item.xhr = xhr;
                xhr.open('PUT', ticket.url);
                Object.keys(ticket.headers || {}).forEach(function (name) {
                    // Content-Length is signed but is the browser's to set.
                    if (name.toLowerCase() !== 'content-length') xhr.setRequestHeader(name, ticket.headers[name]);
                });
                xhr.upload.addEventListener('progress', function (event) {
                    if (event.lengthComputable) setProgress(item, (event.loaded / event.total) * 100);
                });
                xhr.addEventListener('load', function () {
                    if (xhr.status >= 200 && xhr.status < 300) resolve();
                    else reject(new Error('The upload was refused (' + xhr.status + '). Try again.'));
                });
                xhr.addEventListener('error', function () {
                    reject(new Error('The upload failed. Check your connection and try again.'));
                });
                xhr.addEventListener('abort', function () { reject(new Error('cancelled')); });
                // A type-less Blob: no Content-Type header, which the bucket's CORS rules needn't allow.
                xhr.send(item.file.slice(0, item.file.size));
            });
        }

        async function uploadOne(item) {
            try {
                item.row.status.textContent = 'Preparing…';
                const checksum = await sha256Base64(item.file);
                if (item.cancelled) return;
                const started = await postWithRetry(item, box.dataset.startUrl, {
                    name: item.file.name, size: item.file.size, checksum_sha256: checksum, shrink: item.shrink,
                });
                if (started.response.ok) item.imageId = started.data.image_id;
                if (item.cancelled) {
                    cancelOnServer(item);
                    return;
                }
                if (!started.response.ok) {
                    const fallback = started.response.status === 429
                        ? 'Too many uploads at once. Try again in a minute.' : 'The upload could not be started.';
                    showError(item, started.data.error || fallback, started.data.top_up_url);
                    return;
                }
                item.row.status.textContent = 'Uploading…';
                await putFile(item, started.data);
                if (item.cancelled) return;
                // The file is in the bucket: from here `complete` verifies it, and a cancel could no
                // longer stop that, so the button goes away.
                item.row.cancel.classList.add('hidden');
                item.row.status.textContent = 'Finishing…';
                item.putDone = true;
                const completed = await postWithRetry(item, urlFor(box.dataset.completeUrl, started.data.image_id), {});
                if (!completed.response.ok) {
                    const fallback = completed.response.status === 429
                        ? 'Too many uploads at once. Try again in a minute.' : 'The image could not be checked. Try again.';
                    showError(item, completed.data.error || fallback, completed.data.top_up_url);
                    return;
                }
                item.done = true;
                item.row.li.remove();
                insertReference(completed.data.reference);
            } catch (error) {
                if (!item.cancelled) {
                    // A PUT that failed leaves a pending row; release its place.
                    if (!item.putDone) cancelOnServer(item);
                    showError(item, error.message || 'The upload failed.');
                }
            } finally {
                item.xhr = null;
            }
        }

        function pump() {
            while (active < MAX_PARALLEL && pending.length) {
                const item = pending.shift();
                if (item.cancelled) continue;
                active++;
                uploadOne(item).finally(function () {
                    active--;
                    pump();
                    changed();
                });
            }
        }

        function addFiles(files) {
            Array.from(files).forEach(function (file) {
                // The box is read now, so unticking it afterwards doesn't change a file already waiting.
                const item = { file: file, row: createRow(file), shrink: shrinkBox.checked, done: false,
                    cancelled: false, xhr: null, imageId: null, putDone: false };
                items.push(item);
                item.row.cancel.addEventListener('click', function () {
                    if (item.xhr) item.xhr.abort();
                    cancelOnServer(item);
                    item.cancelled = true;
                    item.row.li.remove();
                    changed();
                });
                // A HEIC often has no type here: the server reads the bytes and decides.
                if (file.type && !file.type.startsWith('image/')) {
                    showError(item, 'Only images can be added.');
                } else if (file.size === 0) {
                    showError(item, 'This file is empty.');
                } else if (file.size > maxBytes) {
                    showError(item, 'This image is larger than ' + formatSize(maxBytes) + '.');
                } else {
                    pending.push(item);
                }
            });
            pump();
            changed();
        }

        box.querySelector('[data-add-image]').addEventListener('click', function () { input.click(); });
        input.addEventListener('change', function () {
            addFiles(input.files);
            input.value = '';  // choosing the same file again must fire again
        });
        if (window.initDropZone) window.initDropZone(form, addFiles, { filesOnly: true, onEmpty: function () {} });
        if (window.initClipboardPaste) {
            window.initClipboardPaste(addFiles, {
                within: form, accept: ACCEPTED, hint: box.querySelector('[data-paste-hint]'),
            });
        }
        box.dataset.imagesWired = '1';
    }

    // Capture, on the document: before htmx's own listener on the form, so a save waits.
    document.addEventListener('submit', function (event) {
        const form = event.target;
        if (!form.matches || !form.matches('form[data-note-editor]') || form.dataset.uploading !== '1') return;
        event.preventDefault();
        event.stopPropagation();
        const slot = form.querySelector('#editor-msg');
        if (slot) slot.textContent = WAIT_MESSAGE;
    }, true);

    htmx.onLoad(function (root) {
        const scope = root.querySelectorAll ? root : document;
        scope.querySelectorAll('[data-note-images]').forEach(wire);
        if (root.matches && root.matches('[data-note-images]')) wire(root);
    });
})();
