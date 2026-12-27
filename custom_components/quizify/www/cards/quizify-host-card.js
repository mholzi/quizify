/*
 * quizify-host-card — host controls as a native Lovelace card (#278).
 *
 * Two densities in one resource, per the locked design:
 *   mode: compact  (default, "Remote Control") — one morphing button
 *   mode: expanded ("Cockpit")                 — roster, QR, progress, all controls
 *
 * The card speaks the SAME WebSocket protocol as www/js/admin.js: connect to
 * /api/quizify/ws?role=admin, send `admin_auth` as the FIRST frame (never
 * ?token= in the URL, #359), then `admin_connect`, and render from the
 * `game_state` broadcast plus the lobby roster frames (`player_joined` /
 * `player_left`, #1182). No new server endpoint and no new message type.
 *
 * Quizify is served from hass.http.app.router, i.e. the SAME origin as the
 * Home Assistant frontend, so this card can read the very admin token the
 * admin page stored. It does that through QuizifyUtils.readAdminToken() rather
 * than touching localStorage directly — utils.js is the one place allowed to
 * name the storage key (see tests/test_admin_token_durable_storage.py).
 *
 * A browser without a stored token pairs itself first: the card runs inside
 * the Home Assistant frontend, so it posts to /api/quizify/admin/pair through
 * hass.callApi, which sends the signed-in user's HA access token as a Bearer
 * header. Pairing needs a Home Assistant administrator; for anyone else, and
 * when the pairing fails, the card renders an explicit link instead of dead
 * buttons. #530 was exactly that failure mode — a silent empty surface — and
 * it cost a release candidate.
 */
