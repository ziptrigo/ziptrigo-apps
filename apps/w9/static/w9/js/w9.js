/*
 * W-9 Tracker's dashboard: which rows are ticked, for the bulk bar. The checkboxes belong to a hidden
 * form (`#w9-bulk`, through their `form` attribute) that the bar's button includes in its request, so
 * the filter form around the list never sends them.
 *
 * Loaded as a classic script (not deferred), so the `alpine:init` listener exists before Alpine
 * starts.
 */
document.addEventListener('alpine:init', function () {
    Alpine.data('w9Selection', function () {
        return {
            count: 0,
            boxes() {
                return Array.from(this.$root.querySelectorAll('input[type="checkbox"][name="ids"]'));
            },
            update() {
                this.count = this.boxes().filter((box) => box.checked).length;
            },
            clear() {
                this.boxes().forEach((box) => { box.checked = false; });
                this.update();
            },
        };
    });
});
