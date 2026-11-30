/*
 * W-9 Tracker's settings page (the accounting contacts), loaded deferred after SortableJS and core's
 * `initSortableList` (`core/partials/sortable_script.html`). Wired from `htmx.onLoad`, so it also
 * covers what htmx swaps in:
 *
 *  - Drag and drop. The list (`data-sortable`) is made sortable with core's `initSortableList`
 *    (SortableJS by the `.drag-handle`, arrow keys on the focused handle, announcements); the new
 *    order of the rows' `data-sort-id`s is posted to `data-reorder-url` as `ids[]`. A refusal's message
 *    goes to `data-msg`.
 *  - `w9CancelEdit(form, slot)`: Cancel / Escape on an inline editor throws away what was typed.
 */
(function () {
    'use strict';

    window.w9CancelEdit = function (form, slot) {
        if (form && form.reset) form.reset();
        const message = slot ? document.querySelector(slot) : null;
        if (message) message.replaceChildren();
    };

    function showProblem(list, html) {
        const slot = document.querySelector(list.dataset.msg || '#w9-contact-msg');
        if (slot) slot.innerHTML = html;
    }

    function getCookie(name) {
        const match = document.cookie.match(new RegExp('(?:^|; )' + name + '=([^;]*)'));
        return match ? decodeURIComponent(match[1]) : '';
    }

    function postOrder(list) {
        const body = new URLSearchParams();
        list.querySelectorAll(':scope > [data-sort-id]').forEach(function (row) {
            body.append('ids[]', row.dataset.sortId);
        });
        // `HX-Request` makes the view answer a refusal with its message partial.
        fetch(list.dataset.reorderUrl, {
            method: 'POST',
            headers: {
                'X-CSRFToken': getCookie('csrftoken'),
                'HX-Request': 'true',
                'Content-Type': 'application/x-www-form-urlencoded',
            },
            body: body,
            credentials: 'same-origin',
        }).then(function (response) {
            if (!response.ok) return response.text().then(function (html) { showProblem(list, html); });
            showProblem(list, '');
        }).catch(function () {
            showProblem(list, '<p class="text-red-600 dark:text-red-400" role="alert">Could not save the new order.</p>');
        });
    }

    function makeSortable(list) {
        if (typeof window.initSortableList !== 'function') return;
        window.initSortableList(list, {
            handle: '.drag-handle',
            item: '[data-sort-id]',
            label: function (handle) { return handle.dataset.name || 'Item'; },
            onReorder: postOrder,
        });
    }

    htmx.onLoad(function (root) {
        const scope = root.querySelectorAll ? root : document;
        scope.querySelectorAll('[data-sortable]').forEach(makeSortable);
        if (root.matches && root.matches('[data-sortable]')) makeSortable(root);
    });
})();
