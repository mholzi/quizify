(function () {
    'use strict';

    var _t;

    // Serialize writes so a slow response cannot undo a later slider position.
    var zoomWrites = Promise.resolve();
    var selectionWrites = Promise.resolve();
    var flushZoom = function () {};

    async function initCastPicker() {
        var box = document.getElementById('native-cast');
        if (!box || box.dataset.busy) return;
        var list = document.getElementById('cast-display');
        var controls = document.getElementById('cast-controls');
        var buttons = controls.querySelectorAll('[data-cast]');
        var status = document.getElementById('cast-status');
        var previous = list.value;
        box.hidden = true;
        box.dataset.busy = '1';
        var zoomPanel = document.getElementById('cast-zoom');
        async function request(player, action, percent) {
            var token = await window.QuizifyUtils.getHaAccessToken();
            if (!token) return {status: 'signin'};
            var url = '/api/quizify/cast' + (player ? '?entity_id=' + encodeURIComponent(player) : '');
            if (player) url += '&action=' + encodeURIComponent(action);
            if (action === 'zoom') url += '&percent=' + percent;
            var response = await fetch(url, {
                method: player ? 'POST' : 'GET',
                keepalive: action === 'select',
                headers: {Authorization: 'Bearer ' + token},
                cache: 'no-store'
            });
            if (response.status === 401) return {status: 'signin'};
            return response.json();
        }
        var castMessages = {
            busy: 'dashboard.cast_busy',
            failed: 'dashboard.cast_failed',
            ready: 'dashboard.cast_ready',
            selectionFailed: 'dashboard.cast_selectionFailed',
            sending: 'dashboard.cast_sending',
            sent: 'dashboard.cast_sent',
            signin: 'dashboard.cast_signin',
            timeout: 'dashboard.cast_timeout',
            unavailable: 'dashboard.cast_unavailable',
            unsupported: 'dashboard.cast_unsupported',
            waiting: 'dashboard.cast_waiting',
        };
        function report(key) {
            status.textContent = _t(castMessages[key] || castMessages.failed);
        }
        list.hidden = controls.hidden = zoomPanel.hidden = true;
        try {
            flushZoom();
            await Promise.all([zoomWrites, selectionWrites]);
            var data = await request();
            box.hidden = false;
            if (!data.players || !data.players.length) {
                report(data.status || 'unavailable');
                return;
            }
            list.replaceChildren();
            var preferred = data.players.find(function (player) { return player.selected; });
            if (preferred) previous = preferred.id;
            data.players.forEach(function (player) {
                list.add(new Option(player.name, player.id, false, previous === player.id));
            });
            status.textContent = '';
            list.hidden = controls.hidden = false;
            function rememberSelection(id) {
                selectionWrites = selectionWrites.then(async function () {
                    try {
                        var result = await request(id, 'select');
                        if (result.status === 'sent') return;
                    } catch (e) { /* The current selection still works locally. */ }
                    if (list.value === id && !box.dataset.busy) report('selectionFailed');
                });
            }
            var slider = document.getElementById('cast-zoom-range');
            var reset = document.getElementById('cast-zoom-reset');
            var zoomError = document.getElementById('cast-zoom-error');
            var zoomTimer;
            var dirty;
            function renderZoom(value) {
                slider.value = value;
                slider.setAttribute('aria-valuetext', value + '%');
                document.getElementById('cast-zoom-value').textContent = value + '%';
                document.getElementById('cast-zoom-hint').hidden = value <= 100;
                reset.disabled = value === 100;
            }
            function showZoom() {
                var player = data.players.find(function (item) { return item.id === list.value; });
                zoomPanel.hidden = !player || !Number.isInteger(player.zoom);
                if (!zoomPanel.hidden) {
                    renderZoom(player.zoom);
                    zoomError.hidden = !player.zoomFailed;
                }
            }
            flushZoom = function () {
                clearTimeout(zoomTimer);
                if (!dirty) return;
                var player = dirty;
                var value = player.zoom;
                dirty = null;
                zoomWrites = zoomWrites.then(async function () {
                    var saved = false;
                    try {
                        saved = (await request(player.id, 'zoom', value)).status === 'sent';
                    } catch (e) { /* Report a failed save beside the slider. */ }
                    if (player.zoom !== value) return;
                    player.zoomFailed = !saved;
                    if (list.value === player.id) zoomError.hidden = saved;
                });
            };
            slider.oninput = function () {
                dirty = data.players.find(function (item) { return item.id === list.value; });
                dirty.zoom = Number(slider.value);
                renderZoom(dirty.zoom);
                zoomError.hidden = true;
                clearTimeout(zoomTimer);
                zoomTimer = setTimeout(flushZoom, 180);
            };
            slider.onchange = flushZoom;
            reset.onclick = function () {
                slider.value = 100;
                slider.oninput();
                flushZoom();
            };
            list.onchange = function () {
                flushZoom();
                rememberSelection(list.value);
                status.textContent = '';
                showZoom();
            };
            showZoom();
            var pending = new Set();
            var latest = 0;
            function updateControls() {
                list.disabled = pending.size > 0;
                if (list.disabled) box.dataset.busy = '1';
                else delete box.dataset.busy;
                buttons.forEach(function (button) {
                    var interrupt = ['stop', 'off'].includes(button.dataset.cast);
                    button.disabled = list.disabled &&
                        !(interrupt && pending.size === 1 && pending.has('start'));
                });
            }
            async function runAction() {
                var action = this.dataset.cast;
                var sequence = ++latest;
                pending.add(action);
                updateControls();
                report(action === 'start' ? 'waiting' : 'sending');
                try {
                    if (action === 'start') {
                        // Starting with the initially highlighted TV also counts as choosing it.
                        rememberSelection(list.value);
                        flushZoom();
                        await zoomWrites;
                        if (sequence !== latest) return;
                    }
                    var result = await request(list.value, action);
                    if (sequence === latest) report(result.status || 'failed');
                } catch (e) {
                    if (sequence === latest) report('failed');
                } finally {
                    pending.delete(action);
                    updateControls();
                }
            }
            buttons.forEach(function (button) { button.onclick = runAction; });
        } catch (e) {
            box.hidden = false;
            report('failed');
        } finally {
            delete box.dataset.busy;
        }
    }

    // The TV button and the display picker exist only while Home Assistant's
    // Cast integration is set up; /api/quizify/status says so without sign-in.
    var available = false;
    var onNotHost = false;

    function renderCastButton(notHost) {
        if (notHost !== undefined) onNotHost = !!notHost;
        var button = document.getElementById('admin-tv-btn');
        if (button) button.classList.toggle('hidden', !available || onNotHost);
    }

    function checkCastAvailable() {
        return fetch('/api/quizify/status', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                available = !!(data && data.cast);
                renderCastButton();
            })
            .catch(function () { /* stays as it was */ });
    }

    function openCastPicker() {
        if (available) return initCastPicker();
        var box = document.getElementById('native-cast');
        if (box) box.hidden = true;
    }

    function bind(core) {
        _t = core._t;
    }

    window.QuizifyAdminCast = {
        bind: bind,
        renderCastButton: renderCastButton,
        checkCastAvailable: checkCastAvailable,
        openCastPicker: openCastPicker,
    };
})();
