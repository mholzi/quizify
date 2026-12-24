/**
 * Quizify — Admin panel client.
 * Manages game setup, lobby, live monitoring, and game flow control.
 */

(function () {
    'use strict';
    // Panels split out of this file (#1344): see js/admin/.
    const { _pushTtsConfig, _pushHouseConfig } = window.QuizifyAdminHouse;
    const { _rosterHasName, handleGameState, handleWagerProgress, handleQuestionStarted, handleRoundSummary, handleFinale, handleGameReset, handleAdminLightningSplash, handleAdminLightningQuestion, handleAdminLightningRecap, handleScoringStatus, handlePowerUpApplied, showAdminReaction, handleReactionBonus, handleHotSeatAuction, handleHotSeatBidCount, handleHotSeatNoBids, handleHotSeatAwarded, handleHotSeatQuestion, handleHotSeatTick, handleHotSeatResult, handleAnswerProgress, handleEveningTally, handleHeadToHead, _dismissStarCard, _answerInstallOffer } = window.QuizifyAdminLiveControl;
    const { _applyCustomPreset, updatePackUIScaling, buildHeroPackChips, updateSettingsSummary, updateCategorySummary, setupChips, closeAdminJoinModal, renderLobbyPlayers, setLobbyTeams, _renderNextGameCard, _packsEditedByHost, _worldCupChipForLang, _heroFeatureChipForLang, syncHeroFeatureCardState, syncHeroPackChips, doStartGameNoJoin, generateQR, setupAdminJoinModal, applySeasonalBadges } = window.QuizifyAdminSetup;


    // ---- State ----
    let ws = null;
    let reconnectAttempts = 0;
    // Mirror the player-side reconnect policy (player-utils.js): exponential
    // backoff capped at 30s. An HA restart takes 1-5 min (#290), and since
    // #1182 there is no attempt cap at all while the page is visible: ten
    // attempts were about three minutes, so the host often gave up just
    // before Home Assistant came back.
    const MAX_RECONNECT_DELAY_MS = 30000;
    let _redirecting = false;
    // When the admin joined themselves as a player via "Als Spieler
    // beitreten", we keep them on the admin page during LOBBY. This
    // holds their player name so handleGameState can redirect to
    // /quizify/player once the phase leaves LOBBY (so admin can
    // actually answer questions).
    let _adminJoinedAs = null;
    // #1035: true between a Lightning question and its recap, the stretch in
    // which the server ticks every second. The intro splash is excluded: it
    // holds for seconds with no frame at all. createSocket's stall watchdog
    // reads this through stallGuard.
    let _lightningLive = false;
    // Initial UI language, in priority order (#152):
    //   1. Home Assistant's configured language (Settings → General),
    //      injected server-side into the quizify-ha-lang meta tag.
    //   2. Browser locale — the standalone dev server has no hass, so the
    //      meta tag is empty there.
    //   3. 'en' as a final fallback.
    // HA is authoritative; there is no localStorage persistence. A full-page
    // reload (e.g. player-end "Neues Spiel starten" → /quizify/admin) always
    // resolves back to the HA language rather than a stale per-device choice.
    let selectedLanguage = (function () {
        // The host's UI language IS the game language here: the language chip
        // row drives start_game, and a game is filtered to packs of that
        // language. French has a full UI bundle (#1260) but no French pack
        // yet, so a French Home Assistant must not land on 'fr' — the pool
        // would be empty. A language the server did not render a chip for
        // (it renders one per language present in the loaded packs) is not
        // playable and falls back to English. de/en/es keep their own path.
        function playable(code) {
            if (code !== 'fr' && code !== 'nl') return code;
            var chips = document.getElementById('language-chips');
            return (chips && chips.querySelector('.chip[data-value="' + code + '"]')) ? code : 'en';
        }
        function normalize(code) {
            var c = String(code || '').toLowerCase();
            if (c.indexOf('de') === 0) return 'de';
            if (c.indexOf('es') === 0) return 'es';
            if (c.indexOf('fr') === 0) return playable('fr');
            if (c.indexOf('nl') === 0) return playable('nl');
            return 'en';
        }
        var meta = document.querySelector('meta[name="quizify-ha-lang"]');
        var haLang = meta ? meta.getAttribute('content') : '';
        // Guard against an unsubstituted {{HA_LANG}} token leaking through.
        if (haLang && haLang.indexOf('{') === -1) return normalize(haLang);
        if (window.QuizifyI18n && QuizifyI18n.detectBrowserLanguage) {
            return playable(QuizifyI18n.detectBrowserLanguage());
        }
        return 'en';
    })();

    // Game state
    let currentPhase = 'LOBBY';

    // #215: hook for sw-update.js — is the admin screen idle enough that a
    // service-worker-triggered reload won't interrupt anything? Idle = setup /
    // lobby, the per-round reveal, the lightning recap, and the finale end
    // screen. NOT idle during a live question or a live lightning round, where
    // a reload would yank the host out mid-play.
    window.quizifyIsIdleForReload = function () {
        switch (currentPhase) {
            case 'QUESTION_ACTIVE':
            case 'LIGHTNING':
            // #699: a reload during any of these lands on #setup-screen,
            // which is the default active view and which handleRoundSummary
            // never leaves. From there the only visible way on is Start —
            // and Start resets a non-LOBBY game, so a service-worker update
            // mid-reveal could quietly wipe every score.
            case 'ANSWER_REVEAL':
            case 'WAGER_ACTIVE':
            case 'LIGHTNING_RECAP':
            case 'HOT_SEAT_AUCTION':
            case 'HOT_SEAT':
            case 'HOT_SEAT_REVEAL':
            case 'PAUSED':
                return false;
            default:
                // LOBBY, FINALE, and any setup state before a game starts.
                return true;
        }
    };

    // ---- Simple inline timer ----
    // #706: the seconds used to be written into #admin-timer-bar, which is the
    // 6px .timer-bar-container — so the text wiped .timer-bar-fill and spilled
    // out of a strip six pixels tall, while the element built for it
    // (#admin-timer-bar-text, 1.5rem bold tabular with warning/critical
    // states) was never written at all. The text goes to the text node, the
    // bar keeps its fill, and the fill now actually empties: start() has
    // always been handed the duration and never used it.
    var adminTimerTextEl = null;
    var adminTimerFillEl = null;
    var adminTimerDuration = 0;
    var adminTimerInterval = null;

    function _adminTimerText() {
        if (!adminTimerTextEl) {
            adminTimerTextEl = document.getElementById('admin-timer-bar-text');
        }
        return adminTimerTextEl;
    }

    function _adminTimerFill() {
        if (!adminTimerFillEl) {
            var bar = document.getElementById('admin-timer-bar');
            adminTimerFillEl = bar ? bar.querySelector('.timer-bar-fill') : null;
        }
        return adminTimerFillEl;
    }

    var adminTimer = {
        start: function(duration) {
            adminTimerDuration = typeof duration === 'number' && duration > 0
                ? duration
                : 0;
            clearInterval(adminTimerInterval);
            var fill = _adminTimerFill();
            if (fill) fill.style.width = '100%';
        },
        update: function(remaining) {
            var left = Math.max(0, remaining);
            var textEl = _adminTimerText();
            if (textEl) {
                textEl.textContent = Math.ceil(left) + 's';
                // The same thresholds the player's clock uses, so host and
                // room turn red at the same moment.
                textEl.classList.toggle('critical', left <= 5);
                textEl.classList.toggle('warning', left > 5 && left <= 10);
            }
            var fill = _adminTimerFill();
            if (fill && adminTimerDuration > 0) {
                fill.style.width = (100 * left / adminTimerDuration) + '%';
            }
        },
        stop: function() {
            clearInterval(adminTimerInterval);
            var textEl = _adminTimerText();
            if (textEl) {
                textEl.textContent = '';
                textEl.classList.remove('warning', 'critical');
            }
            var fill = _adminTimerFill();
            if (fill) fill.style.width = '0%';
        }
    };

    // ---- DOM refs ----
    const views = {
        setup: document.getElementById('setup-screen'),
        lobby: document.getElementById('lobby-screen'),
        game: document.getElementById('game-view'),
        finale: document.getElementById('admin-finale-view'),
        lightning: document.getElementById('admin-lightning-view'),
        lightningRecap: document.getElementById('admin-lightning-recap-view'),
        notHost: document.getElementById('not-host-screen'),
    };

    const els = {
        categoryChips: document.getElementById('category-chips'),
        heroPackChips: document.getElementById('hero-pack-chips'),
        featuredSpotlight: document.getElementById('featured-spotlight'),
        spotlightTitle: document.getElementById('spotlight-title'),
        spotlightMeta: document.getElementById('spotlight-meta'),
        themeTabs: document.getElementById('theme-tabs'),
        difficultyChips: document.getElementById('difficulty-chips'),
        roundsChips: document.getElementById('rounds-chips'),
        timerChips: document.getElementById('timer-chips'),
        languageChips: document.getElementById('language-chips'),
        qrContainer: document.getElementById('qr-container'),
        dashboardLink: document.getElementById('dashboard-link'),
        lobbyPlayerChips: document.getElementById('lobby-player-chips'),
        lobbyPlayersEmpty: document.getElementById('lobby-players-empty'),
        startGameBtn: document.getElementById('start-game-btn'),
        heroFeatureCard: document.getElementById('hero-feature-card'),
        startGameplayBtn: document.getElementById('start-gameplay-btn'),
        participateBtn: document.getElementById('participate-btn'),
        // In-game
        adminRound: document.getElementById('admin-round'),
        adminQuestion: document.getElementById('admin-question'),
        // #832: the Hot Seat's second line — bid count, price of the chair,
        // settlement. Not #admin-correct, which is styled as a success.
        adminDetourNote: document.getElementById('admin-detour-note'),
        adminCorrect: document.getElementById('admin-correct'),
        gameLeaderboard: document.getElementById('game-leaderboard'),
        // #830: who the room is still waiting for, and the two analytics
        // lines the server has always sent this page and this page dropped.
        adminAnswerProgress: document.getElementById('admin-answer-progress'),
        adminLobbyH2h: document.getElementById('admin-lobby-h2h'),
        // #741: the same power-up strip the television got, on the screen
        // where the host notices why the points jumped.
        powerupBanners: document.getElementById('powerup-banners'),
        reactionLayer: document.getElementById('reaction-layer'),
        nextQuestionBtn: document.getElementById('next-question-btn'),
        endGameBtn: document.getElementById('end-game-btn'),
        // #1017: the live-question controls and the row that holds them.
        liveControls: document.getElementById('admin-live-controls'),
        skipBtn: document.getElementById('admin-skip-btn'),
        pauseBtn: document.getElementById('admin-pause-btn'),
        resumeBtn: document.getElementById('admin-resume-btn'),
        // #1024 review: the "game paused" line under the frozen clock.
        pausedIndicator: document.getElementById('admin-paused-indicator'),
        resetGameBtn: document.getElementById('reset-game-btn'),
        // Finale
        adminPodium: document.getElementById('admin-podium'),
        adminFinaleLeaderboard: document.getElementById('admin-finale-leaderboard'),
        adminFinaleH2h: document.getElementById('admin-finale-h2h'),
        adminEveningTally: document.getElementById('admin-evening-tally'),
        newGameBtn: document.getElementById('new-game-btn'),
        starCard: document.getElementById('admin-star-card'),
        starCardGive: document.getElementById('admin-star-give'),
        starCardNo: document.getElementById('admin-star-no'),
        lobbyBackBtn: document.getElementById('lobby-back-btn'),
        // #1213: the setup screen's "lobby still open" line and its way back.
        setupLobbyOpen: document.getElementById('setup-lobby-open'),
        setupLobbyOpenText: document.getElementById('setup-lobby-open-text'),
        setupLobbyReturnBtn: document.getElementById('setup-lobby-return-btn'),
        // #1341: restart-pending notice (HACS update, no HA restart yet).
        setupUpdatePending: document.getElementById('setup-update-pending'),
        setupUpdateHowtoBtn: document.getElementById('setup-update-howto-btn'),
        setupUpdateSteps: document.getElementById('setup-update-steps'),
        // Lightning Round (issue #42 mechanics, #285 auto-trigger). The manual
        // start / start-questions / end / again controls were retired; only
        // the display elements + the recap "Continue" button remain.
        adminLightningProgress: document.getElementById('admin-lightning-progress'),
        adminLightningQuestion: document.getElementById('admin-lightning-question'),
        adminLightningTimer: document.getElementById('admin-lightning-timer'),
        adminLightningSplash: document.getElementById('admin-lightning-splash'),
        adminLightningSplashRules: document.getElementById('admin-lightning-splash-rules'),
        adminLightningQuestionSection: document.getElementById('admin-lightning-question-section'),
        adminLightningRecapLeaderboard: document.getElementById('admin-lightning-recap-leaderboard'),
        adminLightningRecapGrid: document.getElementById('admin-lightning-recap-grid'),
        adminLightningContinueBtn: document.getElementById('admin-lightning-continue-btn'),
        // Admin join modal
        adminJoinModal: document.getElementById('admin-join-modal'),
        adminNameInput: document.getElementById('admin-name-input'),
        adminJoinBtn: document.getElementById('admin-join-btn'),
        adminCancelBtn: document.getElementById('admin-cancel-btn'),
    };
    // Hand the shared state and helpers to the panels (#1344).
    window.QuizifyAdminHouse.bind({
        _sendLobbyPush: _sendLobbyPush,
        _t: _t,
        _adminFetch: _adminFetch,
        on: on,
        send: send,
    });
    window.QuizifyAdminLiveControl.bind({
        get currentPhase() { return currentPhase; },
        set currentPhase(v) { currentPhase = v; },
        get _adminJoinedAs() { return _adminJoinedAs; },
        set _adminJoinedAs(v) { _adminJoinedAs = v; },
        get _redirecting() { return _redirecting; },
        set _redirecting(v) { _redirecting = v; },
        redirectToPlayer: redirectToPlayer,
        views: views,
        showView: showView,
        initJoinUrl: initJoinUrl,
        _rememberLobby: _rememberLobby,
        adminTimer: adminTimer,
        els: els,
        _t: _t,
        get _lightningLive() { return _lightningLive; },
        set _lightningLive(v) { _lightningLive = v; },
        _tOr: _tOr,
        get _pwaInstall() { return _pwaInstall; },
        send: send,
    });
    window.QuizifyAdminSetup.bind({
        els: els,
        get selectedLanguage() { return selectedLanguage; },
        _t: _t,
        _adminFetch: _adminFetch,
        _applyLanguage: _applyLanguage,
        openConfirmModal: openConfirmModal,
        closeConfirmModal: closeConfirmModal,
        showErrorToast: showErrorToast,
        _pushDifficulty: _pushDifficulty,
        _sendLobbyPush: _sendLobbyPush,
        on: on,
        get currentPhase() { return currentPhase; },
        get _adminJoinedAs() { return _adminJoinedAs; },
        set _adminJoinedAs(v) { _adminJoinedAs = v; },
        openKickModal: openKickModal,
        house: window.QuizifyAdminHouse,
        send: send,
        get _redirecting() { return _redirecting; },
        redirectToPlayer: redirectToPlayer,
    });


    // ---- Redirect helper ----
    function redirectToPlayer(name) {
        _redirecting = true;
        sessionStorage.setItem('quizify_admin_name', name);
        var url = new URL('/quizify/player', location.href);
        url.searchParams.set('name', name);
        url.searchParams.set('admin', 'true');
        // When the admin already registered as a player on the admin WS
        // (via "Als Spieler beitreten"), the player page must reconnect
        // with the fresh session_token instead of doing a fresh join —
        // otherwise the still-open admin WS holds the player slot and
        // the join fails with "Name bereits vergeben".
        if (_adminJoinedAs === name) {
            url.searchParams.set('reconnect', '1');
        }
        window.location.href = url.toString();
    }

    // ---- Lobby reload (#1209) ----
    //
    // The setup → lobby step is a client-side view switch, and a reload
    // starts the page on setup again: the host lost the lobby (QR, roster,
    // Start) and the settings behind it. The host's own seat, joined over
    // this page's socket, was bound to the socket the reload closed, and the
    // new socket never took it back, so the server dropped it after the
    // lobby grace (LOBBY_DISCONNECT_GRACE_PERIOD, 5 s).
    //
    // Both are kept in sessionStorage, which belongs to this tab and survives
    // its reload: other tabs and phones in the same browser share
    // localStorage, and the player session there may be someone else's by
    // now. A new tab or a reset finds neither (_afterLobbyFrame); a started
    // game finds no lobby. The start button writes the lobby, the back
    // button and everything that leaves the lobby forget it.
    //
    // #1346: the seat is the host seat QuizifyClientCore owns (#1212), the
    // same one the redirect at Start resumes on, with the lifetime
    // documented there. This page keeps no copy of its own; it only decides
    // when to *use* the seat: in the lobby, over its own socket.
    var LOBBY_RELOAD_KEY = 'quizify_admin_lobby';
    var _lobbyReloadDone = false;

    function _storeGet(key) {
        try { return sessionStorage.getItem(key); } catch (e) { return null; }
    }

    function _storeSet(key, value) {
        try {
            if (value == null) sessionStorage.removeItem(key);
            else sessionStorage.setItem(key, value);
        } catch (e) { /* storage unavailable: this tab only */ }
    }

    // The lobby is on screen: remember it, and the settings Start will send
    // (the preset shape, so _applyCustomPreset can put them back).
    function _rememberLobby() {
        _storeSet(LOBBY_RELOAD_KEY, JSON.stringify({
            rounds: window.QuizifyAdminSetup.selectedRounds,
            difficulty: window.QuizifyAdminSetup.selectedDifficulty,
            timer: window.QuizifyAdminSetup.selectedTimer,
            lightning: window.QuizifyAdminSetup.selectedLightning,
            hot_seat: window.QuizifyAdminSetup.selectedHotSeat,
            powerups: window.QuizifyAdminSetup.selectedPowerups,
            wager: window.QuizifyAdminSetup.selectedWager,
            auto_advance: window.QuizifyAdminSetup.selectedAutoAdvance,
            language: selectedLanguage,
            packs: (window.QuizifyAdminSetup.selectedCategories || []).slice()
        }));
    }

    function _forgetLobbyReload() {
        _storeSet(LOBBY_RELOAD_KEY, null);
    }

    // Every frame, after handleMessage (routeMessage): the lobby is over once
    // the page has left it, by a start from any surface or a reset. A reset
    // also ends the seat (the server dropped every session). A started game
    // does not: /quizify/player resumes on the seat after the redirect
    // (#1212), and this page only takes it back in a lobby (#1346).
    function _afterLobbyFrame(msg) {
        var type = msg.type || msg.event;
        if (type === 'game_reset' || currentPhase !== 'LOBBY') {
            _forgetLobbyReload();
        }
        if (type === 'game_reset') window.QuizifyClientCore.clearHostSeat();
    }

    // The server's answer to admin_connect (the host confirmation) in the
    // lobby, from _onHostConfirmed: after handleGameState has drawn the
    // frame (and put _adminJoinedAs back, #1156), before the lobby settings
    // are pushed, so the pushes carry what is restored here (#1201).
    function _resumeLobbyAfterReload(msg) {
        // The seat: the roster still lists it inside the grace, and the
        // token this tab was given proves it is ours. Any new admin socket
        // has to take it back, a blip as much as a reload. The server
        // checks the token as for any phone (handle_reconnect).
        // #1346: the host seat QuizifyClientCore keeps for this tab, and
        // only under the name this page joined as.
        var seatName = _adminJoinedAs || _storeGet('quizify_admin_name');
        var seat = window.QuizifyClientCore.getHostSeat();
        if (seatName && seat.token && seat.name === seatName &&
                msg.players && _rosterHasName(msg.players, seatName)) {
            send('reconnect', { session_token: seat.token, name: seatName });
        } else if (seat.token) {
            // Not ours any more (gone after the grace, or never seated).
            window.QuizifyClientCore.clearHostSeat();
        }
        // The view, once per page load: a reconnect without a reload is
        // still on the view it had.
        if (_lobbyReloadDone) return;
        _lobbyReloadDone = true;
        var raw = _storeGet(LOBBY_RELOAD_KEY);
        if (!raw) return;
        var saved = null;
        try { saved = JSON.parse(raw); } catch (e) { saved = null; }
        if (!saved || typeof saved !== 'object') {
            _forgetLobbyReload();
            return;
        }
        _applyCustomPreset(saved);
        showView('lobby');
        initJoinUrl();
    }

    // ---- View management ----
    function showView(name) {
        if (_redirecting) return;
        Object.values(views).forEach(function (v) { if (v) v.classList.remove('active'); });
        if (views[name]) views[name].classList.add('active');
        // Header reset button: only useful once a game exists. Hide it on
        // the setup screen (nothing to reset) and reveal it everywhere
        // else. handleGameReset returns us to 'setup', re-hiding it.
        if (els.resetGameBtn) {
            // #1053: nor on the "not the host" page, which carries no control
            // that changes the game. reset_game is the one command the server
            // lets ANY connection send while no host is connected (#207), so
            // this button in particular must not be offered there.
            els.resetGameBtn.classList.toggle(
                'hidden', name === 'setup' || name === 'notHost'
            );
        }
        // #1030: End Game follows the host into the Lightning Round.
        //
        // #1017 kept End reachable through every phase the game view shows,
        // but the Lightning Round has views of its own, and #end-game-btn
        // lives in the game view's sticky bar — so from the splash to the
        // recap the only control left was the header Reset. Each view that
        // should offer End carries a [data-end-game-slot] action bar; showing
        // that view moves the one button into it (same id, same click wiring,
        // same confirm modal). On the game view the phase handlers decide its
        // visibility as before; the lightning views always offer it, because
        // end_game has no phase guard server-side. Pause is deliberately not
        // carried along: the server only pauses QUESTION_ACTIVE
        // (PhaseController.pause), so it would be a dead button.
        var endBtn = els.endGameBtn;
        var slot = (endBtn && views[name] && typeof views[name].querySelector === 'function')
            ? views[name].querySelector('[data-end-game-slot]') : null;
        if (slot) {
            if (endBtn.parentNode !== slot) slot.appendChild(endBtn);
            if (name === 'lightning' || name === 'lightningRecap') {
                endBtn.classList.remove('hidden');
            }
        }
    }

    // ---- Collapsible sections ----
    function setupCollapsibles() {
        document.addEventListener('click', function (e) {
            var header = e.target.closest('.section-header-collapsible');
            if (!header) return;
            var section = header.closest('.section-collapsible');
            if (section) {
                section.classList.toggle('collapsed');
                header.setAttribute('aria-expanded', String(!section.classList.contains('collapsed')));
            }
        });
    }

    function _t(key, params) {
        if (window.QuizifyI18n && typeof window.QuizifyI18n.t === 'function') {
            return window.QuizifyI18n.t(key, params);
        }
        return key;
    }

    /**
     * ``_t`` with a written-out English fallback.
     *
     * ``_t()`` hands back the key itself when no bundle is loaded, so the
     * fallback has to be chosen on that rather than on falsiness — otherwise
     * the host reads "hotSeat.hostSeated" off the screen (#732).
     */
    function _tOr(key, params, fallback) {
        var text = _t(key, params);
        return (text && text !== key) ? text : fallback;
    }

    // ── Saved presets (#433) ──────────────────────────────────────────
    // Server-stored, so a preset saved on the living-room tablet is there on
    // the host's phone too. The four built-in cards below are untouched by
    // all of this; this only adds a chip row above them.

    // #608: one place that turns "I hold the admin token" into a request.
    //
    // The token used to ride along as ?token=, which put a replayable
    // full-control credential into aiohttp's access log and every reverse proxy
    // in front of HA — the leak #359 removed. The rule was even written down,
    // three lines above one of the four sites that broke it, which is why this
    // is now a function rather than a comment.
    function _adminFetch(url, opts) {
        var tok = QuizifyUtils.readAdminToken();
        var init = opts || {};
        init.headers = init.headers || {};
        if (tok) init.headers['X-Quizify-Token'] = tok;
        return fetch(url, init);
    }
    window.QuizifyAdminSetup.run1();

    window.QuizifyAdminHouse.run1();


    // Tell the server which language the lobby is being run in (#776). No-op
    // until the server has confirmed this socket as the host; the
    // confirmation replays it (#1201), the same contract _pushTtsConfig /
    // _pushHouseConfig work under.
    function _pushLanguage() {
        _sendLobbyPush('set_language', { language: selectedLanguage });
    }

    // The same for the difficulty (#851). `GameState.difficulty` is written by
    // start_game and by nothing else, so the lobby snapshot every phone and
    // the television render described the PREVIOUS game — the constructor
    // default on the first game of the evening, the last game's pick after
    // that. Pushing the chip the moment it changes is what #776 did for the
    // language, for the same reason and with the same no-op-if-closed
    // contract.
    function _pushDifficulty() {
        _sendLobbyPush('set_difficulty', { difficulty: window.QuizifyAdminSetup.selectedDifficulty });
    }

    // #889: everything a language pick has to do, in one callable place.
    // The chip row used to own this body, which meant the ONLY way to change
    // the language was a human tap — a saved preset restoring its language had
    // no way in, and a Spanish preset on a German host activated hidden ES
    // pack chips while start_game still sent `language: 'de'`, so build_pool
    // filtered the pool to nothing and the host read "no questions" with the
    // chosen packs invisible on screen. Called by the chip handler and by
    // _applyCustomPreset alike; painting the chip row here is what keeps the
    // programmatic path honest, because no click ran to do it.
    function _applyLanguage(v) {
        // Session-only switch — not persisted. On the next full-page reload
        // the UI resolves back to the Home Assistant language (#152).
        selectedLanguage = v;
        if (els.languageChips) {
            els.languageChips.querySelectorAll('.chip').forEach(function (c) {
                c.classList.toggle('active', c.dataset.value === v);
            });
        }
        // Carry the pick to the game right away so phones already sitting in
        // the lobby re-render, instead of finding out at start_game (#776).
        _pushLanguage();
        // Show/hide category chips based on selected language
        if (els.categoryChips) {
            var chips = els.categoryChips.querySelectorAll('.chip[data-lang]');
            chips.forEach(function (chip) {
                chip.style.display = (chip.dataset.lang === v) ? '' : 'none';
            });
            // Reset to mixed if current category doesn't match language
            var activeChip = els.categoryChips.querySelector('.chip.active');
            if (activeChip && activeChip.dataset.lang && activeChip.dataset.lang !== v) {
                activeChip.classList.remove('active');
                var mixedChip = els.categoryChips.querySelector('.chip[data-value="mixed"]');
                if (mixedChip) mixedChip.classList.add('active');
                window.QuizifyAdminSetup.selectedCategory = 'mixed';
                window.QuizifyAdminSetup.selectedCategories = [];
            }
        }
        // The update banner names packs of the picked language only (#968).
        if (window.QuizifyAdminPackNews) window.QuizifyAdminPackNews.renderNames(v);
        // Re-evaluate pack-UI scaling: visible pack count may have
        // crossed a threshold (e.g. DE has 12 packs but EN has 3).
        updatePackUIScaling(v);
        // Rebuild the hero pack chips for the new language.
        buildHeroPackChips();
        // Re-translate the entire admin UI so labels switch
        // immediately on language pick (was previously a static
        // mismatch — admin saw mixed DE/EN labels).
        if (window.QuizifyI18n) {
            QuizifyI18n.setLanguage(v).then(function () {
                QuizifyI18n.initPageTranslations();
                updateSettingsSummary();
                updateCategorySummary();
            });
        } else {
            updateSettingsSummary();
            updateCategorySummary();
        }
    }

    setupChips(els.languageChips, _applyLanguage);
    // Init: sync language-chip active state + category-chip visibility to
    // the restored language (default German). Without this, a reloaded admin
    // page always showed the German chip active even after restoring English.
    if (els.languageChips) {
        els.languageChips.querySelectorAll('.chip').forEach(function (c) {
            c.classList.toggle('active', c.dataset.value === selectedLanguage);
        });
    }
    if (els.categoryChips) {
        els.categoryChips.querySelectorAll('.chip[data-lang]').forEach(function (chip) {
            chip.style.display = (chip.dataset.lang === selectedLanguage) ? '' : 'none';
        });
    }
    setupCollapsibles();

    // ---- WebSocket ----
    // #1151: the backoff timer's id. connect() has three callers (this timer,
    // the visibilitychange handler and the retry dot); without the id a
    // foreground during a backoff opened a socket and the timer then opened a
    // second one, and every frame rendered twice.
    var _reconnectTimer = null;

    function connect() {
        if (_reconnectTimer !== null) {
            clearTimeout(_reconnectTimer);
            _reconnectTimer = null;
        }
        // A live or still-connecting socket is the connection; do not stack a
        // second one next to it.
        if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
        var savedToken = QuizifyUtils.readAdminToken();
        var sock = null;
        // #359: the admin token travels as the FIRST frame (admin_auth), never
        // in the URL, where it leaked into access logs and browser history.
        // The server no longer reads ?token= at all.
        sock = ws = window.QuizifyClientCore.createSocket('/api/quizify/ws?role=admin', {
            logPrefix: '[Quizify Admin]',
            onOpen: function () {
                // A socket that is no longer the current one (replaced while
                // it was closing) must not act for the page (#1151).
                if (sock !== ws) return;
                reconnectAttempts = 0;
                updateConnectionStatus('connected');
                // #1341: a reconnect may follow a restart; re-compare versions.
                if (typeof checkRestartPending === 'function') checkRestartPending();
                // Token first, so the server can grant admin before
                // admin_connect. No token: "Admin only", then enterNotHost.
                if (savedToken) send('admin_auth', { token: savedToken });
                send('admin_connect', {});
                // The lobby settings (TTS #281, house #494, language #776,
                // difficulty #851) are NOT pushed here any more (#1201). This
                // socket does not know yet whether it is the host; a page that
                // is not got four refusals and the server four WARNING lines
                // per load. They go out from routeMessage once the server's
                // admin_connect reply confirms the host (_onHostConfirmed).
            },
            // Any frame may move currentPhase; the wake lock follows it
            // here, in one place, after the frame is handled (#1131).
            onMessage: function (msg) {
                if (sock !== ws) return;
                routeMessage(msg);
                _syncWakeLock();
            },
            stallGuard: function () {
                return _lightningLive && currentPhase === 'LIGHTNING';
            },
            onClose: function () {
                // If another socket replaced this one, its late close must
                // neither null the live socket nor arm a second reconnect.
                if (sock !== ws) return;
                ws = null;
                // A hidden tab waits; visibilitychange and online reconnect it.
                if (document.visibilityState === 'hidden') {
                    updateConnectionStatus('reconnecting');
                    return;
                }
                // Exponential backoff, capped at 30s — the same curve the
                // phone uses, which is why it lives in the shared core
                // since #787. 1s, 2s, 4s, 8s, 16s, 30s, 30s, … with no cap
                // (#1182). From the first 30-second wait on, the pill turns
                // into the tappable "Retry connection" while the automatic
                // attempts carry on underneath.
                var delay = window.QuizifyClientCore.backoffDelay(
                    reconnectAttempts, MAX_RECONNECT_DELAY_MS
                );
                reconnectAttempts++;
                updateConnectionStatus(delay >= MAX_RECONNECT_DELAY_MS ? 'disconnected' : 'reconnecting');
                _reconnectTimer = setTimeout(connect, delay);
            }
        });
    }

    // Returns whether the message actually went out (#621).
    //
    // This used to be the same three lines without the `else`: on a closed
    // socket the command vanished with no toast, no log, nothing. #599 made
    // *refused* commands visible; an *undelivered* one looks identical from the
    // host's chair, so half the picture in #586 stayed dark.
    //
    // The boolean matters as much as the toast: callers were disabling their
    // button for 1.5s afterwards, which is a success animation for something
    // that never happened.
    function send(type, payload, opts) {
        // #1053: a page the server refused as host sends the handshake and
        // nothing else. The server would refuse the rest anyway; not asking is
        // what keeps this page free of anything that could change the game.
        if (_notHost && !NOT_HOST_SENDABLE[type]) return false;
        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify(Object.assign({ type: type }, payload)));
            return true;
        }
        _LOG_UNDELIVERED(type);
        // #1154: the toast is visible now. The lobby pushes (language,
        // difficulty, TTS, house) are replayed by onopen, so a push that finds
        // the socket closed is not a failed host action; only a tap is.
        if (!(opts && opts.quiet)) showErrorToast(_t('connection.reconnecting'));
        return false;
    }

    function _LOG_UNDELIVERED(type) {
        // console, not _LOGGER — this is the browser. Kept separate so the
        // toast text and the diagnostic can diverge without touching send().
        if (window.console && console.warn) {
            console.warn('[quizify] command not sent, socket not open:', type);
        }
    }

    // ---- "This device isn't the host" (#1053) ----
    //
    // /quizify/admin can be opened by anyone on the network, but only one
    // browser holds the host token. The server never rejects the socket of the
    // others (#359, fail soft); it withholds the admin role and answers their
    // `admin_connect` with INVALID_ACTION / "Admin only". That pair is sent for
    // nothing else (#586 moved every refused COMMAND to ADMIN_REQUIRED), so it
    // is the server saying "you are not the host" — whether the browser had no
    // token, a stale one, or the token store could not be read (#873).
    //
    // The page used to swallow that answer as handshake noise and stay on its
    // default setup view: a setup and a lobby wired to nothing. Now it says
    // so. The state is decided by the server's answer alone, never by whether
    // a token happens to sit in this browser. It then pairs through Home
    // Assistant, or takes the token the sidebar launcher stores (utils.js).
    var _notHost = false;
    // The handshake is all a refused page may send. It is repeated on every
    // reconnect, which is how the page finds its way back by itself once the
    // server does recognise it.
    var NOT_HOST_SENDABLE = { admin_auth: true, admin_connect: true };

    function isHostRefusal(msg) {
        return (msg.type || msg.event) === 'error'
            && msg.code === 'INVALID_ACTION' && msg.message === 'Admin only';
    }

    function enterNotHost() {
        if (_notHost) return;
        _notHost = true;
        // The setup view was on screen for the moment the answer took; a
        // dialog opened in that moment must not stay on top of this page.
        if (typeof closeAdminJoinModal === 'function') closeAdminJoinModal();
        showView('notHost');
        // #1443: pairing, "checking" and the reason line: admin/not-host.js.
        window.QuizifyAdminNotHost.enter(function (tok) {
            if (!_notHost || !ws || ws.readyState !== WebSocket.OPEN) return;
            send('admin_auth', { token: tok }); send('admin_connect', {});
        });
    }

    function leaveNotHost() {
        _notHost = false;
        // Back to the view a host page starts on; the frame that brought us
        // here goes through handleGameState next and picks the real one.
        showView('setup');
    }

    // ---- Lobby pushes wait for the host confirmation (#1201) ----
    //
    // configure_tts, configure_house, set_language and set_difficulty are
    // host commands. onOpen used to send them right behind admin_connect,
    // before the page knew whether this socket is the host, so every non-host
    // load drew four refusals (and four WARNING lines in the HA log). The
    // server's answer to admin_connect is the confirmation: a game_state that
    // carries admin_session_token, which it sends to the host's socket and to
    // nobody else. Until that frame has arrived on the CURRENT socket the four
    // pushes are held back; the frame then replays all four from the live UI
    // state, so a pick made in between is not lost, and every new socket
    // (reconnect, HA restart) has to be confirmed again.
    var _hostConfirmedSock = null;

    function _sendLobbyPush(type, payload) {
        if (!ws || _hostConfirmedSock !== ws) return false;
        // quiet: a push that finds the socket closing is replayed on the next
        // confirmation; it is not a failed host action (#1154).
        return send(type, payload, { quiet: true });
    }

    function _isHostConfirmation(msg) {
        return (msg.type || msg.event) === 'game_state' && !!msg.admin_session_token;
    }

    function _onHostConfirmed(msg) {
        if (!ws || _hostConfirmedSock === ws) return;
        _hostConfirmedSock = ws;
        // #1209: the host's seat and, after a reload, the lobby come back
        // first, so the pushes below send the restored settings.
        if (msg && msg.phase === 'LOBBY') _resumeLobbyAfterReload(msg);
        // Configure narration up-front so pre-game lobby joins narrate (#281).
        _pushTtsConfig();
        // Same for the house effects (#494) — lobby-time, so they work
        // before start_game.
        _pushHouseConfig();
        // And the language (#776): the game keeps its own `language`, and
        // until start_game lands it is the constructor default "de". Every
        // phone joining an English lobby was handed a German frame.
        _pushLanguage();
        // And the difficulty (#851), which sat at the previous game's value
        // for the same reason.
        _pushDifficulty();
    }

    // Everything the socket delivers passes through here first.
    function routeMessage(msg) {
        if (isHostRefusal(msg)) {
            enterNotHost();
            return;
        }
        if (_notHost) {
            // Only the host's own connect frame ends the state: it carries
            // the session token, which the server hands to nobody else.
            // Anything else (the refusals of what onOpen sent before the
            // answer was in, a stray broadcast) has no view to land on.
            if (!((msg.type || msg.event) === 'game_state' && msg.admin_session_token)) {
                return;
            }
            leaveNotHost();
        }
        handleMessage(msg);
        _afterLobbyFrame(msg);
        // After the frame is handled, so the TTS / house pickers it fills
        // are read with the host's saved selection restored (#1201).
        if (_isHostConfirmation(msg)) _onHostConfirmed(msg);
    }

    // ---- Message router ----
    function handleMessage(msg) {
        switch (msg.type || msg.event) {
            case 'joined':
                // Server confirmed the admin is registered as a player.
                // Stash the session_token where the host's /quizify/player
                // page (?admin=true) reads it on load — when we later
                // redirect (admin clicks Spiel starten), the player page
                // reconnects via token instead of doing a fresh join (which
                // would race against the admin WS still being marked
                // connected and fail with "Name bereits vergeben").
                // #787: through QuizifyClientCore, which owns the key names.
                // #1212: as the host seat, in this tab's sessionStorage only.
                // The shared player session in localStorage is what a
                // /quizify/player tab opened later reconnects by, and it
                // must never be the host's.
                // #1209 reads the same seat for the lobby reload (#1346: one
                // store, no copy of its own here).
                if (msg.session_token && _adminJoinedAs) {
                    window.QuizifyClientCore.saveHostSeat(msg.session_token, _adminJoinedAs);
                }
                break;
            case 'reconnected':
                // #1209: the seat is back on this socket (_resumeLobbyAfterReload).
                // The server rotated the token; the old one is dead, so the
                // host seat takes the new one, for the next lobby reload and
                // the redirect at Start alike (#1212: this tab only).
                if (msg.session_token && _adminJoinedAs) {
                    window.QuizifyClientCore.saveHostSeat(msg.session_token, _adminJoinedAs);
                }
                break;
            case 'reconnect_failed':
                // The token no longer holds the seat (a reset, or the seat
                // has moved on with a newer token). The seat has ended
                // (#1346): nothing to take back, nothing to redirect on.
                window.QuizifyClientCore.clearHostSeat();
                break;
            case 'game_state':
                handleGameState(msg);
                break;
            case 'player_joined':
            case 'player_left':
                // #804: the roster frame carries the teams (#365) — a player
                // leaving also leaves their team, and the last one out
                // dissolves it. Adopt them before repainting, or the host
                // screen keeps grouping people under a team nobody is in.
                if (msg.teams) window.QuizifyAdminSetup._lobbyTeams = msg.teams;
                if (msg.players) renderLobbyPlayers(msg.players);
                break;
            case 'teams_update':
                // A team formed or dissolved without the roster changing
                // (#365/#804) — the host screen has to follow that on its own,
                // exactly as the television does.
                setLobbyTeams(msg.teams);
                break;
            case 'wager_progress':
                handleWagerProgress(msg);
                break;
            case 'question_started':
                handleQuestionStarted(msg);
                break;
            case 'round_summary':
                handleRoundSummary(msg);
                break;
            case 'timer_tick':
                adminTimer.update(msg.remaining);
                break;
            case 'finale':
                handleFinale(msg);
                break;
            case 'game_reset':
                handleGameReset();
                break;
            case 'lightning_splash':
                handleAdminLightningSplash(msg);
                break;
            case 'lightning_question':
                handleAdminLightningQuestion(msg);
                break;
            case 'lightning_tick':
                _lightningLive = true;
                if (els.adminLightningTimer && typeof msg.remaining === 'number') {
                    els.adminLightningTimer.textContent = Math.ceil(msg.remaining) + 's';
                }
                break;
            case 'lightning_recap':
                handleAdminLightningRecap(msg.recap || {});
                break;
            // #741: full broadcasts the host page received and dropped. A
            // steal moved the leaderboard in front of the host with no
            // account of why, and the reveal's reactions were phone-private.
            case 'scoring_status':
                handleScoringStatus(msg);
                break;
            case 'powerup_applied':
                handlePowerUpApplied(msg);
                break;
            case 'reactions':
                // #896: the whole flush window in one frame.
                (msg.reactions || []).forEach(function (r) {
                    showAdminReaction(r.emoji);
                });
                break;
            case 'reaction_bonus':
                handleReactionBonus(msg);
                break;
            // #832/#830: the Hot Seat detour is announced by these broadcasts
            // and by one snapshot at its start. The host page read the
            // snapshot only, so it stayed on the auction notice for the whole
            // detour and offered no Next Question at the end — see the block
            // above handleHotSeatAuction.
            case 'hot_seat_auction':
                handleHotSeatAuction(msg);
                break;
            case 'hot_seat_bid_count':
                handleHotSeatBidCount(msg);
                break;
            case 'hot_seat_no_bids':
                handleHotSeatNoBids();
                break;
            case 'hot_seat_awarded':
                handleHotSeatAwarded(msg);
                break;
            case 'hot_seat_question':
                handleHotSeatQuestion(msg);
                break;
            case 'hot_seat_tick':
                handleHotSeatTick(msg);
                break;
            case 'hot_seat_result':
                handleHotSeatResult(msg);
                break;
            // #830: the last three the host page had no case for. All three
            // are already addressed to it — the tracker rides a plain
            // broadcast, the two analytics lines go to admins AND dashboards
            // and were drawn on the dashboard alone.
            case 'answer_progress':
                handleAnswerProgress(msg);
                break;
            case 'evening_tally':
                handleEveningTally(msg);
                break;
            case 'head_to_head':
                handleHeadToHead(msg);
                break;
            case 'error':
                // The initial admin_connect attempt before authentication
                // returns "Admin only" — that's expected handshake noise,
                // not an error worth showing in the console. A REFUSED
                // command arrives as ADMIN_REQUIRED instead and is always
                // shown: swallowing it is what made Skip/Pause/Stop look
                // dead in #586.
                if (!(msg.code === 'INVALID_ACTION' && msg.message === 'Admin only')) {
                    console.warn('[Quizify Admin] Error:', msg.code, msg.message);
                }
                // Translate via i18n so admins in any locale see their own
                // language. Previous inline German-only map ignored locale.
                // Lookup pattern matches player-core.js handleError so both
                // sides agree.
                var tErr = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
                var errKey = 'errors.' + (msg.code || 'UNKNOWN');
                var translatedErr = tErr(errKey);
                var userMsg;
                if (translatedErr && translatedErr !== errKey) {
                    userMsg = translatedErr;
                } else if (msg.message) {
                    userMsg = msg.message;
                } else {
                    userMsg = tErr('errors.UNKNOWN');
                }
                // Suppress the noisy "Admin only" ping from initial admin_connect
                // attempt \u2014 it's expected when not yet authenticated.
                if (msg.code === 'INVALID_ACTION' && msg.message === 'Admin only') {
                    break;
                }
                showErrorToast(userMsg);
                break;
        }
    }

    // ============================================
    // Screen Wake Lock (#1131)
    // A host running the evening from a phone without joining as a player
    // let it auto-lock mid-question: the OS closed the admin socket, every
    // phone saw the host as gone and armed its reset button.
    // The lock is held from the first wager/question of a game through its
    // last reveal and dropped in the lobby/setup and on the finale. The OS
    // releases it whenever the tab hides; the visibilitychange listener takes
    // it back. Feature-detected and silent: an unsupported browser or a
    // refused request just leaves the screen to its normal timeout.
    // ============================================
    var WAKE_LOCK_PHASES = {
        WAGER_ACTIVE: true,
        QUESTION_ACTIVE: true,
        ANSWER_REVEAL: true,
        PAUSED: true,
        LIGHTNING: true,
        LIGHTNING_RECAP: true,
        HOT_SEAT_AUCTION: true,
        HOT_SEAT: true,
        HOT_SEAT_REVEAL: true
    };
    var _wakeLock = window.QuizifyUtils.createWakeLock();

    function _syncWakeLock() {
        if (WAKE_LOCK_PHASES[currentPhase]) {
            _wakeLock.acquire();
        } else {
            _wakeLock.release();
        }
    }

    // ---- Safe event binding helper ----
    function on(id, event, fn) {
        var el = typeof id === 'string' ? document.getElementById(id) : id;
        if (el) el.addEventListener(event, fn);
    }

    // ---- Event listeners ----

    // Setup screen → Lobby screen (shows QR, waits for players)
    on(els.startGameBtn, 'click', function () {
        showView('lobby');
        initJoinUrl();
        // #1209: a reload brings the host back here, with these settings.
        _rememberLobby();
    });

    // Featured pack spotlight (hero) → SELECT/DESELECT the World Cup pack, the
    // same as the other category chips. It does NOT start the game; the host
    // picks packs (card + chips) and then taps "Start Game". Proxies to the
    // World Cup category chip so all existing selection logic runs unchanged.
    on(els.heroFeatureCard, 'click', function () {
        // #335/#1415: the hero pack (in-season or featured) for the active
        // language, resolved from the data-driven grid.
        var target = _heroFeatureChipForLang();
        if (target) target.click();
        syncHeroFeatureCardState();
        syncHeroPackChips();
    });

    // Lobby → setup. Round-trip nav so the host can tweak settings
    // (difficulty, rounds, pack) after the QR is up without nuking
    // already-joined players. No WS reset — server state survives,
    // re-applying settings re-emits them on submit.
    on(els.lobbyBackBtn, 'click', function () {
        showView('setup');
        _forgetLobbyReload();
    });

    // #1213: setup → back to the lobby that is still open. The same switch
    // as "Open lobby": the lobby and its players never went away, so only the
    // form's picks go to the server (setup.js, #1406); any start runs them.
    on(els.setupLobbyReturnBtn, 'click', function () {
        showView('lobby');
        _renderNextGameCard();
        initJoinUrl();
        _rememberLobby();
    });

    // Lobby: "Spiel starten" — starts the game with players already in
    // the lobby. Does NOT auto-join the admin. If admin wants to play,
    // they click "Als Spieler beitreten" first (separate button) — that
    // route just registers them as a player without starting the game.
    // Splitting the actions fixes the "as soon as I join, the game
    // starts" surprise. Was openAdminJoinModal('start') before.
    on(els.startGameplayBtn, 'click', function () {
        if (els.startGameplayBtn) {
            els.startGameplayBtn.disabled = true;
            setTimeout(function () { els.startGameplayBtn.disabled = false; }, 3000);
        }
        doStartGameNoJoin();
    });

    // In-game controls (only shown if admin stays on admin.html without redirect)
    // Button-disable on click to prevent double-advance (#17 in logical review).
    // Re-enabled by handleGameState / handleQuestionStarted when the next phase arrives.
    function _debouncedSend(btn, msgType) {
        if (!btn || btn.disabled) return;
        btn.disabled = true;
        // #621: only hold the button if the command actually left. Disabling
        // for 1.5s after an undelivered send tells the host "received, working
        // on it" — the one thing that did not happen.
        if (!send(msgType, {})) {
            btn.disabled = false;
            return;
        }
        // #1183: held at least 1.5 s AND until the phase moves on, the same
        // lock the phone bar and the Lovelace card hold — a re-enabled "Next"
        // that still shows the old phase invites the tap that skips the
        // question it just started. 8 s frees it if the server refused and
        // nothing moves.
        var phaseAtTap = currentPhase;
        var sentAt = Date.now();
        function release() {
            if (currentPhase === phaseAtTap && Date.now() - sentAt < 8000) {
                setTimeout(release, 250);
                return;
            }
            btn.disabled = false;
        }
        setTimeout(release, 1500);
    }
    on(els.nextQuestionBtn, 'click', function () { _debouncedSend(els.nextQuestionBtn, 'next_question'); });
    // #1017: the same three messages the phone's host bar sends.
    on(els.skipBtn, 'click', function () { _debouncedSend(els.skipBtn, 'admin_skip'); });
    on(els.pauseBtn, 'click', function () { _debouncedSend(els.pauseBtn, 'pause_game'); });
    on(els.resumeBtn, 'click', function () { _debouncedSend(els.resumeBtn, 'resume_game'); });

    // #479: focus management for the destructive confirm dialogs. Opening one
    // by toggling .hidden left keyboard focus behind the backdrop; on close it
    // was never returned to the trigger. openConfirmModal moves focus to the
    // Cancel button (safe default for a destructive action) and remembers the
    // element that opened it; closeConfirmModal restores focus to that trigger.
    var _confirmModalTrigger = null;
    // #487: Tab-trap so keyboard focus stays inside the open aria-modal dialog.
    // Without this, Tab/Shift+Tab escaped behind the backdrop. We install a
    // keydown handler when a modal opens and remove it on close.
    var _confirmTrapHandler = null;

    function _getModalFocusable(modal) {
        var content = modal.querySelector('.modal-content') || modal;
        var nodes = content.querySelectorAll(
            'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
        );
        var out = [];
        for (var i = 0; i < nodes.length; i++) {
            var el = nodes[i];
            if (!el.disabled && el.getAttribute('tabindex') !== '-1'
                && (el.offsetWidth > 0 || el.offsetHeight > 0 || el === document.activeElement)) {
                out.push(el);
            }
        }
        return out;
    }

    function openConfirmModal(modalId, cancelBtnId, triggerEl) {
        var modal = document.getElementById(modalId);
        if (!modal) return;
        _confirmModalTrigger = triggerEl
            || (document.activeElement && document.activeElement !== document.body
                ? document.activeElement
                : null);
        modal.classList.remove('hidden');
        var cancelBtn = document.getElementById(cancelBtnId);
        if (cancelBtn) setTimeout(function () { cancelBtn.focus(); }, 0);

        // Remove any stale trap before installing a fresh one.
        if (_confirmTrapHandler) {
            document.removeEventListener('keydown', _confirmTrapHandler, true);
            _confirmTrapHandler = null;
        }
        _confirmTrapHandler = function (e) {
            if (e.key !== 'Tab') return;
            var focusable = _getModalFocusable(modal);
            if (!focusable.length) return;
            var first = focusable[0];
            var last = focusable[focusable.length - 1];
            var active = document.activeElement;
            if (e.shiftKey) {
                if (active === first || !modal.contains(active)) {
                    e.preventDefault();
                    last.focus();
                }
            } else {
                if (active === last || !modal.contains(active)) {
                    e.preventDefault();
                    first.focus();
                }
            }
        };
        document.addEventListener('keydown', _confirmTrapHandler, true);
    }

    function closeConfirmModal(modalId) {
        var modal = document.getElementById(modalId);
        if (modal) modal.classList.add('hidden');
        if (_confirmTrapHandler) {
            document.removeEventListener('keydown', _confirmTrapHandler, true);
            _confirmTrapHandler = null;
        }
        var trigger = _confirmModalTrigger;
        _confirmModalTrigger = null;
        if (trigger && typeof trigger.focus === 'function') trigger.focus();
    }

    on(els.endGameBtn, 'click', function () {
        openConfirmModal('end-game-modal', 'end-game-cancel-btn', els.endGameBtn);
    });

    on('end-game-confirm-btn', 'click', function () {
        send('end_game', {});
        closeConfirmModal('end-game-modal');
    });
    on('end-game-cancel-btn', 'click', function () {
        closeConfirmModal('end-game-modal');
    });
    var endBackdrop = document.querySelector('#end-game-modal .modal-backdrop');
    if (endBackdrop) on(endBackdrop, 'click', function () {
        closeConfirmModal('end-game-modal');
    });

    // #1560: "Void question" on the reveal. Opening the sheet holds the
    // reveal's countdown; closing it without voiding starts it over.
    function _openVoidModal() {
        var btn = document.getElementById('admin-void-btn');
        if (!btn) return;
        var hotSeat = btn.getAttribute('data-kind') === 'hotSeat';
        var params = { n: btn.getAttribute('data-round') || '' };
        var title = document.getElementById('void-question-modal-title');
        var text = document.getElementById('void-question-modal-text');
        if (title) title.textContent = _t(hotSeat ? 'hotSeat.voidConfirm' : 'admin.voidConfirm', params);
        if (text) text.textContent = _t(hotSeat ? 'hotSeat.voidWarning' : 'admin.voidWarning', params);
        var box = document.getElementById('void-question-flag');
        if (box) box.checked = true;
        send('void_question', { stage: 'hold' });
        openConfirmModal('void-question-modal', 'void-question-cancel-btn', btn);
    }

    function _closeVoidModal(confirmed) {
        var modal = document.getElementById('void-question-modal');
        if (!modal || modal.classList.contains('hidden')) return;
        if (confirmed) {
            var box = document.getElementById('void-question-flag');
            send('void_question', { stage: 'confirm', report: !!(box && box.checked) });
        } else {
            send('void_question', { stage: 'release' });
        }
        closeConfirmModal('void-question-modal');
    }

    on('admin-void-btn', 'click', _openVoidModal);
    on('void-question-confirm-btn', 'click', function () { _closeVoidModal(true); });
    on('void-question-cancel-btn', 'click', function () { _closeVoidModal(false); });
    var voidBackdrop = document.querySelector('#void-question-modal .modal-backdrop');
    if (voidBackdrop) on(voidBackdrop, 'click', function () { _closeVoidModal(false); });

    // #1326: the finale's main action. Not a reset: back_to_lobby keeps every
    // guest's seat and session and lands the room in the lobby, so there is
    // nothing to confirm. The full reset (#1183, with its sheet) stays in the
    // header.
    on(els.newGameBtn, 'click', function () {
        _debouncedSend(els.newGameBtn, 'back_to_lobby');
    });
    // "Change packs": the same round trip as the lobby's Settings button.
    on('lobby-next-game-change', 'click', function () {
        _packsEditedByHost(); showView('setup'); // #1402
        _forgetLobbyReload();
    });
    // The star link opens GitHub in a new tab on its own; both buttons
    // just close the card for good.
    on(els.starCardGive, 'click', _dismissStarCard);
    on(els.starCardNo, 'click', _dismissStarCard);

    // Lightning Round (issue #42 mechanics, #285 auto-trigger). It now fires
    // automatically mid-game and auto-advances, so there is no manual start /
    // end control. The recap's only action resumes the paused main game via
    // the normal next_question advance (server: resume_after_lightning).
    on(els.adminLightningContinueBtn, 'click', function () { _debouncedSend(els.adminLightningContinueBtn, 'next_question'); });

    // ---- Reset Game button (header) ----
    on(els.resetGameBtn, 'click', function () {
        openConfirmModal('reset-game-modal', 'reset-game-cancel-btn', els.resetGameBtn);
    });
    on('reset-game-confirm-btn', 'click', function () {
        send('reset_game', {});
        closeConfirmModal('reset-game-modal');
    });
    on('reset-game-cancel-btn', 'click', function () {
        closeConfirmModal('reset-game-modal');
    });
    var resetBackdrop = document.querySelector('#reset-game-modal .modal-backdrop');
    if (resetBackdrop) on(resetBackdrop, 'click', function () {
        closeConfirmModal('reset-game-modal');
    });

    // ---- Kick player confirmation modal (#480) ----
    // Replaces the raw window.confirm() with the themed btn-danger modal used by
    // end/reset. The kick action itself is unchanged (send('kick_player', ...)).
    var _pendingKickName = null;

    function openKickModal(name, triggerEl) {
        _pendingKickName = name;
        var textEl = document.getElementById('kick-player-modal-text');
        if (textEl) {
            var tmpl = _t('admin.kickConfirm') || 'Remove {name} from the lobby?';
            textEl.textContent = tmpl.replace('{name}', name);
        }
        var modal = document.getElementById('kick-player-modal');
        if (!modal) {
            // Fallback: markup missing → keep the old confirm() so kicks still work.
            var msg = (_t('admin.kickConfirm') || ('Remove ' + name + ' from the lobby?')).replace('{name}', name);
            if (window.confirm(msg)) send('kick_player', { player_name: name });
            _pendingKickName = null;
            return;
        }
        openConfirmModal('kick-player-modal', 'kick-player-cancel-btn', triggerEl);
    }

    on('kick-player-confirm-btn', 'click', function () {
        if (_pendingKickName) send('kick_player', { player_name: _pendingKickName });
        _pendingKickName = null;
        closeConfirmModal('kick-player-modal');
    });
    on('kick-player-cancel-btn', 'click', function () {
        _pendingKickName = null;
        closeConfirmModal('kick-player-modal');
    });
    var kickBackdrop = document.querySelector('#kick-player-modal .modal-backdrop');
    if (kickBackdrop) on(kickBackdrop, 'click', function () {
        _pendingKickName = null;
        closeConfirmModal('kick-player-modal');
    });

    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') {
            closeAdminJoinModal();
            _closeVoidModal(false);
            // Restore focus to the trigger for whichever confirm dialog is open.
            var confirmIds = ['end-game-modal', 'reset-game-modal', 'kick-player-modal'];
            for (var i = 0; i < confirmIds.length; i++) {
                var m = document.getElementById(confirmIds[i]);
                if (m && !m.classList.contains('hidden')) {
                    _pendingKickName = null;
                    closeConfirmModal(confirmIds[i]);
                }
            }
        }
    });

    // The Android HA Companion WebView silently swallows target="_blank"
    // (see launcher.html #348). Detect that context so we can navigate
    // window.location directly instead of relying on a dead new-tab link.
    function isAndroidCompanion() {
        var ua = navigator.userAgent || '';
        return /Android/i.test(ua) && /Home ?Assistant/i.test(ua);
    }

    // ---- #1341: restart-pending notice ----
    // After a HACS update without a Home Assistant restart the pages (served
    // from disk, version stamped into <meta name="quizify-version">) run
    // against the old game server still in memory. /api/quizify/status reports
    // the loaded code's version; a difference means "restart pending". Both
    // come from manifest.json as plain strings, so a trimmed string compare is
    // exact. A failed fetch, a non-JSON answer or a missing/placeholder tag
    // means no notice: unknown is not a mismatch.
    var _restartPending = false;

    function _normVersion(v) {
        return typeof v === 'string' ? v.trim() : '';
    }

    function _pageVersion() {
        var m = document.querySelector('meta[name="quizify-version"]');
        var v = _normVersion(m && m.getAttribute('content'));
        return v.indexOf('{{') === 0 ? '' : v;
    }

    function _renderRestartPending() {
        if (!els.setupUpdatePending) return;
        // Waits for a quiet screen (same gate as the service-worker reload).
        var show = _restartPending && window.quizifyIsIdleForReload();
        els.setupUpdatePending.classList.toggle('hidden', !show);
    }

    function checkRestartPending() {
        var page = _pageVersion();
        if (!page) return Promise.resolve();
        return fetch('/api/quizify/status', { cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                var loaded = _normVersion(data && data.version);
                _restartPending = !!loaded && loaded !== page;
                _renderRestartPending();
            })
            .catch(function () { /* no notice on a failed check */ });
    }

    function initRestartPending() {
        if (!els.setupUpdatePending) return;
        if (els.setupUpdateHowtoBtn) {
            els.setupUpdateHowtoBtn.addEventListener('click', function () {
                var open = els.setupUpdateSteps.classList.toggle('hidden') === false;
                els.setupUpdateHowtoBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
            });
        }
        checkRestartPending();
        // Quiet screens come and go without an event of their own; re-evaluate.
        setInterval(_renderRestartPending, 3000);
    }

    // ---- Generate join URL ----
    var _statsLinkBound = false;

    function initStatsLink() {
        // #706: this used to be called from the "Open lobby" handler alone, so
        // the Stats button on the setup screen did nothing until the host had
        // opened the lobby once — and every further trip through the lobby
        // added another listener, so one tap opened one tab per visit. Bound
        // once, at load, for a button that is visible from the first paint.
        if (_statsLinkBound) return;
        var btn = document.getElementById('setup-stats-btn');
        if (!btn) return;
        _statsLinkBound = true;
        btn.addEventListener('click', function () {
            // Deliberately NO ?token= (#359, #608): analytics.html reads the
            // admin token from localStorage via QuizifyUtils.readAdminToken()
            // and only falls back to the URL param. Appending it here would put
            // a full-control credential back into browser history for no gain.
            var url = window.location.origin + '/quizify/analytics';
            // Android Companion swallows target="_blank" (#348/#377), so
            // navigate the frame there instead of opening a tab.
            if (isAndroidCompanion()) {
                window.location.href = url;
            } else {
                window.open(url, '_blank');
            }
        });
    }

    function initJoinUrl() {
        var joinUrl = window.location.origin + '/quizify/player';
        generateQR(joinUrl);
        if (els.dashboardLink) {
            var dashboardUrl = window.location.origin + '/quizify/dashboard';
            els.dashboardLink.href = dashboardUrl;
            // #622: the button never cast anything — it opened this URL in a
            // tab on the host's own phone. A first-time host tapped it, got the
            // TV view at 390px in their hand, and no hint how it reaches the
            // television. (The one external bug report we have, #586, said
            // exactly this and it was filed as an unexplained symptom.)
            //
            // Tapping now explains the actual mechanic and offers the address
            // to type on the TV. The direct open survives as the secondary
            // action, for a host who IS sitting at the TV device.
            els.dashboardLink.addEventListener('click', function (evt) {
                evt.preventDefault();
                openCastModal(dashboardUrl, els.dashboardLink);
            });
        }
    }

    function openCastModal(dashboardUrl, triggerEl) {
        var urlEl = document.getElementById('cast-tv-url');
        // location.host, not a scheme regex — see the #540 guard note in
        // generateQR. Same reason, same shape.
        if (urlEl) urlEl.textContent = window.location.host + '/quizify/dashboard';

        var openBtn = document.getElementById('cast-tv-open-btn');
        if (openBtn && !openBtn._castWired) {
            openBtn._castWired = true;
            openBtn.addEventListener('click', function () {
                closeConfirmModal('cast-tv-modal');
                // Android Companion swallows target="_blank" (#377), so
                // navigate the frame there instead of opening a tab.
                if (isAndroidCompanion()) {
                    window.location.href = dashboardUrl;
                } else {
                    window.open(dashboardUrl, '_blank');
                }
            });
        }

        var modal = document.getElementById('cast-tv-modal');
        if (!modal) {
            // Markup missing → fall back to the old behaviour rather than
            // leaving the host with a button that does nothing at all.
            if (isAndroidCompanion()) {
                window.location.href = dashboardUrl;
            } else {
                window.open(dashboardUrl, '_blank');
            }
            return;
        }
        openConfirmModal('cast-tv-modal', 'cast-tv-cancel-btn', triggerEl);
    }

    // ---- Error toast ----
    // The look lives in CSS (.qz-toast, 02-shared.css, #1178); this only sets
    // the class, the text and the opacity that shows it.
    var _errorToastTimer = null;

    function showErrorToast(message) {
        var toast = document.getElementById('error-toast');
        if (!toast) {
            toast = document.createElement('div');
            toast.id = 'error-toast';
            document.body.appendChild(toast);
        }
        // #1154: admin.html ships the element with `hidden` and no styling, so
        // setting opacity alone never showed it (`.hidden` is display:none
        // !important). Take the class off and set the toast classes every time.
        toast.classList.remove('hidden');
        toast.classList.add('qz-toast');
        toast.classList.add('qz-toast--error');
        toast.textContent = message;
        toast.style.opacity = '1';
        if (_errorToastTimer) clearTimeout(_errorToastTimer);
        _errorToastTimer = setTimeout(function () {
            toast.style.opacity = '0';
            _errorToastTimer = null;
        }, 3000);
    }

    // ---- Connection status ----
    // The dot itself lives in QuizifyClientCore since #983 — it was written
    // twice, here and on the phone, and the two copies had drifted (the phone
    // had the #424 accessibility work, this one the #290 retry). What stays
    // here is the only part that is genuinely the host's: what "retry" does.
    function updateConnectionStatus(status) {
        window.QuizifyClientCore.updateConnectionIndicator(status, {
            retryHandler: function () {
                // Manual recovery: reset the budget and reconnect immediately.
                reconnectAttempts = 0;
                updateConnectionStatus('reconnecting');
                connect();
            }
        });
    }

    // ---- Init ----
    setupAdminJoinModal();

    if (window.QuizifyI18n) {
        // Apply selected language so admin sees correct labels on
        // first paint (default is German). Selecting a different
        // language chip via setupChips re-runs initPageTranslations.
        QuizifyI18n.init(selectedLanguage).then(function () {
            QuizifyI18n.initPageTranslations();
            updateSettingsSummary();
            updateCategorySummary();
            // Rebuild hero pack chips now that labels are translated (the
            // shared "Mixed" chip reads its translated name post-i18n).
            buildHeroPackChips();
        });
    } else {
        // No i18n: still populate the summary chip with the timer
        // value on first paint (was missing in v1.1.3).
        updateSettingsSummary();
        updateCategorySummary();
    }

    // #706: the Stats button sits on the setup screen, so it is bound here
    // rather than on the way into the lobby.
    initStatsLink();
    initRestartPending();

    connect();
    // #1182 L9: the first connection is 'connecting'; nothing to re-establish.
    updateConnectionStatus('connecting');

    // Reconnect when the host brings the admin tablet back to the foreground.
    // Mirrors the player view (player-core.js): the OS may have frozen/closed
    // the socket while the tab was hidden (e.g. during an HA restart), and the
    // attempt budget may already be exhausted — reset it and reconnect so the
    // host doesn't return to a permanently dead tab (#290).
    document.addEventListener('visibilitychange', function () {
        if (document.visibilityState !== 'visible') return;
        // The OS dropped the wake lock when the tab hid (#1131).
        _syncWakeLock();
        if (!ws || ws.readyState === WebSocket.CLOSING || ws.readyState === WebSocket.CLOSED) {
            reconnectAttempts = 0;
            updateConnectionStatus('reconnecting');
            connect();
        }
    });
    // #1182 L11: the wifi coming back is a reason to try at once rather than
    // sit out the rest of a 30-second backoff.
    window.addEventListener('online', function () {
        if (document.visibilityState === 'hidden') return;
        if (!ws || ws.readyState === WebSocket.CLOSING || ws.readyState === WebSocket.CLOSED) {
            reconnectAttempts = 0;
            updateConnectionStatus('reconnecting');
            connect();
        }
    });

    // ---- New packs that arrived with the last update (#649) ----
    // A getter, not the value: the banner renders after two awaits, and the
    // host may have switched language by then (#968).
    window.QuizifyAdminPackNews.show(function () { return selectedLanguage; });

    // ---- Seasonal pack badges (#276) ----
    applySeasonalBadges();

    // The install flow, for the end-screen offer (#1185 P11): available()
    // and run(). Set by the block below.
    var _pwaInstall = null;
    on(document.getElementById('admin-install-add'), 'click', function () { _answerInstallOffer(true); });
    on(document.getElementById('admin-install-later'), 'click', function () { _answerInstallOffer(false); });

    // ---- PWA install button ----
    // Android Chrome / Edge / Samsung Browser: fire beforeinstallprompt
    // when the page is install-eligible. We cache the prompt so the user
    // can trigger it on click. iOS Safari doesn't support this API, so
    // we detect iOS separately and show the manual Add-to-Home-Screen
    // hint modal instead. If the app is already installed (standalone
    // display-mode or iOS-standalone), do nothing.
    (function () {
        var installBtn = document.getElementById('pwa-install-btn');
        if (!installBtn) return;
        var isStandalone = window.matchMedia('(display-mode: standalone)').matches
            || window.navigator.standalone === true;
        if (isStandalone) return;

        var deferredPrompt = null;

        window.addEventListener('beforeinstallprompt', function (e) {
            e.preventDefault();
            deferredPrompt = e;
            installBtn.classList.remove('hidden');
        });

        window.addEventListener('appinstalled', function () {
            installBtn.classList.add('hidden');
            deferredPrompt = null;
        });

        // iOS detection — Safari on iPhone/iPad never fires
        // beforeinstallprompt, so surface the install button anyway
        // and let it open the manual hint modal.
        // #1185 P11: iPadOS Safari introduces itself as a Mac; the touch
        // points give it away. The iPad is a typical host device.
        var isIOS = (/iPad|iPhone|iPod/.test(window.navigator.userAgent)
            || (/Macintosh/.test(window.navigator.userAgent) && window.navigator.maxTouchPoints > 1))
            && !window.MSStream;
        var iosHint = document.getElementById('pwa-ios-hint');
        if (isIOS && iosHint) {
            installBtn.classList.remove('hidden');
        }

        installBtn.addEventListener('click', function () {
            if (deferredPrompt) {
                deferredPrompt.prompt();
                deferredPrompt.userChoice.then(function () {
                    deferredPrompt = null;
                    installBtn.classList.add('hidden');
                });
            } else if (iosHint) {
                iosHint.classList.remove('hidden');
            }
        });

        _pwaInstall = {
            available: function () { return !!deferredPrompt || !!(isIOS && iosHint); },
            run: function () { installBtn.click(); },
        };

        var iosClose = document.getElementById('pwa-ios-hint-close');
        if (iosClose && iosHint) {
            iosClose.addEventListener('click', function () {
                iosHint.classList.add('hidden');
            });
            // Backdrop click + Escape close the hint.
            iosHint.addEventListener('click', function (e) {
                if (e.target === iosHint) iosHint.classList.add('hidden');
            });
            document.addEventListener('keydown', function (e) {
                if (e.key === 'Escape' && !iosHint.classList.contains('hidden')) {
                    iosHint.classList.add('hidden');
                }
            });
        }
    })();
})();
