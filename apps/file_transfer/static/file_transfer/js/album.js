/**
 * The photo album page (issue #491, `album.html`): the grid, its order, and the photos still being
 * prepared, which are asked for again (`album/`, JSON) less and less often until they are done. The
 * full-screen viewer is `album_viewer.js`; both make up the one Alpine component `photoAlbum`.
 *
 * File names and camera texts come from strangers: the template only binds them as text and
 * attributes, and an image's address is built from the photo's id.
 */
document.addEventListener('alpine:init', function () {
    const POLL_FIRST_MS = 3000;
    const POLL_MOST_MS = 30000;
    // Asking gives up after this long with no photo finished.
    const POLL_GIVE_UP_MS = 30 * 60 * 1000;
    // The waits before a thumbnail that failed is asked for again.
    const RETRY_MS = [3000, 15000];

    Alpine.data('photoAlbum', function () {
        const data = JSON.parse(document.getElementById('album-data').textContent);
        let base = '';
        let retries = 0;
        let pollTimer = null;
        let pollDelay = POLL_FIRST_MS;
        let progressAt = Date.now();
        let sort = 'sender';

        const page = {
            photos: data.photos,
            cover: data.cover,
            notice: '',

            init() {
                // Not the page's address: a wrong password is answered at another one.
                base = this.$root.dataset.base;
                this.orders = Object.assign({ sender: data.photos.map((p) => p.id) }, data.orders);
                document.addEventListener('visibilitychange', () => {
                    if (document.hidden) window.clearTimeout(pollTimer);
                    else {
                        // The time away doesn't count as time without progress.
                        progressAt = Date.now();
                        pollDelay = POLL_FIRST_MS;
                        this.poll();
                    }
                });
                window.addEventListener('online', () => {
                    this.photos.filter((p) => p.lost).forEach((p) => this.thumbAgain(p));
                });
                this.poll();
                this.startViewer(base, this.$root.dataset.photo);
            },

            image(photo, size) {
                return base + 'album/' + encodeURIComponent(photo.id) + '/' + size + '/';
            },

            ready() { return this.photos.filter((p) => p.state === 'ready'); },
            find(id) { return this.photos.find((p) => p.id === id); },
            coverPhoto() {
                const photo = this.find(this.cover);
                return photo && photo.state === 'ready' ? photo : null;
            },
            ratio(photo) { return photo.width && photo.height ? photo.width / photo.height : 1; },

            sortBy(order) {
                sort = order in this.orders ? order : 'sender';
                const place = new Map(this.orders[sort].map((id, index) => [id, index]));
                this.photos = this.photos.slice().sort((a, b) => place.get(a.id) - place.get(b.id));
            },

            // A thumbnail that fails is asked for twice more, then the photo's name stands in for it
            // until the connection is back or the photo loads full screen.
            thumbFailed(photo) {
                const wait = RETRY_MS[photo.tries || 0];
                photo.tries = (photo.tries || 0) + 1;
                if (wait) window.setTimeout(() => this.retryThumb(photo), wait);
                else photo.lost = true;
            },
            retryThumb(photo) {
                retries += 1;
                photo.again = '?again=' + retries;  // A new address, or the image isn't asked for.
            },
            thumbAgain(photo) {
                photo.tries = 0;
                photo.lost = false;
                this.retryThumb(photo);
            },

            poll() {
                window.clearTimeout(pollTimer);
                if (document.hidden || !this.photos.some((p) => p.state === 'preparing')) return;
                if (Date.now() - progressAt > POLL_GIVE_UP_MS) {
                    this.notice = "Some photos aren't ready yet. Reload the page to check again.";
                    return;
                }
                pollTimer = window.setTimeout(() => this.refresh(), pollDelay);
            },

            async refresh() {
                let response = null;
                try {
                    response = await fetch(base + 'album/');
                } catch (e) { /* no connection: asked again later */ }
                if (response && (response.status === 403 || response.status === 404)) {
                    this.notice = 'This album has changed or is no longer available. Reload the page.';
                    return;
                }
                const answer = response && response.ok ? await response.json().catch(() => null) : null;
                const before = this.photos.filter((p) => p.state === 'preparing').length;
                if (answer) {
                    this.cover = answer.cover;
                    this.orders = Object.assign(
                        { sender: answer.photos.map((p) => p.id) }, answer.orders
                    );
                    // The objects are kept: a photo that is shown isn't drawn again.
                    this.photos = answer.photos.map((p) => Object.assign(this.find(p.id) || {}, p));
                    this.sortBy(sort);
                }
                if (this.photos.filter((p) => p.state === 'preparing').length !== before) {
                    pollDelay = POLL_FIRST_MS;
                    progressAt = Date.now();
                } else {
                    pollDelay = Math.min(pollDelay * 1.5, POLL_MOST_MS);
                }
                this.poll();
            },
        };
        return Object.assign(page, window.albumViewer());
    });
});
