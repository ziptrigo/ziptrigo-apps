/*
 * Files on a comment (the comment forms of the task page, `comment_files_field.html`). The upload
 * engine is `todo/js/uploader.js`, loaded before this; each file is uploaded as soon as it is picked,
 * as a draft for a comment (`for_comment`), and a finished one becomes a chip holding a hidden
 * `attachment_ids` input and a box with its name (`file_name_<id>`, without the extension), so
 * submitting the form saves it with the comment, renamed if the box was changed. Removing a chip asks the
 * server to delete the draft (`discard`; one that is never saved is also swept after a day). The
 * form's submit button is disabled while a file is still uploading, and a submit that gets through
 * anyway (Ctrl+Enter) is stopped. An image pasted from the clipboard while the focus is in the form is
 * added like a picked file (`core/js/clipboard_paste.js`, loaded before this).
 *
 * The comments section is swapped by htmx after every action, so the forms are wired from
 * `htmx:load` (which also fires for the first render) as well as on DOMContentLoaded.
 */
(function () {
    'use strict';

    const NIL_UUID = '00000000-0000-0000-0000-000000000000';

    // `apps.core.services.filenames.split_extension`: a final `.` and 1 to 10 letters or digits,
    // after at least one other character.
    function splitExtension(name) {
        const match = /\.[A-Za-z0-9]{1,10}$/.exec(name);
        if (!match || match.index === 0) return [name, ''];
        return [name.slice(0, match.index), match[0]];
    }

    // A finished file: its name in a box (`file_name_<id>`, the name without the extension, which
    // the server keeps), so it can be renamed before the comment is saved.
    function chip(file, hiddenValue, onRemove) {
        const li = TodoUploader.el('li', 'flex items-center gap-2 text-sm');
        const icon = TodoUploader.el('i', 'fas fa-paperclip w-4 text-center text-sage-400');
        icon.setAttribute('aria-hidden', 'true');
        const parts = splitExtension(file.filename);
        const name = TodoUploader.el('span', 'flex min-w-0 flex-1 items-center gap-1');
        const box = document.createElement('input');
        box.type = 'text';
        box.name = 'file_name_' + hiddenValue;
        box.value = parts[0];
        box.maxLength = 255;
        box.required = true;
        box.autocomplete = 'off';
        box.setAttribute('aria-label', 'Name of ' + file.filename);
        box.className = 'min-w-0 flex-1 rounded-md border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-2 py-0.5 text-sm text-gray-900 dark:text-gray-100';
        name.appendChild(box);
        if (parts[1]) {
            name.appendChild(TodoUploader.el('span', 'text-gray-500 dark:text-gray-400 whitespace-nowrap', parts[1]));
        }
        const size = TodoUploader.el('span', 'text-xs text-gray-500 dark:text-gray-400 whitespace-nowrap', TodoUploader.formatSize(file.size_bytes));
        const remove = TodoUploader.el('button', 'text-xs text-red-600 dark:text-red-400 hover:underline rounded-md', 'Remove');
        remove.type = 'button';
        remove.setAttribute('aria-label', 'Remove ' + file.filename);
        const input = document.createElement('input');
        input.type = 'hidden';
        input.name = 'attachment_ids';
        input.value = hiddenValue;
        remove.addEventListener('click', function () {
            li.remove();
            onRemove();
        });
        li.append(icon, name, size, remove, input);
        return li;
    }

    function init(box) {
        if (box.dataset.filesReady === '1') return;
        box.dataset.filesReady = '1';

        const form = box.closest('form');
        const pick = box.querySelector('[data-files-pick]');
        const input = box.querySelector('[data-files-input]');
        const attached = box.querySelector('[data-files-attached]');
        const uploads = box.querySelector('[data-files-uploads]');
        const submit = form ? form.querySelector('button[type="submit"]') : null;
        const completeUrl = box.dataset.completeUrl;
        const cancelUrl = box.dataset.cancelUrl;
        const discardUrl = box.dataset.discardUrl;

        const uploader = TodoUploader.create({
            startUrl: box.dataset.startUrl,
            startExtra: { for_comment: true },
            completeUrl: function (id) { return completeUrl.replace(NIL_UUID, id); },
            cancelUrl: function (id) { return cancelUrl.replace(NIL_UUID, id); },
            listEl: uploads,
            maxBytes: parseInt(box.dataset.maxBytes, 10),
            // This form's "Shrink images" box (a pasted image follows it too).
            getShrink: function () {
                const shrink = box.querySelector('[data-files-shrink]');
                return shrink ? shrink.checked : undefined;
            },
            onUploaded: function (item, data) {
                item.row.li.remove();
                attached.appendChild(chip(data, data.attachment_id, function () {
                    TodoUploader.postJson(discardUrl.replace(NIL_UUID, data.attachment_id), {})
                        .catch(function () { /* swept after a day */ });
                }));
            },
            onChange: function () {
                if (submit) submit.disabled = uploader.busy();
            },
        });

        if (box.dataset.frozen !== 'true') {
            pick.addEventListener('click', function () { input.click(); });
            input.addEventListener('change', function () {
                if (input.files && input.files.length) uploader.addFiles(input.files);
                input.value = '';
            });
            // Core's `clipboard_paste.js`: an image pasted while the focus is anywhere in this form
            // (the text box included; a paste of text there is left alone) becomes a file of the comment.
            if (window.initClipboardPaste) {
                initClipboardPaste(uploader.addFiles, {
                    within: form || box,
                    hint: box.querySelector('[data-paste-hint]'),
                });
            }
        }
        if (form) {
            // Capture phase on the form itself runs before htmx's own submit listener.
            form.addEventListener('submit', function (event) {
                if (uploader.busy()) {
                    event.preventDefault();
                    event.stopImmediatePropagation();
                }
            }, true);
        }
    }

    function initAll(root) {
        if (!window.TodoUploader || !root || !root.querySelectorAll) return;
        if (root.matches && root.matches('[data-comment-files]')) init(root);
        root.querySelectorAll('[data-comment-files]').forEach(init);
    }

    document.addEventListener('htmx:load', function (event) { initAll(event.target); });
    document.addEventListener('DOMContentLoaded', function () { initAll(document); });
    if (document.readyState !== 'loading') initAll(document);
})();
