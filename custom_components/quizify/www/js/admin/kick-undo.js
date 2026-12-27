/**
 * Quizify — Admin panel: kicking a guest from the lobby (#1585).
 *
 * The row is gone at once and a toast offers Undo for 5 s; kick_player only
 * leaves once that window has closed. Replaces the #480 confirm sheet.
 *
 * The host's phone uses the same panel (#1589, in player.bundle.js): it hands
 * useView() its own way to find and repaint the orbit circles.
 */

(function () {
    'use strict';

    // Wired by admin.js through bind(): the core owns this and hands it over.
    var els;
    var _t;
    var on;
    var send;
    var view; // ADMIN_VIEW until another surface calls useView()

    // How the panel finds and repaints a guest on the admin page. Another
    // surface passes its own to bind().
    var ADMIN_VIEW = {
        rowOf: function (trigger) {
            return trigger && trigger.closest ? trigger.closest('.lobby-e-row-card') : null;
        },
        find: function (name) {
            var chips = els.lobbyPlayerChips;
            if (!chips) return null;
            var btns = chips.querySelectorAll('.player-chip-kick');
            for (var i = 0; i < btns.length; i++) {
                if (btns[i].getAttribute('data-kick-name') === name) {
                    var row = btns[i].closest('.lobby-e-row-card');
                    return row ? { row: row, focus: btns[i] } : null;
                }
            }
            return null;
        },
        repaint: function () {
            window.QuizifyAdminSetup.rerenderLobbyPlayers();
        },
    };
    view = ADMIN_VIEW;

    function useView(other) {
        view = other;
    }

    // Replaces the #480 confirm sheet. The guest's row slides out on the tap
    // and a toast offers Undo; kick_player only leaves once the window has run
    // out, so Undo needs nothing from the server. A second kick, the game
    // starting or this page closing sends the pending one straight away; the
    // guest leaving on their own ends it without a word (setup.js sees them
    // missing from the roster and calls dropPendingKick).
    var KICK_UNDO_MS = 5000;
    var KICK_SLIDE_MS = 200;
    var _pendingKick = null; // { name, deadline, timer, tick }

    function _kickReducedMotion() {
        return !!(window.matchMedia
            && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    }

    function pendingKickName() {
        return _pendingKick ? _pendingKick.name : null;
    }

    function _paintKickCountdown() {
        if (!_pendingKick) return;
        var count = document.getElementById('kick-undo-count');
        var left = Math.max(0, Math.ceil((_pendingKick.deadline - Date.now()) / 1000));
        if (count) count.textContent = String(left);
    }

    function _showKickToast(name) {
        var toast = document.getElementById('kick-undo-toast');
        var text = document.getElementById('kick-undo-text');
        if (!toast || !text) return;
        // "{name} removed" with the name in bold, built from nodes: the name
        // is whatever the guest typed.
        var tmpl = _t('admin.kickRemoved') || '{name} removed';
        var parts = tmpl.split('{name}');
        text.textContent = '';
        for (var i = 0; i < parts.length; i++) {
            if (i > 0) {
                var b = document.createElement('b');
                b.textContent = name;
                text.appendChild(b);
            }
            if (parts[i]) text.appendChild(document.createTextNode(parts[i]));
        }
        _paintKickCountdown();
        // Restart the ring's 5 s sweep (a class toggle alone would not).
        toast.classList.remove('is-counting');
        void toast.offsetWidth;
        toast.classList.add('is-counting');
        toast.classList.remove('hidden');
    }

    function _hideKickToast() {
        var toast = document.getElementById('kick-undo-toast');
        if (!toast) return;
        toast.classList.add('hidden');
        toast.classList.remove('is-counting');
    }

    function _clearPendingKick() {
        if (!_pendingKick) return;
        clearTimeout(_pendingKick.timer);
        clearInterval(_pendingKick.tick);
        _pendingKick = null;
        _hideKickToast();
    }

    // The undo window has closed (timeout, a second kick, game start, page
    // close): the kick the host asked for goes out now.
    function flushPendingKick() {
        if (!_pendingKick) return;
        var name = _pendingKick.name;
        _clearPendingKick();
        // #1588: from_lobby lets the server apply it even when the TV or a
        // phone has started the game in the meantime.
        send('kick_player', { player_name: name, from_lobby: true });
    }

    // The guest left by themselves inside the window: nothing to send.
    function dropPendingKick() {
        _clearPendingKick();
    }

    function kickWithUndo(name, triggerEl) {
        if (!name) return;
        flushPendingKick();
        _pendingKick = { name: name, deadline: Date.now() + KICK_UNDO_MS };
        _pendingKick.timer = setTimeout(flushPendingKick, KICK_UNDO_MS);
        _pendingKick.tick = setInterval(_paintKickCountdown, 250);
        var card = view.rowOf(triggerEl);
        if (card && !_kickReducedMotion()) {
            card.classList.add('is-kicking');
            setTimeout(view.repaint, KICK_SLIDE_MS);
        } else {
            view.repaint();
        }
        _showKickToast(name);
    }

    function _undoKick() {
        if (!_pendingKick) return;
        var name = _pendingKick.name;
        _clearPendingKick();
        view.repaint();
        var found = view.find(name);
        if (!found) return;
        var card = found.row;
        if (!_kickReducedMotion()) {
            card.classList.add('is-returning');
            setTimeout(function () { card.classList.remove('is-returning'); }, KICK_SLIDE_MS + 50);
        }
        // Keyboard users land back on the row they just restored.
        if (found.focus) found.focus.focus();
    }

    function run1() {
        on('kick-undo-btn', 'click', _undoKick);
        // The page going away must not swallow a kick the host already made.
        window.addEventListener('pagehide', flushPendingKick);
    }

    function bind(core) {
        els = core.els;
        _t = core._t;
        on = core.on;
        send = core.send;
    }

    window.QuizifyAdminKickUndo = {
        bind: bind,
        useView: useView,
        run1: run1,
        kickWithUndo: kickWithUndo,
        pendingKickName: pendingKickName,
        dropPendingKick: dropPendingKick,
        flushPendingKick: flushPendingKick,
    };
})();
