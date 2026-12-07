/*
 * Cutting and turning the image of a receipt page, in the browser (issue #385).
 *
 * The stored file never changes. A page's edit is `{quarter, fine, crop}` (see
 * `apps/receipts/services/image_edit.py`): `quarter` whole turns clockwise, `fine` degrees clockwise
 * (-45 to 45, steps of 0.5), `crop` = `[x, y, w, h]` fractions of the *rotated frame* (the smallest
 * rectangle holding the picture once turned; what a tilt opens is white).
 *
 * Two parts, both plain script (no Alpine), idempotent and re-run for whatever htmx swaps in:
 *
 * - Showing: an `<img data-edit='{...}'>` (the big preview, a page-strip picture) is drawn on a
 *   canvas with its edit, next to the image, which is hidden. "Show original" / "Show edited"
 *   (`[data-edit-toggle]`) flips between the two. Pixels are never read back (the picture is
 *   cross-origin, which only allows drawing it).
 * - Editing: `[data-image-edit-open]` opens the dialog `#image-edit-dialog`: turn left / right,
 *   straighten, a crop box (mouse, touch, arrow keys). It keeps the form's hidden inputs in step;
 *   Save is the form's htmx submit, the server stores the edit and reloads the page.
 *
 * Auto-crop (issue #388): an edit may also carry `auto: true` (the AI found the receipt; the page
 * then says "Cropped automatically"). The dialog's Auto-crop button asks the server
 * (`POST .../image-edit/auto/`) for a suggestion and fills the controls with it as if the person had
 * moved them; nothing is saved until Save, and the form posts `auto=1` only while the controls
 * still hold exactly the suggestion (or the automatic edit that was saved).
 *
 * Loaded as a classic script by the receipt page.
 */
