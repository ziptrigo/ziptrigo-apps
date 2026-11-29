/*
 * The Markdown message box of the send pages, the request page and a request's settings (issue
 * #356): `partials/message_field.html` wraps the textarea in the `ftMessageField` component, a
 * Write / Preview switch. Choosing Preview posts the text to the preview endpoint (the wrapper's
 * `data-preview-url`; `FT_PREVIEW_USER` or `FT_PREVIEW_ANON_IP`, 204 over the limit) and shows what
 * the recipient will see, rendered by the server with the very filter their page uses.
 *
 *  - The request is htmx's (`htmx.ajax` from the textarea); the wrapper's `hx-params` keeps the rest of the
 *    form (the password, the recipients) out of it: only `message` and the CSRF token are sent.
 *  - The preview is fetched when the tab is opened, not while typing: the text can't change while
 *    the preview shows (the textarea is hidden).
 *  - Over the rate limit the answer is a 204 and nothing is swapped; the pane then says so rather
 *    than keep a preview of older text.
 *  - A session that ended answers `HX-Redirect` to the sign-in page; that answer is stopped
 *    (`htmx:beforeOnLoad`) and the pane says so, so the form and its text are not lost.
 *  - A refused save puts `aria-invalid` on the textarea; if the Preview tab is showing, the field
 *    goes back to Write so the error is visible and the textarea can take the focus.
 *  - Without JavaScript the switch stays hidden and the plain textarea works.
 *
 * Loaded as a classic script (not `defer`) before Alpine starts, so `alpine:init` fires after it.
 */
document.addEventListener('alpine:init', function () {
    'use strict';

    window.Alpine.data('ftMessageField', function () {
        return {
            tab: 'write',

            setTab(tab) {
                if (tab === this.tab) return;
                this.tab = tab;
                if (tab === 'preview') {
                    this.refresh();
                } else {
                    this.$nextTick(() => this.$root.querySelector('textarea').focus());
                }
            },

            refresh() {
                const area = this.$root.querySelector('textarea');
                const pane = this.$refs.pane;
                pane.textContent = 'Rendering...';
                htmx.ajax('POST', this.$root.dataset.previewUrl, {
                    source: area, target: pane, swap: 'innerHTML',
                });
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
                const area = this.$root.querySelector('textarea');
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
