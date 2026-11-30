/*
 * The page a vendor opens to send a W-9 (`/w9r/<code>`, issue #360, phase 5b): the upload page's
 * script for one file and no account. The file goes through three steps:
 *
 *   1. POST .../upload/start     -> a presigned PUT URL (and the headers its signature binds), for
 *                                   the file's size and SHA-256
 *   2. PUT the file to that URL  -> straight to S3, never through Django
 *   3. POST .../upload/complete  -> the server checks the object and the request is fulfilled; the
 *                                   page is reloaded and says thank you
 *
 * The SHA-256 (base64) is computed here, before step 1, because it is signed into the URL (see
 * `upload.js`, which this is a copy of for a visitor with no session: the two endpoints are CSRF
 * protected by the cookie the page sets, and answer 404 for a link that doesn't work). Dropping a
 * file and pasting an image (`initDropZone`, `initClipboardPaste` of core) feed the same
 * `addFiles`; a second file is refused while one is being sent.
 */
(function () {
    'use strict';

    const root = document.getElementById('request-upload-root');
    if (!root) return;

    const startUrl = root.dataset.startUrl;
    const completeUrl = root.dataset.completeUrl;
    const maxBytes = parseInt(root.dataset.maxBytes, 10);
    function listOf(value) { return (value || '').split(',').filter(Boolean); }
    const SUPPORTED_EXTENSIONS = listOf(root.dataset.extensions);
    const SUPPORTED_TYPES = listOf(root.dataset.types);
    const TYPES_TEXT = root.dataset.typesText;

    const dropZone = document.getElementById('drop-zone');
    const fileInput = document.getElementById('file-input');
    const cameraInput = document.getElementById('camera-input');
    const pickBtn = document.getElementById('pick-file-btn');
    const photoBtn = document.getElementById('take-photo-btn');
    const listEl = document.getElementById('upload-list');

    const MAX_RATE_LIMIT_RETRIES = 3;
    let busy = false;
    let sent = false;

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

    function isSupported(file) {
        const name = file.name.toLowerCase();
        if (SUPPORTED_EXTENSIONS.some(function (ext) { return name.endsWith(ext); })) return true;
        return SUPPORTED_TYPES.indexOf((file.type || '').toLowerCase()) !== -1;
    }

    async function sha256Base64(file) {
        const buffer = await file.arrayBuffer();
        const digest = await crypto.subtle.digest('SHA-256', buffer);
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

    function setBusy(value) {
        busy = value;
        pickBtn.disabled = value;
        photoBtn.disabled = value;
    }

    function createRow(file) {
        listEl.textContent = '';
        const li = el('li', 'rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-4 py-3');
        const top = el('div', 'flex items-center gap-3');
        const name = el('span', 'min-w-0 flex-1 truncate text-sm font-medium text-gray-900 dark:text-gray-100', file.name);
        const size = el('span', 'text-xs text-gray-500 dark:text-gray-400 whitespace-nowrap', formatSize(file.size));
        top.append(name, size);
        const bar = el('div', 'mt-2 h-2 rounded-full bg-gray-200 dark:bg-gray-700 overflow-hidden');
        bar.setAttribute('role', 'progressbar');
        bar.setAttribute('aria-valuemin', '0');
        bar.setAttribute('aria-valuemax', '100');
        bar.setAttribute('aria-valuenow', '0');
        bar.setAttribute('aria-label', 'Upload progress of ' + file.name);
        const fill = el('div', 'h-full bg-brand-primary transition-all duration-150 ease-out');
        fill.style.width = '0%';
        bar.appendChild(fill);
        const status = el('p', 'mt-1 text-xs text-gray-500 dark:text-gray-400', 'Waiting…');
        li.append(top, bar, status);
        listEl.appendChild(li);
        return { bar: bar, fill: fill, status: status };
    }

    function setProgress(row, percent) {
        row.fill.style.width = percent + '%';
        row.bar.setAttribute('aria-valuenow', String(Math.round(percent)));
    }

    function setStatus(row, text) {
        row.status.className = 'mt-1 text-xs text-gray-500 dark:text-gray-400';
        row.status.textContent = text;
    }

    function showError(row, message) {
        row.bar.classList.add('hidden');
        row.status.className = 'mt-1 text-sm text-red-600 dark:text-red-400';
        row.status.setAttribute('role', 'alert');
        row.status.textContent = '✕ ' + message;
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

    async function postWithRetry(row, url, body) {
        for (let attempt = 0; ; attempt++) {
            const result = await postJson(url, body);
            if (result.response.status !== 429 || attempt >= MAX_RATE_LIMIT_RETRIES) return result;
            const wait = Math.min(parseInt(result.response.headers.get('Retry-After') || '5', 10), 30);
            setStatus(row, 'Waiting a moment…');
            await sleep(wait * 1000);
        }
    }

    function putFile(row, file, ticket) {
        return new Promise(function (resolve, reject) {
            const xhr = new XMLHttpRequest();
            xhr.open('PUT', ticket.url);
            Object.keys(ticket.headers || {}).forEach(function (name) {
                // Content-Length is signed but is the browser's to set.
                if (name.toLowerCase() !== 'content-length') xhr.setRequestHeader(name, ticket.headers[name]);
            });
            xhr.upload.addEventListener('progress', function (event) {
                if (event.lengthComputable) setProgress(row, (event.loaded / event.total) * 100);
            });
            xhr.addEventListener('load', function () {
                if (xhr.status >= 200 && xhr.status < 300) resolve();
                else reject(new Error('The upload was refused (' + xhr.status + '). Try again.'));
            });
            xhr.addEventListener('error', function () {
                reject(new Error('The upload failed. Check your connection and try again.'));
            });
            // A type-less Blob: no Content-Type header (it would need the bucket's CORS to allow it).
            xhr.send(file.slice(0, file.size));
        });
    }

    async function send(file) {
        const row = createRow(file);
        if (file.size === 0) { showError(row, 'This file is empty.'); return; }
        if (!isSupported(file)) { showError(row, 'Unsupported file type. Use ' + TYPES_TEXT + '.'); return; }
        if (file.size > maxBytes) { showError(row, 'This file is larger than ' + formatSize(maxBytes) + '.'); return; }
        setBusy(true);
        try {
            setStatus(row, 'Preparing…');
            const checksum = await sha256Base64(file);
            const started = await postWithRetry(row, startUrl, {
                name: file.name,
                size: file.size,
                content_type: file.type,
                checksum_sha256: checksum,
            });
            if (!started.response.ok) {
                const fallback = started.response.status === 429
                    ? 'Too many uploads. Try again in a few minutes.'
                    : 'The upload could not be started.';
                showError(row, started.data.error || fallback);
                if (started.response.status === 404) window.location.reload();
                return;
            }
            const ticket = started.data;
            setStatus(row, 'Uploading…');
            await putFile(row, file, ticket);
            setStatus(row, 'Finishing…');
            const completed = await postWithRetry(row, completeUrl, { upload_id: ticket.upload_id });
            if (!completed.response.ok) {
                showError(row, completed.data.error || 'The file could not be checked. Try again.');
                return;
            }
            sent = true;
            setProgress(row, 100);
            setStatus(row, '✓ Sent. Thank you!');
            window.location.reload();
        } catch (error) {
            showError(row, error.message || 'The upload failed.');
        } finally {
            if (!sent) setBusy(false);
        }
    }

    function addFiles(files) {
        const list = Array.from(files);
        if (!list.length || busy || sent) return;
        // One W-9 per request: the first file is the one sent.
        send(list[0]);
    }

    function bindPicker(button, input) {
        button.addEventListener('click', function () { input.click(); });
        input.addEventListener('change', function () {
            if (input.files && input.files.length) addFiles(input.files);
            input.value = '';
        });
    }

    bindPicker(pickBtn, fileInput);
    bindPicker(photoBtn, cameraInput);
    initDropZone(dropZone, addFiles, { onEmpty: function () {} });
    initClipboardPaste(addFiles, {
        keep: ['image/jpeg', 'image/webp'],
        accept: ['image/jpeg', 'image/png', 'image/webp', 'image/heic', 'image/heif'],
        skipEditable: true,
        hint: document.getElementById('paste-hint'),
    });
})();