(function () {
    'use strict';

    var MIN_CROP = 0.05; // the editor's smallest side; the server accepts down to 0.02
    var KEY_STEP = 0.01;

    function clamp(value, low, high) {
        return Math.min(Math.max(value, low), high);
    }

    function identity() {
        return { quarter: 0, fine: 0, crop: [0, 0, 1, 1] };
    }

    function clone(edit) {
        return { quarter: edit.quarter, fine: edit.fine, crop: edit.crop.slice() };
    }

    /** Whether two edits are the same turn, straightening and crop (the automatic flag aside). */
    function sameEdit(a, b) {
        return (
            ((a.quarter % 4) + 4) % 4 === ((b.quarter % 4) + 4) % 4 &&
            a.fine === b.fine &&
            a.crop.join() === b.crop.join()
        );
    }

    function isIdentity(edit) {
        return edit.quarter % 4 === 0 && edit.fine === 0 && edit.crop.join() === '0,0,1,1';
    }

    /** The edit in `text` (a JSON object) or `null` for none, a damaged value or one that changes nothing. */
    function parseEdit(text) {
        if (!text) return null;
        var data;
        try {
            data = JSON.parse(text);
        } catch (error) {
            return null;
        }
        if (!data || typeof data !== 'object' || !Array.isArray(data.crop) || data.crop.length !== 4) return null;
        var edit = { quarter: Number(data.quarter) || 0, fine: Number(data.fine) || 0, crop: data.crop.map(Number) };
        if (!edit.crop.every(isFinite) || !isFinite(edit.fine) || !isFinite(edit.quarter)) return null;
        if (data.auto === true) edit.auto = true;
        return isIdentity(edit) ? null : edit;
    }

    function angleOf(edit) {
        return edit.quarter * 90 + edit.fine;
    }

    /** The rotated frame of an image of `iw` x `ih` pixels, in pixels. */
    function frameSize(iw, ih, edit) {
        var radians = (angleOf(edit) * Math.PI) / 180;
        var cos = Math.abs(Math.cos(radians));
        var sin = Math.abs(Math.sin(radians));
        return [Math.max(1, Math.round(iw * cos + ih * sin)), Math.max(1, Math.round(iw * sin + ih * cos))];
    }

    /**
     * Draw `source` (an image, with its natural size) with `edit` onto `into` (a new canvas when
     * omitted): turned, cut to the crop and shrunk so that the longer side is at most `maxSide`.
     * One transform draws it, so no big intermediate canvas is made.
     */
    function render(source, edit, maxSide, into) {
        var iw = source.naturalWidth;
        var ih = source.naturalHeight;
        var frame = frameSize(iw, ih, edit);
        var crop = edit.crop;
        var cropWidth = crop[2] * frame[0];
        var cropHeight = crop[3] * frame[1];
        var scale = Math.min(1, maxSide / Math.max(cropWidth, cropHeight));
        var canvas = into || document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(cropWidth * scale));
        canvas.height = Math.max(1, Math.round(cropHeight * scale));
        var context = canvas.getContext('2d');
        context.fillStyle = 'white';
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.imageSmoothingQuality = 'high';
        context.translate(-crop[0] * frame[0] * scale, -crop[1] * frame[1] * scale);
        context.translate((frame[0] * scale) / 2, (frame[1] * scale) / 2);
        context.rotate((angleOf(edit) * Math.PI) / 180);
        context.scale(scale, scale);
        context.drawImage(source, -iw / 2, -ih / 2);
        return canvas;
    }

    // -- Showing --------------------------------------------------------------------------------

    function whenLoaded(image, then) {
        if (image.complete && image.naturalWidth) then();
        else image.addEventListener('load', then, { once: true });
    }

    function lineOf(image) {
        var scope = image.closest('#receipt-preview');
        return scope ? scope.querySelector('[data-edit-line]') : null;
    }

    function showEdited(image) {
        var edit = parseEdit(image.dataset.edit);
        if (!edit || image.dataset.editReady) return;
        image.dataset.editReady = '1';
        whenLoaded(image, function () {
            var canvas = document.createElement('canvas');
            canvas.className = image.className;
            canvas.setAttribute('role', 'img');
            canvas.setAttribute('aria-label', image.alt || '');
            render(image, edit, parseInt(image.dataset.editSize || '1600', 10), canvas);
            image.after(canvas);
            image.style.display = 'none';
            image._ztCanvas = canvas;
            var line = lineOf(image);
            if (line) line.classList.remove('hidden');
        });
    }

    function setOriginal(button, original) {
        var image = document.querySelector('#receipt-preview [data-edit-source]');
        if (!image || !image._ztCanvas) return;
        image.style.display = original ? '' : 'none';
        image._ztCanvas.style.display = original ? 'none' : '';
        button.setAttribute('aria-pressed', String(original));
        button.textContent = original ? 'Show edited' : 'Show original';
        var line = lineOf(image);
        var text = line && line.querySelector('[data-edit-text]');
        if (text) {
            text.textContent = original
                ? 'Showing the original file.'
                : line.dataset.shownText || 'Shown cropped and rotated. The original file is unchanged.';
        }
    }

    // -- Editing --------------------------------------------------------------------------------

    var state = null;

    function dialog() {
        return document.getElementById('image-edit-dialog');
    }

    function field(name) {
        return dialog().querySelector('[name="' + name + '"]');
    }

    /** The crop with its edges rounded to four places and the sizes taken from them, so that x + w never passes 1. */
    function roundedCrop(crop) {
        var left = Math.round(crop[0] * 10000) / 10000;
        var top = Math.round(crop[1] * 10000) / 10000;
        var right = Math.round((crop[0] + crop[2]) * 10000) / 10000;
        var bottom = Math.round((crop[1] + crop[3]) * 10000) / 10000;
        return [left, top, right - left, bottom - top];
    }

    function summary(edit) {
        var bits = [];
        var quarter = ((edit.quarter % 4) + 4) % 4;
        if (quarter) bits.push({ 1: 'turned 90° right', 2: 'turned 180°', 3: 'turned 90° left' }[quarter]);
        if (edit.fine) bits.push('straightened ' + edit.fine + '°');
        if (edit.crop.join() !== '0,0,1,1') {
            bits.push('cropped to ' + Math.round(edit.crop[2] * 100) + '% × ' + Math.round(edit.crop[3] * 100) + '%');
        }
        var label = dialog().dataset.pageLabel || 'The image';
        return bits.length ? label + ' will be ' + bits.join(', ') + '.' : 'No changes yet.';
    }

    var summaryTimer = null;

    /** The summary line shows every change at once; a screen reader hears it only once the person pauses. */
    function announceSummary(text) {
        window.clearTimeout(summaryTimer);
        summaryTimer = window.setTimeout(function () {
            var live = dialog() && dialog().querySelector('#image-edit-summary-live');
            if (live) live.textContent = text;
        }, 500);
    }

    function sync() {
        var edit = state.edit;
        var crop = roundedCrop(edit.crop);
        field('quarter').value = String(edit.quarter);
        field('fine').value = String(edit.fine);
        ['crop_x', 'crop_y', 'crop_w', 'crop_h'].forEach(function (name, index) {
            field(name).value = crop[index].toFixed(4);
        });
        var slider = dialog().querySelector('#image-edit-straighten');
        slider.value = String(edit.fine);
        slider.setAttribute('aria-valuetext', edit.fine + ' degrees');
        // Only a suggestion that was not touched is still "automatic" when it is saved.
        field('auto').value = state.auto && sameEdit(edit, state.auto) ? '1' : '';
        dialog().querySelector('#image-edit-straighten-out').textContent = (edit.fine > 0 ? '+' : '') + edit.fine + '°';
    }

    function placeBox() {
        var box = dialog().querySelector('#image-edit-crop');
        var crop = state.edit.crop;
        box.style.left = crop[0] * state.width + 'px';
        box.style.top = crop[1] * state.height + 'px';
        box.style.width = crop[2] * state.width + 'px';
        box.style.height = crop[3] * state.height + 'px';
    }

    /** Draw the whole rotated frame (the crop is the box over it) and refresh everything that follows from the edit. */
    function draw() {
        var work = dialog().querySelector('#image-edit-work');
        var source = state.source;
        var edit = state.edit;
        var frame = frameSize(source.naturalWidth, source.naturalHeight, edit);
        var area = dialog().querySelector('#image-edit-area');
        var maxWidth = Math.max(200, Math.min(760, area.clientWidth - 48));
        var maxHeight = Math.max(200, Math.min(520, Math.round(window.innerHeight * 0.5)));
        var fit = Math.min(maxWidth / frame[0], maxHeight / frame[1], 1);
        render(source, { quarter: edit.quarter, fine: edit.fine, crop: [0, 0, 1, 1] }, Math.max(frame[0], frame[1]) * fit, work);
        state.width = work.width;
        state.height = work.height;
        work.style.width = work.width + 'px';
        work.style.height = work.height + 'px';
        placeBox();
        sync();
        var text = summary(edit);
        dialog().querySelector('#image-edit-summary').textContent = text;
        announceSummary(text);
    }

    /**
     * The edit after the straightening slider moved to `fine` (degrees): the crop box keeps its size
     * in image pixels and stays over the same part of the picture (its centre is carried round the
     * frame's centre by the change of angle), re-expressed as fractions of the new, differently
     * sized frame and kept inside it. Without this the box, which is fractions of a frame that
     * grows with the angle, would slide off what it was around.
     */
    function straightened(edit, fine) {
        var iw = state.source.naturalWidth;
        var ih = state.source.naturalHeight;
        var before = frameSize(iw, ih, edit);
        var next = { quarter: edit.quarter, fine: fine, crop: edit.crop };
        var after = frameSize(iw, ih, next);
        var delta = ((fine - edit.fine) * Math.PI) / 180;
        var cos = Math.cos(delta);
        var sin = Math.sin(delta);
        var crop = edit.crop;
        var cx = (crop[0] + crop[2] / 2) * before[0] - before[0] / 2;
        var cy = (crop[1] + crop[3] / 2) * before[1] - before[1] / 2;
        var nx = cx * cos - cy * sin + after[0] / 2;
        var ny = cx * sin + cy * cos + after[1] / 2;
        var w = clamp((crop[2] * before[0]) / after[0], MIN_CROP, 1);
        var h = clamp((crop[3] * before[1]) / after[1], MIN_CROP, 1);
        var x = clamp(nx / after[0] - w / 2, 0, 1 - w);
        var y = clamp(ny / after[1] - h / 2, 0, 1 - h);
        return { quarter: edit.quarter, fine: fine, crop: [x, y, w, h] };
    }

    // -- Auto-crop ------------------------------------------------------------------------------

    function autoLabel(price) {
        return 'Auto-crop (' + (price ? price + ' credit' + (price === 1 ? '' : 's') : 'free') + ')';
    }

    function autoHint(price) {
        return (price ? 'Uses ' + price + ' credit' + (price === 1 ? '' : 's') + ' when a crop is found, even if you then cancel.' : 'Free.') +
            ' You can adjust the result before saving.';
    }

    function setAutoPrice(button, price) {
        button.dataset.price = String(price);
        var label = dialog().querySelector('#image-edit-auto-label');
        var hint = dialog().querySelector('#image-edit-auto-hint');
        if (label) label.textContent = autoLabel(price);
        if (hint) hint.textContent = autoHint(price);
    }

    /** A line in the dialog's message slot (`kind` is 'error' or 'info'), with an optional Top up link. */
    function say(text, kind, topUpUrl) {
        var slot = dialog().querySelector('#image-edit-msg');
        if (!slot) return;
        if (!text) {
            slot.replaceChildren();
            return;
        }
        var line = document.createElement('p');
        line.className = kind === 'error' ? 'text-red-600 dark:text-red-400' : 'text-gray-700 dark:text-gray-300';
        line.textContent = text;
        if (topUpUrl) {
            var link = document.createElement('a');
            link.href = topUpUrl;
            link.className = 'ml-1 underline';
            link.textContent = 'Top up';
            line.append(' ', link);
        }
        slot.replaceChildren(line);
    }

    function csrfToken() {
        var input = field('csrfmiddlewaretoken');
        return input ? input.value : '';
    }

    /** Ask the server where the receipt is and fill the controls with the answer. Saves nothing. */
    function autoCrop(button) {
        if (!isOpen() || state.autoRequest || button.disabled) return;
        var controller = new AbortController();
        var mine = state;
        state.autoRequest = controller;
        var label = dialog().querySelector('#image-edit-auto-label');
        button.disabled = true;
        if (label) label.textContent = 'Finding the receipt…';
        say('', 'info');
        var body = new URLSearchParams({
            page: field('page').value,
            page_token: field('page_token').value,
            confirm_cost: button.dataset.price || '0',
            csrfmiddlewaretoken: csrfToken(),
        });
        fetch(button.dataset.url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'X-CSRFToken': csrfToken(), 'Content-Type': 'application/x-www-form-urlencoded' },
            body: body.toString(),
            signal: controller.signal,
        })
            .then(function (response) {
                return response.json().then(
                    function (data) { return { status: response.status, data: data }; },
                    function () { return { status: response.status, data: {} }; }
                );
            })
            .then(function (result) {
                if (state !== mine) return; // closed (and maybe reopened) meanwhile
                var data = result.data;
                if (result.status === 200 && data.found) {
                    state.edit = { quarter: data.quarter, fine: data.fine, crop: data.crop.map(Number) };
                    state.auto = clone(state.edit);
                    draw();
                    var used = data.charged ? ' (' + data.charged + ' credit' + (data.charged === 1 ? '' : 's') + ' used)' : '';
                    say('Found the receipt' + used + '. Check the crop, adjust it if you like, then Save.', 'info');
                    announceSummary('Auto-crop found the receipt. ' + summary(state.edit) + ' Review it, then save.');
                } else if (result.status === 200) {
                    say(data.message || "Couldn't find the edges of the receipt. Adjust the crop by hand.", 'info');
                } else {
                    if (typeof data.price === 'number') setAutoPrice(button, data.price);
                    var text = data.error || data.detail || "Auto-crop didn't work. Try again.";
                    say(typeof data.price === 'number' ? text + ' Press Auto-crop again to continue.' : text, 'error', data.top_up_url);
                }
            })
            .catch(function (error) {
                if (state !== mine || (error && error.name === 'AbortError')) return;
                say("Auto-crop didn't work. Check your connection and try again.", 'error');
            })
            .finally(function () {
                if (state === mine) state.autoRequest = null;
                if (document.contains(button)) {
                    button.disabled = false;
                    var current = parseInt(button.dataset.price || '0', 10) || 0;
                    if (label) label.textContent = autoLabel(current);
                }
            });
    }

    function turn(direction) {
        var crop = state.edit.crop;
        // A quarter turn turns the crop box with the picture.
        state.edit.crop =
            direction > 0
                ? [1 - crop[1] - crop[3], crop[0], crop[3], crop[2]]
                : [crop[1], 1 - crop[0] - crop[2], crop[3], crop[2]];
        state.edit.quarter = (((state.edit.quarter + direction) % 4) + 4) % 4;
        draw();
    }

    /** The crop after moving a handle (or, for 'move', the whole box) by (dx, dy) fractions. */
    function dragged(start, handle, dx, dy) {
        var left = start[0];
        var top = start[1];
        var right = start[0] + start[2];
        var bottom = start[1] + start[3];
        if (handle === 'move') {
            var width = right - left;
            var height = bottom - top;
            left = clamp(left + dx, 0, 1 - width);
            top = clamp(top + dy, 0, 1 - height);
            right = left + width;
            bottom = top + height;
        } else {
            if (handle.indexOf('w') >= 0) left = clamp(left + dx, 0, right - MIN_CROP);
            if (handle.indexOf('e') >= 0) right = clamp(right + dx, left + MIN_CROP, 1);
            if (handle.indexOf('n') >= 0) top = clamp(top + dy, 0, bottom - MIN_CROP);
            if (handle.indexOf('s') >= 0) bottom = clamp(bottom + dy, top + MIN_CROP, 1);
        }
        return [left, top, right - left, bottom - top];
    }

    function open(button) {
        var root = dialog();
        // A shrunk page (issue #391) is edited on its kept original, which the page loads hidden.
        var source = document.querySelector('#receipt-preview [data-edit-original]')
            || document.querySelector('#receipt-preview [data-edit-source]');
        if (!root || !source) return;
        whenLoaded(source, function () {
            var saved = parseEdit(root.dataset.edit) || identity();
            state = {
                source: source,
                saved: saved,
                edit: clone(saved),
                auto: saved.auto ? clone(saved) : null,
                autoRequest: null,
                opener: button,
                width: 1,
                height: 1,
                drag: null,
            };
            document.documentElement.classList.add('overflow-hidden');
            root.classList.remove('hidden');
            var message = root.querySelector('#image-edit-msg');
            if (message) message.replaceChildren();
            draw();
            root.querySelector('#image-edit-crop').focus();
        });
    }

    function close() {
        if (!state) return;
        window.clearTimeout(summaryTimer);
        if (state.autoRequest) state.autoRequest.abort();
        var opener = state.opener;
        dialog().classList.add('hidden');
        document.documentElement.classList.remove('overflow-hidden');
        state = null;
        if (opener && document.contains(opener)) opener.focus();
    }

    function isOpen() {
        return state !== null && !dialog().classList.contains('hidden');
    }

    function trapTab(event) {
        var items = Array.from(
            dialog().querySelectorAll('button, [href], input:not([type="hidden"]), select, textarea, [tabindex]:not([tabindex="-1"])')
        ).filter(function (item) {
            return !item.disabled && item.offsetParent !== null;
        });
        if (!items.length) return;
        var first = items[0];
        var last = items[items.length - 1];
        if (event.shiftKey && document.activeElement === first) {
            event.preventDefault();
            last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault();
            first.focus();
        }
    }

    document.addEventListener('click', function (event) {
        var target = event.target;
        if (!(target instanceof Element)) return;
        var openButton = target.closest('[data-image-edit-open]');
        if (openButton) {
            open(openButton);
            return;
        }
        var toggle = target.closest('[data-edit-toggle]');
        if (toggle) {
            setOriginal(toggle, toggle.getAttribute('aria-pressed') !== 'true');
            return;
        }
        if (!isOpen()) return;
        if (target.closest('[data-image-edit-cancel]')) close();
        else if (target.closest('#image-edit-auto')) autoCrop(target.closest('#image-edit-auto'));
        else if (target.closest('#image-edit-turn-left')) turn(-1);
        else if (target.closest('#image-edit-turn-right')) turn(1);
        else if (target.closest('#image-edit-whole')) {
            state.edit.crop = [0, 0, 1, 1];
            draw();
        } else if (target.closest('#image-edit-reset')) {
            state.edit = identity();
            draw();
        }
    });

    document.addEventListener('input', function (event) {
        if (!isOpen() || !(event.target instanceof Element) || event.target.id !== 'image-edit-straighten') return;
        state.edit = straightened(state.edit, parseFloat(event.target.value) || 0);
        draw();
    });

    document.addEventListener('keydown', function (event) {
        if (!isOpen()) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            close();
        } else if (event.key === 'Tab') {
            trapTab(event);
        }
    });

    // The crop box: pointer drags (mouse, pen, touch) and the arrow keys.
    document.addEventListener('pointerdown', function (event) {
        var box = event.target instanceof Element ? event.target.closest('#image-edit-crop') : null;
        if (!box || !isOpen()) return;
        var handle = event.target.dataset && event.target.dataset.h ? event.target.dataset.h : 'move';
        state.drag = { handle: handle, x: event.clientX, y: event.clientY, crop: state.edit.crop.slice() };
        box.setPointerCapture(event.pointerId);
        event.preventDefault();
        box.focus();
    });

    document.addEventListener('pointermove', function (event) {
        if (!state || !state.drag) return;
        var drag = state.drag;
        state.edit.crop = dragged(
            drag.crop,
            drag.handle,
            (event.clientX - drag.x) / state.width,
            (event.clientY - drag.y) / state.height
        );
        placeBox();
    });

    function endDrag() {
        if (!state || !state.drag) return;
        state.drag = null;
        draw();
    }
    document.addEventListener('pointerup', endDrag);
    document.addEventListener('pointercancel', endDrag);

    document.addEventListener('keydown', function (event) {
        if (!isOpen() || !(event.target instanceof Element) || event.target.id !== 'image-edit-crop') return;
        var steps = {
            ArrowLeft: [-KEY_STEP, 0],
            ArrowRight: [KEY_STEP, 0],
            ArrowUp: [0, -KEY_STEP],
            ArrowDown: [0, KEY_STEP],
        };
        var step = steps[event.key];
        if (!step) return;
        event.preventDefault();
        var crop = state.edit.crop;
        if (event.shiftKey) {
            // Shift and an arrow move the right / bottom edge: wider or narrower, taller or shorter.
            state.edit.crop = dragged(crop, step[0] ? 'e' : 's', step[0], step[1]);
        } else {
            state.edit.crop = dragged(crop, 'move', step[0], step[1]);
        }
        draw();
    });

    // -- Wiring ---------------------------------------------------------------------------------

    function init(root) {
        root.querySelectorAll('img[data-edit]').forEach(showEdited);
        // Controls that only work with this script stay hidden without it.
        root.querySelectorAll('[data-image-edit-open].hidden').forEach(function (button) {
            button.classList.remove('hidden');
        });
    }

    window.ztImageEdit = { render: render, parseEdit: parseEdit };
    document.addEventListener('DOMContentLoaded', function () {
        init(document);
    });
    document.addEventListener('htmx:load', function (event) {
        if (event.target instanceof Element) init(event.target);
    });
    if (document.readyState !== 'loading') init(document);
})();
