/*
 * Merging receipts (issue #383), in the browser:
 *
 * - `receiptSelection` (the dashboard): which rows are ticked, kept across the refreshes of the
 *   list (the three-second poll, a filter, another page), and "Merge into one receipt", which
 *   fetches the dialog for the ticked receipts into #merge-modal.
 * - `ztMergeMove` (the dialog): moves a page up or down in the list of pages and numbers them
 *   again; the form's own `change` event then refreshes the "will read" block.
 *
 * Loaded as a classic script (not deferred), so the `alpine:init` listener exists before Alpine
 * starts.
 */
document.addEventListener('alpine:init', function () {
    Alpine.data('receiptSelection', function () {
        return {
            selected: [],
            get count() {
                return this.selected.length;
            },
            boxes() {
                return Array.from(this.$root.querySelectorAll('input[type="checkbox"][data-merge-select]'));
            },
            init() {
                this.$root.addEventListener('change', (event) => {
                    const box = event.target;
                    if (!(box instanceof HTMLInputElement) || !box.matches('[data-merge-select]')) return;
                    this.selected = this.selected.filter((id) => id !== box.value);
                    if (box.checked) this.selected.push(box.value);
                });
                // The list is replaced by htmx (a poll, a filter, a page): tick what is selected again.
                document.body.addEventListener('htmx:afterSettle', () => this.restore());
                this.restore();
            },
            restore() {
                const boxes = this.boxes();
                // A receipt that can't be merged now (it is being read again: its box is disabled)
                // is no longer selected, so the count and "Merge" never include it. Receipts on
                // other pages have no box here and stay selected.
                const blocked = new Set(boxes.filter((box) => box.disabled).map((box) => box.value));
                this.selected = this.selected.filter((id) => !blocked.has(id));
                boxes.forEach((box) => {
                    box.checked = this.selected.includes(box.value);
                });
            },
            clear() {
                this.selected = [];
                this.restore();
            },
            openMerge() {
                if (this.selected.length < 2) return;
                const query = this.selected.map((id) => 'ids=' + encodeURIComponent(id)).join('&');
                htmx.ajax('GET', this.$root.dataset.mergeUrl + '?' + query, {
                    target: '#merge-modal',
                    swap: 'innerHTML',
                });
            },
        };
    });
});

window.ztMergeNumber = function (list) {
    Array.from(list.children).forEach(function (item, index) {
        const badge = item.querySelector('[data-page-number]');
        if (badge) badge.textContent = String(index + 1);
        const up = item.querySelector('[data-move-up]');
        const down = item.querySelector('[data-move-down]');
        if (up) up.disabled = index === 0;
        if (down) down.disabled = index === list.children.length - 1;
    });
};

window.ztMergeMove = function (button, delta) {
    const item = button.closest('li');
    if (!item) return;
    const list = item.parentElement;
    const sibling = delta < 0 ? item.previousElementSibling : item.nextElementSibling;
    if (!sibling) return;
    if (delta < 0) list.insertBefore(item, sibling);
    else list.insertBefore(sibling, item);
    window.ztMergeNumber(list);
    const live = document.getElementById('merge-live');
    if (live) live.textContent = 'Moved to page ' + (Array.from(list.children).indexOf(item) + 1);
    const again = delta < 0 ? item.querySelector('[data-move-up]') : item.querySelector('[data-move-down]');
    (again && !again.disabled ? again : button).focus();
    list.closest('form').dispatchEvent(new Event('change', { bubbles: true }));
};

/*
 * The page thumbnails of a merged receipt (`partials/page_strip.html`, issue #383): drag one by its
 * handle, or press the arrow keys on a focused handle, to change the page order (core's
 * `initSortableList`, loaded deferred before DOMContentLoaded). The new order, as the pages' current
 * numbers, is posted to the list's `data-reorder-url` with `current`, the page the preview shows;
 * the answer is an `HX-Redirect` to the page showing that same file at its new number. A refusal
 * (422) puts its message in #page-order-msg and the thumbnails go back where they were.
 */
(function () {
    'use strict';

    function cookie(name) {
        const match = document.cookie.match(new RegExp('(?:^|; )' + name + '=([^;]*)'));
        return match ? decodeURIComponent(match[1]) : '';
    }

    function wire(list) {
        if (typeof window.initSortableList !== 'function') return;
        const slot = document.getElementById('page-order-msg');
        const numbers = function () {
            return Array.from(list.querySelectorAll(':scope > [data-order-number]')).map(function (item) {
                return item.dataset.orderNumber;
            });
        };
        const saved = numbers();
        let busy = false;
        const problem = '<p class="text-red-600 dark:text-red-400" role="alert">Could not save the new order.</p>';

        function restore() {
            const byNumber = {};
            list.querySelectorAll(':scope > [data-order-number]').forEach(function (item) {
                byNumber[item.dataset.orderNumber] = item;
            });
            saved.forEach(function (number) {
                if (byNumber[number]) list.appendChild(byNumber[number]);
            });
        }

        function setBusy(on) {
            busy = on;
            // A drag or an arrow key while a save is in flight would be dropped: no input then.
            list.style.pointerEvents = on ? 'none' : '';
            list.setAttribute('aria-busy', on ? 'true' : 'false');
        }

        list.addEventListener('keydown', function (event) {
            if (busy) { event.preventDefault(); event.stopPropagation(); }
        }, true);

        function fail(html) {
            restore();
            if (slot) slot.innerHTML = html || problem;
            setBusy(false);
        }

        function save() {
            const order = numbers();
            if (busy || order.join() === saved.join()) return;
            setBusy(true);
            const body = new URLSearchParams();
            order.forEach(function (number) { body.append('order', number); });
            body.append('current', list.dataset.current || '1');
            // `HX-Request` makes the view answer with its message partial and an `HX-Redirect`.
            fetch(list.dataset.reorderUrl, {
                method: 'POST',
                headers: {
                    'X-CSRFToken': cookie('csrftoken'),
                    'HX-Request': 'true',
                    'Content-Type': 'application/x-www-form-urlencoded',
                },
                body: body,
                credentials: 'same-origin',
            }).then(function (response) {
                const target = response.headers.get('HX-Redirect');
                if (response.ok && target) {
                    window.location.assign(target);
                    return null;
                }
                // Only our own 422 / 429 message partials are shown; anything else is a generic line.
                if (response.status === 422 || response.status === 429) {
                    return response.text().then(fail);
                }
                fail('');
                return null;
            }).catch(function () { fail(''); });
        }

        window.initSortableList(list, {
            handle: '.drag-handle',
            item: '[data-order-number]',
            horizontalKeys: true,
            label: function (handle) { return handle.dataset.name || 'Page'; },
            onReorder: save,
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('[data-page-order]').forEach(wire);
    });
})();
