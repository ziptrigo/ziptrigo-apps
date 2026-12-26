/**
 * The full-screen viewer of the photo album page (issue #491): the part of `album.js`'s component
 * that shows one photo at a time. Previous and next (buttons, arrow keys, swipe), zoom (double tap
 * or click, pinch, + and -), slideshow, photo info and a link to the photo.
 *
 * The address follows the photo (`?photo=<id>`), so it can be shared and a reload keeps it. Opening
 * from the grid adds a step to the browser's history, so Back closes the viewer. A photo's thumbnail
 * is shown at once and replaced by the low-res copy when that has loaded; the slideshow waits for it.
 *
 * Loaded before `album.js`. It has no getters: the two halves are put together with `Object.assign`.
 */
window.albumViewer = function () {
    const SLIDE_MS = 5000;
    const MAX_ZOOM = 5;
    const TAP_ZOOM = 2.5;
    const SWIPE_PX = 50;
    const TAP_PX = 10;
    const DOUBLE_TAP_MS = 300;

    // The low-res copies loaded, or on their way: id -> promise of whether it worked.
    const loads = new Map();
    // The fingers (or the mouse button) down on the photo.
    const pointers = new Map();
    let base = '';
    let gesture = null;
    let lastTap = null;
    let slideTimer = null;
    let toastTimer = null;
    let copiedTimer = null;
    // Opened from the grid in this page: closing goes back in the history.
    let pushed = false;

    function distance(a, b) { return Math.hypot(a.x - b.x, a.y - b.y); }
    function middle(a, b) { return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }; }

    return {
        open: null,
        src: '',
        loading: false,
        info: false,
        playing: false,
        copied: false,
        toast: '',
        zoom: 1,
        panX: 0,
        panY: 0,
        canFullscreen: !!document.fullscreenEnabled,
        fullscreen: false,

        startViewer(pageAddress, asked) {
            base = pageAddress;
            window.addEventListener('popstate', () => this.followAddress());
            document.addEventListener('visibilitychange', () => {
                window.clearTimeout(slideTimer);
                if (!document.hidden) this.nextSlide();
            });
            document.addEventListener('fullscreenchange', () => {
                this.fullscreen = !!document.fullscreenElement;
            });
            if (!asked) return;
            const photo = this.find(asked);
            if (photo && photo.state === 'ready') this.show(photo.id);
            else window.history.replaceState(null, '', base);
        },

        current() { return this.open === null ? null : this.find(this.open); },
        position() {
            const ready = this.ready();
            return (ready.findIndex((p) => p.id === this.open) + 1) + ' of ' + ready.length;
        },
        // What the photo says about itself; what it doesn't say is left out.
        facts() {
            const p = this.current();
            if (!p) return [];
            return [
                ['Taken', p.taken],
                ['Camera', p.camera],
                ['Lens', p.lens],
                ['Exposure', p.exposure],
                ['Size', [p.width && p.height ? p.width + ' × ' + p.height : '', p.size]
                    .filter(Boolean).join(', ')],
                ['File', p.name],
            ].filter((fact) => fact[1]);
        },

        openFromGrid(photo) {
            window.history.pushState(null, '', base + '?photo=' + encodeURIComponent(photo.id));
            pushed = true;
            this.show(photo.id);
        },

        show(id) {
            const opening = this.open === null;
            const photo = this.find(id);
            window.clearTimeout(slideTimer);
            this.open = id;
            this.resetZoom();
            this.src = this.image(photo, 'thumb');
            this.loading = true;
            this.load(photo).then((worked) => {
                if (this.open !== id) return;
                this.loading = false;
                if (worked) this.src = this.image(photo, 'low');
                else this.say("The full-size view of this photo couldn't be loaded.");
                this.loadNeighbours();
                this.nextSlide();
            });
            if (!opening) return;
            document.body.style.overflow = 'hidden';
            this.focusClose(20);
        },
        // Alpine shows the viewer a frame or more later, and what is hidden takes no focus.
        focusClose(tries) {
            const close = this.$refs.close;
            if (this.open === null || !tries) return;
            close.focus();
            if (document.activeElement !== close) {
                window.setTimeout(() => this.focusClose(tries - 1), 30);
            }
        },

        load(photo) {
            if (!loads.has(photo.id)) {
                loads.set(photo.id, new Promise((resolve) => {
                    const img = new Image();
                    img.onload = () => resolve(true);
                    img.onerror = () => {
                        loads.delete(photo.id);  // Tried again the next time it is shown.
                        resolve(false);
                    };
                    img.src = this.image(photo, 'low');
                }));
            }
            return loads.get(photo.id);
        },

        neighbour(by) {
            const ready = this.ready();
            const at = ready.findIndex((p) => p.id === this.open);
            return ready[(at + by + ready.length) % ready.length];
        },
        loadNeighbours() {
            this.load(this.neighbour(1));
            this.load(this.neighbour(-1));
        },
        step(by) {
            const photo = this.neighbour(by);
            window.history.replaceState(null, '', base + '?photo=' + encodeURIComponent(photo.id));
            this.show(photo.id);
        },

        shut() {
            if (pushed) window.history.back();
            else window.history.replaceState(null, '', base);
            this.hide();
        },
        hide() {
            if (this.open === null) return;
            const id = this.open;
            pushed = false;
            this.pause();
            this.open = null;
            this.info = false;
            pointers.clear();
            document.body.style.overflow = '';
            if (document.fullscreenElement) document.exitFullscreen();
            this.$nextTick(() => {
                const tile = document.getElementById('photo-' + id);
                if (tile) tile.focus();
            });
        },
        // Back and Forward.
        followAddress() {
            const photo = this.find(new URLSearchParams(window.location.search).get('photo'));
            if (!photo || photo.state !== 'ready') {
                this.hide();
                return;
            }
            pushed = true;
            this.show(photo.id);
        },

        // -- Slideshow ------------------------------------------------------------------------

        togglePlay() {
            this.playing = !this.playing;
            if (this.playing) this.nextSlide();
            else window.clearTimeout(slideTimer);
        },
        pause() {
            this.playing = false;
            window.clearTimeout(slideTimer);
        },
        nextSlide() {
            window.clearTimeout(slideTimer);
            if (!this.playing || this.loading || document.hidden) return;
            slideTimer = window.setTimeout(() => this.step(1), SLIDE_MS);
        },

        // -- Buttons --------------------------------------------------------------------------

        toggleFullscreen() {
            if (document.fullscreenElement) document.exitFullscreen();
            else this.$refs.viewer.requestFullscreen().catch(() => { this.canFullscreen = false; });
        },
        async copyLink() {
            const link = window.location.origin + base + '?photo=' + encodeURIComponent(this.open);
            try {
                await navigator.clipboard.writeText(link);
            } catch (e) {
                this.say("The link couldn't be copied. It is in the address bar.");
                return;
            }
            this.copied = true;
            this.say('Link to this photo copied');
            window.clearTimeout(copiedTimer);
            copiedTimer = window.setTimeout(() => { this.copied = false; }, 1500);
        },
        say(text) {
            this.toast = text;
            window.clearTimeout(toastTimer);
            toastTimer = window.setTimeout(() => { this.toast = ''; }, 3000);
        },

        keys(event) {
            if (this.open === null || event.ctrlKey || event.metaKey || event.altKey) return;
            const act = {
                Escape: () => this.shut(),
                ArrowLeft: () => this.step(-1),
                ArrowRight: () => this.step(1),
                '+': () => this.zoomTo(this.zoom * 1.5, { x: 0, y: 0 }),
                '=': () => this.zoomTo(this.zoom * 1.5, { x: 0, y: 0 }),
                '-': () => this.zoomTo(this.zoom / 1.5, { x: 0, y: 0 }),
            }[event.key];
            if (!act) return;
            event.preventDefault();
            act();
        },
        trap(event) {
            const buttons = Array.from(this.$refs.viewer.querySelectorAll('button'))
                .filter((b) => b.offsetParent !== null);
            const first = buttons[0];
            const last = buttons[buttons.length - 1];
            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus();
            }
        },

        // -- Zoom, pan and swipe ----------------------------------------------------------------

        resetZoom() {
            this.zoom = 1;
            this.panX = 0;
            this.panY = 0;
        },
        // `at`, from the middle of the photo's area, stays under the finger.
        zoomTo(zoom, at) {
            const next = Math.min(MAX_ZOOM, Math.max(1, zoom));
            const ratio = next / this.zoom;
            this.zoom = next;
            this.moveTo(at.x - (at.x - this.panX) * ratio, at.y - (at.y - this.panY) * ratio);
        },
        moveTo(x, y) {
            const stage = this.$refs.stage;
            const mostX = (this.zoom - 1) * stage.clientWidth / 2;
            const mostY = (this.zoom - 1) * stage.clientHeight / 2;
            this.panX = Math.min(mostX, Math.max(-mostX, x));
            this.panY = Math.min(mostY, Math.max(-mostY, y));
        },
        pointAt(event) {
            const box = this.$refs.stage.getBoundingClientRect();
            return {
                x: event.clientX - box.left - box.width / 2,
                y: event.clientY - box.top - box.height / 2,
            };
        },
        pointerDown(event) {
            if (event.pointerType === 'mouse' && event.button !== 0) return;
            this.$refs.stage.setPointerCapture(event.pointerId);
            pointers.set(event.pointerId, this.pointAt(event));
            const points = Array.from(pointers.values());
            if (points.length === 1) {
                gesture = { from: points[0], panX: this.panX, panY: this.panY, pinched: false };
            } else if (points.length === 2) {
                gesture = {
                    pinched: true, apart: distance(points[0], points[1]), zoom: this.zoom,
                    middle: middle(points[0], points[1]),
                };
            }
        },
        pointerMove(event) {
            if (!pointers.has(event.pointerId) || !gesture) return;
            pointers.set(event.pointerId, this.pointAt(event));
            const points = Array.from(pointers.values());
            if (points.length === 2 && gesture.apart) {
                const now = middle(points[0], points[1]);
                this.zoomTo(gesture.zoom * distance(points[0], points[1]) / gesture.apart, now);
                this.moveTo(
                    this.panX + now.x - gesture.middle.x, this.panY + now.y - gesture.middle.y
                );
                gesture.middle = now;
            } else if (points.length === 1 && !gesture.pinched && this.zoom > 1) {
                this.moveTo(
                    gesture.panX + points[0].x - gesture.from.x,
                    gesture.panY + points[0].y - gesture.from.y
                );
            }
        },
        pointerUp(event) {
            const point = pointers.get(event.pointerId);
            pointers.delete(event.pointerId);
            // The finger left after a pinch neither swipes nor taps.
            if (!point || !gesture || gesture.pinched || event.type === 'pointercancel') return;
            const x = point.x - gesture.from.x;
            const y = point.y - gesture.from.y;
            if (Math.hypot(x, y) < TAP_PX) {
                const now = Date.now();
                if (lastTap && now - lastTap.at < DOUBLE_TAP_MS && distance(lastTap.point, point) < 30) {
                    lastTap = null;
                    if (this.zoom > 1) this.resetZoom();
                    else this.zoomTo(TAP_ZOOM, point);
                } else {
                    lastTap = { at: now, point: point };
                }
            } else if (this.zoom === 1 && Math.abs(x) > SWIPE_PX && Math.abs(x) > Math.abs(y)) {
                this.step(x < 0 ? 1 : -1);
            }
        },
    };
};
