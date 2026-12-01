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
