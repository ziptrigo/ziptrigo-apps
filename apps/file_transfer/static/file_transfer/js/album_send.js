/**
 * The photo album of the send page (issue #491, `send.html`): the "Photo album" box and its
 * suggestion, the warnings, the grid of photos with their order and cover, and what recipients can
 * download.
 *
 * The choices live on the draft. Each is saved as it is made (`.../album/<choice>/`, JSON), shown at
 * once and then drawn again from the answer, which is the album as the server has it. Saves go one
 * after the other; a read runs beside them, and its answer is dropped if a save was made since it
 * was asked. Every call gives up after `TIMEOUT_MS`. While photos are being prepared the album is
 * read again, less and less often, and not at all while the tab is hidden.
 *
 * A failed save keeps its message until that choice is saved. Where recipients' downloads are
 * concerned it also holds the send back until the sender has chosen again.
 *
 * `initAlbumSend({base, draftId, csrftoken, state, removeFiles})` returns the three hooks the
 * upload script takes: `filesChanged(files)`, `beforeSubmit()`, which waits for what is still
 * being saved and answers false if any of it failed, and `waiting(on)`.
 *
 * Names come from users: they only ever reach the page as text or attribute values.
 */
function initAlbumSend(options) {
    const TIMEOUT_MS = 15000;
    const POLL_FIRST_MS = 2000;
    const POLL_MOST_MS = 30000;
    // Polling gives up after this long with no photo finished; any change starts it again.
    const POLL_GIVE_UP_MS = 30 * 60 * 1000;
    // Longer than `initSortableList` waits after the last arrow key before it reports the move.
    const KEY_MOVE_MS = 1500;
    const THUMB_RETRY_MS = 3000;
    const TILE_MESSAGE = 'absolute inset-0 flex flex-col items-center justify-center px-1 pt-8 pb-6 text-center text-xs text-gray-500 dark:text-gray-400';
    const CARD = 'group relative rounded-lg overflow-hidden bg-gray-100 dark:bg-gray-700 aspect-square';
    const COVER_RING = ['ring-2', 'ring-sage-300', 'ring-offset-2', 'ring-offset-white', 'dark:ring-offset-gray-800'];
    const TILE_BUTTON = 'absolute z-10 flex h-7 w-7 items-center justify-center rounded-md bg-black/60 text-xs text-white hover:bg-black/80';

    function byId(id) { return document.getElementById(id); }
    const box = byId('album-on');
    const section = byId('album-section');
    const grid = byId('album-grid');
    const status = byId('album-status');
    const errorLine = byId('album-error');
    const qualityError = byId('album-quality-error');
    const fileBox = byId('file-list-box');
    const maxDownloads = byId('id_max_downloads');
    const dismissedKey = 'zt-album-dismissed-' + options.draftId;
    // Dragging a whole photo would stop a finger scrolling the grid: there, only the handle drags.
    const dragByPicture = window.matchMedia('(pointer: fine)').matches;

    let state = options.state;
    let ticked = state.album;
    let files = [];
    let filesSignature = '';
    let started = false;
    // The file list was opened here for an upload, so it closes again when that is done.
    let listOpened = false;
    const tiles = new Map();

    let saves = Promise.resolve();
    let saving = 0;
    // Counts the saves made, so a read can tell that one was made while it was on its way.
    let saveCount = 0;
    let failures = 0;
    // A save failed and the album has not been read since: what is shown may not be what is saved.
    let outOfSync = false;
    // What recipients can download failed to save, and hasn't been chosen since.
    let qualityUnsaved = false;
    // The messages of the other failures, by choice.
    const errors = new Map();
    let reading = null;
    let readWanted = false;
    let readTimer = null;
    let uploadedSignature = '';
    let pollTimer = null;
    let pollDelay = POLL_FIRST_MS;
    let progressAt = Date.now();
    let preparing = -1;
    let keyMoveUntil = 0;
    let dragging = false;
    // The next move reported is one a later choice of order has overtaken.
    let dropMove = false;
    let drawTimer = null;
    let holding = false;
    let dismissed = false;
    try { dismissed = window.localStorage.getItem(dismissedKey) === '1'; } catch (e) { /* no storage */ }

    function showErrors() { errorLine.textContent = Array.from(errors.values()).join(' '); }

    function showQuality() {
        qualityError.textContent = qualityUnsaved
            ? "Your choice of what recipients can download wasn't saved. Choose again before sending."
            : '';
    }

    function plural(count, one, many) { return count === 1 ? one : many; }

    function preparingCount(photos) {
        return photos.filter(function (p) { return p.state === 'preparing'; }).length;
    }

    // -- Talking to the server ----------------------------------------------------------------

    async function call(path, body) {
        const request = body === undefined ? {} : {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': options.csrftoken },
            body: JSON.stringify(body),
        };
        request.signal = AbortSignal.timeout(TIMEOUT_MS);
        const failed = 'Something went wrong. Reload the page and try again.';
        let response;
        try {
            response = await fetch(options.base + path, request);
        } catch (e) {
            return {
                ok: false,
                error: e.name === 'TimeoutError'
                    ? 'The server took too long to answer.'
                    : 'No connection. Check your network and try again.',
            };
        }
        // A session that ended is answered by the login page.
        if (response.redirected) return { ok: false, error: 'Your session has ended. Sign in again.' };
        const data = await response.json().catch(function () { return null; });
        if (response.ok && data) return { ok: true, data: data };
        return {
            ok: false,
            error: (data && data.error) || failed,
            retryAfter: Number(response.headers.get('Retry-After')) || 0,
        };
    }

    // `choice` names what is being saved, for its message.
    function save(choice, path, body) {
        saving += 1;
        saveCount += 1;
        saves = saves.then(async function () {
            const result = await call(path, body);
            saving -= 1;
            if (result.ok) {
                outOfSync = false;
                errors.delete(choice);
                if (choice === 'quality') qualityUnsaved = false;
                if (!saving) apply(result.data);
            } else {
                failures += 1;
                outOfSync = true;
                if (choice === 'quality') qualityUnsaved = true;
                else errors.set(choice, choice + " wasn't saved. " + result.error);
                read();  // Back to what is saved.
            }
            showErrors();
            showQuality();
        }).catch(function () {});
    }

    async function readOnce() {
        if (saving) return;  // The save's answer is the album.
        const before = saveCount;
        const result = await call('');
        if (before !== saveCount) return;
        if (result.ok) {
            outOfSync = false;
            apply(result.data);
        } else {
            // Asked again later, never sooner than the server says.
            pollDelay = Math.max(result.retryAfter * 1000, Math.min(pollDelay * 2, POLL_MOST_MS));
            schedulePoll(true);
        }
    }

    // One read at a time; one asked for meanwhile follows it.
    function read() {
        readWanted = true;
        if (!reading) {
            reading = (async function () {
                while (readWanted) {
                    readWanted = false;
                    await readOnce();
                }
                reading = null;
            })();
        }
        return reading;
    }

    function apply(data) {
        state = data;
        ticked = data.album;
        const busy = preparingCount(data.photos);
        if (busy !== preparing) {
            pollDelay = POLL_FIRST_MS;
            progressAt = Date.now();
        } else {
            pollDelay = Math.min(pollDelay * 1.5, POLL_MOST_MS);
        }
        preparing = busy;
        draw();
        schedulePoll(false);
    }

    function schedulePoll(retry) {
        window.clearTimeout(pollTimer);
        if (!ticked || document.hidden || Date.now() - progressAt > POLL_GIVE_UP_MS) return;
        if (retry || preparingCount(state.photos)) pollTimer = window.setTimeout(read, pollDelay);
    }

    document.addEventListener('visibilitychange', function () {
        if (document.hidden) window.clearTimeout(pollTimer);
        else if (ticked) read();
    });

    // -- Drawing ------------------------------------------------------------------------------

    // The photos as last read, without the files removed since, then those uploaded since.
    function currentPhotos() {
        const present = new Set(files.map(function (f) { return f.id; }));
        const photos = state.photos.filter(function (p) { return present.has(p.id); });
        const read = new Set(photos.map(function (p) { return p.id; }));
        files.forEach(function (f) {
            if (f.uploaded && f.isPhoto && !read.has(f.id)) {
                photos.push({ id: f.id, name: f.name, state: 'preparing' });
            }
        });
        return photos;
    }

    function otherFiles() {
        return files.filter(function (f) { return f.uploaded && !f.isPhoto; });
    }

    function fillList(list, items, iconClass) {
        list.textContent = '';
        items.forEach(function (item) {
            const li = document.createElement('li');
            const icon = document.createElement('i');
            icon.className = 'fas mr-1 ' + iconClass;
            icon.setAttribute('aria-hidden', 'true');
            li.append(icon, item.name);
            list.appendChild(li);
        });
    }

    // Rewritten only when it changes, so the alert isn't announced again at every read.
    function drawWarning(id, items, lead, detail, iconClass) {
        const warning = byId(id);
        const signature = items.length
            ? JSON.stringify([items.map(function (i) { return [i.id, i.name]; }), lead, detail])
            : '';
        warning.hidden = !items.length;
        if (warning.dataset.signature === signature) return;
        warning.dataset.signature = signature;
        if (!items.length) return;
        byId(id + '-lead').textContent = lead;
        byId(id + '-detail').textContent = detail;
        fillList(byId(id + '-list'), items, iconClass);
    }

    function drawWarnings(photos) {
        const low = state.quality === 'low';
        const others = otherFiles();
        const n = others.length;
        drawWarning(
            'album-others', others,
            n + plural(n, " file is not a photo and won't be shown in the album.",
                " files are not photos and won't be shown in the album."),
            low
                ? 'With low res only, ' + plural(n, 'it', 'they') + " won't be sent to recipients."
                : plural(n, 'It is', 'They are') + ' only included when someone downloads all the originals.',
            'fa-file'
        );
        const none = photos.filter(function (p) { return p.state === 'none'; });
        const m = none.length;
        drawWarning(
            'album-no-preview', none,
            m + plural(m, ' photo has no preview.', ' photos have no preview.'),
            low
                ? "With low res only, recipients can't download " + plural(m, 'it', 'them') + ' at all.'
                : 'Only the original can be downloaded.',
            'fa-file-image'
        );
    }

    function element(tag, className) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        return node;
    }

    function makeTile(id) {
        const li = element('li', CARD);
        li.dataset.photo = id;
        const picture = element('div', 'absolute inset-0');
        if (dragByPicture) {
            picture.setAttribute('data-drag', '');
            picture.classList.add('cursor-move');
        }
        const handle = element('span', TILE_BUTTON + ' left-1 top-1 cursor-move');
        handle.setAttribute('role', 'button');
        handle.setAttribute('tabindex', '0');
        handle.setAttribute('data-drag', '');
        handle.setAttribute('data-handle', '');
        handle.title = 'Drag to move';
        handle.innerHTML = '<i class="fas fa-grip-vertical" aria-hidden="true"></i>';
        const star = element('button', TILE_BUTTON + ' right-1 top-1');
        star.type = 'button';
        star.title = 'Use as cover';
        star.innerHTML = '<i class="fa-star" aria-hidden="true"></i>';
        star.addEventListener('click', function () {
            state.cover = id;
            draw();
            save('The cover', 'cover/', { file_id: id });
        });
        const label = element('span', 'absolute inset-x-0 bottom-0 bg-black/65 py-1 text-center text-xs text-white pointer-events-none');
        label.textContent = 'Cover';
        li.append(picture, handle, star, label);
        return { li: li, picture: picture, handle: handle, star: star, label: label, shown: '' };
    }

    // A photo that can't be shown: its name, and why.
    function namedMessage(photoName, why) {
        const message = element('span', TILE_MESSAGE);
        const name = element('span', 'w-full truncate');
        name.textContent = photoName;
        const reason = element('span', 'font-medium');
        reason.textContent = why;
        message.append(name, reason);
        return message;
    }

    function drawPicture(tile, photo) {
        const signature = JSON.stringify([photo.state, photo.name]);
        if (tile.shown === signature) return;
        tile.shown = signature;
        tile.picture.textContent = '';
        if (photo.state === 'ready') {
            const img = element('img', 'h-full w-full object-cover');
            const address = '/transfer/send/' + encodeURIComponent(options.draftId)
                + '/album/thumb/' + encodeURIComponent(photo.id) + '/';
            let tries = 0;
            // Asked for once more after a while, then named instead of left as a broken image.
            img.addEventListener('error', function () {
                tries += 1;
                if (tries > 1) {
                    if (img.isConnected) img.replaceWith(namedMessage(photo.name, 'Not loaded'));
                    return;
                }
                window.setTimeout(function () { img.src = address + '?again=1'; }, THUMB_RETRY_MS);
            });
            img.src = address;
            img.alt = photo.name;
            img.loading = 'lazy';
            img.draggable = false;
            tile.picture.appendChild(img);
            return;
        }
        if (photo.state === 'preparing') {
            const message = element('span', TILE_MESSAGE);
            message.innerHTML = '<i class="fas fa-circle-notch fa-spin" aria-hidden="true"></i>';
            const said = element('span', 'sr-only');
            said.textContent = 'Preparing ' + photo.name;
            message.appendChild(said);
            tile.picture.appendChild(message);
        } else {
            tile.picture.appendChild(namedMessage(photo.name, 'No preview'));
        }
    }

    function drawTile(tile, photo) {
        drawPicture(tile, photo);
        const cover = photo.id === state.cover;
        COVER_RING.forEach(function (name) { tile.li.classList.toggle(name, cover); });
        tile.label.hidden = !cover;
        tile.handle.dataset.name = photo.name;
        tile.handle.setAttribute('aria-label', 'Move ' + photo.name + '. Use the arrow keys.');
        tile.star.setAttribute('aria-label', 'Use ' + photo.name + ' as the cover');
        tile.star.setAttribute('aria-pressed', cover ? 'true' : 'false');
        const icon = tile.star.firstElementChild;
        icon.classList.toggle('fas', cover);
        icon.classList.toggle('far', !cover);
    }

    function drawGrid(photos) {
        // Not under a move that hasn't been reported yet: it would put the photo back.
        window.clearTimeout(drawTimer);
        if (dragging || Date.now() < keyMoveUntil) {
            drawTimer = window.setTimeout(draw, 300);
            return;
        }
        const focused = grid.contains(document.activeElement) ? document.activeElement : null;
        const wanted = new Set(photos.map(function (p) { return p.id; }));
        tiles.forEach(function (tile, id) {
            if (!wanted.has(id)) {
                tile.li.remove();
                tiles.delete(id);
            }
        });
        photos.forEach(function (photo, index) {
            let tile = tiles.get(photo.id);
            if (!tile) {
                tile = makeTile(photo.id);
                tiles.set(photo.id, tile);
            }
            drawTile(tile, photo);
            if (grid.children[index] !== tile.li) grid.insertBefore(tile.li, grid.children[index] || null);
        });
        // Moving a node drops the focus it holds.
        if (focused && focused.isConnected && document.activeElement !== focused) focused.focus();
        if (typeof window.initSortableList === 'function' && photos.length) {
            window.initSortableList(grid, {
                handle: '[data-drag]',
                item: 'li[data-photo]',
                horizontalKeys: true,
                label: function (handle) { return handle.dataset.name || 'Photo'; },
                liveRegion: status,
                onReorder: moved,
            });
        }
    }

    function moved(container, items, info) {
        keyMoveUntil = 0;
        dragging = false;
        if (dropMove) {
            dropMove = false;
            draw();  // Back to the order chosen since.
            return;
        }
        const ids = items.map(function (li) { return li.dataset.photo; });
        const wasManual = state.sort === 'manual';
        state.sort = 'manual';
        state.photos.sort(function (a, b) { return ids.indexOf(a.id) - ids.indexOf(b.id); });
        if (!wasManual) {
            // After the move's own announcement, which a key press has already made.
            status.textContent = (info.viaKeyboard ? status.textContent + ' ' : '')
                + 'The order is now manual.';
        }
        draw();
        save('The order', 'order/', { file_ids: ids });
    }

    function drawFiles() {
        const uploaded = files.filter(function (f) { return f.uploaded; });
        const photos = uploaded.filter(function (f) { return f.isPhoto; }).length;
        const others = uploaded.length - photos;
        fileBox.hidden = !files.length;
        byId('file-summary').textContent = ticked && others
            ? uploaded.length + plural(uploaded.length, ' file: ', ' files: ')
                + photos + plural(photos, ' photo', ' photos') + ' and '
                + others + plural(others, ' other', ' others')
            : files.length + plural(files.length, ' file', ' files');
        // Not before every upload is done: the ones to come may not be photos.
        const suggest = !ticked && !dismissed && photos >= 2 && photos === files.length;
        byId('album-suggestion').hidden = !suggest;
        if (suggest) {
            byId('album-suggestion-text').textContent =
                'All ' + photos + ' files are photos. Send them as a photo album?';
        }
    }

    function drawForm() {
        const low = ticked && state.quality === 'low';
        byId('send-album').value = ticked ? '1' : '';
        byId('send-album-quality').value = state.quality;
        byId('send-label').textContent = holding ? 'Saving...' : ticked ? 'Send album' : 'Send';
        maxDownloads.disabled = low;
        maxDownloads.classList.toggle('opacity-50', low);
        maxDownloads.placeholder = low ? 'No limit' : '';
        maxDownloads.setAttribute('aria-describedby', 'max-downloads-help');
        byId('max-downloads-help').textContent = !ticked ? '' : low
            ? 'Low res downloads are not counted, so there is nothing to limit.'
            : 'Only high res downloads count. A zip counts as one.';
    }

    function draw() {
        box.checked = ticked;
        section.hidden = !ticked;
        drawFiles();
        drawForm();
        if (!ticked) return;

        const photos = currentPhotos();
        drawWarnings(photos);
        const busy = preparingCount(photos);
        const uploading = files.some(function (f) { return f.active; });
        const unfinished = files.some(function (f) { return !f.uploaded; });
        byId('album-count').textContent = photos.length
            ? photos.length + plural(photos.length, ' photo', ' photos')
            : files.length && !uploading
                ? 'There are no photos to show. Add some, or untick Photo album.'
                : 'Add photos to see them here.';
        // "You can send now" only once every file has uploaded: the others would be left out.
        const preparingText = busy ? 'Preparing ' + busy + '. ' : '';
        byId('album-busy').hidden = !busy && !unfinished;
        byId('album-busy-text').textContent = preparingText + (uploading
            ? 'Files are still uploading.'
            : unfinished ? "Some files haven't finished uploading." : 'You can send now.');
        byId('album-order').hidden = !photos.length;
        grid.hidden = !photos.length;
        byId('album-grid-help').hidden = !photos.length;
        section.querySelectorAll('[data-sort]').forEach(function (button) {
            button.setAttribute('aria-pressed', button.dataset.sort === state.sort ? 'true' : 'false');
        });
        drawGrid(photos);
        section.querySelectorAll('input[name="album_quality_choice"]').forEach(function (radio) {
            radio.checked = radio.value === state.quality;
        });
        const located = state.location_count;
        const found = located ? located + plural(located, ' photo contains the place where it was taken.',
            ' photos contain the place where they were taken.') : '';
        // A photo's place is only known once it has been prepared.
        const checking = busy ? (located ? 'Others are' : 'Photos are')
            + ' still being checked for the place where they were taken.' : '';
        byId('album-location').hidden = state.quality !== 'both' || (!located && !busy);
        byId('album-location-text').textContent = [found, checking,
            'Anyone who downloads the originals can see it.'].filter(Boolean).join(' ');
    }

    // -- What the sender does -----------------------------------------------------------------

    function closeFinishedList() {
        if (files.length && files.every(function (f) { return f.uploaded; })) fileBox.open = false;
    }

    function tick(on) {
        ticked = on;
        state.album = on;
        if (on) {
            progressAt = Date.now();
            closeFinishedList();
        } else {
            window.clearTimeout(pollTimer);
        }
        draw();
        save('The Photo album box', 'toggle/', { on: on });
    }

    box.disabled = false;
    box.addEventListener('change', function () { tick(box.checked); });
    byId('album-suggestion-accept').addEventListener('click', function () {
        tick(true);
        box.focus();
    });
    byId('album-suggestion-dismiss').addEventListener('click', function () {
        dismissed = true;
        try { window.localStorage.setItem(dismissedKey, '1'); } catch (e) { /* no storage */ }
        drawFiles();
        box.focus();
    });
    section.querySelectorAll('[data-sort]').forEach(function (button) {
        button.addEventListener('click', function () {
            const chosen = button.dataset.sort;
            // An arrow-key move is reported a moment after the key: an order chosen since wins.
            // Manual keeps the move, which is saved after it.
            if (Date.now() < keyMoveUntil && chosen !== 'manual') {
                dropMove = true;
                keyMoveUntil = 0;
            }
            if (state.sort === chosen) {
                draw();
                return;
            }
            state.sort = chosen;
            draw();
            save('The order', 'sort/', { sort: chosen });
        });
    });
    // `click`, not `change`: choosing the one already shown is a choice too.
    section.querySelectorAll('input[name="album_quality_choice"]').forEach(function (radio) {
        radio.addEventListener('click', function () {
            state.quality = radio.value;
            qualityUnsaved = false;
            showQuality();
            draw();
            save('quality', 'quality/', { quality: radio.value });
        });
    });
    byId('album-others-remove').addEventListener('click', async function () {
        const button = byId('album-others-remove');
        button.disabled = true;
        try {
            await options.removeFiles(otherFiles().map(function (f) { return f.id; }));
        } finally {
            button.disabled = false;
        }
        // The warning goes with the files, and the button that had the focus with it.
        (byId('album-others').hidden ? box : button).focus();
    });

    grid.addEventListener('keydown', function (event) {
        if (event.key.indexOf('Arrow') === 0 && event.target.closest('[data-handle]')) {
            keyMoveUntil = Date.now() + KEY_MOVE_MS;
            dropMove = false;
        }
    });
    grid.addEventListener('pointerdown', function (event) {
        if (!event.target.closest('[data-drag]')) return;
        dragging = true;
        dropMove = false;
    });
    ['pointerup', 'dragend', 'drop', 'touchend', 'touchcancel'].forEach(function (name) {
        document.addEventListener(name, function () {
            // After SortableJS has reported the move.
            window.setTimeout(function () { dragging = false; }, 0);
        }, true);
    });

    // -- The hooks ----------------------------------------------------------------------------

    function filesChanged(list) {
        files = list;
        const signature = JSON.stringify(list.map(function (f) {
            return [f.id, f.name, f.uploaded, f.active];
        }));
        if (signature === filesSignature) return;
        filesSignature = signature;
        if (list.some(function (f) { return !f.uploaded; })) {
            if (!fileBox.open) listOpened = true;
            fileBox.open = true;
        } else if (listOpened && ticked) {
            listOpened = false;
            fileBox.open = false;
        }
        draw();
        // Only a finished file, its name or a removal changes the album; several uploads finishing
        // together are one read.
        const uploaded = JSON.stringify(list.filter(function (f) { return f.uploaded; }).map(function (f) {
            return [f.id, f.name];
        }));
        if (uploaded === uploadedSignature) return;
        uploadedSignature = uploaded;
        if (started && ticked && !readTimer) {
            readTimer = window.setTimeout(function () {
                readTimer = null;
                progressAt = Date.now();
                read();
            }, 600);
        }
    }

    async function settled() {
        // A key press moves a photo at once and is saved a moment later.
        while (Date.now() < keyMoveUntil) {
            await new Promise(function (resolve) { window.setTimeout(resolve, 100); });
        }
        let last;
        do {
            last = saves;
            await last;
        } while (last !== saves);
    }

    async function beforeSubmit() {
        errors.delete('send');
        showErrors();
        const before = failures;
        await settled();
        if (outOfSync) await read();
        if (ticked && qualityUnsaved) {
            qualityError.scrollIntoView({ block: 'center' });
            return false;
        }
        if (failures > before || outOfSync) {
            errors.set('send', "Your last change to the album wasn't saved, so nothing was sent. "
                + 'Check the album and send again.');
            showErrors();
            errorLine.scrollIntoView({ block: 'center' });
            return false;
        }
        return true;
    }

    function waiting(on) {
        holding = on;
        drawForm();
    }

    // The upload script reports the draft's files as it starts, after this returns.
    window.setTimeout(function () {
        started = true;
        draw();
        if (ticked) {
            closeFinishedList();
            schedulePoll(false);
        }
    }, 0);

    return { filesChanged: filesChanged, beforeSubmit: beforeSubmit, waiting: waiting };
}
