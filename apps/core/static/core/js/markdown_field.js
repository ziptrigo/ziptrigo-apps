/*
 * The `markdownField` Alpine component (issue #436; it is file transfer's message box of issue #356,
 * generalised): a textarea with a Write / Preview switch, shared by every product with a Markdown
 * text box. File transfer's message, To-do's description and comments use it through
 * `{% markdown_field %}` (`core/templatetags/markdown_field.py`, markup in
 * `core/components/markdown_field.html`). Choosing Preview posts the text to the preview endpoint
 * the page gives (the wrapper's `data-preview-url`; each product has its own, since the references,
 * the profile and the rate limit are the product's, see `apps/core/markdown_preview.py`) and shows
 * what the server renders with the very code the saved text is shown with.
 *
 *  - The request is htmx's (`htmx.ajax` from the textarea). The wrapper's `hx-params` keeps the rest
 *    of the form (a password, the recipients, other fields) out of it: only the text, sent as the
 *    parameter named by `data-preview-param` (default `text`), and the CSRF token are posted.
 *  - The preview is fetched when the tab is opened, not while typing: the text can't change while
 *    the preview shows (the textarea is hidden).
 *  - Over the rate limit the answer is a 204 and nothing is swapped; the pane then says so rather
 *    than keep a preview of older text.
 *  - A session that ended answers `HX-Redirect` to the sign-in page; that answer is stopped
 *    (`htmx:beforeOnLoad`) and the pane says so, so the form and its text are not lost.
 *  - A refused save puts `aria-invalid` on the textarea; if the Preview tab is showing, the field
 *    goes back to Write so the error is visible and the textarea can take the focus.
 *  - Resetting the form (To-do's Cancel and Escape do) goes back to Write.
 *  - With `data-submit-shortcut`, Ctrl+Enter / Cmd+Enter anywhere in the field submits the form,
 *    from the textarea and from the preview alike.
 *  - Without JavaScript the switch stays hidden and the plain textarea works.
 *
 * The pane carries `data-markdown-pane`: scripts that enable what a rendered text holds (To-do's
 * checklist boxes) skip it, a preview is never interactive.
 *
 * Loaded as a classic script (not `defer`) before Alpine starts, so `alpine:init` fires after it.
 */
document.addEventListener('alpine:init', function () {
    'use strict';

    window.Alpine.data('markdownField', function () {
        return {
            tab: 'write',

            init() {
                const form = this.$root.closest('form');
                if (form) form.addEventListener('reset', () => { this.tab = 'write'; });
            },

            area() {
                return this.$root.querySelector('textarea');
            },

            setTab(tab) {
                if (tab === this.tab) return;
                this.tab = tab;
                if (tab === 'preview') {
                    this.refresh();
                } else {
                    this.$nextTick(() => this.area().focus());
                }
            },

            refresh() {
                const area = this.area();
                const pane = this.$refs.pane;
                const values = {};
                values[this.$root.dataset.previewParam || 'text'] = area.value;
                pane.textContent = 'Rendering...';
                htmx.ajax('POST', this.$root.dataset.previewUrl, {
                    source: area, target: pane, swap: 'innerHTML', values: values,
                });
            },

            submitForm() {
                const form = this.$root.closest('form');
                if (form) form.requestSubmit();
            },

            beforeOnLoad(event) {
                const xhr = event.detail && event.detail.xhr;
                if (!xhr || !xhr.getResponseHeader('HX-Redirect')) return;
                event.preventDefault();
                if (this.tab === 'preview') {
                    this.$refs.pane.textContent = 'Your session has ended. Sign in again to preview.';
                }
            },

            settled(event) {
                // A refused save (field_errors.js marks the textarea) while the textarea is hidden.
                if (this.tab !== 'preview' || this.$refs.pane.contains(event.target)) return;
                const area = this.area();
                if (area && area.getAttribute('aria-invalid') === 'true') {
                    this.tab = 'write';
                    this.$nextTick(() => area.focus());
                }
            },

            afterRequest(event) {
                const xhr = event.detail && event.detail.xhr;
                if (!xhr || this.tab !== 'preview') return;
                if (xhr.status === 204) {
                    this.$refs.pane.textContent = 'The preview is busy. Switch back and try again in a moment.';
                } else if (!event.detail.successful) {
                    this.$refs.pane.textContent = 'The preview could not be loaded.';
                }
            },
        };
    });
});
