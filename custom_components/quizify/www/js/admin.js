/**
 * Quizify — Admin panel client.
 * Manages game setup, lobby, live monitoring, and game flow control.
 */

(function () {
    'use strict';
    // Panels split out of this file (#1344): see js/admin/.
    const { _pushTtsConfig, _pushHouseConfig, _readTtsConfig, _populateEntitySelect, _setRoomChannel, _loadTtsEntities, _populateHouseEntities, _readHouseConfig, _loadHouseEntities } = window.QuizifyAdminHouse;
    const { _rosterHasName, handleGameState, handleWagerProgress, handleQuestionStarted, handleRoundSummary, handleFinale, handleGameReset, handleAdminLightningSplash, handleAdminLightningQuestion, handleAdminLightningRecap, handleScoringStatus, handlePowerUpApplied, showAdminReaction, handleReactionBonus, handleHotSeatAuction, handleHotSeatBidCount, handleHotSeatNoBids, handleHotSeatAwarded, handleHotSeatQuestion, handleHotSeatTick, handleHotSeatResult, handleAnswerProgress, handleEveningTally, handleHeadToHead, _dismissStarCard, _answerInstallOffer } = window.QuizifyAdminLiveControl;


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

    // Settings (from chips)
    let selectedCategory = 'mixed';
    let selectedCategories = [];
    let selectedDifficulty = 'medium';
    let selectedRounds = 10;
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
            if (code !== 'fr') return code;
            var chips = document.getElementById('language-chips');
            return (chips && chips.querySelector('.chip[data-value="fr"]')) ? 'fr' : 'en';
        }
        function normalize(code) {
            var c = String(code || '').toLowerCase();
            if (c.indexOf('de') === 0) return 'de';
            if (c.indexOf('es') === 0) return 'es';
            if (c.indexOf('fr') === 0) return playable('fr');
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
    let selectedTimer = 30;  // seconds per question (5-300; chips 20 / 30 / 45 / 180 or Custom, #506, #1328)
    // Auto Lightning Round toggle (#285), default ON. The surprise fast round
    // fires once at a random mid-game round; the host opts out via the setup
    // toggle. Read live from the checkbox at start_game time.
    let selectedLightning = true;
    let selectedHotSeat = true;
    // Power-ups (#340) and the final-round wager (#656), reachable by the host
    // since #742. Same shape as the two above: default ON, read live from the
    // checkbox at start_game time.
    let selectedPowerups = true;
    let selectedWager = true;
    // Auto-advance after the reveal (#1249), in seconds; 0 = Off (default,
    // the reveal waits for Next). _autoAdvanceChoice is the chip the host
    // last picked, so switching the toggle off and on keeps it (60 s first).
    let selectedAutoAdvance = 0;
    var _autoAdvanceChoice = 60;

    // Game state
    let currentPhase = 'LOBBY';
    let playerCount = 0;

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
        categorySummary: document.getElementById('category-summary'),
        featuredSpotlight: document.getElementById('featured-spotlight'),
        spotlightTitle: document.getElementById('spotlight-title'),
        spotlightMeta: document.getElementById('spotlight-meta'),
        themeTabs: document.getElementById('theme-tabs'),
        difficultyChips: document.getElementById('difficulty-chips'),
        roundsChips: document.getElementById('rounds-chips'),
        timerChips: document.getElementById('timer-chips'),
        languageChips: document.getElementById('language-chips'),
        gameSettingsSummary: document.getElementById('game-settings-summary'),
        qrContainer: document.getElementById('qr-container'),
        dashboardLink: document.getElementById('dashboard-link'),
        lobbyPlayerCount: document.getElementById('lobby-player-count'),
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
        get _presetsLoaded() { return _presetsLoaded; },
        set _presetsLoaded(v) { _presetsLoaded = v; },
        _loadCustomPresets: _loadCustomPresets,
        get _lobbyTeams() { return _lobbyTeams; },
        set _lobbyTeams(v) { _lobbyTeams = v; },
        get _adminJoinedAs() { return _adminJoinedAs; },
        set _adminJoinedAs(v) { _adminJoinedAs = v; },
        renderLobbyPlayers: renderLobbyPlayers,
        get _redirecting() { return _redirecting; },
        set _redirecting(v) { _redirecting = v; },
        redirectToPlayer: redirectToPlayer,
        views: views,
        _renderNextGameCard: _renderNextGameCard,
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
            rounds: selectedRounds,
            difficulty: selectedDifficulty,
            timer: selectedTimer,
            lightning: selectedLightning,
            hot_seat: selectedHotSeat,
            powerups: selectedPowerups,
            wager: selectedWager,
            auto_advance: selectedAutoAdvance,
            language: selectedLanguage,
            packs: (selectedCategories || []).slice()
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

    // ---- Chip selectors ----
    function setupChips(container, onSelect) {
        if (!container) return;
        container.addEventListener('click', function (e) {
            var chip = e.target.closest('.chip');
            if (!chip) return;
            container.querySelectorAll('.chip').forEach(function (c) { c.classList.remove('active'); });
            chip.classList.add('active');
            onSelect(chip.dataset.value);
        });
    }

    function setupCategoryChips(container) {
        if (!container) return;
        container.addEventListener('click', function (e) {
            var chip = e.target.closest('.chip');
            if (!chip) return;
            var val = chip.dataset.value;

            if (val === 'mixed') {
                container.querySelectorAll('.chip').forEach(function (c) { c.classList.remove('active'); });
                chip.classList.add('active');
                selectedCategory = 'mixed';
                selectedCategories = [];
            } else {
                var mixedChip = container.querySelector('.chip[data-value="mixed"]');
                if (mixedChip) mixedChip.classList.remove('active');
                chip.classList.toggle('active');
                selectedCategories = Array.from(container.querySelectorAll('.chip.active'))
                    .map(function (c) { return c.dataset.value; });
                if (selectedCategories.length === 0) {
                    if (mixedChip) mixedChip.classList.add('active');
                    selectedCategory = 'mixed';
                } else if (selectedCategories.length === 1) {
                    selectedCategory = selectedCategories[0];
                } else {
                    selectedCategory = 'multi';
                }
            }
            updateCategorySummary();
        });
    }

    // ---- Hero pack picker (variant C) ----
    // The hero chips are a thin proxy over #category-chips, which stays the
    // single source of truth for selection + the start payload. Building from
    // it means we never hand-maintain a second pack list. The featured pack
    // (World Cup / Weltmeisterschaft) is excluded — it has the spotlight card.
    // #335: exclusion is now theme-driven (data-theme="worldcup") instead of a
    // hardcoded slug list, so a World Cup pack in any language (incl. a future
    // Spanish one) is correctly surfaced via the hero feature card, not the
    // grid. Languages without a World Cup pack (e.g. es today) simply have
    // nothing to exclude and the hero feature card hides itself.
    var _FEATURED_PACK_THEME = 'worldcup';

    // SVG line icons + accent tints now live in the shared module
    // (www/js/icons.js, loaded before admin.js) so both admin and player
    // JS reuse one glyph set (issue #212). These thin aliases keep the
    // existing call-sites unchanged.
    var _CATEGORY_TINT = window.QuizifyIcons.CATEGORY_TINT;

    function _categoryIconSvg(theme) {
        return window.QuizifyIcons.icon(theme);
    }

    // Hero category grid: color-tinted SVG tiles (Direction A "Categories-
    // forward"). Built from #category-chips so it stays the single source of
    // truth for selection + the start payload. The featured pack (World Cup /
    // Weltmeisterschaft) is excluded — it has the spotlight card above.
    // #335 (AC2): count the grid-selectable packs (excludes Mixed + the
    // World-Cup hero pack) for the active language. When there is exactly one,
    // "Mixed" is degenerate (it equals that single pack) so we hide the Mixed
    // tile and auto-select the lone pack instead.
    function _gridPackChipsForLang() {
        if (!els.categoryChips) return [];
        var out = [];
        els.categoryChips.querySelectorAll('.chip[data-lang]').forEach(function (c) {
            if (c.dataset.theme === _FEATURED_PACK_THEME) return;
            if (c.dataset.lang === selectedLanguage) out.push(c);
        });
        return out;
    }

    // #866: copy a `data-i18n` key from the chip a hero tile was built from
    // onto the tile itself, so the page-wide language sweep owns the tile's
    // text from then on. Silent when the source has no key — a pack name is
    // data, not a bundle string, and must not be handed one.
    function _carryI18nKey(source, target) {
        if (!source || !target) return;
        var key = source.getAttribute('data-i18n');
        if (key) target.setAttribute('data-i18n', key);
    }

    function buildHeroPackChips() {
        if (!els.heroPackChips || !els.categoryChips) return;
        els.heroPackChips.innerHTML = '';
        var singlePack = _gridPackChipsForLang().length === 1;
        els.categoryChips.querySelectorAll('.chip').forEach(function (cat) {
            var value = cat.dataset.value;
            // World Cup packs live on the hero feature card, not the grid.
            if (cat.dataset.theme === _FEATURED_PACK_THEME) return;
            // AC2: with only one pack for this language, the "Mixed" tile is
            // redundant — skip it (the lone pack auto-selects below).
            if (value === 'mixed' && singlePack) return;
            // Language filter: Mixed (no data-lang) plus the active language.
            var lang = cat.dataset.lang;
            if (lang && lang !== selectedLanguage) return;

            var nameEl = cat.querySelector('.pack-card-name');
            var name = nameEl ? nameEl.textContent : value;
            var countEl = cat.querySelector('.pack-card-count');
            var count = countEl ? countEl.textContent : '';
            var theme = cat.dataset.theme || 'mixed';

            var tile = document.createElement('button');
            tile.type = 'button';
            tile.className = 'hero-cat-tile hpt-' + (_CATEGORY_TINT[theme] || 'mix') +
                (cat.classList.contains('active') ? ' active' : '');
            tile.dataset.value = value;
            tile.innerHTML = '<span class="hct-icon">' + _categoryIconSvg(theme) + '</span>' +
                '<span class="hct-name"></span>' +
                '<span class="hct-count"></span>';
            var tileName = tile.querySelector('.hct-name');
            var tileCount = tile.querySelector('.hct-count');
            tileName.textContent = name;
            tileCount.textContent = count;
            // #866: every other tile on this grid carries a pack's own name,
            // which arrives already native to the pack's language and is
            // replaced wholesale when the grid is rebuilt for a new language.
            // The Mixed tile is the only one whose two lines come from the UI
            // bundle, and this function runs BEFORE `setLanguage()` resolves —
            // so the text copied out of the source chip is still the language
            // the host just left, and the sweep that follows skips a node with
            // no key on it. Carrying the source chip's `data-i18n` across is
            // the same answer #776, #809 and #851 gave: the element says which
            // string it is, and `initPageTranslations` repaints it like every
            // other label on the page.
            _carryI18nKey(nameEl, tileName);
            _carryI18nKey(countEl, tileCount);
            tile.addEventListener('click', function () {
                // Proxy to the real category chip so all existing selection
                // logic (mixed/single/multi + summary) runs unchanged.
                var target = els.categoryChips.querySelector('.chip[data-value="' + value + '"]');
                if (target) target.click();
                syncHeroPackChips();
                syncHeroFeatureCardState();
            });
            els.heroPackChips.appendChild(tile);
        });
        // AC2: when the language has a single pack and Mixed is still the
        // active selection, auto-select the lone pack so the (now hidden) Mixed
        // tile isn't the implicit choice. Guard against the World-Cup-only edge
        // by reusing the same grid-pack set.
        if (singlePack && selectedCategory === 'mixed') {
            var lone = _gridPackChipsForLang()[0];
            if (lone) {
                els.categoryChips.querySelectorAll('.chip').forEach(function (c) {
                    c.classList.remove('active');
                });
                lone.classList.add('active');
                selectedCategory = lone.dataset.value;
                selectedCategories = [lone.dataset.value];
                if (typeof updateCategorySummary === 'function') updateCategorySummary();
                syncHeroPackChips();
            }
        }
        // #1127: the "Missing a topic? / Ask for a pack" tile closes the grid.
        // pack-submit.js owns it and adds it only while pack requests are
        // enabled; it is re-added here because the grid was just emptied.
        if (window.QuizifyPackSubmit && typeof window.QuizifyPackSubmit.appendWishTile === 'function') {
            window.QuizifyPackSubmit.appendWishTile(els.heroPackChips);
        }
        syncHeroFeatureCardState();
    }

    function syncHeroPackChips() {
        if (!els.heroPackChips || !els.categoryChips) return;
        els.heroPackChips.querySelectorAll('.hero-cat-tile').forEach(function (tile) {
            var cat = els.categoryChips.querySelector('.chip[data-value="' + tile.dataset.value + '"]');
            tile.classList.toggle('active', !!(cat && cat.classList.contains('active')));
        });
    }

    // #335: derive the World Cup pack chip for the active language from the
    // data-driven grid (any pack with data-theme="worldcup" + matching
    // data-lang) instead of a hardcoded de→weltmeisterschaft / *→world-cup map.
    // Returns null when the active language has no World Cup pack (e.g. es), so
    // callers can hide the static hero feature card cleanly.
    function _worldCupChipForLang() {
        if (!els.categoryChips) return null;
        var chips = els.categoryChips.querySelectorAll('.chip[data-theme="worldcup"]');
        for (var i = 0; i < chips.length; i++) {
            if (chips[i].dataset.lang === selectedLanguage) return chips[i];
        }
        return null;
    }

    // Reflect the World Cup pack's selected state on the featured card (active
    // border + checkmark), mirroring the category chip for the active language.
    // When the active language has no World Cup pack, hide the card entirely so
    // a language like Spanish never shows a non-functional World Cup tile.
    function syncHeroFeatureCardState() {
        if (!els.heroFeatureCard || !els.categoryChips) return;
        var cat = _worldCupChipForLang();
        if (!cat) {
            els.heroFeatureCard.classList.add('hidden');
            els.heroFeatureCard.classList.remove('active');
            els.heroFeatureCard.setAttribute('aria-pressed', 'false');
            return;
        }
        els.heroFeatureCard.classList.remove('hidden');
        var active = cat.classList.contains('active');
        els.heroFeatureCard.classList.toggle('active', active);
        els.heroFeatureCard.setAttribute('aria-pressed', active ? 'true' : 'false');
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

    // ---- Seasonal pack badges (#276) ----
    // Packs may carry a recurring season window (e.g. Christmas). The
    // /api/quizify/packs endpoint resolves which packs are in-season *today*
    // (server-side date math) and returns is_seasonal + season_label per slug.
    // For each in-season pack we badge its picker card with that label. Purely
    // additive: packs that aren't seasonal are untouched, and a failed fetch
    // just means no badges (the picker still works).
    function _applySeasonalBadge(chip, label) {
        if (!chip) return;
        // Idempotent: never stack badges across re-renders / lang toggles.
        var existing = chip.querySelector('.pack-card-season-badge');
        if (existing) existing.remove();
        var badge = document.createElement('span');
        badge.className = 'pack-card-season-badge';
        badge.textContent = label;
        chip.appendChild(badge);
    }

    function applySeasonalBadges() {
        if (!els.categoryChips) return;
        fetch('/api/quizify/packs')
            .then(function (resp) { return resp.ok ? resp.json() : null; })
            .then(function (packs) {
                if (!packs) return;
                Object.keys(packs).forEach(function (slug) {
                    var meta = packs[slug];
                    if (!meta || !meta.is_seasonal || !meta.season_label) return;
                    var chip = els.categoryChips.querySelector(
                        '.chip[data-value="' + slug + '"]');
                    _applySeasonalBadge(chip, meta.season_label);
                });
            })
            .catch(function (e) {
                console.warn('[quizify] applySeasonalBadges failed:', e);
            });
    }

    // ---- Phase 2: Pack-UI (Featured-Spotlight + Theme-Tabs) ----
    // Always-on per the approved mockup
    // (~/.gstack/designs/pack-ui-2026-05-27/phase2-themes.html). The
    // spotlight + tabs render regardless of pack count; Markus made the
    // call on 2026-05-27 to drop the threshold gating after seeing the
    // first cut with 3 packs and asking for "genauso wie in den Mockups".

    // Fallback Featured Pack — used while the /api/quizify/featured-pack
    // fetch is in flight, and as a hard fallback if the endpoint errors.
    // Real selection comes from the backend (most-played on even days,
    // most-difficult on odd days). Markus 2026-05-29 (msg 283).
    // Count is NOT hardcoded — it's read from the matching pack card's
    // data-count at paint time (see _featuredFallback) so the fallback can
    // never drift from the real pack size the way a literal "47" did.
    var FEATURED_PACK = {
        de: { value: 'geographie',  title: '🌍 Geographie',  unit: 'Fragen',    sub: 'Familienfreundlich' },
        en: { value: 'geography',   title: '🌍 Geography',   unit: 'questions', sub: 'Family-friendly' },
    };

    // Build the fallback spotlight object, pulling the live question count
    // from the matching pack card in the DOM (same source the grid shows).
    function _featuredFallback(lang) {
        var base = FEATURED_PACK[lang];
        if (!base) return null;
        var meta = base.sub;
        if (els.categoryChips) {
            var chip = els.categoryChips.querySelector('.chip[data-value="' + base.value + '"]');
            var count = chip ? parseInt(chip.dataset.count || '0', 10) : 0;
            if (count > 0) meta = count + ' ' + base.unit + ' · ' + base.sub;
        }
        return { value: base.value, title: base.title, meta: meta };
    }

    // Cache resolved featured packs by language so a quick lang-toggle
    // doesn't double-fetch. Cleared on a real page reload.
    var _featuredCache = {};

    // #335: a language can have zero featured-eligible packs (e.g. a brand-new
    // language with a single pack, or one where the backend returned {}). In
    // that case the spotlight must hide cleanly rather than show stale or
    // wrong-language content. _hideSpotlight collapses it out of layout; any
    // valid paint re-shows it.
    function _hideSpotlight() {
        if (!els.featuredSpotlight) return;
        els.featuredSpotlight.classList.add('hidden');
        els.featuredSpotlight.dataset.value = '';
    }

    function _paintFeatured(lang, data) {
        if (!els.featuredSpotlight) return;
        if (!data || !data.value || !data.title) { _hideSpotlight(); return; }
        els.featuredSpotlight.classList.remove('hidden');
        if (els.spotlightTitle) els.spotlightTitle.textContent = data.title;
        if (els.spotlightMeta)  els.spotlightMeta.textContent  = data.meta || '';
        // Remember selection for the spotlight-click handler.
        els.featuredSpotlight.dataset.value = data.value;
    }

    function _fetchFeatured(lang) {
        if (_featuredCache[lang]) {
            _paintFeatured(lang, _featuredCache[lang]);
            return;
        }
        fetch('/api/quizify/featured-pack?lang=' + encodeURIComponent(lang))
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                if (data && data.value && data.title) {
                    _featuredCache[lang] = data;
                    _paintFeatured(lang, data);
                } else {
                    // Backend has nothing to feature for this language — only
                    // hide if the synchronous fallback didn't already paint a
                    // valid spotlight (i.e. dataset.value is empty).
                    if (!els.featuredSpotlight ||
                        !els.featuredSpotlight.dataset.value) {
                        _hideSpotlight();
                    }
                }
            })
            .catch(function () { /* paint already showed fallback (or hid) */ });
    }

    function updatePackUIScaling(lang) {
        // Paint fallback synchronously so the spotlight is never blank for a
        // language with a known fallback (de/en). For languages without one
        // (#335, e.g. es), hide the spotlight up-front so a prior language's
        // content never lingers while the live fetch is in flight — the fetch
        // either re-shows it with a real pack or leaves it hidden.
        var fallback = _featuredFallback(lang);
        if (els.featuredSpotlight) {
            if (fallback) {
                _paintFeatured(lang, fallback);
            } else if (!_featuredCache[lang]) {
                _hideSpotlight();
            }
        }
        _fetchFeatured(lang);
        // Re-apply the "all" theme filter so a language switch clears any
        // leftover hidden-by-theme state on chips that just became
        // visible for the new language.
        applyThemeFilter('all');
    }

    function applyThemeFilter(theme) {
        if (!els.categoryChips) return;
        if (els.themeTabs) {
            els.themeTabs.querySelectorAll('.theme-tab').forEach(function (t) {
                var isActive = t.dataset.theme === theme;
                t.classList.toggle('active', isActive);
                // #463: these filter buttons expose aria-pressed (role="group",
                // not a tablist) so screen readers announce the active filter.
                t.setAttribute('aria-pressed', isActive ? 'true' : 'false');
            });
        }
        els.categoryChips.querySelectorAll('.chip[data-theme]').forEach(function (chip) {
            var matches = (theme === 'all') || (chip.dataset.theme === theme);
            chip.classList.toggle('hidden-by-theme', !matches);
        });
    }

    function setupThemeTabs() {
        if (!els.themeTabs) return;
        els.themeTabs.addEventListener('click', function (e) {
            var tab = e.target.closest('.theme-tab');
            if (!tab) return;
            applyThemeFilter(tab.dataset.theme || 'all');
        });
    }

    // P1 of #212: replace emoji UI-icons with the shared SVG line-icon set
    // (Option 2 "Rounded Duotone"). Two surfaces:
    //  - theme filter tabs  → fill the empty .qz-icon span per data-theme
    //  - detail-view pack cards → swap the emoji glyph in .pack-card-icon
    // Selection wiring is untouched — we only paint icon markup; the chip
    // data-value/data-theme/data-lang/.active contract is preserved.
    function paintP1Icons() {
        var Icons = window.QuizifyIcons;
        if (!Icons) return;
        // Theme filter tabs: each themed tab has an empty .qz-icon span.
        if (els.themeTabs) {
            els.themeTabs.querySelectorAll('.theme-tab[data-theme]').forEach(function (tab) {
                var theme = tab.dataset.theme;
                if (!theme || theme === 'all') return;
                var slot = tab.querySelector('.qz-icon');
                if (slot) slot.innerHTML = Icons.icon(theme);
            });
        }
        // Detail-view pack cards: swap emoji for the themed SVG. Mixed (no
        // data-theme) falls back to the mixed glyph. The duotone backing
        // disc + tint come from CSS keyed off the qz-icon--<tint> class.
        if (els.categoryChips) {
            els.categoryChips.querySelectorAll('.pack-card-icon').forEach(function (slot) {
                var chip = slot.closest('.chip');
                var theme = (chip && chip.dataset.theme) || 'mixed';
                slot.classList.add('qz-icon', 'qz-icon--' + Icons.tint(theme));
                slot.innerHTML = Icons.icon(theme);
            });
        }
    }

    // P4 of #225: paint the static UI emoji-icon spans (admin lobby
    // cast/join/start) with the shared Rounded Duotone set. Any element
    // carrying both `.qz-icon` and `data-ui-icon="<name>"` gets its emoji
    // swapped for the matching window.QuizifyIcons.uiIcon() <svg>. Existing
    // layout classes (.btn-icon etc.) + the qz-icon--<tint> class stay put.
    function paintUiIcons() {
        var Icons = window.QuizifyIcons;
        if (!Icons || !Icons.uiIcon) return;
        document.querySelectorAll('.qz-icon[data-ui-icon]').forEach(function (slot) {
            var svg = Icons.uiIcon(slot.getAttribute('data-ui-icon'));
            if (svg) slot.innerHTML = svg;
        });
    }

    function setupFeaturedSpotlight() {
        if (!els.featuredSpotlight || !els.categoryChips) return;
        els.featuredSpotlight.addEventListener('click', function () {
            var lang = (typeof selectedLanguage === 'string') ? selectedLanguage : 'de';
            // Prefer the dynamically resolved spotlight pack (data-value
            // set by _paintFeatured); fall back to the static map if the
            // fetch hadn't landed yet.
            var packValue = els.featuredSpotlight.dataset.value
                || (FEATURED_PACK[lang] && FEATURED_PACK[lang].value);
            if (!packValue) return;
            // Featured click = pick exactly this pack. Clears Mixed + any
            // multi-select from prior interactions.
            els.categoryChips.querySelectorAll('.chip').forEach(function (c) {
                c.classList.remove('active');
            });
            var target = els.categoryChips.querySelector('.chip[data-value="' + packValue + '"]');
            if (target) {
                target.classList.add('active');
                selectedCategory = packValue;
                selectedCategories = [packValue];
                updateCategorySummary();
            }
        });
    }

    function updateCategorySummary() {
        // Keep the ready-screen topics line in sync with every category
        // change (chips, spotlight click, language switch).
        updateHeroSummary();
        // #890: every one of those paths can turn the selection into an
        // estimate-only one (or back), so the gate is re-evaluated here rather
        // than wired onto each handler separately.
        applyEstimateOnlyModeGate();
        if (!els.categorySummary) return;
        var countEl = document.getElementById('question-count-summary');
        if (selectedCategory === 'mixed') {
            els.categorySummary.textContent = _t('admin.categoryMixed');
            if (countEl) countEl.classList.add('hidden');
        } else if (selectedCategory === 'multi') {
            els.categorySummary.textContent = _t('admin.categoriesCount', { count: selectedCategories.length });
            if (countEl) {
                var total = 0;
                selectedCategories.forEach(function (val) {
                    var chip = els.categoryChips.querySelector('.chip[data-value="' + val + '"]');
                    if (chip) total += parseInt(chip.dataset.count || '0', 10);
                });
                countEl.textContent = _t('admin.packsAndQuestions', {
                    packs: selectedCategories.length,
                    questions: total,
                });
                countEl.classList.remove('hidden');
            }
        } else {
            var activeChip = els.categoryChips.querySelector('.chip.active');
            els.categorySummary.textContent = activeChip ? activeChip.textContent : selectedCategory;
            if (countEl) {
                var count = activeChip ? parseInt(activeChip.dataset.count || '0', 10) : 0;
                if (count > 0) {
                    countEl.textContent = _t('admin.questionsOnly', {
                        questions: count,
                    });
                    countEl.classList.remove('hidden');
                } else {
                    countEl.classList.add('hidden');
                }
            }
        }
    }

    function updateSettingsSummary() {
        if (els.gameSettingsSummary) {
            var diffChip = els.difficultyChips ? els.difficultyChips.querySelector('.chip.active') : null;
            var diffLabel = diffChip ? diffChip.textContent : _t('difficulties.medium');
            els.gameSettingsSummary.textContent = _t('admin.settingsSummary', {
                difficulty: diffLabel,
                questions: selectedRounds,
                timer: selectedTimer,
            });
        }
        updateHeroSummary();
        markActivePreset();
    }

    // Hero summary line: "Klassiker · 10 Runden · Mittel · 30 s · 🇩🇪"
    // Mirrors the preset name when one matches the current settings,
    // otherwise just lists the values. Drives the variant-A hero state.
    function updateHeroSummary() {
        var heroEl = document.getElementById('setup-summary');
        if (!heroEl) return;
        var preset = _matchingPreset();
        var diffLabel = (els.difficultyChips && els.difficultyChips.querySelector('.chip.active'))
            ? els.difficultyChips.querySelector('.chip.active').textContent.trim()
            : _t('difficulties.medium');
        // Map, not a ternary (#625): "English or else German" flew a German
        // flag over every Spanish game. An unknown code falls back to the
        // globe rather than to some language's flag — wrong-but-plausible is
        // worse here than visibly neutral.
        var LANG_FLAGS = { en: '🇬🇧', de: '🇩🇪', es: '🇪🇸', fr: '🇫🇷' };
        var langFlag = LANG_FLAGS[selectedLanguage] || '🌐';
        var parts = [];
        if (preset) parts.push(preset.label);
        // #1177: "10 questions", one key with a plural, lower case mid-line
        // (the old unit key was a capitalised heading word: "10 Rondas").
        parts.push(_t('game.questionsCount', { count: selectedRounds }));
        parts.push(diffLabel);
        parts.push(selectedTimer + '\u00a0s');
        // The flag never wraps onto a line of its own.
        heroEl.textContent = parts.join(' · ') + '\u00a0·\u00a0' + langFlag;

        // Topics line below the summary row: list the manually-chosen packs
        // so the ready screen reflects a custom topic selection. Hidden for
        // 'mixed' (no specific topics) since that needs no callout.
        var topicsEl = document.getElementById('setup-topics');
        if (topicsEl) {
            var names = _selectedCategoryNames();
            if (names.length === 0) {
                topicsEl.classList.add('hidden');
                topicsEl.textContent = '';
            } else {
                topicsEl.textContent = '🎯 ' + names.join(' · ');
                topicsEl.classList.remove('hidden');
            }
        }
    }

    // Display names of the manually-selected topic packs, read from the
    // pack cards in the DOM. Returns [] for the 'mixed' (all-packs) case.
    function _selectedCategoryNames(slugs) {
        if (selectedCategory === 'mixed' && !slugs || !els.categoryChips) return [];
        var values = slugs || (selectedCategory === 'multi'
            ? selectedCategories
            : [selectedCategory]);
        var names = [];
        values.forEach(function (val) {
            var chip = els.categoryChips.querySelector('.chip[data-value="' + val + '"]');
            if (!chip) return;
            var nameEl = chip.querySelector('.pack-card-name');
            names.push(nameEl ? nameEl.textContent.trim() : val);
        });
        return names;
    }

    // #1326: the "Next game: <packs>" card in the lobby, shown after the
    // finale's "Next game". It reads the settings the setup form holds, which
    // is exactly what Start will send, so card and game cannot disagree.
    // The card's own `hidden` class is the flag (no page state to forget).
    function _renderNextGameCard(on) {
        var card = document.getElementById('lobby-next-game');
        if (!card) return;
        if (on === undefined) on = !card.classList.contains('hidden');
        card.classList.toggle('hidden', !on);
        if (!on) return;
        // #1395: last_settings win for a start; the snapshot's packs beat the form.
        var names = _selectedCategoryNames(JSON.parse(card.dataset.packs || 'null'));
        var packs = names.length ? names.join(' · ') : _t('admin.mixedAllPacks');
        var textEl = document.getElementById('lobby-next-game-text');
        if (textEl) {
            var params = { packs: packs };
            textEl.setAttribute('data-i18n-params', JSON.stringify(params));
            textEl.textContent = _t('lobby.nextGame', params);
        }
    }

    // ---- #890: the three modes that need a multiple-choice pool ----
    // Lightning (game/lightning.py), the Hot Seat auction (game/hot_seat.py)
    // and the final wager (game/state.py `_needs_wager_window`) all skip
    // estimate questions by construction. Pick "Schätzfragen" on its own —
    // fifteen estimates out of fifteen — and all three quietly do nothing while
    // their toggles still read ON, so the host has no way to learn the evening
    // cannot have them. The setup screen says so instead: the rows grey out and
    // each carries one line of explanation.
    var _MC_ONLY_MODES = [
        { toggle: 'lightning-enabled-toggle', row: 'lightning-toggle-row', note: 'lightning-mc-note' },
        { toggle: 'hot-seat-enabled-toggle',  row: 'hot-seat-toggle-row',  note: 'hot-seat-mc-note' },
        { toggle: 'wager-enabled-toggle',     row: 'wager-toggle-row',     note: 'wager-mc-note' }
    ];

    // The pack cards the current selection will actually draw from: the named
    // packs, or — for "Mixed" — every pack of the active language, which is the
    // set the language filter leaves visible.
    function _selectedPackChips() {
        if (!els.categoryChips) return [];
        var values = null;
        if (selectedCategory !== 'mixed') {
            values = (selectedCategory === 'multi')
                ? (selectedCategories || [])
                : [selectedCategory];
        }
        var out = [];
        els.categoryChips.querySelectorAll('.chip[data-lang]').forEach(function (chip) {
            if (values === null) {
                if (chip.dataset.lang === selectedLanguage) out.push(chip);
            } else if (values.indexOf(chip.dataset.value) !== -1) {
                out.push(chip);
            }
        });
        return out;
    }

    // Whether the selection carries any question with an answer grid.
    //
    // `data-mc-count` is served per pack card from the bank metadata
    // (views.py `_render_category_chips`). A *missing* attribute means the
    // server did not report one, which is not the same as "zero": an unknown
    // count must never grey out a working toggle, so both that and an
    // unresolvable selection answer true.
    function _selectionHasMultipleChoice() {
        var chips = _selectedPackChips();
        if (!chips.length) return true;
        var total = 0;
        for (var i = 0; i < chips.length; i++) {
            var raw = chips[i].getAttribute('data-mc-count');
            if (raw === null) return true;
            total += parseInt(raw, 10) || 0;
        }
        return total > 0;
    }

    // Grey the three rows (and unhide their one-line note) when the selection
    // has no multiple-choice pool; restore them the moment one is added again.
    // Purely presentational: the checkboxes keep the host's own choice, so the
    // settings they had before picking an estimate-only pack come back with it.
    function applyEstimateOnlyModeGate() {
        var ok = _selectionHasMultipleChoice();
        _MC_ONLY_MODES.forEach(function (mode) {
            var input = document.getElementById(mode.toggle);
            if (input) input.disabled = !ok;
            var row = document.getElementById(mode.row);
            if (row) row.classList.toggle('is-disabled', !ok);
            var note = document.getElementById(mode.note);
            if (note) note.classList.toggle('hidden', ok);
        });
    }

    // `lightning` mirrors data-lightning on the cards in admin.html (1/0) and
    // arms or disarms the auto Lightning Round (#285) for the bundle.
    var _PRESETS = [
        { id: 'schnellrunde', rounds: 5,  difficulty: 'easy',   timer: 20, lightning: true,  hotSeat: true,  powerups: true,  wager: true, autoAdvance: 0,  labelKey: 'setup.preset.fastName'     },
        { id: 'klassiker',    rounds: 10, difficulty: 'medium', timer: 30, lightning: true,  hotSeat: true,  powerups: true,  wager: true, autoAdvance: 0,  labelKey: 'setup.preset.classicName'  },
        // #506: the long-timer bundle for hosts playing with small kids. Its
        // timer must stay one of the #timer-chips values — _applyPreset calls
        // _activateChip, which silently highlights nothing otherwise.
        // #513: Lightning off — 5 questions at 15 s each would undo the long
        // timer this preset exists for, right in the middle of the game.
        // #616: Hot Seat off for the same family of reasons as Lightning —
        // the auction is built on losing points, which is the mechanic
        // children like least about the game.
        // #742: power-ups and the final-round wager off, which is the same
        // call a third and fourth time. Steal and Freeze take points off
        // another child, and the last question staked "no answer costs you the
        // stake" against a score a seven-year-old spent the evening building.
        { id: 'kinder',       rounds: 5,  difficulty: 'easy',   timer: 180, lightning: false, hotSeat: false, powerups: false, wager: false, autoAdvance: 0, labelKey: 'setup.preset.kidsName'   },
        { id: 'marathon',     rounds: 20, difficulty: 'hard',   timer: 45, lightning: true,  hotSeat: true,  powerups: true,  wager: true, autoAdvance: 0,  labelKey: 'setup.preset.marathonName' },
    ];

    // #433: the host's own saved presets, loaded from the server so a preset
    // saved on the tablet exists on the phone too.
    var _customPresets = [];
    var _presetsLoaded = false;

    function _sameBundle(p) {
        // Lightning is part of the bundle (#513) — flipping the toggle by
        // hand makes the run "Eigene" again, same as picking own topics.
        return p.rounds === selectedRounds && p.difficulty === selectedDifficulty
            && p.timer === selectedTimer && p.lightning === selectedLightning
            // #616: the Hot Seat rides the bundle for the same reason — a kids
            // run with the auction switched back on is no longer "Mit Kindern".
            && p.hotSeat === selectedHotSeat
            // #742: and neither is one with Steal and the final bet back on.
            && p.powerups === selectedPowerups
            && p.wager === selectedWager
            // #1249: and the pace. Every built-in preset is Off; a saved one
            // carries its own value, or none (saved before #1249) = Off.
            && _presetAutoAdvance(p) === selectedAutoAdvance;
    }

    function _presetAutoAdvance(p) {
        var v = p.autoAdvance != null ? p.autoAdvance : p.auto_advance;
        return _coerceAutoAdvance(v);
    }

    // The three paces the setup offers; anything else is Off, as on the server.
    function _coerceAutoAdvance(v) {
        var n = parseInt(v, 10);
        return (n === 30 || n === 60 || n === 90) ? n : 0;
    }

    function _samePacks(packs) {
        var mine = selectedCategories || [];
        var theirs = packs || [];
        if (mine.length !== theirs.length) return false;
        var a = mine.slice().sort(), b = theirs.slice().sort();
        for (var i = 0; i < a.length; i++) { if (a[i] !== b[i]) return false; }
        return true;
    }

    function _matchingPreset() {
        // A built-in preset (Schnellrunde / Klassiker / Marathon) is a full
        // bundle that implies mixed topics. Once the host picks specific
        // topics it is no longer that preset — it's custom (Eigene). So a
        // non-mixed category selection never matches a BUILT-IN preset, which
        // stops the ready screen from mislabelling a custom topic run as
        // "Klassiker".
        if (selectedCategory === 'mixed') {
            for (var i = 0; i < _PRESETS.length; i++) {
                var p = _PRESETS[i];
                if (_sameBundle(p)) return { id: p.id, label: _t(p.labelKey) };
            }
        }
        // #433: saved presets CAN express a pack choice, so they are matched
        // on packs as well — checked after the built-ins so a saved preset
        // that happens to equal Klassiker still reads as Klassiker.
        for (var j = 0; j < _customPresets.length; j++) {
            var c = _customPresets[j];
            if (_sameBundle(c) && _samePacks(c.packs)) {
                return { id: c.id, label: c.name, custom: true };
            }
        }
        return null;
    }

    function markActivePreset() {
        var match = _matchingPreset();
        document.querySelectorAll('.preset-card[data-preset]').forEach(function (card) {
            var id = card.getAttribute('data-preset');
            // "Eigene" is active when no built-in preset matches — including
            // when a SAVED preset does (#433). A saved preset has no card of
            // its own, so without this branch the whole card row ends up with
            // nothing highlighted, which reads as "no mode selected".
            var active = (match && !match.custom)
                ? (id === match.id)
                : (id === 'eigene');
            card.classList.toggle('is-active', active);
        });
        // The chips answer the same question as the cards, so they have to be
        // repainted from the same place. Rendering them only on load/save/apply
        // left a chip lit after the host changed a setting afterwards.
        _renderCustomPresets();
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

    function _presetFetch(opts) {
        var init = opts || {};
        return _adminFetch('/api/quizify/presets' + (init._q || ''), init);
    }

    function _loadCustomPresets() {
        return _presetFetch({ method: 'GET' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                _customPresets = (data && data.presets) || [];
                _renderCustomPresets();
            })
            .catch(function () { /* no presets is a fine steady state */ });
    }

    function _renderCustomPresets() {
        var wrap = document.getElementById('my-presets');
        var row = document.getElementById('my-presets-row');
        if (!wrap || !row) return;

        row.innerHTML = '';
        var match = _matchingPreset();

        _customPresets.forEach(function (p) {
            var chip = document.createElement('button');
            chip.type = 'button';
            chip.className = 'preset-chip'
                + (match && match.custom && match.id === p.id ? ' is-active' : '');
            chip.setAttribute('data-preset-id', p.id);

            var label = document.createElement('span');
            label.textContent = p.name;
            chip.appendChild(label);

            var del = document.createElement('button');
            del.type = 'button';
            del.className = 'preset-chip-remove';
            del.textContent = '×';
            del.setAttribute('aria-label', _t('setup.deletePreset') + ' ' + p.name);
            del.addEventListener('click', function (ev) {
                ev.stopPropagation();   // deleting must never also select
                _deleteCustomPreset(p, del);
            });
            chip.appendChild(del);

            chip.addEventListener('click', function () { _applyCustomPreset(p); });
            row.appendChild(chip);
        });

        var add = document.createElement('button');
        add.type = 'button';
        add.className = 'preset-chip preset-chip--add';
        add.textContent = '+ ' + _t('setup.savePreset');
        // Pass the button, not the event: addEventListener hands the handler an
        // Event, and openConfirmModal stores its argument to restore focus on
        // close (#479). An Event there has no .focus() and the restore silently
        // does nothing — the keyboard user lands back at the top of the page.
        add.addEventListener('click', function () { _saveCurrentPreset(add); });
        row.appendChild(add);

        // Hidden entirely while nothing is saved: the label plus a lone
        // "save" chip would be furniture explaining nothing. The save chip
        // still needs a home, so the row shows as soon as the host has
        // anything — and before that it lives in the Eigene panel's flow.
        wrap.hidden = _customPresets.length === 0;
    }

    function _applyCustomPreset(p) {
        // The built-in presets above use hotSeat; a preset that came back from
        // the server carries hot_seat, because that is the wire name the store
        // persists. Read both rather than renaming one of them: the JS side
        // stays camelCase and the payload stays snake_case, and the boundary
        // is the one place that has to know.
        var hotSeat = p.hotSeat != null ? p.hotSeat : p.hot_seat;
        // #742: powerups/wager need no such translation — the JS name and the
        // wire name are already the same word.
        // #1249: the built-ins say autoAdvance, the store says auto_advance.
        var autoAdvance = p.autoAdvance != null ? p.autoAdvance : p.auto_advance;
        _applyPreset(
            p.rounds, p.difficulty, p.timer, p.lightning, hotSeat,
            p.powerups, p.wager, autoAdvance
        );
        // #889: the language first, and only then the packs. _applyLanguage
        // hides the chips of every other language and drops an active chip
        // that no longer belongs — run it afterwards and it would throw away
        // the very packs the preset just chose. A preset saved before the
        // store carried the field has no language: leave the room's current
        // one alone rather than guessing one for it.
        if (p.language) _applyLanguage(String(p.language));
        _applyPacks(p.packs || []);
        // markActivePreset repaints the chips too, so no separate call here.
        markActivePreset();
    }

    function _applyPacks(packs) {
        var container = document.getElementById('category-chips');
        if (!container) return;
        var wanted = packs.slice();
        container.querySelectorAll('.chip').forEach(function (c) {
            var v = c.dataset.value;
            c.classList.toggle('active',
                wanted.length ? wanted.indexOf(v) !== -1 : v === 'mixed');
        });
        selectedCategories = wanted;
        selectedCategory = wanted.length === 0 ? 'mixed'
            : (wanted.length === 1 ? wanted[0] : 'multi');
        if (typeof updateCategorySummary === 'function') updateCategorySummary();
    }

    function _saveCurrentPreset(triggerEl) {
        // #626: themed modal instead of window.prompt. The dialog stays open on
        // a server refusal so the typed name survives — an alert() throws it
        // away and the host retypes from memory.
        var modal = document.getElementById('save-preset-modal');
        var input = document.getElementById('save-preset-input');
        var errorEl = document.getElementById('save-preset-error');
        if (!modal || !input) {
            // Markup drift must not cost the host the feature entirely.
            var fallbackName = window.prompt(_t('setup.savePresetPrompt'));
            if (fallbackName === null) return;
            fallbackName = fallbackName.trim();
            if (fallbackName) _postPreset(fallbackName, null, null);
            return;
        }

        input.value = '';
        if (errorEl) {
            errorEl.textContent = '';
            errorEl.classList.add('hidden');
        }

        var confirmBtn = document.getElementById('save-preset-confirm-btn');
        if (confirmBtn && !confirmBtn._presetWired) {
            confirmBtn._presetWired = true;
            confirmBtn.addEventListener('click', function () {
                var name = (input.value || '').trim();
                if (!name) {
                    input.focus();
                    return;
                }
                _postPreset(name, errorEl, 'save-preset-modal');
            });
        }
        if (!input._presetWired) {
            input._presetWired = true;
            // Enter submits: this dialog has one field and one obvious action.
            input.addEventListener('keydown', function (e) {
                if (e.key === 'Enter' && confirmBtn) {
                    e.preventDefault();
                    confirmBtn.click();
                }
            });
        }

        openConfirmModal('save-preset-modal', 'save-preset-cancel-btn', triggerEl);
        setTimeout(function () { input.focus(); }, 0);
    }

    // #1332: server error code -> i18n key. The server's English text is never
    // shown; a code missing from this table (a newer server, a validation added
    // later) falls back to the generic key. Add new codes here and in the
    // setup.preset.* bundles.
    var _PRESET_ERROR_KEYS = {
        invalid_json: 'setup.preset.errGeneric',
        invalid: 'setup.preset.errGeneric',
        invalid_number: 'setup.preset.errGeneric',
        timer_out_of_range: 'setup.preset.errTimerRange',
        name_required: 'setup.preset.errNameRequired',
        name_too_long: 'setup.preset.errNameTooLong',
        limit_reached: 'setup.preset.errLimitReached',
        unknown_id: 'setup.preset.errUnknown',
        id_required: 'setup.preset.errUnknown'
    };

    function _presetErrorText(code) {
        var key = (code && Object.prototype.hasOwnProperty.call(_PRESET_ERROR_KEYS, code))
            ? _PRESET_ERROR_KEYS[code] : 'setup.preset.errGeneric';
        return _t(key);
    }

    function _postPreset(name, errorEl, modalId) {
        _presetFetch({
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name: name,
                rounds: selectedRounds,
                difficulty: selectedDifficulty,
                timer: selectedTimer,
                lightning: selectedLightning,
                hot_seat: selectedHotSeat,
                powerups: selectedPowerups,
                wager: selectedWager,
                auto_advance: selectedAutoAdvance,
                category: selectedCategory,
                // #889: the packs a preset names belong to one language, so
                // the language is part of the preset, not of the session that
                // saved it.
                language: selectedLanguage,
                packs: selectedCategories || []
            })
        })
            .then(function (r) {
                return r.json().then(function (body) {
                    if (!r.ok) {
                        var failure = new Error('save failed');
                        failure.presetCode = body && body.code;
                        throw failure;
                    }
                    return body;
                }, function () {
                    // A non-JSON reply (proxy error page) is a failed save too.
                    var failure = new Error('save failed');
                    if (r.ok) return {};
                    throw failure;
                });
            })
            .then(function (body) {
                if (modalId) closeConfirmModal(modalId);
                return body;
            })
            .then(_loadCustomPresets)
            .catch(function (err) {
                // Stay open, show why, keep the name. Falls back to the toast
                // when the modal is not the surface in play. #1332: always a
                // localized sentence - never the server's English text or the
                // browser's own "Failed to fetch".
                var text = _presetErrorText(err && err.presetCode);
                if (errorEl) {
                    errorEl.textContent = text;
                    errorEl.classList.remove('hidden');
                } else {
                    showErrorToast(text);
                }
            });
    }

    function _deleteCustomPreset(p, triggerEl) {
        // #626: the themed danger modal, the same one kicks have used since
        // #480. The name goes in the sentence — "delete preset?" alone makes
        // the host guess which one they tapped.
        var modal = document.getElementById('delete-preset-modal');
        var textEl = document.getElementById('delete-preset-modal-text');
        var confirmBtn = document.getElementById('delete-preset-confirm-btn');

        function doDelete() {
            _presetFetch({ method: 'DELETE', _q: '?id=' + encodeURIComponent(p.id) })
                .then(_loadCustomPresets)
                .catch(function () { /* stays on screen; next load reconciles */ });
        }

        if (!modal || !confirmBtn) {
            // #1177: one sentence that names the preset, not a prefix
            // glued to hard-coded German quotes.
            if (window.confirm(_t('setup.deletePresetBody', { name: p.name }))) {
                doDelete();
            }
            return;
        }

        if (textEl) {
            var tmpl = _t('setup.deletePresetBody') || '"{name}" will be removed for good.';
            textEl.textContent = tmpl.replace('{name}', p.name);
        }
        // Re-wired per open: the closure carries THIS preset, and a stale
        // listener from a previous open would delete the wrong one.
        confirmBtn.onclick = function () {
            closeConfirmModal('delete-preset-modal');
            doDelete();
        };
        openConfirmModal('delete-preset-modal', 'delete-preset-cancel-btn', triggerEl);
    }

    // Apply preset: write to the active-chip state AND to the typed vars
    // so the existing chip group serialization works unchanged.
    function _applyPreset(rounds, difficulty, timer, lightning, hotSeat, powerups, wager, autoAdvance) {
        if (rounds != null) {
            selectedRounds = rounds;
            _activateChip(els.roundsChips, String(rounds));
        }
        if (difficulty != null) {
            selectedDifficulty = difficulty;
            _activateChip(els.difficultyChips, difficulty);
        }
        if (timer != null) {
            _setTimer(timer);
        }
        // #513: the Lightning Round rides the bundle. Write the checkbox too,
        // not just the variable — _buildStartGamePayload reads the DOM first,
        // and the host opening "Eigene" must see the state that will ship.
        if (lightning != null) {
            selectedLightning = lightning;
            var lightningEl = document.getElementById('lightning-enabled-toggle');
            if (lightningEl) lightningEl.checked = lightning;
        }
        // #616: same treatment — write the checkbox, not only the variable,
        // because _buildStartGamePayload reads the DOM first.
        if (hotSeat != null) {
            selectedHotSeat = hotSeat;
            var hotSeatEl = document.getElementById('hot-seat-enabled-toggle');
            if (hotSeatEl) hotSeatEl.checked = hotSeat;
        }
        // #742: the same again for both new toggles — the checkbox is what
        // _buildStartGamePayload reads, so writing only the variable would
        // ship the DOM's stale value.
        if (powerups != null) {
            selectedPowerups = powerups;
            var powerupsEl = document.getElementById('powerups-enabled-toggle');
            if (powerupsEl) powerupsEl.checked = powerups;
        }
        if (wager != null) {
            selectedWager = wager;
            var wagerEl = document.getElementById('wager-enabled-toggle');
            if (wagerEl) wagerEl.checked = wager;
        }
        // #1249: the toggle and the chips, for the same DOM-first reason.
        if (autoAdvance != null) _setAutoAdvance(_coerceAutoAdvance(autoAdvance));
        // #851: a preset is the other way the difficulty changes, and the one
        // the live test used — "Schnellrunde" sets easy without the chip
        // handler ever running.
        _pushDifficulty();
        updateSettingsSummary();
    }

    // #1249: one writer for the setting, the toggle and the chips, so a
    // preset, a reload and a tap can never leave them disagreeing.
    function _setAutoAdvance(seconds) {
        selectedAutoAdvance = seconds;
        if (seconds > 0) _autoAdvanceChoice = seconds;
        var toggle = document.getElementById('auto-advance-toggle');
        if (toggle) toggle.checked = seconds > 0;
        var chips = document.getElementById('auto-advance-chips');
        if (chips) {
            chips.hidden = seconds <= 0;
            _activateChip(chips, String(_autoAdvanceChoice));
        }
    }

    // #1328: the timer is any whole second from 5 to 300 (what the server
    // accepts). Out-of-range input is clamped, junk keeps the fallback.
    var TIMER_MIN = 5;
    var TIMER_MAX = 300;
    function _clampTimer(raw, fallback) {
        var n = parseInt(raw, 10);
        if (isNaN(n)) n = fallback;
        return Math.min(TIMER_MAX, Math.max(TIMER_MIN, n));
    }

    // One writer for the timer: a preset value with a chip lights that chip,
    // anything else (or an explicit Custom pick) lights Custom + the field.
    function _setTimer(v, forceCustom) {
        selectedTimer = _clampTimer(v, selectedTimer);
        var chip = els.timerChips
            ? els.timerChips.querySelector('.chip[data-value="' + selectedTimer + '"]') : null;
        var custom = !!forceCustom || !chip;
        _activateChip(els.timerChips, custom ? 'custom' : String(selectedTimer));
        var row = document.getElementById('timer-custom-row');
        var input = document.getElementById('timer-custom-input');
        if (row) row.hidden = !custom;
        if (input && custom) input.value = String(selectedTimer);
        updateSettingsSummary();
    }

    function _activateChip(container, value) {
        if (!container) return;
        container.querySelectorAll('.chip').forEach(function (c) {
            c.classList.toggle('active', c.dataset.value === value);
        });
    }

    // Hero ↔ detail toggle.
    function _setSetupMode(mode) {
        var screen = document.getElementById('setup-screen');
        if (screen) screen.setAttribute('data-mode', mode === 'detail' ? 'detail' : 'hero');
    }

    function _wireSetupHeroAndPresets() {
        var tweakBtn = document.getElementById('setup-tweak-btn');
        var backBtn  = document.getElementById('setup-back-btn');
        var applyBtn = document.getElementById('setup-apply-btn');
        var custom   = document.getElementById('setup-custom');

        if (tweakBtn) tweakBtn.addEventListener('click', function () {
            _setSetupMode('detail');
            markActivePreset();
        });
        if (backBtn)  backBtn.addEventListener('click', function () { _setSetupMode('hero'); });
        if (applyBtn) applyBtn.addEventListener('click', function () { _setSetupMode('hero'); });

        document.querySelectorAll('.preset-card[data-preset]').forEach(function (card) {
            card.addEventListener('click', function () {
                var id = card.getAttribute('data-preset');
                if (id === 'eigene') {
                    if (custom) custom.classList.remove('hidden');
                    markActivePreset();
                    return;
                }
                if (custom) custom.classList.add('hidden');
                var rounds = parseInt(card.getAttribute('data-rounds'), 10);
                var difficulty = card.getAttribute('data-difficulty');
                var timer = parseInt(card.getAttribute('data-timer'), 10);
                var lightningAttr = card.getAttribute('data-lightning');
                var lightning = lightningAttr == null ? null : lightningAttr === '1';
                var hotSeatAttr = card.getAttribute('data-hot-seat');
                var hotSeat = hotSeatAttr == null ? null : hotSeatAttr === '1';
                var powerupsAttr = card.getAttribute('data-powerups');
                var powerups = powerupsAttr == null ? null : powerupsAttr === '1';
                var wagerAttr = card.getAttribute('data-wager');
                var wager = wagerAttr == null ? null : wagerAttr === '1';
                var autoAdvanceAttr = card.getAttribute('data-auto-advance');
                var autoAdvance = autoAdvanceAttr == null ? null : parseInt(autoAdvanceAttr, 10);
                _applyPreset(
                    rounds, difficulty, timer, lightning, hotSeat, powerups, wager,
                    autoAdvance
                );
            });
        });
    }
    _wireSetupHeroAndPresets();
    // Initial hero summary paint
    updateHeroSummary();
    markActivePreset();

    setupCategoryChips(els.categoryChips);
    setupThemeTabs();
    paintP1Icons();
    paintUiIcons();
    setupFeaturedSpotlight();
    // Initial scaling pass — paints spotlight/tabs once we know the
    // visible-pack-count for the default language.
    updatePackUIScaling(typeof selectedLanguage === 'string' ? selectedLanguage : 'de');
    buildHeroPackChips();
    // #890: first paint — the restored selection may already be estimate-only.
    applyEstimateOnlyModeGate();
    setupChips(els.difficultyChips, function (v) {
        selectedDifficulty = v;
        // Carry the pick to the game right away so the lobby the guests are
        // sitting in re-renders, instead of showing the last game's until
        // start_game (#851).
        _pushDifficulty();
        updateSettingsSummary();
    });
    setupChips(els.roundsChips, function (v) {
        selectedRounds = parseInt(v, 10);
        updateSettingsSummary();
    });
    // #1328: the Custom chip reveals a number field; presets and a lobby
    // restore go through _setTimer so a value without a chip lights Custom.
    setupChips(els.timerChips, function (v) {
        if (v === 'custom') {
            var customInput = document.getElementById('timer-custom-input');
            _setTimer(_clampTimer(customInput && customInput.value, selectedTimer), true);
            if (customInput) customInput.focus();
        } else {
            _setTimer(parseInt(v, 10));
        }
    });
    var timerCustomInput = document.getElementById('timer-custom-input');
    if (timerCustomInput) {
        on(timerCustomInput, 'input', function () {
            var n = parseInt(timerCustomInput.value, 10);
            if (n >= TIMER_MIN && n <= TIMER_MAX) {
                selectedTimer = n;
                updateSettingsSummary();
            }
        });
        on(timerCustomInput, 'change', function () {
            _setTimer(_clampTimer(timerCustomInput.value, selectedTimer), true);
        });
    }
    // Lightning Round toggle (#285) — keep selectedLightning in sync with the
    // checkbox so the start payload reflects the host's choice.
    var lightningToggle = document.getElementById('lightning-enabled-toggle');
    if (lightningToggle) {
        selectedLightning = !!lightningToggle.checked;
        on(lightningToggle, 'change', function () {
            selectedLightning = !!lightningToggle.checked;
            // #513: Lightning is part of a preset bundle now, so flipping it
            // by hand has to re-run the match — otherwise a kids run with
            // Lightning switched back on still reads "Mit Kindern".
            updateSettingsSummary();
        });
    }
    // Hot Seat auction toggle (#616) — same sync, same bundle-rematch.
    var hotSeatToggle = document.getElementById('hot-seat-enabled-toggle');
    if (hotSeatToggle) {
        selectedHotSeat = !!hotSeatToggle.checked;
        on(hotSeatToggle, 'change', function () {
            selectedHotSeat = !!hotSeatToggle.checked;
            updateSettingsSummary();
        });
    }
    // Power-ups and the final-round wager (#742) — same sync, same
    // bundle-rematch as the two toggles above.
    var powerupsToggle = document.getElementById('powerups-enabled-toggle');
    if (powerupsToggle) {
        selectedPowerups = !!powerupsToggle.checked;
        on(powerupsToggle, 'change', function () {
            selectedPowerups = !!powerupsToggle.checked;
            updateSettingsSummary();
        });
    }
    var wagerToggle = document.getElementById('wager-enabled-toggle');
    if (wagerToggle) {
        selectedWager = !!wagerToggle.checked;
        on(wagerToggle, 'change', function () {
            selectedWager = !!wagerToggle.checked;
            updateSettingsSummary();
        });
    }
    // Auto-advance after the reveal (#1249): a toggle like the four above,
    // and the 30/60/90 s chips under it that only show while it is on.
    var autoAdvanceToggle = document.getElementById('auto-advance-toggle');
    if (autoAdvanceToggle) {
        on(autoAdvanceToggle, 'change', function () {
            _setAutoAdvance(autoAdvanceToggle.checked ? _autoAdvanceChoice : 0);
            updateSettingsSummary();
        });
    }
    var autoAdvanceChips = document.getElementById('auto-advance-chips');
    if (autoAdvanceChips) {
        autoAdvanceChips.querySelectorAll('.chip').forEach(function (chip) {
            on(chip, 'click', function () {
                _setAutoAdvance(_coerceAutoAdvance(chip.dataset.value));
                updateSettingsSummary();
            });
        });
    }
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
        _sendLobbyPush('set_difficulty', { difficulty: selectedDifficulty });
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
                selectedCategory = 'mixed';
                selectedCategories = [];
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
        // #359: the admin session token used to be appended to the WS URL as
        // ?token=..., where it leaked into aiohttp / reverse-proxy access logs
        // and browser history. It is now sent as the FIRST WebSocket frame
        // (admin_auth) below, before admin_connect or any other traffic, so it
        // never lands in a URL. The server still accepts ?token= as a
        // deprecated fallback, but we no longer put it there.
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
                // Send the token out-of-URL first so the server can grant admin
                // before admin_connect. On a fresh bootstrap there is no saved
                // token yet — the server grants admin on the token-less handshake
                // (bootstrap path), so skipping admin_auth here is safe.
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
    // a token happens to sit in this browser: a first visit to a fresh install
    // has no token either, and is granted the host role (try_bootstrap_admin).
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
                if (msg.teams) _lobbyTeams = msg.teams;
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
            case 'reaction':
                // Kept for one release — see player-core.js.
                showAdminReaction(msg.emoji);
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
    var _wakeLock = null;
    var _wakeLockPending = false;
    var _wakeLockWanted = false;

    async function _acquireWakeLock() {
        _wakeLockWanted = true;
        if (!('wakeLock' in navigator)) return;  // unsupported browser
        if (_wakeLock || _wakeLockPending) return;  // held or on its way
        if (document.visibilityState !== 'visible') return;  // would reject
        _wakeLockPending = true;
        try {
            var lock = await navigator.wakeLock.request('screen');
            _wakeLockPending = false;
            if (!_wakeLockWanted) {
                // The game ended while the request was in flight.
                try { lock.release(); } catch (e) { /* ignore */ }
                return;
            }
            _wakeLock = lock;
            lock.addEventListener('release', function () {
                // OS released it (tab hidden, low battery, etc.) - clear
                // so the visibilitychange handler re-acquires.
                if (_wakeLock === lock) _wakeLock = null;
            });
        } catch (e) {
            // NotAllowedError (permissions policy, battery saver) - silent.
            _wakeLockPending = false;
            _wakeLock = null;
        }
    }

    function _releaseWakeLock() {
        _wakeLockWanted = false;
        if (_wakeLock) {
            var lock = _wakeLock;
            _wakeLock = null;
            try { lock.release(); } catch (e) { /* ignore */ }
        }
    }

    function _syncWakeLock() {
        if (WAKE_LOCK_PHASES[currentPhase]) {
            _acquireWakeLock();
        } else {
            _releaseWakeLock();
        }
    }

    // ---- Renderers ----

    // Fallback for a roster entry without a server colour. The palette is
    // generated from design/tokens.json, the same list as PLAYER_COLORS in
    // game/palette.py (#1178), so the dot in the lobby card matches the dot
    // the player sees on their phone. Read on use (tokens.js leads
    // common.bundle.js, but the module should not depend on load order).
    function _lobbyPalette() {
        return (window.QuizifyTokens && window.QuizifyTokens.players) || ['var(--color-text-light)'];
    }

    // Minimum players required before "ready" — keep in sync with
    // the server (there is no server-side minimum: solo play allowed).
    // Used to flip the marquee text between "Waiting…" and "About to
    // start…" and to gate the Start Game button.
    var LOBBY_MIN_PLAYERS = 1;

    // The teams as of the last roster / snapshot / teams_update (#804). The
    // television has grouped its lobby by team since #365; the host screen
    // showed a flat name list, so the one person running the evening was the
    // only one in the room who could not see that the game is in team mode —
    // and therefore could not see why the Hot Seat and the final wager behave
    // differently. Kept beside the roster rather than derived from it, exactly
    // as dashboard.html does: a team can form or dissolve without the roster
    // changing at all.
    var _lobbyTeams = [];
    var _lastLobbyPlayers = [];

    /** True once at least one team exists — the server's ``team_mode``. */
    function isTeamMode() {
        return _lobbyTeams.length > 0;
    }

    /**
     * Adopt the teams carried by a roster/snapshot frame, then repaint (#804).
     *
     * ``player_joined`` / ``player_left`` / ``game_state`` all carry ``teams``
     * (a player leaving also leaves their team, #365), and ``teams_update``
     * fires when a team forms or dissolves with no roster change at all.
     */
    function setLobbyTeams(teams) {
        _lobbyTeams = Array.isArray(teams) ? teams : [];
        renderLobbyPlayers(_lastLobbyPlayers);
    }

    // #1213: "Settings" in the lobby keeps the server lobby (the players, the
    // phones, the TV) and only switches this page to setup. While that lobby
    // has players, the setup screen says so and offers the way back. Driven by
    // the roster, so a reload on setup with an open lobby (the back button
    // forgets the lobby view, not the lobby) shows it from the first frame.
    function _renderSetupLobbyOpen() {
        var open = currentPhase === 'LOBBY' && playerCount > 0;
        els.setupLobbyOpen.classList.toggle('hidden', !open);
        if (els.setupLobbyOpenText) {
            // The params ride on the element so a language switch re-renders it.
            var params = { count: playerCount };
            els.setupLobbyOpenText.setAttribute('data-i18n-params', JSON.stringify(params));
            els.setupLobbyOpenText.textContent = _t('setup.lobbyStillOpen', params);
        }
    }

    function renderLobbyPlayers(players) {
        var list = window.QuizifyRenderShared.rosterList(players);
        // #1182 L8: the first roster replaces the skeleton (innerHTML below).
        if (els.lobbyPlayerChips) els.lobbyPlayerChips.removeAttribute('aria-busy');
        _lastLobbyPlayers = list;
        playerCount = list.length;
        if (els.lobbyPlayerCount) els.lobbyPlayerCount.textContent = playerCount;

        var isReady = playerCount >= LOBBY_MIN_PLAYERS;

        // Marquee text — "Waiting…" until min reached, then "About to start…"
        var marqueeEl = document.getElementById('lobby-marquee');
        if (marqueeEl) {
            marqueeEl.textContent = _t(isReady ? 'lobby.marqueeReady' : 'lobby.marqueeWaiting');
        }

        // Countdown line under the QR row. Once we're at threshold we
        // hide it entirely — "Ready at 1 player · still need 0 more" is
        // noise once the Start button is visible.
        var countdownEl = document.getElementById('lobby-countdown');
        var missingEl = document.getElementById('lobby-missing-players');
        if (missingEl) {
            // #1177: one sentence with a plural rule, not four fragments
            // around two numbers ("noch 2 fehlt", "faltan 1 más"). The params
            // ride on the element so a language switch re-renders it.
            var missingParams = { count: Math.max(0, LOBBY_MIN_PLAYERS - playerCount) };
            missingEl.setAttribute('data-i18n-params', JSON.stringify(missingParams));
            missingEl.textContent = _t('lobby.missingPlayers', missingParams);
        }
        if (countdownEl) {
            countdownEl.classList.toggle('is-ready', isReady);
            // #706: at LOBBY_MIN_PLAYERS = 1 the only state that shows this
            // line is the empty lobby, where it reads "Ready at 1 players ·
            // still need 1 more" — a plural for one and a countdown for a
            // threshold nobody is waiting on. The marquee already says the
            // room is waiting. Kept in the markup for a higher threshold.
            var worthShowing = LOBBY_MIN_PLAYERS > 1 && !isReady;
            countdownEl.classList.toggle('hidden', !worthShowing);
        }

        if (els.startGameplayBtn) {
            // Gated on min-players: shows as soon as we can run a round.
            els.startGameplayBtn.classList.toggle('hidden', !isReady);
        }

        // Once the admin has joined as a player, swap the "Als Spieler
        // beitreten" button into a static confirmation chip so they see
        // they're registered and can't accidentally re-join under a
        // different name. We don't strictly need the server state here —
        // _adminJoinedAs is set the moment we send the join message — but
        // we double-check the roster so the chip survives a reload.
        if (els.participateBtn && _adminJoinedAs) {
            // #244: disable the "Join as Player" control the moment the admin
            // has claimed a player slot — don't wait for the roster broadcast
            // to round-trip, otherwise there's a window where a second tap
            // creates a duplicate player. The confirmation chip ("Joined as
            // …") still requires roster confirmation so it survives a reload.
            els.participateBtn.disabled = true;
            var rosterHasMe = list.some(function (p) {
                var n = typeof p === 'string' ? p : (p && p.name);
                return n === _adminJoinedAs;
            });
            if (rosterHasMe) {
                els.participateBtn.classList.add('is-joined');
                els.participateBtn.innerHTML =
                    '<span class="btn-icon" aria-hidden="true">✓</span>' +
                    '<span>' + QuizifyUtils.escapeHtml(_t('admin.joinedAs', { name: _adminJoinedAs })) + '</span>';
            }
        }
        if (els.setupLobbyOpen) _renderSetupLobbyOpen();
        if (els.lobbyPlayersEmpty) {
            els.lobbyPlayersEmpty.classList.toggle('hidden', playerCount > 0);
        }
        if (els.lobbyPlayerChips) {
            var hostBadge = '<span class="host-badge" title="'
                + QuizifyUtils.escapeHtml(_t('admin.hostBadge') || 'Host')
                + '" aria-label="'
                + QuizifyUtils.escapeHtml(_t('admin.hostBadge') || 'Host')
                + '">👑</span>';
            var card = function (p, idx) {
                    var name = typeof p === 'string' ? p : (p.name || p);
                    var isAdmin = typeof p === 'object' && p && p.is_admin;
                    var palette = _lobbyPalette();
                    var fallbackColor = palette[idx % palette.length];
                    // #312 defense-in-depth: p.color is server-provided and is
                    // injected into a style="background:..." attribute. Accept
                    // only a strict #rrggbb hex; otherwise fall back to the
                    // palette so a hostile value can't break out of the style.
                    var rawColor = (typeof p === 'object' && p && p.color) ? p.color : '';
                    var color = /^#[0-9a-fA-F]{6}$/.test(rawColor)
                        ? rawColor
                        : fallbackColor;
                    var initial = (name || '?').charAt(0).toUpperCase();
                    var kickBtn = isAdmin
                        ? ''
                        : '<button type="button" class="player-chip-kick" data-kick-name="'
                            + QuizifyUtils.escapeHtml(name)
                            + '" aria-label="'
                            + QuizifyUtils.escapeHtml(_t('admin.kickPlayer') || ('Remove ' + name))
                            + '" title="'
                            + QuizifyUtils.escapeHtml(_t('admin.kickPlayer') || ('Remove ' + name))
                            + '">&times;</button>';
                    return '<div class="lobby-e-row-card' + (isAdmin ? ' is-host' : '') + '">'
                        + '<span class="dot" style="background:' + color + '">' + QuizifyUtils.escapeHtml(initial) + '</span>'
                        + '<span class="name">' + QuizifyUtils.escapeHtml(name) + '</span>'
                        + (isAdmin ? hostBadge : '')
                        + kickBtn
                        + '</div>';
            };

            if (!isTeamMode()) {
                els.lobbyPlayerChips.innerHTML = list.map(card).join('');
            } else {
                // Same grouping the television has used since #365 — which is
                // what the comment here used to say instead of sharing it.
                // #787 moved it to render-shared.js; the card, the palette
                // index and the #312 colour validation stay this page's.
                els.lobbyPlayerChips.innerHTML =
                    window.QuizifyRenderShared.teamGroupedRosterHtml(list, _lobbyTeams, {
                        entry: card,
                        groupClass: 'lobby-e-team',
                        nameClass: 'lobby-e-team-name',
                        sizeClass: 'lobby-e-team-size'
                    });
            }
            // Single delegated click handler — re-attaching per render is fine
            // because innerHTML wipes the previous listeners with the nodes.
            els.lobbyPlayerChips.querySelectorAll('.player-chip-kick').forEach(function (btn) {
                btn.addEventListener('click', function (ev) {
                    ev.stopPropagation();
                    var name = btn.getAttribute('data-kick-name');
                    if (!name) return;
                    // #480: themed confirm modal instead of window.confirm().
                    openKickModal(name, btn);
                });
            });
        }
        applyTeamModeSetupNotes();
    }

    /**
     * Explain what teams do to the two settings, before Start (#804).
     *
     * The Hot Seat and the final wager are chosen on the setup screen; the
     * teams are formed by the guests in the lobby, i.e. afterwards. So a host
     * who ticked both had no way to learn from the host screen that the room
     * had since split into teams, nor what that does to the two toggles —
     * which for the whole of #668/#669 was "switches them off", and is now
     * "the team bids and bets as one". Either way the host should read it
     * before Start rather than infer it from what does or does not happen.
     *
     * The note lives on the setup rows because that is where the promise was
     * made, and the lobby's "Settings" button leads straight back to it.
     */
    function applyTeamModeSetupNotes() {
        var on = isTeamMode();
        ['hot-seat-team-note', 'wager-team-note'].forEach(function (id) {
            var node = document.getElementById(id);
            if (node) node.classList.toggle('hidden', !on);
        });
    }

    // ---- QR Code ----
    var _qrInstance = null;
    function generateQR(url) {
        var container = document.getElementById('qr-container');
        if (!container) return;
        container.innerHTML = '';
        // #620: the address in plain text next to the code, always — not only
        // in the branch below where the QR library itself is missing. The
        // failure this covers is a phone that cannot reach the address, and
        // the code renders perfectly in that case.
        var urlEl = document.getElementById('admin-join-url');
        // location.host, not a scheme-stripping regex — see the note in
        // dashboard.html's renderLobbyQr and the #540 guard.
        if (urlEl) urlEl.textContent = window.location.host + '/quizify/player';
        if (typeof QRCode !== 'undefined') {
            _qrInstance = new QRCode(container, {
                text: url, width: 180, height: 180,
                colorDark: '#0b0e1a', colorLight: '#ffffff',
                correctLevel: QRCode.CorrectLevel.M,
            });
        } else {
            container.innerHTML = '<div style="padding:20px;word-break:break-all;font-size:var(--fs-1);">' + url + '</div>';
        }
    }

    // ---- Admin Join Modal (Start Game flow) ----

    function openAdminJoinModal(mode) {
        // mode: 'start' — submit will send start_game + join the admin.
        //       'join'  — submit will ONLY register the admin as a player
        //                 (game stays in LOBBY). Used by the "Als Spieler
        //                 beitreten" button so admin can join without
        //                 starting the game.
        _adminModalMode = mode === 'join' ? 'join' : 'start';
        var isStart = _adminModalMode === 'start';
        var titleEl = document.getElementById('admin-join-modal-title');
        var subtitleEl = document.getElementById('admin-join-modal-subtitle');
        var btnLabelEl = document.getElementById('admin-join-btn-label');
        if (titleEl) titleEl.textContent = _t(isStart ? 'admin.joinModalTitleStart' : 'admin.joinModalTitleJoin');
        if (subtitleEl) subtitleEl.textContent = _t(isStart ? 'admin.joinModalSubtitleStart' : 'admin.joinModalSubtitleJoin');
        if (btnLabelEl) btnLabelEl.textContent = _t(isStart ? 'admin.joinModalBtnStart' : 'admin.joinModalBtnJoin');
        if (els.adminJoinModal) els.adminJoinModal.classList.remove('hidden');
        if (els.adminNameInput) {
            els.adminNameInput.value = '';
            setTimeout(function() { els.adminNameInput.focus(); }, 100);
        }
        if (els.adminJoinBtn) els.adminJoinBtn.disabled = true;
    }

    function closeAdminJoinModal() {
        if (els.adminJoinModal) els.adminJoinModal.classList.add('hidden');
    }

    // Active mode for the admin-join modal \u2014 set by openAdminJoinModal,
    // read by the submit handler so it knows whether to send start_game
    // or just register the admin as a player.
    var _adminModalMode = 'start';

    function _readName() {
        var name = els.adminNameInput ? els.adminNameInput.value.trim() : '';
        if (!name) {
            if (els.adminNameInput) {
                els.adminNameInput.style.border = '2px solid var(--color-error)';
                setTimeout(function() { els.adminNameInput.style.border = ''; }, 1500);
            }
            return null;
        }
        return name;
    }

    function _buildStartGamePayload() {
        var categoryPayload = selectedCategory === 'mixed'
            ? null
            : selectedCategory === 'multi'
                ? selectedCategories
                : selectedCategory;
        // Read the Lightning toggle live so a last-second flip is honoured even
        // if the change listener didn't fire (e.g. programmatic state).
        var lightningEl = document.getElementById('lightning-enabled-toggle');
        var lightningEnabled = lightningEl ? !!lightningEl.checked : selectedLightning;
        // Same live read for the Hot Seat auction (#616).
        var hotSeatEl = document.getElementById('hot-seat-enabled-toggle');
        var hotSeatEnabled = hotSeatEl ? !!hotSeatEl.checked : selectedHotSeat;
        // Same live read for power-ups and the final-round wager (#742).
        var powerupsEl = document.getElementById('powerups-enabled-toggle');
        var powerupsEnabled = powerupsEl ? !!powerupsEl.checked : selectedPowerups;
        var wagerEl = document.getElementById('wager-enabled-toggle');
        var wagerEnabled = wagerEl ? !!wagerEl.checked : selectedWager;
        // #1249: Off unless the toggle is on, whatever chip is lit.
        var autoAdvanceEl = document.getElementById('auto-advance-toggle');
        var autoAdvance = (autoAdvanceEl && !autoAdvanceEl.checked) ? 0 : selectedAutoAdvance;
        return {
            category: categoryPayload,
            difficulty: selectedDifficulty === 'mixed' ? null : selectedDifficulty,
            num_rounds: selectedRounds,
            language: selectedLanguage,
            timer_duration: selectedTimer,
            lightning_enabled: lightningEnabled,
            hot_seat_enabled: hotSeatEnabled,
            powerups_enabled: powerupsEnabled,
            wager_enabled: wagerEnabled,
            auto_advance: autoAdvance,
            // TTS narration toggles (#281), read live from the inputs.
            tts: _readTtsConfig(),
            // House Plays Along config (#494), read live from the inputs.
            house: _readHouseConfig(),
        };
    }

    function doStartGame() {
        // Mode "start" \u2014 admin enters name, server starts the game AND
        // registers them as a player. Used by the legacy "Mitspielen &
        // starten" CTA when admin wants one-tap join + start.
        var name = _readName();
        if (!name) return;

        if (els.adminJoinBtn) {
            els.adminJoinBtn.disabled = true;
            var btnLabelEl = document.getElementById('admin-join-btn-label');
            if (btnLabelEl) btnLabelEl.textContent = _t('admin.starting');
        }

        sessionStorage.setItem('quizify_admin_name', name);
        send('start_game', _buildStartGamePayload());

        // Safety timeout: if for any reason the server doesn't respond in
        // 3s, fall back to the old behavior so the user isn't stuck.
        setTimeout(function () {
            if (!_redirecting) {
                redirectToPlayer(name);
            }
        }, 3000);

        closeAdminJoinModal();
    }

    function doJoinAsPlayer() {
        // Mode "join" \u2014 register the admin as a player on the SAME
        // WebSocket the admin page already holds, then stay on the
        // admin lobby. The admin sees the QR + roster + Spiel-starten
        // button as the host; the redirect to /quizify/player only
        // happens once they press Spiel starten (handled by the
        // phase-change branch in handleGameState).
        //
        // Previous behavior redirected immediately, which surprised
        // hosts who wanted to keep monitoring the lobby (QR for
        // late-joiners) before tipping into gameplay.
        var name = _readName();
        if (!name) return;

        if (els.adminJoinBtn) {
            els.adminJoinBtn.disabled = true;
            var btnLabelEl = document.getElementById('admin-join-btn-label');
            if (btnLabelEl) btnLabelEl.textContent = _t('admin.starting');
        }

        // Mark that the admin claims this name as their player slot;
        // handleGameState reads this when the phase leaves LOBBY to
        // know it should redirect to /quizify/player so the admin can
        // actually answer questions.
        _adminJoinedAs = name;
        sessionStorage.setItem('quizify_admin_name', name);
        // #244: disable the trigger immediately so a fast second tap (before
        // the server's roster broadcast re-renders the lobby) can't open the
        // modal again and create a duplicate self-join.
        if (els.participateBtn) els.participateBtn.disabled = true;
        // #358: carry the admin session token so the server can authorise a
        // crown transfer from a stale (disconnected) admin slot — without it a
        // LAN client could seize the crown during a host reload.
        var _joinMsg = { name: name, is_admin: true };
        var _adminTok = QuizifyUtils.readAdminToken();
        if (_adminTok) _joinMsg.admin_token = _adminTok;
        send('join', _joinMsg);
        closeAdminJoinModal();
    }

    function doStartGameNoJoin() {
        // Admin clicks "Spiel starten" without joining as a player.
        // Server starts the game with whichever players are in the
        // lobby; admin stays on /quizify/admin as the pure TV host
        // view. No leaderboard entry for admin.
        send('start_game', _buildStartGamePayload());
    }

    function _submitAdminModal() {
        if (_adminModalMode === 'join') doJoinAsPlayer();
        else doStartGame();
    }

    function setupAdminJoinModal() {
        // Participate button — opens the modal in "join" mode (game
        // is in lobby, admin choosing to play along, no fresh start).
        on(els.participateBtn, 'click', function () {
            // #244: once the admin has self-joined as a player, re-tapping
            // must be a no-op — never open the modal again, otherwise the
            // host can create a duplicate/ghost player from one admin session.
            if (_adminJoinedAs) return;
            openAdminJoinModal('join');
        });
        on(els.adminCancelBtn, 'click', closeAdminJoinModal);

        var backdrop = els.adminJoinModal ? els.adminJoinModal.querySelector('.modal-backdrop') : null;
        if (backdrop) backdrop.addEventListener('click', closeAdminJoinModal);

        on(els.adminNameInput, 'input', function () {
            // Use the shared validator (utils.js) so the admin self-join
            // modal enforces the exact same name rule + limit as the player
            // join flow — no second hardcoded `length > 20` to drift.
            var result = window.QuizifyUtils.validateName(this.value);
            if (els.adminJoinBtn) els.adminJoinBtn.disabled = !result.valid;
            // Surface the (now localised) error in the dedicated slot —
            // only when the field is non-empty but invalid (i.e. too long);
            // an empty field just disables the button without nagging.
            var errEl = document.getElementById('admin-name-error');
            if (errEl) {
                if (!result.valid && this.value.trim()) {
                    errEl.textContent = result.error;
                    errEl.classList.remove('hidden');
                } else {
                    errEl.textContent = '';
                    errEl.classList.add('hidden');
                }
            }
        });

        on(els.adminNameInput, 'keydown', function (e) {
            if (e.key === 'Enter' && els.adminJoinBtn && !els.adminJoinBtn.disabled) {
                _submitAdminModal();
            }
        });

        on(els.adminJoinBtn, 'click', _submitAdminModal);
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
        // #335: resolve the World Cup pack for the active language from the
        // data-driven grid rather than a hardcoded slug map.
        var target = _worldCupChipForLang();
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
    // as "Open lobby": the server lobby and its players never went away, so
    // nothing is sent; the settings changed on setup reach the game with
    // Start in the lobby (start_game carries them).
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

    // #1326: the finale's main action. Not a reset: back_to_lobby keeps every
    // guest's seat and session and lands the room in the lobby, so there is
    // nothing to confirm. The full reset (#1183, with its sheet) stays in the
    // header.
    on(els.newGameBtn, 'click', function () {
        _debouncedSend(els.newGameBtn, 'back_to_lobby');
    });
    // "Change packs": the same round trip as the lobby's Settings button.
    on('lobby-next-game-change', 'click', function () {
        showView('setup');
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