(function () {
    'use strict';

    var TAG = 'quizify-host-card';
    if (window.customElements && window.customElements.get(TAG)) return;

    var UTILS_URL = '/quizify/static/js/utils.js';
    var QR_URL = '/quizify/static/js/vendor/qrcode.min.js';
    var ADMIN_URL = '/quizify/admin';
    var WS_PATH = '/api/quizify/ws?role=admin';

    /*
     * Reconnect policy (#1182, decision 3): back off 1, 2, 4, 8, 16, 30, 30…
     * seconds with no attempt cap while the page is visible, and try again at
     * once when the tab comes back or the network returns. The card used to
     * stop after ten attempts and fall silent with no way back short of a
     * page reload. From the first 30-second wait on, the offline block offers
     * a "Connect now" button for the host who knows the server is back.
     */
    var MAX_BACKOFF_MS = 30000;
    // #1452 (parity with #1035): while a Lightning question is live the server
    // ticks at 1 Hz. Five seconds of silence is five missed ticks, so the
    // socket is presumed half-open. Same window as client-core.js.
    var STALL_TIMEOUT_MS = 5000;
    var STALL_CHECK_MS = 1000;

    /*
     * #1183: a host step locks the card's buttons the moment it is sent — at
     * least HOST_STEP_MIN_MS and until the phase has moved on, the same lock
     * the console and the phone bar hold. Without it a second tap on the
     * morphing main button landed on "Reveal" of the question the first tap
     * had just started, and the server scored it on the spot: 0 points for
     * the whole room. HOST_STEP_MAX_MS frees the buttons if nothing moves
     * (a refused step), so the card is never left dead.
     */
    var HOST_STEP_MIN_MS = 1500;
    var HOST_STEP_MAX_MS = 8000;

    /*
     * Phase -> primary action. Phase strings are GamePhase in
     * game/phase_controller.py; every message here is one admin.js already
     * sends for the same phase. The card must not invent transitions.
     *
     * EVERY phase gets an entry, including the ones the host cannot act on
     * (#801). An absent phase used to fall through to a disabled button
     * reading 'Connecting…', so a host on a wall tablet watched a lie for the
     * whole wager window and the whole Hot Seat auction while the game was
     * running perfectly well. A phase with `msg: null` is the honest version
     * of the same button: still disabled, but it says what the room is doing.
     * tests/test_host_card_278.py asserts the map covers GamePhase, so the
     * next phase added to the game cannot silently reintroduce 'Connecting…'.
     *
     * What each `msg` costs on the server (server/websocket.py):
     *   admin_skip  — WAGER_ACTIVE closes the betting window and asks the
     *                 question; QUESTION_ACTIVE evaluates the round now.
     *                 Anywhere else it falls through to _handle_next_question.
     *   next_question — accepted in LOBBY (started), ANSWER_REVEAL,
     *                 LIGHTNING_RECAP and HOT_SEAT_REVEAL; refused with
     *                 ERR_INVALID_ACTION everywhere else.
     */
    var PHASE_ACTIONS = {
        LOBBY: { labelKey: 'start', msg: 'start_game' },
        // #656: the question has not been asked yet, so "skip" here means
        // stop waiting for bets — anyone who has not bet has no bet.
        WAGER_ACTIVE: { labelKey: 'closeBets', msg: 'admin_skip' },
        QUESTION_ACTIVE: { labelKey: 'skip', msg: 'admin_skip' },
        ANSWER_REVEAL: { labelKey: 'next', msg: 'next_question' },
        PAUSED: { labelKey: 'resume', msg: 'resume_game' },
        // #1436: the main finale action keeps every guest seated and opens the
        // lobby (back_to_lobby, #1326); 'Play again' is the secondary button.
        FINALE: { labelKey: 'nextGame', msg: 'back_to_lobby' },
        // The lightning loop is server-driven and has no host step: admin_skip
        // reaches _handle_next_question, which refuses LIGHTNING with
        // ERR_INVALID_ACTION. Say so rather than offering a button that errors.
        LIGHTNING: { labelKey: 'lightningRunning', msg: null },
        LIGHTNING_RECAP: { labelKey: 'next', msg: 'next_question' },
        // #616: the auction and the seat question run themselves to a close;
        // only the reveal hands the game back to the host.
        HOT_SEAT_AUCTION: { labelKey: 'auctionRunning', msg: null },
        HOT_SEAT: { labelKey: 'seatAnswering', msg: null },
        HOT_SEAT_REVEAL: { labelKey: 'next', msg: 'next_question' }
    };

    // #1589: a lobby kick waits this long for Undo, as on the host page
    // (#1585); the row slides out for KICK_SLIDE_MS first.
    var KICK_UNDO_MS = 5000;
    var KICK_SLIDE_MS = 200;

    /*
     * Phases in which the expanded card's extra 'Reveal' button (admin_skip)
     * actually does something. Outside these two the server answers it with
     * ERR_INVALID_ACTION, so the button is hidden rather than shown dead
     * (#801) — during the Hot Seat auction it was pure noise.
     */
    var SKIPPABLE_PHASES = { QUESTION_ACTIVE: true, WAGER_ACTIVE: true };

    /*
     * #1177: the card speaks the app's own words. It used to carry 34 labels
     * × 3 languages of its own, and they had drifted from the host page
     * (Kick / Rauswerfen / Expulsar for Remove, "Zur Auflösung" for Reveal,
     * "Der Hot Seat antwortet"). Now each label names its key in
     * /quizify/static/i18n/{lang}.json — the bundle the host page loads — and
     * the card fetches that file. FALLBACK is English and only covers the time
     * before the bundle arrives, or a dashboard that cannot reach it.
     */
    var I18N_URL = '/quizify/static/i18n/';
    var SUPPORTED_LANGS = { en: true, de: true, es: true, fr: true, nl: true };
    var KEYS = {
        start: 'admin.startGame', skip: 'admin.reveal', next: 'admin.nextQuestion',
        resume: 'admin.resume', again: 'admin.playAgainSame',
        nextGame: 'admin.nextGame', nextGameSub: 'admin.nextGameSub', closeBets: 'admin.closeBets',
        lightningRunning: 'hostCard.lightningRunning', auctionRunning: 'hostCard.auctionRunning',
        seatAnswering: 'hostCard.seatAnswering', reveal: 'admin.reveal', end: 'admin.endGame',
        reset: 'admin.resetGame', kick: 'admin.kickPlayer',
        removed: 'admin.kickRemoved', undo: 'admin.kickUndo',
        scoringOut: 'admin.scoringOut', scoringBack: 'admin.scoringBack',
        scoringSection: 'admin.scoringSection', scoringPodium: 'admin.scoringPodium',
        meta: 'hostCard.meta', join: 'admin.joinModalBtnJoin', waiting: 'lobby.marqueeWaiting',
        connecting: 'common.connecting', offline: 'connection.reconnecting',
        noToken: 'hostCard.noToken', openAdmin: 'launcher.openQuizify',
        resetConfirm: 'admin.resetGameConfirm',
        // #1182 L2: the offline block.
        asOf: 'states.cardAsOf', offlineLine: 'states.cardOffline',
        connectNow: 'states.connectNow', lockedNote: 'states.cardLocked',
        // #1183: the console's confirm sheets, word for word.
        endConfirm: 'admin.endGameConfirm', endWarn: 'admin.endGameWarning',
        resetWarn: 'admin.resetGameWarning', cancel: 'common.cancel'
    };
    var FALLBACK = {
        start: 'Start game', skip: 'Reveal', next: 'Next question', resume: 'Resume',
        again: 'Play again', nextGame: 'Next game', nextGameSub: 'Everyone stays in',
        closeBets: 'Close wagers',
        lightningRunning: 'Lightning round running', auctionRunning: 'Bidding for the hot seat',
        seatAnswering: 'Hot seat: {name} is answering', reveal: 'Reveal', end: 'End game',
        reset: 'Reset game', kick: 'Remove player', removed: '{name} removed', undo: 'Undo',
        scoringOut: 'Out of scoring', scoringBack: 'Bring back',
        scoringSection: 'Not in the scoring', scoringPodium: 'Otherwise on the podium',
        meta: 'Question {current} of {total} · {count, plural, one{1 player} other{# players}}',
        join: 'Join', waiting: 'Waiting for players…', connecting: 'Connecting to the game…',
        offline: 'Reconnecting…', noToken: 'Open Quizify once to link this dashboard',
        openAdmin: 'Open Quizify', resetConfirm: 'Reset game?',
        asOf: 'As of {time}', offlineLine: 'No connection to Quizify. We keep trying.',
        connectNow: 'Connect now', lockedNote: 'End and Reset are locked until the connection is back.',
        endConfirm: 'End game?',
        endWarn: 'The game ends here. Everyone jumps straight to the final results, and any remaining questions are skipped.',
        cancel: 'Cancel'
        // resetWarn has no fallback: its English carries an apostrophe the
        // fallback table cannot hold verbatim, and an empty line beats a
        // paraphrase that check_i18n would flag as drift.
    };
    var BUNDLES = {};   // lang -> parsed bundle, once fetched
    var LOADING = {};   // lang -> in-flight promise

    function loadBundle(lang) {
        if (BUNDLES[lang]) return Promise.resolve(BUNDLES[lang]);
        if (!LOADING[lang]) {
            LOADING[lang] = fetch(I18N_URL + lang + '.json')
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (json) {
                    if (json) BUNDLES[lang] = json;
                    return json;
                })
                .catch(function () { return null; })
                .then(function (json) { delete LOADING[lang]; return json; });
        }
        return LOADING[lang];
    }

    function lookup(bundle, key) {
        var node = bundle;
        var parts = key.split('.');
        for (var i = 0; i < parts.length; i++) {
            if (!node || typeof node !== 'object') return undefined;
            node = node[parts[i]];
        }
        return typeof node === 'string' ? node : undefined;
    }

    /*
     * The bundles' template syntax, reduced to what the card's labels use:
     * {param} and one level of {count, plural, one{…} other{…}} with # for
     * the count. i18n.js is not loaded here — it would claim window.t on the
     * Home Assistant page.
     */
    function fmt(template, params, lang) {
        var text = String(template);
        params = params || {};
        text = text.replace(/\{(\w+), plural,((?:[^{}]|\{[^{}]*\})*)\}/g, function (_m, name, body) {
            var count = Number(params[name]);
            var branches = {};
            body.replace(/(=?\w+)\{([^{}]*)\}/g, function (_b, sel, val) { branches[sel] = val; return ''; });
            var cat = 'other';
            try { cat = new Intl.PluralRules(lang).select(count); } catch (e) { cat = count === 1 ? 'one' : 'other'; }
            var chosen = branches['=' + count] || branches[cat] || branches.other || '';
            return chosen.replace(/#/g, String(count));
        });
        return text.replace(/\{(\w+)\}/g, function (m, name) {
            return params[name] != null ? String(params[name]) : m;
        });
    }

    var STYLE = [
        ':host{display:block}',
        'ha-card{padding:16px;display:flex;flex-direction:column;gap:12px}',
        '.head{display:flex;align-items:baseline;justify-content:space-between;gap:8px}',
        '.head .name{font-weight:600}',
        '.head .meta{color:var(--secondary-text-color);font-size:.85em}',
        '.primary{width:100%;min-height:48px;border:0;border-radius:10px;cursor:pointer;',
        'font:inherit;font-weight:600;font-size:1.05em;padding:12px 16px;',
        'background:var(--primary-color);color:var(--text-primary-color)}',
        '.primary[disabled]{opacity:.5;cursor:default}',
        '.primary .sub{display:block;font-weight:400;opacity:.85}',
        '.row{display:flex;gap:8px;flex-wrap:wrap}',
        '.row button{flex:1 1 auto;min-height:48px;min-width:88px;border-radius:10px;cursor:pointer;',
        'font:inherit;padding:10px 12px;background:transparent;',
        'border:1px solid var(--divider-color);color:var(--primary-text-color)}',
        '.row button[disabled]{opacity:.5;cursor:default}',
        // #1183: the confirm sheet that stands in for the controls.
        '.confirm{display:flex;flex-direction:column;gap:.5rem}',
        '.cf-title{margin:0;font-weight:600}',
        '.row button.danger{background:var(--error-color,#db4437);border-color:transparent;',
        'color:var(--text-primary-color,#fff);font-weight:600}',
        '.foot{display:flex;justify-content:space-between;align-items:center;gap:8px;',
        'color:var(--secondary-text-color);font-size:.85em}',
        '.foot a{color:var(--primary-color)}',
        '.foot .note{flex:1;text-align:center}',
        // The compact card\'s only secondary action. Deliberately text-weight:
        // ending a game is rare next to the primary button, and a second solid
        // button would compete with it.
        '.linky{border:0;background:none;padding:0;min-height:44px;cursor:pointer;font:inherit;',
        'color:var(--secondary-text-color);text-decoration:underline}',
        '.linky:hover{color:var(--primary-text-color)}',
        '.split{display:flex;gap:16px;align-items:flex-start;flex-wrap:wrap}',
        '.roster{flex:1 1 200px;display:flex;flex-direction:column;gap:2px;margin:0;padding:0;list-style:none}',
        '.roster li{display:flex;align-items:center;gap:8px;padding:6px 0;',
        'border-bottom:1px solid var(--divider-color)}',
        '.roster li:last-child{border-bottom:0}',
        '.roster .nm{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
        '.roster .sc{font-variant-numeric:tabular-nums;color:var(--secondary-text-color)}',
        '.dot{width:8px;height:8px;border-radius:50%;flex:none;background:var(--success-color,#4caf50)}',
        '.dot.off{background:var(--disabled-text-color,#9e9e9e)}',
        '.roster li.wrap{flex-wrap:wrap}',
        '.roster .hint{flex-basis:100%;color:var(--secondary-text-color);font-size:.9em}',
        '.roster .section{padding:8px 0 2px;color:var(--secondary-text-color);font-size:.8em;',
        'letter-spacing:.08em;text-transform:uppercase;border-bottom:0}',
        '.scoring{min-height:44px;padding:0 12px;border:1px solid var(--divider-color);border-radius:10px;',
        'background:transparent;color:var(--primary-text-color);font:inherit;font-weight:600;cursor:pointer;white-space:nowrap}',
        // #1183: 44 × 44, the size every other tap target in Quizify has.
        '.kick{border:0;background:transparent;cursor:pointer;color:var(--secondary-text-color);',
        'font:inherit;min-height:44px;min-width:44px;padding:0}',
        '.qr{flex:0 0 auto}',
        '.qr img,.qr canvas{display:block;border-radius:6px}',
        // #1589: the undo toast (variant B of #1585): light card, countdown
        // ring, coral Undo pill. It sits in the card, not over the dashboard.
        // The Quizify token names with their values as fallbacks, since a
        // dashboard does not load tokens.css.
        '.roster li.is-kicking{pointer-events:none;',
        'animation:kick-row-out var(--dur-kick-slide,200ms) ease-out forwards}',
        '.roster li.is-returning{animation:kick-row-out var(--dur-kick-slide,200ms) ease-out reverse both}',
        '@keyframes kick-row-out{from{transform:translateX(0);opacity:1}to{transform:translateX(60%);opacity:0}}',
        '.undo{display:flex;align-items:center;gap:var(--space-sm,8px);',
        'padding:var(--space-sm,8px) var(--space-sm,8px) var(--space-sm,8px) var(--space-md,16px);',
        'background:var(--card-background-color,var(--color-bg-surface,#fff));',
        'border:1px solid var(--divider-color);border-radius:var(--radius-lg,14px);',
        'box-shadow:var(--elevation-2,0 6px 20px rgba(42,40,32,.1))}',
        '.ring{position:relative;flex:none;width:30px;height:30px}',
        '.ring svg{display:block;width:30px;height:30px}',
        '.ring circle{fill:none;stroke-width:3;stroke:var(--divider-color)}',
        '.ring .fill{stroke:var(--color-accent-primary,#E88A7F);stroke-linecap:round;stroke-dasharray:75.4;',
        'animation:kick-undo-ring var(--dur-kick-undo,5s) linear forwards}',
        '@keyframes kick-undo-ring{from{stroke-dashoffset:0}to{stroke-dashoffset:75.4}}',
        '.ring .count{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;',
        'font-size:var(--fs-1,.75rem);font-weight:700}',
        '.undo .text{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
        '.undo button{flex:none;min-height:44px;padding:0 var(--space-md,16px);border:0;cursor:pointer;',
        'border-radius:var(--radius-full,9999px);background:var(--color-accent-primary,#E88A7F);',
        'color:var(--on-accent,#2A2820);font:inherit;font-weight:700}',
        '.bar{height:4px;border-radius:999px;background:var(--divider-color);overflow:hidden}',
        '.bar > i{display:block;height:100%;background:var(--primary-color)}',
        '.note{color:var(--secondary-text-color);font-size:.9em;margin:0}',
        // #1182: the offline block. Old numbers may stay on screen, but only
        // under this block and the "as of" stamp, never looking current.
        '.offline{display:flex;flex-direction:column;gap:.5em;padding:.75em;border-radius:var(--ha-card-border-radius,12px);',
        'border:1px solid var(--divider-color);background:var(--secondary-background-color,transparent)}',
        '.offline .line{margin:0;font-weight:600}',
        '.offline .row button{flex:0 0 auto}',
        '.stale .roster,.stale .bar{opacity:.6}',
        // #1183: press and keyboard focus. The card re-renders on every state,
        // so the press has to show at once, not when the server answers.
        'button:not([disabled]):active{transform:scale(.97)}',
        'button:focus-visible,a:focus-visible{outline:2px solid var(--primary-color);outline-offset:2px}',
        '@media(prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}'
    ].join('');

    function loadScript(url) {
        return new Promise(function (resolve, reject) {
            var existing = document.querySelector('script[data-quizify-src="' + url + '"]');
            if (existing) {
                if (existing.dataset.loaded === '1') return resolve();
                existing.addEventListener('load', function () { resolve(); });
                existing.addEventListener('error', reject);
                return;
            }
            var s = document.createElement('script');
            s.src = url;
            s.dataset.quizifySrc = url;
            s.addEventListener('load', function () { s.dataset.loaded = '1'; resolve(); });
            s.addEventListener('error', reject);
            document.head.appendChild(s);
        });
    }

    function esc(text) {
        return String(text == null ? '' : text)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    class QuizifyHostCard extends HTMLElement {
        constructor() {
            super();
            this.attachShadow({ mode: 'open' });
            this._config = { mode: 'compact' };
            this._state = null;
            this._ws = null;
            this._status = 'connecting';
            this._token = undefined;   // undefined = not looked up yet, null = none
            this._attempts = 0;
            this._retry = null;
            this._removed = false;
            this._freshAt = null;      // when the last frame arrived
            // #1452: true between a Lightning question and its recap, the
            // stretch in which the server ticks every second; the intro splash
            // holds for seconds with no frame and is excluded.
            this._lightningLive = false;
            this._lastFrameAt = 0;
            this._stallTimer = null;
            this._startError = '';     // a rejected quizify.start_game call
            this._onWake = this._onWake.bind(this);
            this._lang = 'en';
            this._qrDrawnFor = null;
            // #1589: the kick inside its undo window, { name, deadline, timer,
            // tick } or null.
            this._pendingKick = null;
            this._flushKick = this._flushKick.bind(this);
            // #1183: the open confirm sheet, { kind, name } or null.
            this._confirm = null;
            // #1183: the running host-step lock, { phase, at, timer } or null.
            this._lock = null;
        }

        // ---- Lovelace contract -------------------------------------------

        setConfig(config) {
            var mode = (config && config.mode) || 'compact';
            if (mode !== 'compact' && mode !== 'expanded') {
                throw new Error("quizify-host-card: mode must be 'compact' or 'expanded'");
            }
            this._config = {
                mode: mode,
                title: (config && config.title) || null
            };
            this._render();
        }

        getCardSize() {
            return this._config.mode === 'expanded' ? 5 : 2;
        }

        static getStubConfig() {
            return { type: 'custom:quizify-host-card', mode: 'compact' };
        }

        set hass(hass) {
            // The game state comes from Quizify's own socket, which is the
            // authority on the game. hass is kept for exactly two things: the
            // display language, and calling the quizify.start_game SERVICE
            // (#744) — see _startGame.
            this._hass = hass;
            var lang = (hass && (hass.language || (hass.locale && hass.locale.language))) || 'en';
            lang = String(lang).slice(0, 2);
            if (SUPPORTED_LANGS[lang] && lang !== this._lang) {
                this._lang = lang;
                this._render();
                this._loadLabels();
            }
            // The card attached before Lovelace handed it hass, so its first
            // connect could not pair. Try once more now that it can.
            if (!this._pairTried && !this._removed && !this._ws && this._status === 'no-token') {
                this._connect();
            }
        }

        connectedCallback() {
            // Lovelace detaches and re-attaches cards on view switches and
            // reflows; a re-attached card starts its backoff from the bottom.
            this._attempts = 0;
            this._loadLabels();
            this._removed = false;
            this._listen('addEventListener');
            this._connect();
        }

        disconnectedCallback() {
            // Leaving the view must not swallow a kick the host made.
            this._flushKick();
            if (this._retry) { clearTimeout(this._retry); this._retry = null; }
            this._removed = true;   // stop reconnecting once removed
            this._listen('removeEventListener');
            if (this._lock) { clearTimeout(this._lock.timer); this._lock = null; }
            var ws = this._ws;
            this._ws = null;
            this._stopStallWatch();
            if (ws) {
                // Detach the handlers first (#1090): the close event fires
                // later, possibly after a re-attach opened a new socket, and
                // must not null that one.
                ws.onopen = ws.onmessage = ws.onclose = ws.onerror = null;
                try { ws.close(); } catch (e) { /* already gone */ }
            }
        }

        // ---- Wiring ------------------------------------------------------

        // The labels in the card's language: the app bundle's words where it
        // has arrived, the English FALLBACK where it has not (#1177).
        get _t() {
            var bundle = BUNDLES[this._lang] || null;
            var out = {};
            Object.keys(KEYS).forEach(function (k) {
                var v = bundle ? lookup(bundle, KEYS[k]) : undefined;
                out[k] = v !== undefined ? v : (FALLBACK[k] || '');
            });
            return out;
        }

        _loadLabels() {
            var self = this;
            var lang = this._lang;
            if (BUNDLES[lang]) return;
            loadBundle(lang).then(function (bundle) {
                if (bundle && lang === self._lang) self._render();
            });
        }

        _connect() {
            var self = this;
            var ensureUtils = window.QuizifyUtils
                ? Promise.resolve()
                : loadScript(UTILS_URL).catch(function () { /* fall through to no-token */ });

            ensureUtils.then(function () {
                self._token = (window.QuizifyUtils && window.QuizifyUtils.readAdminToken())
                    ? window.QuizifyUtils.readAdminToken()
                    : null;
                return self._token ? self._token : self._pair();
            }).then(function (token) {
                self._token = token || null;
                if (!self._token) {
                    // No credential on this browser yet. Say so — never render a
                    // control surface that silently does nothing (#530).
                    self._status = 'no-token';
                    self._render();
                    return;
                }
                self._open();
            });
        }

        // Pair this browser as the host through the Home Assistant sign-in.
        // Resolves to the admin token (also stored for the admin page) or null.
        _pair() {
            var hass = this._hass;
            if (!hass || typeof hass.callApi !== 'function') return Promise.resolve(null);
            this._pairTried = true;
            return Promise.resolve(hass.callApi('POST', 'quizify/admin/pair'))
                .then(function (body) {
                    var tok = body && body.admin_session_token;
                    if (typeof tok !== 'string' || !tok) return null;
                    if (window.QuizifyUtils) window.QuizifyUtils.writeAdminToken(tok);
                    return tok;
                })
                .catch(function () { return null; });
        }

        _open() {
            var self = this;
            var proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
            var ws;
            try {
                ws = new WebSocket(proto + '//' + location.host + WS_PATH);
            } catch (e) {
                this._scheduleRetry();
                return;
            }
            this._ws = ws;
            this._stopStallWatch();
            this._lightningLive = false;
            this._lastFrameAt = Date.now();

            // The close path, shared by a real close and a detected stall.
            function dropped() {
                if (self._ws !== ws) return;
                self._ws = null;
                self._stopStallWatch();
                if (!self._refused) self._status = 'offline';
                self._render();
                self._scheduleRetry();
            }

            // #1452: the stall watchdog the other surfaces got in #1035. A
            // half-open socket fires neither onclose nor onerror, so the card
            // would keep showing a frozen Lightning round with a green dot.
            // While a question is live, silence past the window drops the
            // socket and takes the reconnect path whose game_state restores
            // the view.
            this._stallTimer = setInterval(function () {
                if (self._ws !== ws || ws.readyState !== 1 /* OPEN */) return;
                if (!self._lightningLive) return;
                if (Date.now() - self._lastFrameAt < STALL_TIMEOUT_MS) return;
                if (window.console && console.warn) {
                    console.warn('[Quizify host card] No frame for ' + STALL_TIMEOUT_MS +
                        'ms during a live round, reconnecting');
                }
                // Detach first so a late close cannot schedule a second retry.
                ws.onopen = ws.onmessage = ws.onclose = ws.onerror = null;
                try { ws.close(); } catch (e) { /* already gone */ }
                dropped();
            }, STALL_CHECK_MS);
            // Never keep a non-browser host (a test harness) alive for it.
            if (this._stallTimer && this._stallTimer.unref) this._stallTimer.unref();

            ws.onopen = function () {
                if (self._ws !== ws) return;
                self._lastFrameAt = Date.now();
                self._attempts = 0;
                self._retryDelay = 0;
                if (!self._refused) self._status = 'online';
                // Token first, out of the URL (#359), then the connect frame.
                ws.send(JSON.stringify({ type: 'admin_auth', token: self._token }));
                ws.send(JSON.stringify({ type: 'admin_connect' }));
            };

            // Every handler ignores a socket that has been superseded (#1090):
            // a stale close would otherwise null the live socket and leave
            // the buttons rendering game_state but sending nothing.
            ws.onmessage = function (evt) {
                if (self._ws !== ws) return;
                self._lastFrameAt = Date.now();
                var msg;
                try { msg = JSON.parse(evt.data); } catch (e) { return; }
                self._handleMessage(msg);
            };

            ws.onclose = dropped;

            ws.onerror = function () { /* onclose does the reconnecting */ };
        }

        /*
         * The card's message router. Same shape as the three page routers so
         * tests/test_frame_surface_coverage_787.py can read its cases (#1182).
         *
         * L1 of the states review: the card used to take players from
         * game_state alone, but a join in the lobby produces only the
         * coalesced player_joined frame (#453) — no snapshot. The card showed
         * "0 players · Waiting for players" with Start locked while the TV
         * listed everyone.
         */
        _handleMessage(msg) {
            var self = this;
            // #1452: arm the stall watchdog from the frame type. Kept out of
            // the switch below, which lists only what the card renders.
            var kind = msg.type || msg.event;
            if (kind === 'lightning_question' || kind === 'lightning_tick') {
                this._lightningLive = true;
            } else if (kind === 'lightning_splash' || kind === 'lightning_recap'
                    || kind === 'game_state' || kind === 'game_reset') {
                this._lightningLive = false;
            }
            if (this._status === 'online') this._freshAt = new Date();
            if (msg.admin_session_token && window.QuizifyUtils) {
                window.QuizifyUtils.writeAdminToken(msg.admin_session_token);
                self._token = msg.admin_session_token;
                if (self._refused) { self._refused = false; self._status = 'online'; }
            }
            // The server refused this browser's token (#1155): "Admin only"
            // on the handshake, ADMIN_REQUIRED on a command. Same note as
            // having no token, never live buttons that fail silently. Sticky
            // until the server grants a token, since game_state is still
            // broadcast to a refused connection.
            if ((msg.type || msg.event) === 'error' && (msg.code === 'ADMIN_REQUIRED'
                    || (msg.code === 'INVALID_ACTION' && msg.message === 'Admin only'))) {
                self._refused = true;
                self._status = 'no-token';
                self._state = null;
                self._dropKick();
                self._render();
                return;
            }
            if (self._refused) return;
            switch (msg.type || msg.event) {
                case 'game_state':
                    self._state = msg;
                    // #1589: started from elsewhere inside the undo window;
                    // the server still takes the kick for a moment (#1588).
                    if (msg.phase !== 'LOBBY') self._flushKick();
                    else self._dropKickIfGone(msg.players);
                    self._render();
                    break;
                case 'player_joined':
                case 'player_left':
                    // The roster frame carries the whole live list, so it
                    // replaces the snapshot's rather than patching it.
                    if (self._state && msg.players) {
                        self._state.players = msg.players;
                        self._dropKickIfGone(msg.players);
                        self._render();
                    }
                    break;
                case 'round_summary':
                    // The reveal carries the new ranking; adopt it so the
                    // cockpit's scores move with the room's.
                    if (self._state) {
                        if (msg.leaderboard) self._state.leaderboard = msg.leaderboard;
                        if (msg.players) self._state.players = msg.players;
                        self._render();
                    }
                    break;
                case 'game_reset':
                    self._dropKick();
                    // The host's socket stays open through a reset and a
                    // fresh snapshot follows; until then the old roster
                    // is gone, not current.
                    if (self._state) {
                        self._state.players = [];
                        self._state.phase = 'LOBBY';
                        self._state.round = 0;
                        self._render();
                    }
                    break;
                case 'scoring_status':
                    self._scoring = msg;
                    self._render();
                    break;
                case 'error':
                    // Refusals were handled above; other errors are for
                    // the page that sent the command.
                    break;
            }
        }

        /*
         * No cap while visible (#1182). A hidden tab waits; _onWake picks it
         * up again the moment the dashboard is looked at or the network
         * returns.
         */
        _stopStallWatch() {
            if (this._stallTimer !== null) {
                clearInterval(this._stallTimer);
                this._stallTimer = null;
            }
        }

        _scheduleRetry() {
            if (this._removed || this._retry) return;
            if (typeof document !== 'undefined' && document.hidden) return;
            var self = this;
            var delay = Math.min(1000 * Math.pow(2, this._attempts), MAX_BACKOFF_MS);
            this._attempts += 1;
            this._retryDelay = delay;
            this._retry = setTimeout(function () { self._retry = null; self._open(); }, delay);
        }

        _listen(method) {
            if (typeof window[method] === 'function') {
                window[method]('online', this._onWake);
                window[method]('pagehide', this._flushKick);
            }
            if (typeof document[method] === 'function') document[method]('visibilitychange', this._onWake);
        }

        _onWake() {
            if (this._removed || this._ws || this._status === 'no-token') return;
            if (typeof document !== 'undefined' && document.hidden) return;
            this._connectNow();
        }

        _connectNow() {
            if (this._retry) { clearTimeout(this._retry); this._retry = null; }
            if (this._ws) return;
            this._open();
        }

        _send(type, data) {
            if (!this._ws || this._ws.readyState !== 1) return;
            var payload = data || {};
            payload.type = type;
            this._ws.send(JSON.stringify(payload));
        }

        /*
         * Starting goes through the quizify.start_game SERVICE, not the socket
         * (#744).
         *
         * The card has no setup screen, so its start_game frame carried no
         * settings at all — and the admin path reads an absent field and an
         * explicit null the same way, so the server could only answer it with
         * the factory game: mixed packs, medium, 10 rounds, German, narrator
         * off. The service is the surface that knows what "no settings given"
         * means: it replays the host's last game. Falls back to the socket when
         * hass is not available (the card can be rendered outside a Lovelace
         * view), so the button is never dead.
         */
        _startGame() {
            var self = this;
            var hass = this._hass;
            this._startError = '';
            // #1589: a kick still in its undo window goes out first.
            this._flushKick();
            if (hass && typeof hass.callService === 'function') {
                var call;
                try {
                    call = hass.callService('quizify', 'start_game', {});
                } catch (e) {
                    call = null;   // a synchronous throw: fall through to the socket
                }
                if (call) {
                    // #1182: the try above only ever caught a synchronous
                    // throw. callService returns a promise, and a refused
                    // start (ServiceValidationError: "no players yet", "not
                    // ready") rejected it with nobody listening — the host
                    // tapped Start and nothing happened. The service's own
                    // message is localized by Home Assistant, so it is shown
                    // as is. A rejection without one means Home Assistant
                    // itself was unreachable, and the socket is the way left.
                    Promise.resolve(call).catch(function (err) {
                        var text = err && (err.message || (err.error && err.error.message));
                        if (text) {
                            self._startError = String(text);
                            self._render();
                        } else {
                            self._send('start_game');
                        }
                    });
                    return;
                }
            }
            this._send('start_game');
        }

        // ---- Rendering ---------------------------------------------------

        /*
         * The one morphing button.
         *
         * Three outcomes, and the middle one is the point of #801:
         *   - a known phase with a message  -> live button
         *   - a known phase without one     -> disabled button naming the
         *     phase ("Bidding for the hot seat"), because the game is running
         *     and the host is simply not the one who advances it
         *   - genuinely no state yet        -> 'Connecting…', which is now
         *     only ever true when it is true
         */
        _primary() {
            var phase = this._state && this._state.phase;
            var action = PHASE_ACTIONS[phase] || null;
            var players = this._visiblePlayers();
            // An empty lobby has nothing to start; say why rather than letting
            // the host tap a button that refuses.
            var blocked = phase === 'LOBBY' && players.length === 0;
            var msg = (action && action.msg) || null;
            var label = action ? this._t[action.labelKey] : this._t.connecting;
            if (phase === 'HOT_SEAT') {
                var seat = (this._state && this._state.hot_seat) || {};
                label = fmt(label, { name: seat.entrant || seat.winner || '…' }, this._lang);
            }
            return {
                label: label,
                msg: msg,
                sub: phase === 'FINALE' ? this._t.nextGameSub : null,
                disabled: !msg || blocked || this._status !== 'online' || this._locked(),
                blockedReason: blocked ? this._t.waiting : null
            };
        }

        _render() {
            if (!this.shadowRoot) return;
            var t = this._t;
            var s = this._state;
            var expanded = this._config.mode === 'expanded';
            var title = this._config.title || t.title;

            if (this._status === 'no-token') {
                this.shadowRoot.innerHTML =
                    '<style>' + STYLE + '</style>' +
                    '<ha-card>' +
                    '<div class="head"><span class="name">' + esc(title) + '</span></div>' +
                    '<p class="note">' + esc(t.noToken) + '</p>' +
                    '<div class="foot"><a href="' + ADMIN_URL + '">' + esc(t.openAdmin) + '</a></div>' +
                    '</ha-card>';
                return;
            }

            var players = this._visiblePlayers();
            var primary = this._primary();
            var offline = this._status === 'offline';
            var meta;
            if (offline && s && this._freshAt) {
                // Old numbers on an offline card carry their age (#1182).
                meta = fmt(t.asOf, { time: this._clock(this._freshAt) }, this._lang);
            } else if (s) {
                meta = fmt(t.meta, {
                    current: s.round || 0,
                    total: s.total_rounds || 0,
                    count: players.length
                }, this._lang);
            } else {
                meta = t.connecting;
            }

            var html = '<style>' + STYLE + '</style><ha-card' + (offline ? ' class="stale"' : '') + '>';
            html += '<div class="head"><span class="name">' + esc(title) + '</span>' +
                    '<span class="meta">' + esc(meta) + '</span></div>';

            if (expanded) {
                html += '<div class="split"><ul class="roster">';
                if (players.length === 0) {
                    html += '<li><span class="nm">' + esc(t.waiting) + '</span></li>';
                }
                // Kicking is lobby-only on the server (#1150), and an × that
                // can only be refused is a lie. During a game the card lists
                // the ranked rows, so a team has one button, as on the host page.
                html += s && s.phase !== 'LOBBY'
                    ? this._gameRosterHtml(players)
                    : this._lobbyRosterHtml(players);
                html += '</ul><div class="qr" id="qr"></div></div>';

                var total = (s && s.total_rounds) || 0;
                var done = (s && s.round) || 0;
                var pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
                html += '<div class="bar"><i style="width:' + pct + '%"></i></div>';
            }

            if (this._pendingKick) html += this._undoHtml();

            var joinUrl = (s && s.join_url) || '/quizify/player';
            if (offline) {
                // L2: a lost socket used to change one footnote while every
                // button stayed live and _send() returned without a word.
                html += '<div class="offline" role="status">' +
                    '<p class="line">' + esc(t.offlineLine) + '</p>';
                if ((this._retryDelay || 0) >= MAX_BACKOFF_MS) {
                    html += '<div class="row"><button id="reconnect">' + esc(t.connectNow) + '</button></div>';
                }
                if (s) html += '<p class="note">' + esc(t.lockedNote) + '</p>';
                html += '</div>';
            }

            // #1183: while a confirm sheet is open it takes the place of the
            // controls, so no tap can land on the main button behind it.
            if (this._confirm && !offline) {
                html += this._confirmHtml();
            } else {
                html += '<button class="primary" id="primary"' + (primary.disabled ? ' disabled' : '') + '>' +
                        esc(primary.label) +
                        (primary.sub ? '<small class="sub">' + esc(primary.sub) + '</small>' : '') +
                        '</button>';

                // #1436: after the finale's main action, the same-settings replay.
                if (s && s.phase === 'FINALE') {
                    html += '<div class="row"><button data-msg="play_again"' +
                        (offline || this._locked() ? ' disabled' : '') + '>' +
                        esc(t.again) + '</button></div>';
                }

                if (expanded) {
                    html += '<div class="row">';
                    // Reveal is admin_skip: it cuts the timer short and shows the
                    // answer, which is what admin.js does behind the same label.
                    // Only two phases accept it (#801) — elsewhere the server
                    // answers ERR_INVALID_ACTION, so the button is not offered.
                    var lock = offline ? ' disabled' : '';
                    if (s && SKIPPABLE_PHASES[s.phase]) {
                        html += '<button data-msg="admin_skip"' + (lock || (this._locked() ? ' disabled' : '')) + '>' +
                            esc(t.reveal) + '</button>';
                    }
                    html += '<button data-ask="end"' + lock + '>' + esc(t.end) + '</button>' +
                        '<button data-ask="reset"' + lock + '>' + esc(t.reset) + '</button>' +
                        '</div>';
                }

                var footNote = offline ? '' : (this._startError || primary.blockedReason || '');
                html += '<div class="foot"><a href="' + esc(joinUrl) + '">' + esc(t.join) + '</a>' +
                        '<span class="note">' + esc(footNote) + '</span>';
                // End game lives in the compact footer (#278 spec). Expanded already
                // carries it in the control row, and there is nothing to end while
                // the lobby is still open — so it appears only where it can act.
                if (!expanded && s && s.phase && s.phase !== 'LOBBY') {
                    html += '<button class="linky" data-ask="end"' + (offline ? ' disabled' : '') + '>' +
                            esc(t.end) + '</button>';
                }
                html += '</div>';
            }

            html += '</ha-card>';
            // A re-render must not drop the keyboard focus off Undo.
            var held = this.shadowRoot.activeElement;
            var undoHeld = !!held && held.id === 'kick-undo';
            this.shadowRoot.innerHTML = html;
            this._bind(primary);
            if (undoHeld) {
                var undo = this.shadowRoot.getElementById('kick-undo');
                if (undo) undo.focus();
            }
            if (expanded) this._drawQr(joinUrl);
        }

        _clock(date) {
            var pad = function (n) { return (n < 10 ? '0' : '') + n; };
            return pad(date.getHours()) + ':' + pad(date.getMinutes());
        }

        /*
         * #1183: the one confirm sheet for everything that reaches every guest
         * (end, reset). Same words and the same
         * button order as the console's dialogs; focus starts on Cancel.
         */
        _confirmHtml() {
            var t = this._t;
            var c = this._confirm;
            var title = c.kind === 'end' ? t.endConfirm : t.resetConfirm;
            var text = c.kind === 'end' ? t.endWarn : t.resetWarn;
            var yes = c.kind === 'end' ? t.end : t.reset;
            return '<div class="confirm" role="alertdialog" aria-modal="true" ' +
                'aria-labelledby="cf-title" aria-describedby="cf-text">' +
                '<p class="cf-title" id="cf-title">' + esc(title) + '</p>' +
                (text ? '<p class="note" id="cf-text">' + esc(text) + '</p>' : '') +
                '<div class="row"><button class="danger" id="cf-yes">' + esc(yes) + '</button>' +
                '<button id="cf-no">' + esc(t.cancel) + '</button></div></div>';
        }

        _ask(kind) {
            this._confirm = { kind: kind };
            this._confirmFocus = true;
            this._render();
        }

        _cancelConfirm() {
            this._confirm = null;
            this._render();
        }

        // The only place the card sends end_game or reset_game.
        _onConfirmed() {
            var c = this._confirm;
            this._confirm = null;
            // #1182: nothing leaves an offline card; the sheet just closes.
            if (this._status !== 'online') c = null;
            if (c && c.kind === 'end') this._send('end_game');
            else if (c && c.kind === 'reset') this._send('reset_game');
            this._render();
        }

        // ---- Kick with undo (#1589, same rules as admin/kick-undo.js) ----

        // The roster without the guest inside the undo window.
        _visiblePlayers() {
            var players = (this._state && this._state.players) || [];
            var pending = this._pendingKick;
            if (!pending) return players;
            return players.filter(function (p) { return p.name !== pending.name; });
        }

        _kickWithUndo(name, button) {
            if (!name) return;
            this._flushKick();
            var self = this;
            var pending = { name: name, deadline: Date.now() + KICK_UNDO_MS };
            pending.timer = setTimeout(function () { self._flushKick(); self._render(); }, KICK_UNDO_MS);
            pending.tick = setInterval(function () { self._paintKickCount(); }, 250);
            this._pendingKick = pending;
            var row = button && button.closest ? button.closest('li') : null;
            var reduced = !!(window.matchMedia
                && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
            if (row && !reduced) {
                // The row slides out before the render that drops it.
                row.classList.add('is-kicking');
                setTimeout(function () { self._render(); }, KICK_SLIDE_MS);
            } else {
                this._render();
            }
        }

        _secondsLeft() {
            return Math.max(0, Math.ceil((this._pendingKick.deadline - Date.now()) / 1000));
        }

        _paintKickCount() {
            var el = this._pendingKick && this.shadowRoot.getElementById('kick-count');
            if (el) el.textContent = String(this._secondsLeft());
        }

        _undoHtml() {
            var t = this._t;
            var name = this._pendingKick.name;
            var text = String(t.removed).split('{name}').map(esc)
                .join('<b>' + esc(name) + '</b>');
            // Every render rebuilds the ring; the negative delay keeps its
            // sweep where the countdown is.
            var gone = KICK_UNDO_MS - (this._pendingKick.deadline - Date.now());
            return '<div class="undo" role="status">' +
                '<span class="ring" aria-hidden="true"><svg viewBox="0 0 30 30">' +
                '<circle cx="15" cy="15" r="12"></circle>' +
                '<circle class="fill" cx="15" cy="15" r="12" transform="rotate(-90 15 15)" ' +
                'style="animation-delay:-' + Math.max(0, gone) + 'ms"></circle></svg>' +
                '<span class="count" id="kick-count">' + this._secondsLeft() + '</span></span>' +
                '<span class="text">' + text + '</span>' +
                '<button type="button" id="kick-undo">' + esc(t.undo) + '</button></div>';
        }

        // Ends the pending kick without sending: Undo, the guest left, a reset.
        _dropKick() {
            var pending = this._pendingKick;
            if (!pending) return null;
            clearTimeout(pending.timer);
            clearInterval(pending.tick);
            this._pendingKick = null;
            return pending.name;
        }

        _dropKickIfGone(players) {
            var pending = this._pendingKick;
            if (!pending || !players) return;
            if (!players.some(function (p) { return p.name === pending.name; })) this._dropKick();
        }

        // The undo window has closed (timeout, a second kick, game start, the
        // card going away): the kick goes out now. The only place the card
        // sends kick_player.
        _flushKick() {
            var name = this._dropKick();
            if (name === null) return;
            this._send('kick_player', { name: name, from_lobby: true });
            // Keep the row gone until the server's roster says the same.
            if (this._state && this._state.players && this._ws && this._ws.readyState === 1) {
                this._state.players = this._state.players.filter(function (p) { return p.name !== name; });
            }
        }

        _undoKick() {
            var name = this._dropKick();
            if (name === null) return;
            this._render();
            var buttons = this.shadowRoot.querySelectorAll('[data-kick]');
            for (var i = 0; i < buttons.length; i++) {
                if (buttons[i].getAttribute('data-kick') !== name) continue;
                var row = buttons[i].closest('li');
                if (row) row.classList.add('is-returning');
                // Keyboard users land back on the row they just restored.
                buttons[i].focus();
            }
        }

        _lobbyRosterHtml(players) {
            var t = this._t;
            var lock = this._status === 'offline' ? ' disabled' : '';
            return players.map(function (p) {
                return '<li>' +
                    '<span class="dot' + (p.connected ? '' : ' off') + '"></span>' +
                    '<span class="nm">' + esc(p.name) + '</span>' +
                    '<span class="sc">' + esc(p.score != null ? p.score : '—') + '</span>' +
                    '<button class="kick" data-kick="' + esc(p.name) + '"' + lock + ' ' +
                    'title="' + esc(t.kick) + '" aria-label="' + esc(t.kick) + ' ' + esc(p.name) + '">×</button>' +
                    '</li>';
            }).join('');
        }

        _gameRosterHtml(players) {
            var t = this._t;
            var status = this._scoring || { out: [], back: [], flags: {} };
            var offline = this._status === 'offline';
            var connected = {};
            players.forEach(function (p) { connected[p.name] = p.connected; });
            var out = {};
            status.out.forEach(function (r) { out[r.entrant_id] = true; });
            var board = this._state.leaderboard || players;
            var rows = board
                .filter(function (r) { return !out[r.entrant_id || r.name]; })
                .concat(status.back.filter(function (r) {
                    return !board.some(function (b) { return b.entrant_id === r.entrant_id; });
                }))
                .sort(function (a, b) { return b.score - a.score; });
            var html = rows.map(function (r) {
                var id = r.entrant_id || r.name;
                var flag = status.flags[id];
                var on = id in connected ? connected[id] : !(flag && flag.present === 0);
                return '<li class="wrap">' +
                    '<span class="dot' + (on ? '' : ' off') + '"></span>' +
                    '<span class="nm">' + esc(r.name) + '</span>' +
                    '<span class="sc">' + esc(r.score) + '</span>' +
                    (flag && flag.can_take_out && !offline
                        ? '<button class="scoring" data-scoring-out="' + esc(id) + '">' + esc(t.scoringOut) + '</button>'
                        : '') +
                    (flag && flag.on_podium ? '<span class="hint">' + esc(t.scoringPodium) + '</span>' : '') +
                    '</li>';
            }).join('');
            if (status.out.length) {
                html += '<li class="section">' + esc(t.scoringSection) + '</li>';
                html += status.out.map(function (r) {
                    return '<li>' +
                        '<span class="dot off"></span>' +
                        '<span class="nm">' + esc(r.name) + '</span>' +
                        '<span class="sc">' + esc(r.score) + '</span>' +
                        '<button class="scoring" data-scoring-back="' + esc(r.entrant_id) + '"' + (offline ? ' disabled' : '') + '>' + esc(t.scoringBack) + '</button>' +
                        '</li>';
                }).join('');
            }
            return html;
        }

        _locked() {
            return !!this._lock;
        }

        // Every host step goes through here (#1183): sent once, then locked.
        _hostStep(msg) {
            if (this._lock || !msg) return;
            this._dispatch(msg);
            var self = this;
            var lock = { phase: this._state && this._state.phase, at: Date.now(), timer: null };
            this._lock = lock;
            function release() {
                if (self._lock !== lock) return;
                var phase = self._state && self._state.phase;
                if (phase === lock.phase && Date.now() - lock.at < HOST_STEP_MAX_MS) {
                    lock.timer = setTimeout(release, 250);
                    return;
                }
                self._lock = null;
                self._render();
            }
            lock.timer = setTimeout(release, HOST_STEP_MIN_MS);
            this._render();
        }

        // One place decides socket vs service, so every button reaches start_game
        // the same way no matter which control fired it (#744).
        _dispatch(msg) {
            if (msg === 'start_game') { this._startGame(); return; }
            this._send(msg);
        }

        _bind(primary) {
            var self = this;
            var again = this.shadowRoot.getElementById('reconnect');
            if (again) {
                again.addEventListener('click', function () { self._connectNow(); });
            }
            var btn = this.shadowRoot.getElementById('primary');
            if (btn && primary.msg) {
                btn.addEventListener('click', function () { self._hostStep(primary.msg); });
            }
            var others = this.shadowRoot.querySelectorAll('[data-msg]');
            for (var i = 0; i < others.length; i++) {
                (function (el) {
                    el.addEventListener('click', function () { self._hostStep(el.dataset.msg); });
                })(others[i]);
            }
            var asks = this.shadowRoot.querySelectorAll('[data-ask]');
            for (var q = 0; q < asks.length; q++) {
                (function (el) {
                    el.addEventListener('click', function () {
                        self._ask(el.dataset.ask);
                    });
                })(asks[q]);
            }
            var kicks = this.shadowRoot.querySelectorAll('[data-kick]');
            for (var k = 0; k < kicks.length; k++) {
                (function (el) {
                    el.addEventListener('click', function () {
                        self._kickWithUndo(el.getAttribute('data-kick'), el);
                    });
                })(kicks[k]);
            }
            var undo = this.shadowRoot.getElementById('kick-undo');
            if (undo) undo.addEventListener('click', function () { self._undoKick(); });
            var yes = this.shadowRoot.getElementById('cf-yes');
            var no = this.shadowRoot.getElementById('cf-no');
            if (yes) yes.addEventListener('click', function () { self._onConfirmed(); });
            if (no) {
                no.addEventListener('click', function () { self._cancelConfirm(); });
                var sheet = this.shadowRoot.querySelector('.confirm');
                sheet.addEventListener('keydown', function (e) {
                    if (e.key === 'Escape') { e.preventDefault(); self._cancelConfirm(); }
                });
                if (this._confirmFocus) { this._confirmFocus = false; no.focus(); }
            }
            var scoring = this.shadowRoot.querySelectorAll('[data-scoring-out],[data-scoring-back]');
            for (var c = 0; c < scoring.length; c++) {
                (function (el) {
                    var takeOut = el.hasAttribute('data-scoring-out');
                    el.addEventListener('click', function () {
                        self._send('set_scoring', {
                            entrant_id: el.getAttribute(takeOut ? 'data-scoring-out' : 'data-scoring-back'),
                            out: takeOut
                        });
                    });
                })(scoring[c]);
            }
        }

        _drawQr(joinUrl) {
            var box = this.shadowRoot.getElementById('qr');
            if (!box) return;
            var absolute = new URL(joinUrl, location.origin).href;
            var self = this;
            loadScript(QR_URL).then(function () {
                if (typeof QRCode === 'undefined') return;
                if (self._qrDrawnFor === absolute && box.firstChild) return;
                box.innerHTML = '';
                new QRCode(box, {
                    text: absolute, width: 96, height: 96,
                    correctLevel: QRCode.CorrectLevel.M
                });
                self._qrDrawnFor = absolute;
            }).catch(function () { /* no QR is survivable; the link stays */ });
        }
    }

    window.customElements.define(TAG, QuizifyHostCard);

    // Card picker entry, so the card is discoverable in the UI editor rather
    // than only via YAML.
    window.customCards = window.customCards || [];
    window.customCards.push({
        type: TAG,
        name: 'Quizify Host',
        description: 'Start, advance and end a Quizify game from a dashboard.',
        preview: false
    });
})();
