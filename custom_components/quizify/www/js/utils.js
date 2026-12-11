/**
 * Quizify - Shared Utilities
 * Minimal shared helpers used by admin.js, dashboard.html, and analytics.html.
 * Player modules use player-utils.js instead.
 */
(function () {
    'use strict';

    // Single source of truth for the player-name limit. Both the player
    // join flow (via player-utils.js) and the admin self-join modal
    // (admin.js) validate against this — keep the two in sync by routing
    // through validateName() below, never re-implementing the rule.
    var MAX_NAME_LENGTH = 20;

    function escapeHtml(str) {
        if (str == null) return '';
        return String(str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    // Localised name validation shared across player + admin. Error
    // messages resolve through QuizifyI18n when ready (so a German player
    // sees German), with an English fallback if i18n hasn't loaded yet.
    function validateName(name) {
        var i18n = window.QuizifyI18n;
        var ready = i18n && i18n.isReady && i18n.isReady();
        var trimmed = (name || '').trim();
        if (!trimmed) {
            return {
                valid: false,
                error: ready ? i18n.t('errors.NAME_INVALID') : 'Please enter a name'
            };
        }
        if (trimmed.length > MAX_NAME_LENGTH) {
            return {
                valid: false,
                error: ready
                    ? i18n.t('errors.NAME_TOO_LONG', { max: MAX_NAME_LENGTH })
                    : 'Name too long (max ' + MAX_NAME_LENGTH + ' characters)'
            };
        }
        return { valid: true, name: trimmed };
    }

    // ---- Question image URLs -------------------------------------------
    //
    // Mirror of the server's _sanitize_image_url (game/questions.py). Two
    // forms are allowed: an absolute http(s) URL, and a path under the
    // integration's own static mount (#536). Everything else — any other
    // relative path, javascript:/data:, a non-string — renders text-only.
    //
    // The server already sanitises; this stays as defence-in-depth for a
    // payload that never went through it. It lives here, in one place, so
    // the rule can't drift per view again: the dashboard, the player and
    // the lightning round each carried their own copy of an http(s)-only
    // test, which silently dropped every image the packs from #537 ship
    // (#540).
    var LOCAL_IMAGE_PREFIX = '/quizify/static/';
    var TRAVERSAL_MARKERS = ['..', '%2e%2e'];

    function safeImageUrl(url) {
        if (typeof url !== 'string') return '';
        var trimmed = url.trim();
        if (!trimmed) return '';
        if (/^https?:\/\//i.test(trimmed)) return trimmed;
        if (trimmed.indexOf(LOCAL_IMAGE_PREFIX) === 0) {
            var lowered = trimmed.toLowerCase();
            for (var i = 0; i < TRAVERSAL_MARKERS.length; i++) {
                if (lowered.indexOf(TRAVERSAL_MARKERS[i]) !== -1) return '';
            }
            return trimmed;
        }
        return '';
    }

    // ---- Admin session token -------------------------------------------
    //
    // The admin session token is a PERSISTENT credential, and every reader
    // must go through the two helpers below so the storage choice lives in
    // exactly one place.
    //
    // It used to be kept in sessionStorage, which dies with the tab. The
    // server, meanwhile, persists its copy to disk and only ever issues a NEW
    // token when no token exists at all (connection.py try_bootstrap_admin).
    // Closing the tab — or restarting HA — therefore
    // orphaned the credential: no client could present it, and no client
    // could earn a replacement. Every fresh admin tab was refused with
    // "Admin only", so the admin-connect frame never arrived and the setup
    // panel's TTS/light/media_player dropdowns stayed empty (the symptom
    // that surfaced this, 2026-08-05). localStorage gives the token the
    // same lifetime the server already assumes it has.
    var ADMIN_TOKEN_KEY = 'quizify_admin_session_token';

    function writeAdminToken(token) {
        if (!token) return;
        try {
            localStorage.setItem(ADMIN_TOKEN_KEY, token);
        } catch (e) { /* storage disabled/full — the socket still works */ }
    }

    function readAdminToken() {
        try {
            var tok = localStorage.getItem(ADMIN_TOKEN_KEY);
            if (tok) return tok;
            // Migration: a tab opened before this change still holds the
            // old per-tab token. Promote it to the durable store on first
            // read so that tab's session survives its own closing.
            var legacy = sessionStorage.getItem(ADMIN_TOKEN_KEY);
            if (legacy) {
                writeAdminToken(legacy);
                return legacy;
            }
        } catch (e) { /* storage disabled — fall through to null */ }
        return null;
    }

    // ---- Pairing this browser as the host through Home Assistant -------
    //
    // The admin token is issued only against a Home Assistant sign-in:
    // POST /api/quizify/admin/pair with the signed-in user's HA access token
    // as a Bearer header (server/views.py admin_pair_view). Quizify is served
    // from the Home Assistant origin, so a page running inside the HA
    // frontend (the sidebar launcher, or the admin page when it is opened in
    // the panel frame) can take the token from the parent window. A page in
    // its own tab falls back to the access token HA keeps in localStorage
    // when "Keep me logged in" is ticked, while it is still valid. Nothing
    // here ever puts a token in a URL.
    function _haAuthFromParent() {
        var p = null;
        try { p = window.parent; } catch (e) { p = null; }
        if (!p || p === window) return Promise.resolve(null);
        try {
            var hc = p.hassConnection;
            if (hc && typeof hc.then === 'function') {
                // HA resolves this once its socket is up; never wait forever.
                return Promise.race([
                    hc.then(
                        function (c) { return (c && c.auth) || null; },
                        function () { return null; }
                    ),
                    new Promise(function (resolve) { setTimeout(resolve, 4000, null); }),
                ]);
            }
            var el = p.document && p.document.querySelector('home-assistant');
            return Promise.resolve((el && el.hass && el.hass.auth) || null);
        } catch (e) {
            // A cross-origin parent throws on access: not Home Assistant.
            return Promise.resolve(null);
        }
    }

    function _haTokenFromAuth(auth) {
        if (!auth) return Promise.resolve(null);
        var refresh = (auth.expired && typeof auth.refreshAccessToken === 'function')
            ? auth.refreshAccessToken()
            : null;
        return Promise.resolve(refresh).then(function () {
            return auth.accessToken || (auth.data && auth.data.access_token) || null;
        }, function () { return null; });
    }

    function _haTokenFromStorage() {
        try {
            var t = JSON.parse(localStorage.getItem('hassTokens') || 'null');
            if (t && typeof t.access_token === 'string'
                    && typeof t.expires === 'number' && t.expires > Date.now() + 10000) {
                return t.access_token;
            }
        } catch (e) { /* storage disabled or not JSON */ }
        return null;
    }

    function getHaAccessToken() {
        return _haAuthFromParent()
            .then(_haTokenFromAuth)
            .catch(function () { return null; })
            .then(function (tok) { return tok || _haTokenFromStorage(); });
    }

    // Resolves to the admin token (also written to storage) or null. One
    // request at a time; a failed pairing is never retried in a loop here.
    var _pairing = null;
    // #1443: why the last pairing came back empty, for the not-host page:
    // 'not_signed_in' | 'not_admin' | 'expired' | 'no_answer' (null on success).
    var _pairReason = null;

    // Did this browser ever hold a Home Assistant sign-in? (Then a missing
    // token means it ran out, not that there never was one.)
    function _hasStoredHaSession() {
        try {
            var t = JSON.parse(localStorage.getItem('hassTokens') || 'null');
            return !!(t && typeof t.access_token === 'string');
        } catch (e) { return false; }
    }

    function _inParentFrame() {
        try { return !!window.parent && window.parent !== window; } catch (e) { return true; }
    }

    function pairAdmin() {
        if (_pairing) return _pairing;
        _pairReason = null;
        _pairing = getHaAccessToken().then(function (haToken) {
            if (!haToken) {
                // Inside the HA frame the connection never delivered a token
                // (the wait is capped); in a tab of its own there is none.
                _pairReason = _inParentFrame() ? 'no_answer'
                    : (_hasStoredHaSession() ? 'expired' : 'not_signed_in');
                return null;
            }
            return fetch('/api/quizify/admin/pair', {
                method: 'POST',
                headers: { 'Authorization': 'Bearer ' + haToken },
                credentials: 'same-origin',
                cache: 'no-store',
            }).then(function (r) {
                if (r.ok) return r.json();
                if (r.status !== 401) { _pairReason = 'no_answer'; return null; }
                // The 401 body says whether the sign-in was valid (#1443).
                return r.json().then(function (b) {
                    _pairReason = (b && b.reason === 'not_admin') ? 'not_admin' : 'expired';
                    return null;
                }, function () { _pairReason = 'expired'; return null; });
            }).then(function (body) {
                var tok = body && body.admin_session_token;
                if (typeof tok !== 'string' || !tok) {
                    if (!_pairReason) _pairReason = 'no_answer';
                    return null;
                }
                writeAdminToken(tok);
                return tok;
            });
        }).catch(function () {
            _pairReason = 'no_answer';
            return null;
        }).then(function (tok) {
            _pairing = null;
            return tok;
        });
        return _pairing;
    }

    // For a page the server does not treat as the host yet: onToken(token)
    // gets the token of one pairing attempt and every token another tab
    // stores later (the sidebar launcher pairs on load and may finish after
    // it opened the admin tab). Only the first call per page registers.
    var _watchingPairing = false;

    function watchAdminPairing(onToken) {
        if (_watchingPairing) return;
        _watchingPairing = true;
        window.addEventListener('storage', function (evt) {
            if (evt.key === ADMIN_TOKEN_KEY && evt.newValue) onToken(evt.newValue);
        });
        pairAdmin().then(function (tok) {
            if (tok) onToken(tok);
        });
    }

    // ---- Screen wake lock ------------------------------------------------
    //
    // One helper for the phone, the host page and the TV (#1428). A request is
    // async, so two quick acquire() calls must not issue two requests (the
    // second would find nothing held yet) and a release() that arrives while
    // request() is in flight must be honoured when it resolves; otherwise the
    // lock stays held for the rest of the screen and drains the battery.
    function createWakeLock() {
        var lock = null;
        var pending = false;
        var wanted = false;

        async function acquire() {
            wanted = true;
            if (!('wakeLock' in navigator)) return;  // unsupported browser
            if (lock || pending) return;  // held or on its way
            if (document.visibilityState !== 'visible') return;  // would reject
            pending = true;
            try {
                var granted = await navigator.wakeLock.request('screen');
                pending = false;
                if (!wanted) {
                    // Released while the request was in flight.
                    try { granted.release(); } catch (e) { /* ignore */ }
                    return;
                }
                lock = granted;
                granted.addEventListener('release', function () {
                    // OS released it (tab hidden, low battery, etc.) - clear
                    // so the visibilitychange handler re-acquires.
                    if (lock === granted) lock = null;
                });
            } catch (e) {
                // NotAllowedError (permissions policy, battery saver) - silent.
                pending = false;
                lock = null;
            }
        }

        function release() {
            wanted = false;
            if (lock) {
                var held = lock;
                lock = null;
                try { held.release(); } catch (e) { /* ignore */ }
            }
        }

        return {
            acquire: acquire,
            release: release,
            isHeld: function () { return !!lock; },
        };
    }

    window.QuizifyUtils = {
        escapeHtml: escapeHtml,
        safeImageUrl: safeImageUrl,
        validateName: validateName,
        MAX_NAME_LENGTH: MAX_NAME_LENGTH,
        readAdminToken: readAdminToken,
        writeAdminToken: writeAdminToken,
        ADMIN_TOKEN_KEY: ADMIN_TOKEN_KEY,
        getHaAccessToken: getHaAccessToken,
        pairAdmin: pairAdmin,
        lastPairReason: function () { return _pairReason; },
        watchAdminPairing: watchAdminPairing,
        createWakeLock: createWakeLock,
    };
})();
