/**
 * Quizify Player - Lobby Module
 * Lobby rendering, player list, QR code, admin controls, "How to Play" section
 */

(function () {
    'use strict';

    var pu = window.QuizifyPlayerUtils;
    var state = pu.state;

    // A guest whose color the server has not sent yet: orbit chip and the
    // remove sheet (#1561) paint the same circle.
    var _GUEST_FALLBACK_COLOR = '#A89E89';

    // ============================================
    // Player List Rendering
    // ============================================

    // Variant B+D layout. Paints the hero (mega avatar + name + "DU BIST DRIN")
    // for this player, and the orbit chips for the OTHER players. The
    // count line reads "+ N weitere" or "Du wartest noch allein…". Pure
    // DOM writes — no state of its own; relies on state.playerName as
    // the source of truth for "who am I".
    function _renderHeroAndOrbits(players, data) {
        var hero = document.getElementById('pl-mega-avatar');
        var nameEl = document.getElementById('pl-mega-name');
        var alsoEl = document.getElementById('pl-also');
        var orbits = document.getElementById('player-list');
        var metaEl = document.getElementById('pl-meta');
        if (!orbits) return;  // legacy markup — nothing to paint

        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        var myName = state.playerName || '';
        var me = null;
        var others = [];
        for (var i = 0; i < players.length; i++) {
            var p = players[i];
            if (p && p.name === myName) me = p;
            else others.push(p);
        }

        // Hero — only meaningful once we know our color from the server.
        if (hero && nameEl) {
            var initial = (myName || '?').charAt(0).toUpperCase();
            var color = (me && me.color) || state.playerColor || 'var(--color-accent-primary)';
            hero.textContent = initial;
            hero.style.background = color;
            hero.style.boxShadow = '0 0 0 6px ' + _hexWithAlpha(color, 0.22);
            nameEl.textContent = myName || '…';
        }

        // Meta line under the hero: difficulty + round count if known.
        //
        // #809: built out of data-i18n spans, not one composed string. The
        // first game_state after `joined` runs the async setLanguage and then,
        // synchronously, repaints this line — so a textContent write froze it
        // in the bundle that was still loaded, and the later
        // initPageTranslations() sweep found no attribute to re-render. The
        // words each live in their own span with their own key; only the round
        // NUMBER is written as text, because a number is the same in every
        // language. Same shape as the renderAllTime fix below (#776).
        if (metaEl) {
            var bits = [];
            var diffIcons = { 'easy': '🌱', 'medium': '🎯', 'hard': '🔥' };
            var diff = data && (data.difficulty || data.game_difficulty);
            if (diff && diffIcons[diff]) {
                bits.push(diffIcons[diff] + ' ' + _i18nSpan('difficulties.' + diff, t));
            }
            var total = data && (data.total_rounds || data.num_rounds);
            if (total) {
                // #1177: one key with a plural; the count rides along as
                // params so the sweep re-renders it in a new language.
                bits.push(_i18nSpan('game.questionsCount', t, { count: Number(total) }));
            }
            metaEl.innerHTML = bits.length
                ? bits.join(' · ')
                : _i18nSpan('lobby.gameLobby', t);
        }

        // Companion line — #809, same cause, one string. This one takes a
        // {count}, so the params ride along as JSON the way #776 taught the
        // sweep to read them.
        if (alsoEl) {
            var alsoKey = 'lobby.aloneWaiting';
            var alsoParams = null;
            if (others.length > 0) {
                alsoKey = 'lobby.also';
                alsoParams = { count: others.length };
            }
            alsoEl.setAttribute('data-i18n', alsoKey);
            if (alsoParams) {
                alsoEl.setAttribute('data-i18n-params', JSON.stringify(alsoParams));
            } else {
                alsoEl.removeAttribute('data-i18n-params');
            }
            alsoEl.textContent = t(alsoKey, alsoParams);
        }

        // #1561: the host on a phone may remove a guest. Read off our own
        // roster entry, not state.isAdmin — updateAdminControls sets that
        // only after this paint. The crowned guest is never removable (the
        // server refuses it too), and our own circle is not in `others`.
        var amHost = !!(me && me.is_admin === true);
        var anyAway = false;

        // Orbit chips — one per OTHER player. Uses the same color the
        // server assigned so chips match what each player sees on their
        // own phone.
        orbits.innerHTML = others.map(function (p) {
            var initial = (p.name || '?').charAt(0).toUpperCase();
            var bg = p.color || _GUEST_FALLBACK_COLOR;
            var awayClass = p.connected === false ? ' is-away' : '';
            var hostClass = p.is_admin ? ' is-host' : '';
            var hostMark = p.is_admin ? '<span class="pl-orbit-host" aria-hidden="true">👑</span>' : '';
            var kickable = amHost && !p.is_admin;
            if (kickable && p.connected === false) anyAway = true;
            var kickAttrs = kickable
                ? ' role="button" tabindex="0" aria-haspopup="dialog"'
                : '';
            return '<div class="pl-orbit' + awayClass + hostClass
                + (kickable ? ' is-kickable' : '') + '" data-player="' + _escape(p.name) + '"'
                + kickAttrs + '>' +
                '<span class="pl-orbit-av" style="background:' + bg + '">' + _escape(initial) + '</span>' +
                '<span class="pl-orbit-nm">' + _escape(p.name || '') + '</span>' +
                hostMark +
            '</div>';
        }).join('');

        // #1561: the quiet hint, host only and only while a guest is away
        // (Markus' call on the design) — a full lobby of connected guests
        // has nothing to clean up, so it does not get a line about it.
        var kickHint = document.getElementById('pl-kick-hint');
        if (kickHint) kickHint.classList.toggle('hidden', !(amHost && anyAway));

        _syncKickSheet(players, amHost);
    }

    // ============================================
    // Remove a guest from the host's phone (#1561)
    // ============================================

    // The guest the open sheet is about, or null when it is closed.
    var _kickTarget = null;
    // A removal that was sent and is waiting for the roster to drop the name;
    // that roster is what says "Lena2 ist raus", not the tap.
    var _kickPending = null;
    var _kickPendingTimer = null;
    var _kickTrigger = null;
    var _kickKeyHandler = null;
    // The roster of the last paint, so a tap can find the guest's status.
    var _lastPlayers = [];

    function _findPlayer(players, name) {
        for (var i = 0; i < players.length; i++) {
            if (players[i] && players[i].name === name) return players[i];
        }
        return null;
    }

    // Paint the sheet's circle, name and connection line for one guest.
    function _paintKickSheet(p) {
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        var av = document.getElementById('kick-sheet-avatar');
        var nm = document.getElementById('kick-sheet-name');
        var st = document.getElementById('kick-sheet-status');
        var hint = document.getElementById('kick-sheet-rejoin');
        var name = p.name || '';
        if (av) {
            av.textContent = (name || '?').charAt(0).toUpperCase();
            av.style.background = p.color || _GUEST_FALLBACK_COLOR;
        }
        if (nm) nm.textContent = name;
        if (st) {
            var away = p.connected === false;
            var key = away ? 'lobby.away' : 'lobby.connected';
            st.setAttribute('data-i18n', key);
            st.textContent = t(key);
            st.classList.toggle('is-away', away);
        }
        if (hint) {
            var params = { name: name };
            hint.setAttribute('data-i18n', 'lobby.kickRejoinHint');
            hint.setAttribute('data-i18n-params', JSON.stringify(params));
            hint.textContent = t('lobby.kickRejoinHint', params);
        }
    }

    function openKickSheet(name, triggerEl) {
        var modal = document.getElementById('kick-sheet');
        if (!modal) return;
        var p = _findPlayer(_lastPlayers, name);
        if (!p || p.is_admin) return;
        _kickTarget = name;
        _kickTrigger = triggerEl || null;
        _paintKickSheet(p);
        modal.classList.remove('hidden');

        var confirmBtn = document.getElementById('kick-sheet-confirm-btn');
        var cancelBtn = document.getElementById('kick-sheet-cancel-btn');
        // Cancel takes the focus: a stray Enter must not remove anyone.
        setTimeout(function () { if (cancelBtn && cancelBtn.focus) cancelBtn.focus(); }, 0);

        if (_kickKeyHandler) document.removeEventListener('keydown', _kickKeyHandler, true);
        _kickKeyHandler = function (e) {
            if (e.key === 'Escape') {
                e.preventDefault();
                closeKickSheet();
                return;
            }
            if (e.key !== 'Tab' || !confirmBtn || !cancelBtn) return;
            var active = document.activeElement;
            if (e.shiftKey) {
                if (active === confirmBtn || !modal.contains(active)) {
                    e.preventDefault();
                    cancelBtn.focus();
                }
            } else if (active === cancelBtn || !modal.contains(active)) {
                e.preventDefault();
                confirmBtn.focus();
            }
        };
        document.addEventListener('keydown', _kickKeyHandler, true);
    }

    function closeKickSheet() {
        var modal = document.getElementById('kick-sheet');
        var wasOpen = _kickTarget !== null;
        _kickTarget = null;
        if (modal) modal.classList.add('hidden');
        if (_kickKeyHandler) {
            document.removeEventListener('keydown', _kickKeyHandler, true);
            _kickKeyHandler = null;
        }
        var trigger = _kickTrigger;
        _kickTrigger = null;
        if (wasOpen && trigger && trigger.focus && document.body
                && document.body.contains && document.body.contains(trigger)) {
            trigger.focus();
        }
    }

    // Every roster repaint: keep the open sheet honest, and say "ist raus"
    // once the removed guest has left the roster.
    function _syncKickSheet(players, amHost) {
        _lastPlayers = players || [];
        if (_kickTarget !== null) {
            var p = _findPlayer(players, _kickTarget);
            // Gone (left, or someone else removed them), crowned, or we lost
            // the crown: nothing left to confirm.
            if (!p || p.is_admin || !amHost) {
                _kickTrigger = null;
                closeKickSheet();
            } else {
                _paintKickSheet(p);
            }
        }
        if (_kickPending !== null && !_findPlayer(players, _kickPending)) {
            var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
            pu.showToast(t('lobby.kickDone', { name: _kickPending }));
            _kickPending = null;
        }
    }

    function setupKickSheet(sendFn) {
        var orbits = document.getElementById('player-list');
        if (orbits) {
            var openFrom = function (e) {
                var el = e.target && e.target.closest
                    ? e.target.closest('.pl-orbit.is-kickable')
                    : null;
                if (!el) return false;
                openKickSheet(el.getAttribute('data-player') || '', el);
                return true;
            };
            orbits.addEventListener('click', openFrom);
            orbits.addEventListener('keydown', function (e) {
                if (e.key !== 'Enter' && e.key !== ' ') return;
                if (openFrom(e)) e.preventDefault();
            });
        }

        var modal = document.getElementById('kick-sheet');
        var backdrop = modal ? modal.querySelector('.qz-modal-backdrop') : null;
        var cancelBtn = document.getElementById('kick-sheet-cancel-btn');
        var confirmBtn = document.getElementById('kick-sheet-confirm-btn');
        if (backdrop) backdrop.addEventListener('click', closeKickSheet);
        if (cancelBtn) cancelBtn.addEventListener('click', closeKickSheet);
        // The sheet IS the confirmation (design, variant B): it names the
        // guest and their connection, with Cancel beside the red button.
        if (confirmBtn) confirmBtn.addEventListener('click', function () {
            var name = _kickTarget;
            if (!name) return;
            if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
                var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
                pu.showToast(t('connection.reconnecting'), 2500);
                return;
            }
            _kickPending = name;
            // A refused removal (the game just started, the list was stale)
            // must not toast "ist raus" when that guest leaves later on.
            if (_kickPendingTimer) clearTimeout(_kickPendingTimer);
            _kickPendingTimer = setTimeout(function () { _kickPending = null; }, 5000);
            _kickTrigger = null;
            closeKickSheet();
            sendFn('kick_player', { player_name: name });
        });
    }

    /**
     * Render this player's own all-time standing (#371, variant A).
     *
     * Called from player-core on `joined` / `reconnected`. The payload is
     * per-player and arrives once — there is no roster path that could
     * refresh it mid-lobby, and none is wanted: the numbers only change
     * when a game ends.
     *
     * @param {Object|null} standing - {rank, total_players, wins, games_played}
     *                                 or null for a player with no history.
     */
    // #624: `elementId` lets the same line render on the end screen too. It
    // defaults to the lobby element, so every existing caller is unchanged.
    function renderAllTime(standing, elementId) {
        var el = document.getElementById(elementId || 'pl-alltime');
        if (!el) return;  // legacy markup
        if (!standing || !standing.total_players) {
            // First-timer, or analytics not wired: show nothing at all
            // rather than "1st of 1", which would be a hollow brag.
            el.textContent = '';
            el.removeAttribute('data-i18n');
            el.removeAttribute('data-i18n-params');
            el.classList.add('hidden');
            return;
        }
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        var key = _allTimeKey();
        var params = {
            rank: standing.rank,
            total: standing.total_players,
            wins: standing.wins || 0,
            games: standing.games_played || 0
        };
        // #776: this line is written on `joined`, which lands BEFORE the first
        // game_state frame — i.e. before the phone learns the game language.
        // Without a data-i18n attribute the later initPageTranslations() sweep
        // walks straight past it and the standing stays in the join-screen
        // language while everything around it switches. Same shape as #648;
        // the params ride along as JSON so the sweep can re-interpolate them.
        el.setAttribute('data-i18n', key);
        el.setAttribute('data-i18n-params', JSON.stringify(params));
        el.textContent = t(key, params);
        el.classList.remove('hidden');
    }

    /**
     * The all-time sentence (#776, #1177).
     *
     * One key since #1177: the bundle's plural rule picks "no win yet" for
     * zero wins ("0 wins" reads like a taunt on the screen you just joined),
     * and singular/plural for wins and games — it used to be five flat keys.
     */
    function _allTimeKey() {
        return 'lobby.allTime';
    }

    /**
     * One translated word, wrapped so the sweep can find it again (#809).
     *
     * initPageTranslations() re-renders every element carrying `data-i18n`, so
     * a line assembled from these spans survives a language change that lands
     * after it was painted — which a single textContent write does not.
     */
    function _i18nSpan(key, t, params) {
        var attr = params
            ? ' data-i18n-params="' + _escape(JSON.stringify(params)) + '"'
            : '';
        return '<span data-i18n="' + _escape(key) + '"' + attr + '>'
            + _escape(t(key, params)) + '</span>';
    }

    // Tiny helpers — keep scope tight.
    function _escape(s) {
        // #1429: the one shared escape (utils.js loads first).
        return pu.escapeHtml(s);
    }
    function _hexWithAlpha(hex, alpha) {
        // Accepts #RRGGBB or already-rgba/var() — fallback to original.
        if (typeof hex !== 'string' || !hex.startsWith('#') || hex.length !== 7) return hex;
        var r = parseInt(hex.slice(1, 3), 16);
        var g = parseInt(hex.slice(3, 5), 16);
        var b = parseInt(hex.slice(5, 7), 16);
        return 'rgba(' + r + ',' + g + ',' + b + ',' + alpha + ')';
    }

    /**
     * Render the full lobby view from game state
     * @param {Object} data - game_state message
     */
    function renderLobby(data) {
        var players = data.players || [];
        // Resolved here rather than off the `window.t` global the rest of this
        // function used, so the lobby renders the same way every other block
        // in this file does — and so it still renders when i18n has not
        // published that global yet.
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };

        // Player count badge
        var countBadgeEl = document.getElementById('player-count-badge');
        if (countBadgeEl) countBadgeEl.textContent = players.length;

        // Difficulty badge — was rendering as an empty pill because no
        // code wrote into it. Map server difficulty value to a localised
        // label via i18n + a small icon.
        //
        // #851: built out of a data-i18n span, not one composed string, for
        // the reason #776/#809 keep proving — a textContent write freezes the
        // word in whichever bundle happened to be loaded when the frame
        // arrived, and leaves the initPageTranslations sweep nothing to find.
        // The phone follows the room's language, so the badge in a German
        // lobby read the English "Medium". Only the icon is written as text:
        // an emoji is the same in every language.
        var diffBadgeEl = document.getElementById('lobby-difficulty-badge');
        if (diffBadgeEl) {
            var diffIcons = { 'easy': '🌱', 'medium': '🎯', 'hard': '🔥' };
            var diff = data.difficulty || data.game_difficulty || '';
            if (diff && diffIcons[diff]) {
                diffBadgeEl.innerHTML = diffIcons[diff] + ' '
                    + _i18nSpan('difficulties.' + diff, t);
                diffBadgeEl.classList.remove('hidden');
            } else {
                // No difficulty info yet — hide the empty pill instead of
                // rendering a hollow placeholder.
                diffBadgeEl.classList.add('hidden');
                diffBadgeEl.textContent = '';
            }
        }

        // Players summary count
        var playersSummaryEl = document.getElementById('players-summary');
        if (playersSummaryEl) playersSummaryEl.textContent = players.length;

        // Empty state
        var playersEmptyEl = document.getElementById('players-empty');
        if (playersEmptyEl) playersEmptyEl.classList.toggle('hidden', players.length > 0);

        // Variant B+D layout: paint the hero (mega avatar + name + tag),
        // then render OTHER players as orbit chips. Falls back gracefully
        // on legacy markup — if the hero nodes aren't present, the orbit
        // call still writes into #player-list as before.
        _renderHeroAndOrbits(players, data);

        // Admin controls
        updateAdminControls(players);

        // QR code / invite section
        if (data.join_url) {
            setupInviteSection(data.join_url);
        }
    }

    // ============================================
    // Player Joined / Left Handlers
    // ============================================

    function handlePlayerJoined(data) {
        var players = data.players || [];

        var countBadgeEl = document.getElementById('player-count-badge');
        if (countBadgeEl) countBadgeEl.textContent = players.length;

        var playersSummaryEl = document.getElementById('players-summary');
        if (playersSummaryEl) playersSummaryEl.textContent = players.length;

        var playersEmptyEl = document.getElementById('players-empty');
        if (playersEmptyEl) playersEmptyEl.classList.toggle('hidden', players.length > 0);

        _renderHeroAndOrbits(players, data);
        updateAdminControls(players);
    }

    function handlePlayerLeft(data) {
        var players = data.players || [];

        var countBadgeEl = document.getElementById('player-count-badge');
        if (countBadgeEl) countBadgeEl.textContent = players.length;

        var playersSummaryEl = document.getElementById('players-summary');
        if (playersSummaryEl) playersSummaryEl.textContent = players.length;

        var playersEmptyEl = document.getElementById('players-empty');
        if (playersEmptyEl) playersEmptyEl.classList.toggle('hidden', players.length > 0);

        _renderHeroAndOrbits(players, data);
        updateAdminControls(players);
    }

    // ============================================
    // Invite Section (QR + Dashboard Link)
    // ============================================

    var currentJoinUrl = null;

    function setupInviteSection(joinUrl) {
        if (!joinUrl) return;
        currentJoinUrl = joinUrl;

        // Render QR code
        pu.generateQR('player-qr-code', joinUrl);

        // Set dashboard link
        var dashLink = document.getElementById('player-dashboard-url');
        if (dashLink) {
            dashLink.href = window.location.origin + '/quizify/dashboard';
        }

        // Make QR clickable to open modal
        var qrContainer = document.getElementById('player-qr-code');
        if (qrContainer) {
            qrContainer.onclick = openQRModal;
            qrContainer.onkeydown = function (e) {
                if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    openQRModal();
                }
            };
        }
    }

    // ============================================
    // QR Modal
    // ============================================

    function openQRModal() {
        if (!currentJoinUrl) return;

        var modal = document.getElementById('qr-modal');
        var modalCode = document.getElementById('qr-modal-code');
        if (!modal || !modalCode) return;

        modalCode.innerHTML = '';
        if (typeof QRCode !== 'undefined') {
            new QRCode(modalCode, {
                text: currentJoinUrl,
                width: 256,
                height: 256,
                colorDark: '#000000',
                colorLight: '#ffffff',
                correctLevel: QRCode.CorrectLevel.M
            });
        }

        modal.classList.remove('hidden');
        document.body.style.overflow = 'hidden';

        var closeBtn = document.getElementById('qr-modal-close');
        if (closeBtn) closeBtn.focus();
    }

    function closeQRModal() {
        var modal = document.getElementById('qr-modal');
        if (modal) {
            modal.classList.add('hidden');
            document.body.style.overflow = '';
        }
    }

    function setupQRModal() {
        var modal = document.getElementById('qr-modal');
        var backdrop = modal ? modal.querySelector('.qr-modal-backdrop') : null;
        var closeBtn = document.getElementById('qr-modal-close');

        if (backdrop) backdrop.addEventListener('click', closeQRModal);
        if (closeBtn) closeBtn.addEventListener('click', closeQRModal);

        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && modal && !modal.classList.contains('hidden')) {
                closeQRModal();
            }
        });
    }

    // ============================================
    // Invite Modal (in-game sharing)
    // ============================================

    function openInviteModal() {
        if (!currentJoinUrl) return;

        var modal = document.getElementById('invite-modal');
        var modalCode = document.getElementById('invite-modal-code');
        var urlInput = document.getElementById('invite-modal-url');
        if (!modal || !modalCode) return;

        modalCode.innerHTML = '';
        if (typeof QRCode !== 'undefined') {
            new QRCode(modalCode, {
                text: currentJoinUrl,
                width: 256,
                height: 256,
                colorDark: '#000000',
                colorLight: '#ffffff',
                correctLevel: QRCode.CorrectLevel.M
            });
        }

        if (urlInput) urlInput.value = currentJoinUrl;

        modal.classList.remove('hidden');
        document.body.style.overflow = 'hidden';

        var closeBtn = document.getElementById('invite-modal-close');
        if (closeBtn) closeBtn.focus();
    }

    function closeInviteModal() {
        var modal = document.getElementById('invite-modal');
        if (modal) {
            modal.classList.add('hidden');
            document.body.style.overflow = '';
        }
    }

    function copyJoinUrl() {
        var urlInput = document.getElementById('invite-modal-url');
        var feedback = document.getElementById('invite-copy-feedback');
        if (!urlInput || !currentJoinUrl) return;

        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(currentJoinUrl).then(function () {
                showCopyFeedback(feedback);
            }).catch(function () {
                fallbackCopy(urlInput, feedback);
            });
        } else {
            fallbackCopy(urlInput, feedback);
        }
    }

    function fallbackCopy(urlInput, feedback) {
        urlInput.select();
        urlInput.setSelectionRange(0, 99999);
        try {
            document.execCommand('copy');
            showCopyFeedback(feedback);
        } catch (e) {
            console.warn('[Quizify] Copy failed:', e);
        }
    }

    function showCopyFeedback(feedback) {
        if (!feedback) return;
        feedback.classList.remove('hidden');
        setTimeout(function () { feedback.classList.add('hidden'); }, 2000);
    }

    function setupInviteModal() {
        var modal = document.getElementById('invite-modal');
        var backdrop = modal ? modal.querySelector('.invite-modal-backdrop') : null;
        var closeBtn = document.getElementById('invite-modal-close');
        var inviteBtn = document.getElementById('invite-players-btn');
        var copyBtn = document.getElementById('invite-copy-btn');

        if (backdrop) backdrop.addEventListener('click', closeInviteModal);
        if (closeBtn) closeBtn.addEventListener('click', closeInviteModal);
        if (inviteBtn) inviteBtn.addEventListener('click', openInviteModal);
        if (copyBtn) copyBtn.addEventListener('click', copyJoinUrl);

        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && modal && !modal.classList.contains('hidden')) {
                closeInviteModal();
            }
        });
    }

    // ============================================
    // Admin Controls
    // ============================================

    function updateAdminControls(players) {
        var adminControls = document.getElementById('admin-controls');
        var lobbyStatus = document.getElementById('lobby-status');
        if (!adminControls) return;

        var currentPlayer = null;
        if (players && Array.isArray(players)) {
            for (var i = 0; i < players.length; i++) {
                if (players[i].name === state.playerName) {
                    currentPlayer = players[i];
                    break;
                }
            }
        }

        // Only trust this roster's is_admin flag when our OWN entry is in it
        // (issue #257). A broadcast that transiently omits us must not clobber
        // state.isAdmin to false — otherwise the host loses admin controls on
        // any roster snapshot that races their own (re)join. When our entry is
        // absent we keep the prior state.isAdmin and hide the panel for now.
        var playerIsAdmin;
        if (currentPlayer) {
            playerIsAdmin = currentPlayer.is_admin === true;
            state.isAdmin = playerIsAdmin;
        } else {
            playerIsAdmin = false; // can't show controls without our entry
        }

        if (playerIsAdmin) {
            adminControls.classList.remove('hidden');
            if (lobbyStatus) lobbyStatus.classList.add('hidden');

            // Show start button when at least 1 player
            var startBtn = document.getElementById('start-game-btn');
            if (startBtn) {
                startBtn.disabled = players.length < 1;
            }
        } else {
            adminControls.classList.add('hidden');
            if (lobbyStatus) lobbyStatus.classList.remove('hidden');
        }
    }

    // The Start button's markup from before the click swapped it for
    // "Starting..." (#1445), so a refused start can put it back.
    var _startBtnHtml = null;

    // #1445: the server refused the host's command (ADMIN_REQUIRED); nothing is
    // starting, so give the button back instead of leaving it on "Starting...".
    function rearmStartButton() {
        var startBtn = document.getElementById('start-game-btn');
        if (!startBtn || _startBtnHtml === null) return;
        startBtn.innerHTML = _startBtnHtml;
        startBtn.disabled = false;
        _startBtnHtml = null;
    }

    function setupAdminControls(sendFn) {
        var startBtn = document.getElementById('start-game-btn');
        if (startBtn) {
            startBtn.addEventListener('click', function () {
                // #625: was a hardcoded "Starting...". `admin.starting` exists
                // in all three bundles. Local `t` per this file's convention.
                var t = (window.QuizifyI18n && window.QuizifyI18n.t)
                    || function (k) { return k; };
                // #621: this guard used to `return` in silence, so the host
                // tapping Start during a reconnect saw the button do nothing
                // at all — indistinguishable from a broken button.
                if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
                    var pu = window.QuizifyPlayerUtils;
                    if (pu && pu.showToast) {
                        pu.showToast(t('connection.reconnecting'), 2500);
                    }
                    return;
                }

                _startBtnHtml = startBtn.innerHTML;
                startBtn.disabled = true;
                startBtn.innerHTML = '<span class="btn-icon" aria-hidden="true">🎉</span><span>'
                    + t('admin.starting') + '</span>';

                sendFn('start_game', {});
            });
        }
    }

    // ============================================
    // Init (called by core)
    // ============================================

    function init(sendFn) {
        setupQRModal();
        setupInviteModal();
        setupAdminControls(sendFn);
        setupKickSheet(sendFn);
        pu.setupCollapsibles();
    }

    // ============================================
    // Export
    // ============================================

    window.QuizifyPlayerLobby = {
        init: init,
        renderLobby: renderLobby,
        renderAllTime: renderAllTime,
        handlePlayerJoined: handlePlayerJoined,
        handlePlayerLeft: handlePlayerLeft,
        setupInviteSection: setupInviteSection,
        updateAdminControls: updateAdminControls,
        rearmStartButton: rearmStartButton,
        closeInviteModal: closeInviteModal,
        closeKickSheet: closeKickSheet
    };

})();
