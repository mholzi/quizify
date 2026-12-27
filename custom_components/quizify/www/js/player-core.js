/**
 * Quizify Player - Core Module (Entry Point)
 * WebSocket connection, session management, state routing, reconnect logic
 */

(function () {
    'use strict';

    var pu = window.QuizifyPlayerUtils;
    var lobby = window.QuizifyPlayerLobby;
    var game = window.QuizifyPlayerGame;
    var reveal = window.QuizifyPlayerReveal;
    var end = window.QuizifyPlayerEnd;
    var lightning = window.QuizifyPlayerLightning;
    var hotSeat = window.QuizifyPlayerHotSeat;
    var team = window.QuizifyPlayerTeam;
    var state = pu.state;

    // ============================================
    // DOM Refs
    // ============================================

    var els = {
        nameInput: document.getElementById('name-input'),
        joinBtn: document.getElementById('join-btn')
    };

    // ============================================
    // Local State
    // ============================================

    var currentQuestion = null;
    var myPowerUp = null;

    // ============================================
    // Send Helper
    // ============================================

    // Returns whether the message actually went out (#621).
    //
    // The phone had the same silent drop as the admin page, and here it is
    // worse: a guest taps an answer while the socket is down, the tile lights
    // up, and the round closes without them. Nothing on screen ever said so.
    function send(type, payload) {
        var SUBMIT_TYPES = /^(submit_answer|submit_wager|hot_seat_bid|hot_seat_bet|hot_seat_answer|lightning_answer|use_powerup)$/;
        if (state.ws && state.ws.readyState === WebSocket.OPEN) {
            state.ws.send(JSON.stringify(Object.assign({ type: type }, payload || {})));
            // #1183: the messages that submit this phone's own move get the
            // Android haptic tick; a send that never left gets none.
            if (SUBMIT_TYPES.test(type) && pu.submitHaptic) pu.submitHaptic();
            return true;
        }
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        if (pu && pu.showToast) pu.showToast(t('connection.reconnecting'), 2500);
        if (window.console && console.warn) {
            console.warn('[quizify] command not sent, socket not open:', type);
        }
        return false;
    }

    // ============================================
    // Identity
    // ============================================

    // One spelling of "this phone is nobody any more" (#981).
    //
    // Dropping the name is not bookkeeping. `createWebSocket`'s onclose in
    // player-utils.js arms the reconnect ladder on `state.playerName`, and
    // connect()'s onOpen above then re-sends `join` under it — with
    // `is_admin: true` if this tab was the host's. So the four fields go
    // together or not at all: a path that clears the token but keeps the
    // name has not left the game, it has only forgotten how to prove who it
    // was, and the next socket close walks it back in.
    //
    // Before #981 this was hand-spelled at five call sites and one of them
    // (`reconnect_failed`) spelled it short.
    function forgetIdentity() {
        // #1589: no seat, no kick — a pending one ends here.
        if (typeof lobby !== 'undefined' && lobby && lobby.dropPendingKick) lobby.dropPendingKick();
        pu.clearSession();
        state.sessionToken = null;
        state.playerName = null;
        state.playerId = null;
        state.isAdmin = false;
        state.restoringSession = false;
    }

    // The in-memory half alone (#1193). A tab whose seat moved to another
    // tab must not clear the shared storage: the session there is the other
    // tab's now.
    function dropIdentity() {
        if (typeof lobby !== 'undefined' && lobby && lobby.dropPendingKick) lobby.dropPendingKick();
        state.sessionToken = null;
        state.playerName = null;
        state.playerId = null;
        state.isAdmin = false;
        state.restoringSession = false;
    }

    // ============================================
    // Connect WebSocket
    // ============================================

    var _wsOpenTimeout = null;

    function connect() {
        // #1193: a tab whose seat moved stays put until the guest picks a
        // button; the online/visibility handlers must not walk it back in.
        if (state.sessionMoved) return;
        // Guard against reconnecting on top of a live socket — a stray
        // connect() while state.ws is OPEN/CONNECTING would orphan the
        // existing socket and double up message handlers.
        if (state.ws && (state.ws.readyState === WebSocket.OPEN ||
                         state.ws.readyState === WebSocket.CONNECTING)) {
            return;
        }
        state.ws = pu.createWebSocket('/api/quizify/ws', {
            onOpen: function () {
                // Clear the connection timeout
                if (_wsOpenTimeout) { clearTimeout(_wsOpenTimeout); _wsOpenTimeout = null; }

                // Re-enable join button once WS is open. Compare via i18n
                // so a German player whose button reads "Erneut verbinden"
                // also gets flipped back to "Beitreten".
                if (els.joinBtn && !state.playerName) {
                    var tConn = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
                    var nameVal = els.nameInput ? els.nameInput.value.trim() : '';
                    els.joinBtn.disabled = nameVal.length === 0;
                    if (els.joinBtn.textContent === tConn('connection.retryConnection')) {
                        els.joinBtn.textContent = tConn('join.joinButton');
                    }
                }

                // Try session-based reconnect first — but skip for admin
                // self-join (?admin=true) to avoid a stale session token
                // from a prior game blocking the fresh join. The exception
                // is `?reconnect=1`, which the admin lobby sets when it
                // redirects after joining-as-player on the admin WS: the
                // token in sessionStorage was JUST written, so we trust it
                // and reconnect instead of doing a fresh join (which would
                // race against the still-open admin WS and fail with
                // "Name bereits vergeben").
                //
                // #1193: a tab that already holds a seat resumes THAT seat.
                // The stored session is shared by every tab of the browser,
                // and after a second tab joined it belongs to someone else.
                var mine = (state.sessionToken && state.playerName)
                    ? { token: state.sessionToken, name: state.playerName, game: null } : null;
                var session = mine || (state.ignoreStoredSession
                    ? { token: null, name: null, game: null } : pu.getSession());
                var params = new URLSearchParams(location.search);
                var isAdminSelfJoin = params.get('admin') === 'true';
                var forceReconnect = params.get('reconnect') === '1';
                var useReconnect = (!isAdminSelfJoin || forceReconnect) && session.token && session.name;
                // #1234: arm the reconnect ladder for this attempt, so a
                // socket lost before the answer retries with the same stored
                // token instead of leaving the guest on the join form. Set
                // per open: once storage is empty there is nothing to retry.
                state.restoringSession = !!useReconnect;
                if (useReconnect) {
                    var reconnectMsg = { session_token: session.token, name: session.name };
                    // #1193: a seat read from storage on a fresh page says
                    // which game it last sat in; if that game is over the
                    // server answers reconnect_stale and we ask first.
                    if (!mine && !forceReconnect && !state.staleConfirmed &&
                            typeof session.game === 'string') {
                        reconnectMsg.last_game_id = session.game;
                    }
                    send('reconnect', reconnectMsg);
                } else if (state.playerName) {
                    var joinMsg = { name: state.playerName };
                    // Admin self-join: send `is_admin: true` in the join
                    // message. Server trusts the flag (Beatify pattern).
                    // No more cryptographic token threading through join
                    // — the persisted admin token is only validated for
                    // the pure admin-dashboard WS connect, not for player
                    // joins. See DESIGN.md for the trust model.
                    if (isAdminSelfJoin) {
                        state.isAdmin = true;
                    }
                    if (state.isAdmin) {
                        joinMsg.is_admin = true;
                        // #358: attach the admin session token (if this tab
                        // holds one) so the server can authorise a crown
                        // transfer from a stale admin slot. Optional + fail-soft
                        // — a missing token just means no auto-crown, never a
                        // rejected join, so the DESIGN.md trust model stands.
                        var _at = QuizifyUtils.readAdminToken();
                        if (_at) joinMsg.admin_token = _at;
                    }
                    // #729: arm the answer timeout for this auto-join too —
                    // a refusal here (a stale name taken mid-game) has to
                    // reach the guest, not vanish into the reconnect loop.
                    beginJoinPending();
                    send('join', joinMsg);
                }
                // else: waiting for auto-join interval or user to click join
            },
            onMessage: handleMessage,
            onReconnect: connect,
            onClose: function () {
                state.ws = null;
            }
        });
    }

    // ============================================
    // Document title — reflects current phase so users with multiple
    // tabs open can tell which one is active. Was previously stuck on
    // "Quizify - Join Game" forever.
    // ============================================

    // Snapshot of the most-recent phase/msg so updatePageTitle can fire
    // again once i18n finishes loading. Without this, an admin-self-join
    // redirect that lands while game_state is already QUESTION_ACTIVE
    // would lose its title-update call (i18n.isReady() was still false
    // at that moment) and the tab title stuck on "Quizify — Beitreten"
    // for the entire round.
    var _lastTitlePhase = null;
    var _lastTitleMsg = null;

    // ============================================
    // Screen Wake Lock
    // Phones lock the screen mid-question if the player isn't tapping —
    // by the time they look up the next question is on. Hold a wake
    // lock during QUESTION_ACTIVE only (don't drain battery in lobby
    // or reveal). The lock auto-releases when the tab goes hidden;
    // we re-acquire on visibilitychange below.
    // ============================================
    var _wakeLock = window.QuizifyUtils.createWakeLock();

    function _acquireWakeLock() { return _wakeLock.acquire(); }
    function _releaseWakeLock() { _wakeLock.release(); }

    function updatePageTitle(phase, msg) {
        _lastTitlePhase = phase;
        _lastTitleMsg = msg;
        if (!window.QuizifyI18n || !window.QuizifyI18n.isReady()) return;
        var t = window.QuizifyI18n.t;
        var title;
        switch (phase) {
            case 'LOBBY':
                title = state.playerName ? t('page.titleLobby') : t('page.titleJoin');
                break;
            case 'WAGER_ACTIVE':
                // #656: without this the betting window fell to the default
                // and the tab said "Join" mid-game.
                title = t('page.titleWager');
                break;
            case 'QUESTION_ACTIVE':
            case 'PLAYING':
                title = t('page.titleQuestion', { current: (msg && msg.round) || 1 });
                break;
            case 'ANSWER_REVEAL':
            case 'REVEAL':
                title = t('page.titleReveal');
                break;
            case 'FINALE':
            case 'END':
                title = t('page.titleFinale');
                break;
            default:
                title = t('page.titleJoin');
        }
        if (title && title !== document.title) document.title = title;
    }

    // Re-fire any pending title update once i18n has finished loading.
    function _flushPendingTitle() {
        if (_lastTitlePhase) updatePageTitle(_lastTitlePhase, _lastTitleMsg);
    }

    // ============================================
    // Message Router
    // ============================================

    function handleMessage(msg) {
        // #1193: the seat went to another tab. Nothing that still arrives
        // here is for this tab.
        if (state.sessionMoved) return;
        switch (msg.type || msg.event) {
            case 'session_moved':
                handleSessionMoved();
                break;

            case 'reconnect_stale':
                // #1193: the stored seat is from a game that is over. A
                // shared phone handed to the next guest must not walk them
                // in under the last guest's name.
                // #1234: the guest decides now; no automatic retry.
                state.restoringSession = false;
                showSessionChoice('stale', (pu.getSession() || {}).name || '');
                break;

            case 'game_state':
                handleGameState(msg);
                break;

            case 'game_reset':
                // Admin wiped the whole session (issue #207). Drop our
                // identity + session token so the now-stale token can't
                // resurrect us, and return to the join screen explicitly.
                // The server also closes our socket right after this, but
                // handling the broadcast directly makes the return to the
                // join screen deterministic instead of relying on the
                // close + reconnect_failed race.
                endJoinPending();
                // #1018: read the name before it is forgotten, so the form
                // can hand it back.
                var resetName = lastPlayerName();
                forgetIdentity();
                // Clear rank-delta memos (issue #257) so the next game's
                // first leaderboard/reveal doesn't show phantom ▲/▼ deltas
                // computed against the wiped game's standings.
                if (game && game.resetRankMemo) game.resetRankMemo();
                if (reveal && reveal.resetRankMemo) reveal.resetRankMemo();
                // #322: kill any in-flight freeze countdown so its interval
                // doesn't leak past a full session wipe.
                if (game && game.stopFrozenOverlay) game.stopFrozenOverlay();
                // #838: the join screen is not a game screen. Everything the
                // game hung outside the view stack goes with the game.
                clearGameChrome();
                returnToJoin('join.resetHint', resetName);
                break;

            case 'kicked':
                // #750: the host removed us from the lobby. The server sends
                // this and then closes the socket, so the ONLY difference
                // between being removed and losing wifi is this message —
                // without handling it the phone just went quiet.
                //
                // Clearing playerName first also disarms the reconnect ladder
                // in createWebSocket's onclose (it only retries while a name
                // is set), so we don't spend five backoff rounds climbing
                // back into a lobby we were just thrown out of.
                forgetIdentity();
                if (game && game.stopFrozenOverlay) game.stopFrozenOverlay();
                if (pu.hideReconnectingOverlay) pu.hideReconnectingOverlay();
                // No retry affordance on the dot: the socket is not what
                // failed, and re-opening it would re-join a lobby we were
                // just removed from (#983).
                pu.updateConnectionIndicator('disconnected', { noRetry: true });
                // #838: same leftovers, same screen furniture — the reaction
                // bar and the last toast are fixed to the page, not to the
                // view we are leaving.
                clearGameChrome();
                pu.showView('kicked-view');
                break;

            case 'joined':
            case 'reconnected':
                endJoinPending();
                hideJoinHint();
                state.restoringSession = false;
                state.playerName = msg.player_id || state.playerName;
                state.playerId = msg.player_id;
                if (msg.session_token) {
                    state.sessionToken = msg.session_token;
                    pu.saveSession(msg.session_token, state.playerName);
                }
                // #1445: the server's word is the truth. ?admin=true only asks
                // for the crown; a denied claim (no valid admin token) must
                // drop the host controls instead of leaving them on the page.
                state.isAdmin = !!msg.is_admin;
                // #1193: seated; from here on the tab's own token leads.
                state.ignoreStoredSession = false;
                state.staleConfirmed = false;
                // #1183: from here on back is caught (see handleBack).
                armBackGuard();
                // #1150: the host had taken them out, and coming back undid it.
                if (typeof msg.welcome_back_score === 'number') {
                    pu.showToast(t('game.welcomeBackScore', {
                        name: state.playerName,
                        score: msg.welcome_back_score
                    }), 4000);
                }
                // #288: restore the assigned power-up on (re)join. The server
                // sends the current power-up in `msg.powerup`; without this a
                // reconnecting player whose power-up was assigned earlier never
                // sees the button (it was wiped at the previous reveal).
                if (msg.powerup !== undefined) {
                    myPowerUp = msg.powerup;
                    if (game && game.renderPowerUp) game.renderPowerUp(myPowerUp);
                }
                // #371 variant A: own all-time standing, sent once on
                // join/reconnect. `undefined` (older server) leaves whatever
                // is on screen; `null` (first-timer) clears the line.
                if (msg.all_time !== undefined && lobby && lobby.renderAllTime) {
                    lobby.renderAllTime(msg.all_time);
                }
                if (msg.color) {
                    state.playerColor = msg.color;
                    // Apply as CSS custom property on root for global use
                    document.documentElement.style.setProperty('--my-player-color', msg.color);
                }
                // No get_state needed: the server already pushes a per-player
                // PROJECTED game_state snapshot immediately after joined /
                // reconnected (own shuffled answer order, own timer, flat
                // reveal — #253). A redundant get_state would just re-deliver
                // the same projected snapshot (#286). The handleGameState case
                // below switches us to the correct view from that push.
                break;

            case 'reconnect_failed':
                // The stored session token no longer maps to a joinable game
                // (game ended/reset, or token expired). Drop the identity
                // and route back to the join screen — without this the client
                // is left with every view hidden → blank screen (issue #227,
                // same family as #207/#221). Mirror the deterministic return
                // used by game_reset above.
                //
                // #981: this case used to clear the token alone, which left
                // the name behind — and the name is what arms the reconnect
                // ladder. A guest whose token had expired was therefore sent
                // to the join screen and, on the next socket close, silently
                // re-joined under the old name (as the host, if this tab was
                // the host's). The server has just said this identity is not
                // joinable; retrying it is the one thing not to do.
                //
                // #1182: the server says why. A phone that slept through a
                // reset (display off, the normal case) never saw game_reset
                // and read "we could not bring you back", as if its own phone
                // were at fault; after an HA restart nobody said the game was
                // gone. Expired and removed keep the general hint.
                var failedName = lastPlayerName();
                forgetIdentity();
                var failedHint = msg.reason === 'reset' ? 'join.resetHint'
                    : msg.reason === 'restart' ? 'states.restartPhone'
                    : 'join.reconnectFailedHint';
                returnToJoin(failedHint, failedName);
                break;

            case 'host_presence':
                // #842: the frame that exists so this phone does not have to
                // guess. An admin-only host arriving or leaving produces
                // nothing else — no roster row, no pause, no phase change —
                // and guessing from the roster is what armed the escape hatch
                // under a host who was sitting right there (#834).
                _rememberHostFlag(msg);
                refreshStageReset();
                break;

            case 'player_joined':
                lobby.handlePlayerJoined(msg);
                _rememberRoster(msg);
                refreshStageReset();
                break;

            case 'player_left':
                lobby.handlePlayerLeft(msg);
                // #803: this is the frame that says the host's phone just
                // died. Nothing else follows it while the room waits on a
                // results screen — no game_state, no tick — so re-deciding
                // the escape hatch here is what catches a host who drops
                // DURING a waiting stage rather than before it.
                _rememberRoster(msg);
                refreshStageReset();
                break;

            // Teams (#365). `teams_update` is the room's view and arrives on
            // every formation change; `team_joined` / `team_left` are the
            // confirmations to the player who acted.
            case 'teams_update':
                if (team) team.handleTeamsUpdate(msg);
                break;

            case 'team_joined':
                if (team) team.handleTeamJoined(msg);
                break;

            case 'team_left':
                if (team) team.handleTeamLeft(msg);
                break;

            case 'team_answer':
                if (team) team.handleTeamAnswer(msg);
                break;

            case 'wager_window':
                // #656: the final round's betting window. Arrives BEFORE the
                // question — that is the whole fix — so there is no flourish
                // to play here; the 3·2·1 still runs on question_started.
                handleWagerWindow(msg);
                break;

            case 'question_started':
                // On the final round, play a brief dramatic flourish + 3·2·1
                // countdown on the big screen BEFORE revealing the question.
                // Pure tension/UX — works regardless of finale type. If timing
                // data is missing or anything goes wrong, we reveal instantly.
                // #941: the server's clock starts when it sends this frame,
                // not when the flourish ends 2.5 s later. Stamped here so the
                // countdown and the server's timer_tick agree on the digit.
                var questionReceivedAt = Date.now();
                if (isFinalRound(msg)) {
                    playFinaleCountdown(function () {
                        handleQuestionStarted(msg, questionReceivedAt);
                    });
                } else {
                    handleQuestionStarted(msg, questionReceivedAt);
                }
                break;

            case 'timer_tick':
                game.updateTimer(msg.remaining);
                break;

            // #619: who the room is still waiting for. renderSubmissionTracker
            // has existed since the tracker markup landed; its only caller was
            // a view updater nothing ever invoked, so the row stayed empty for
            // every game ever played. That updater went with #894; the
            // `answer_progress` case below is the tracker's only caller now.
            // #624: the season standing, sent once the finished game has
            // actually been written to analytics — which happens after the
            // finale, not with it.
            case 'all_time_update':
                if (msg.all_time !== undefined && lobby && lobby.renderAllTime) {
                    lobby.renderAllTime(msg.all_time, 'end-alltime');
                }
                break;

            case 'answer_progress':
                game.renderSubmissionTracker(msg.players);
                break;

            case 'answer_result':
                game.handleAnswerResult(msg);
                // #1185: no streak toast here. This frame lands while the
                // question is still live, and "3 in a row" on a raised phone
                // told the room the answer was right. The reveal card shows
                // the streak, at the reveal.
                break;

            case 'auto_advance':
                // #1560: the host's void sheet holds the countdown, and
                // closing it starts it over. #1558: or the host's Hold
                // stopped it for this reveal (``held``).
                reveal.syncAutoAdvance(msg.auto_advance || null, !!msg.held);
                break;

            case 'round_summary':
                handleRoundSummary(msg);
                // #1249: the server's countdown to the next question.
                // #1558: a held reveal sent again (after a void) stays held.
                reveal.syncAutoAdvance(msg.auto_advance || null, !!msg.auto_advance_held);
                // #736: the reveal is the one stretch of the round with an idle
                // network, and the server has told us which picture comes next.
                // Warm it here so `question_started` finds it in cache instead
                // of starting a 21-client burst with the countdown running.
                if (msg.next_image_url && window.QuizifyPlayerGame
                    && QuizifyPlayerGame.preloadNextImage) {
                    QuizifyPlayerGame.preloadNextImage(msg.next_image_url);
                }
                break;

            case 'finale':
                handleFinale(msg);
                break;

            case 'powerup_assigned':
                // #288: render immediately. powerup_assigned arrives AFTER
                // question_started, so handleQuestionStarted's renderPowerUp
                // ran while myPowerUp was still null — only the final round
                // (its flourish delays the render) ever showed the button.
                // Set + render here so the button appears in every round.
                myPowerUp = msg.powerup_type;
                game.renderPowerUp(myPowerUp);
                break;

            case 'powerup_applied':
                handlePowerUpApplied(msg);
                break;

            // #1150: reaches this phone only if it is the host playing along.
            case 'scoring_status':
                reveal.updateScoringStatus(msg);
                break;

            // (Removed dead 'rematch_started' case: the server's
            // _handle_play_again broadcasts a 'game_state' message, never
            // 'rematch_started', so this branch was unreachable. The rematch
            // flow is driven entirely by the game_state phase transition.)

            case 'reactions':
                // #896: one frame per 150 ms flush window carrying every
                // distinct (player, emoji) of that window.
                (msg.reactions || []).forEach(function (r) {
                    showFloatingReaction(r.emoji, r.player_name);
                });
                break;

            case 'reaction_bonus':
                // Server awarded +1 to one or more correct answerers
                // (gameplay idea #11). If I'm one of the recipients,
                // flash a "+1 from X 🎉" toast. Either way the
                // leaderboard payload updates scores.
                handleReactionBonus(msg);
                break;

            case 'wager_accepted':
                // Server confirmed our final-round wager. Nothing to
                // do — the local UI already collapsed the panel on
                // submit. Useful as a hook for analytics later.
                break;

            // ---- Hot Seat auction (issue #616) ----
            case 'hot_seat_auction_you':
                if (hotSeat) hotSeat.handleAuctionYou(msg);
                break;

            case 'hot_seat_bid_count':
                if (hotSeat) hotSeat.handleBidCount(msg);
                break;

            case 'hot_seat_bid_accepted':
            case 'hot_seat_bet_accepted':
            case 'hot_seat_answer_accepted':
                // Server confirmed. The panel already locked itself on tap —
                // this is the acknowledgement, not the state change.
                break;

            case 'hot_seat_awarded':
                if (hotSeat) hotSeat.handleAwarded(msg);
                break;

            case 'hot_seat_no_bids':
                if (hotSeat) hotSeat.handleNoBids();
                break;

            case 'hot_seat_question':
                // #852: a question starting empties the timer's polite region,
                // and this is the one question that never goes through
                // startCountdown — the chair's clock arrives as
                // `hot_seat_tick`. Without this the auction's last sentence
                // ("10 seconds left") is still standing when the seat question
                // opens with a full clock. Cleared here rather than inside the
                // Hot Seat module because it is the timer's region, and every
                // other question clears it from the same layer.
                if (game && game.clearTimeAnnouncement) game.clearTimeAnnouncement();
                if (hotSeat) hotSeat.handleQuestion(msg);
                break;

            case 'hot_seat_tick':
                if (hotSeat) hotSeat.handleTick(msg);
                break;

            case 'hot_seat_result':
                if (hotSeat) hotSeat.handleResult(msg);
                // #1577: the bar still carried the chair question's Reveal.
                setSettledHotSeatHostBar();
                // #803: the settlement leaves the room on HOT_SEAT_REVEAL,
                // which only a host tap leaves. If the host was the seat
                // holder and their phone died, the clock settles the stake
                // (#653) and stops here — with no way out for anyone. The
                // hatch is armed by STAGE_ENTERED_BY, not from here (#858).
                break;

            // ---- Lightning Round (issue #42) ----
            case 'lightning_splash':
                if (lightning) lightning.handleLightningSplash(msg);
                // #1558: the intro starts by itself; no clock to pause yet.
                setLightningHostBar(false);
                break;

            case 'lightning_question':
                if (lightning) lightning.handleLightningQuestion(msg);
                setLightningHostBar(true);
                break;
            case 'lightning_tick':
                if (lightning) lightning.handleLightningTick(msg);
                break;
            case 'lightning_answer_result':
                if (lightning) lightning.handleLightningAnswerResult(msg);
                break;
            case 'lightning_team_answer':
                // The team's standing lightning answer (#552) — same idea as
                // `team_answer` in a normal round.
                if (lightning) lightning.handleLightningTeamAnswer(msg);
                break;
            case 'lightning_recap':
                if (lightning) lightning.handleLightningRecap(msg);
                setLightningHostBar(false);
                // #803: the recap waits for the host's "Continue game" and
                // nothing else. Same dead-end as the reveal, same hatch —
                // armed by STAGE_ENTERED_BY, not from here (#858).
                break;

            case 'guess_accepted':
                // #275/#750: an estimate round has no per-answer
                // answer_result, so this ack is the only word the server ever
                // says about the guess. The slider greys out on tap to stop a
                // double submit, but the "Submitted!" tick waits for this —
                // otherwise a rejected guess left a confirmed-looking screen
                // over a round the player was never in.
                if (game && game.confirmGuess) game.confirmGuess();
                break;

            case 'error':
                handleError(msg);
                break;
        }

        // #858: the live half of the same decision the snapshot makes one
        // line below `_rememberRoster` in handleGameState. Deliberately here
        // rather than inside three `case` blocks — the bug this closes was a
        // fourth case that nobody wrote.
        enterStageFor(msg);
        // #1249: whatever took the reveal down takes its countdown with it.
        reveal.stopAutoAdvanceUnlessRevealing();
        // #864: and its counterpart. Same reason for living here rather than
        // in a `case`: the teardown that was forgotten was the one nobody
        // thought to write.
        clearStalePanels(msg);
    }

    function handleReactionBonus(msg) {
        var to = msg.to_players || [];
        var from = msg.from_player || '';
        if (state.playerName && to.indexOf(state.playerName) !== -1 && from) {
            var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
            var toast = document.createElement('div');
            toast.className = 'reaction-bonus-toast';
            var rbIcon = pu.feedbackIconHtml ? pu.feedbackIconHtml('party', 'coral') : '';
            if (rbIcon) {
                toast.classList.add('toast--with-icon');
                toast.innerHTML = rbIcon + '<span class="toast-text">' + pu.escapeHtml(t('wager.bonusFromReaction', { from: from })) + '</span>';
            } else {
                toast.textContent = t('wager.bonusFromReaction', { from: from });
            }
            document.body.appendChild(toast);
            setTimeout(function () { toast.remove(); }, 1600);
        }
        // If the server included an updated leaderboard, refresh it.
        if (msg.leaderboard && game && game.updateLeaderboard) {
            game.updateLeaderboard({ leaderboard: msg.leaderboard }, 'reveal-leaderboard-list');
        }
    }

    // ============================================
    // Game State Handler
    // ============================================

    function handleGameState(msg) {
        pu.setPhase(msg.phase);

        // #1193: remember which game this seat is in, so a reload knows
        // whether it is coming back to the same one.
        if (state.playerId && msg.game_id !== undefined && pu.saveSessionGame) {
            pu.saveSessionGame(msg.game_id);
        }

        // Teams ride along on every snapshot (#365), so a phone that
        // reconnects mid-game gets its team indicator back instead of
        // believing it is playing alone.
        if (team && msg.teams) team.handleTeamsUpdate(msg);

        // Keep the in-game leaderboard panel current from ANY game_state that
        // carries a leaderboard (the round-start refresh and the ANSWER_REVEAL
        // broadcast both do). Without this the panel was never fed during a
        // live question — only the reveal's own `reveal-leaderboard-list` was —
        // so #leaderboard-list/#leaderboard-summary sat at "--" mid-round (#235).
        if (msg.leaderboard && game && game.updateLeaderboard) {
            game.updateLeaderboard({ leaderboard: msg.leaderboard }, 'leaderboard-list');
        }

        // Wake lock: only hold during active question. Cheap battery,
        // doesn't fight the OS on lobby/reveal/finale screens where
        // a sleeping screen costs nothing.
        if (msg.phase === 'QUESTION_ACTIVE' || msg.phase === 'PLAYING') {
            _acquireWakeLock();
        } else {
            _releaseWakeLock();
            // Drop any in-flight finale flourish when leaving an active round
            // (pause / reveal / reset / reconnect into a non-question phase).
            _clearFinaleCountdown();
        }

        // Sync UI language with the server-side game language so a German game
        // shows German labels even if the player's browser is English — unless
        // this player picked a language themselves (#492). See
        // _syncServerLanguage; it returns false when it did not take over, in
        // which case the title still needs updating here.
        if (!_syncServerLanguage(msg)) {
            updatePageTitle(msg.phase, msg);
        }

        if (msg.players) lobby.handlePlayerJoined(msg);

        // #299/#803: the host-gone reset escape hatch. A snapshot always
        // carries the roster, so this is the authoritative reading; leaving a
        // waiting stage drops the hatch (e.g. the host came back and resumed),
        // and entering one re-arms it if the host is still missing.
        if (msg.phase !== 'PAUSED') disarmResetAffordance('paused-reset-btn');
        // #842: a snapshot is what a phone gets on join, on reconnect and on
        // get_state, so it is where one that was not listening when the host
        // arrived or left catches up.
        _rememberHostFlag(msg);
        _rememberRoster(msg);
        setResetStage(STAGE_RESET_AFFORDANCES[msg.phase] ? msg.phase : null);
        // #864: and the panels the phase no longer owns. #1558: a pause keeps
        // the panels of the phase it stopped in (the Hot Seat's bid, say);
        // the resume snapshot brings that phase straight back.
        clearStalePanelsForPhase(
            (msg.phase === 'PAUSED' && msg.pause_where && msg.pause_where.phase) || msg.phase
        );
        switch (msg.phase) {
            case 'LOBBY':
                // #1032: a lobby has no answered row yet. The next game's
                // entrants arrive with its first answer_progress; until then
                // the last game's roster must not be repainted.
                if (game && game.resetSubmissionRoster) game.resetSubmissionRoster();
                if (!state.playerName) {
                    pu.showView('join-view');
                } else {
                    pu.showView('lobby-view');
                    lobby.renderLobby(msg);
                }
                break;

            case 'WAGER_ACTIVE':
                // #656: reconnect (or first snapshot) landing in the betting
                // window. The snapshot carries category and the room's
                // remaining seconds — never the question text, so a phone that
                // drops mid-window cannot come back knowing what it is
                // betting on. #876: the bank and this phone's own standing bet
                // ride along too, so the window comes back as the player left
                // it rather than as a fresh slider over a bank of zero.
                if (msg.wager) {
                    handleWagerWindow(wagerWindowFromSnapshot(msg));
                } else {
                    pu.showView('game-view');
                }
                break;

            case 'QUESTION_ACTIVE':
            case 'PLAYING':
                if (msg.question) {
                    // #875: read before handleQuestionStarted, which replaces
                    // currentQuestion and resets the submission state. On a
                    // snapshot for the round we are already in, this phone is
                    // the only place the answer it picked still exists — the
                    // server tells us THAT we answered, never WHICH one.
                    var priorRound = currentQuestion && currentQuestion.round_num;
                    var priorIndex = game.getLastSubmittedIndex();

                    handleQuestionStarted(questionStartedFromSnapshot(msg));

                    // #875: the standing team answer is a one-shot frame, so
                    // handleQuestionStarted's resetRound above would leave the
                    // whole team looking at an unanswered question after any
                    // pause/resume. Repaint it from the snapshot instead.
                    if (team && msg.team_answer) {
                        team.handleTeamAnswer(msg.team_answer);
                    }

                    // #870: the roster row, which only ever arrived on a live
                    // `answer_progress` frame. A phone that reloads mid-
                    // question misses those for good — the next one is not
                    // sent until somebody else answers, and if everyone
                    // already has, none is — so it played the rest of the
                    // question with no way to tell whether the room was
                    // waiting for it. The snapshot has carried name, colour,
                    // connected and submitted for every player all along.
                    game.renderSubmissionTracker(msg.players || []);

                    // #14: if we're reconnecting mid-round and server thinks
                    // we've already submitted, lock the UI accordingly so we
                    // don't get ERR_ALREADY_SUBMITTED toasts on re-tap.
                    if (msg.leaderboard && state.playerName) {
                        var me = msg.leaderboard.find(function (p) {
                            return p && p.name === state.playerName;
                        });
                        if (me && me.submitted) {
                            // #875 (solo half): hand the index back so the
                            // lock re-marks the answer instead of only greying
                            // the row out — a resumed phone that shows three
                            // dead buttons and no pick reads as a bug. Only
                            // for the round it was picked in; a snapshot from
                            // a later round knows nothing about this pick.
                            var sameRound = (priorRound !== null &&
                                priorRound !== undefined &&
                                priorRound === msg.round);
                            game.lockSubmitted(sameRound ? priorIndex : -1);
                        }
                    }
                } else {
                    pu.showView('game-view');
                }
                break;

            case 'ANSWER_REVEAL':
            case 'REVEAL':
                game.stopCountdown();  // #1174: as handleRoundSummary does
                pu.showView('reveal-view');
                reveal.updateRevealView(msg);
                // #1249: a phone that (re)joins mid-pause. Only a full
                // snapshot carries the key; a leaderboard refresh does not.
                if ('auto_advance' in msg) {
                    reveal.syncAutoAdvance(msg.auto_advance || null, !!msg.auto_advance_held);
                }
                // The hatch itself is armed by setResetStage above, which
                // reads this same phase off the snapshot.
                disarmResetAffordance('paused-reset-btn');
                break;

            case 'FINALE':
            case 'END':
                handleFinale(msg);
                break;

            case 'LIGHTNING':
                // Reconnect / fresh snapshot landing into a live lightning
                // round. Server pushes per-question lightning_question events
                // for the live flow; this just gets us onto the right view
                // with the current question if present.
                if (lightning && msg.lightning && msg.lightning.splash_pending) {
                    // Round armed but the intro splash (#201) is still up.
                    lightning.handleLightningSplash({
                        num_questions: msg.lightning.num_questions,
                        seconds_per_question: msg.lightning.seconds_per_question
                    });
                    setLightningHostBar(false);
                } else if (lightning && msg.lightning) {
                    // #1558: End and Pause, as on a normal question.
                    setLightningHostBar(true);
                    var lq = msg.lightning.question;
                    lightning.handleLightningQuestion({
                        question_text: lq ? lq.text : '',
                        answers: lq ? lq.answers : [],
                        index: msg.lightning.index,
                        num_questions: msg.lightning.num_questions,
                        seconds: msg.lightning.time_remaining,
                        category: lq ? lq.category : '',
                        image_url: lq ? lq.image_url : '',
                        // #895b: a reload during a lightning question used to
                        // come back with three live buttons for a question
                        // this phone had already answered. The server refuses
                        // the second tap without a word, so the screen said
                        // "you may answer" and the room said otherwise.
                        you_answered: !!msg.lightning.you_answered,
                        you_answer_index: msg.lightning.you_answer_index
                    });
                } else {
                    pu.showView('lightning-view');
                }
                break;

            case 'LIGHTNING_RECAP':
                if (lightning) lightning.handleLightningRecap({ recap: msg.lightning_recap });
                setLightningHostBar(false);
                break;

            case 'HOT_SEAT_AUCTION':
            case 'HOT_SEAT':
            case 'HOT_SEAT_REVEAL':
                // #664: the detour is driven by one-shot events, so a reload
                // used to fall through to the default case and land on the
                // lobby with the auction still running. For the seat holder
                // that was expensive: an unanswered question forfeits the
                // stake (#653), and they could not answer what they could not
                // see.
                pu.showView('game-view');
                // #859: the snapshot is handed over whole — the settled chair's
                // post-settlement leaderboard lives at the top level of it, not
                // inside the hot_seat block.
                if (hotSeat && msg.hot_seat) hotSeat.restoreFromSnapshot(msg.hot_seat, msg);
                // #697: the detour is entered from ANSWER_REVEAL, which hides
                // the control bar, and nothing here brought it back. A host
                // who plays along — the default, since the admin tab redirects
                // to this page on start — had no Next, no Skip and no End for
                // the rest of the game: HOT_SEAT_REVEAL is left only by an
                // explicit next_round. End and Skip stay. Pause too while the
                // auction or the chair's question runs (#1558); the settlement
                // has no clock.
                var adminBarHS = document.getElementById('admin-control-bar');
                if (adminBarHS) adminBarHS.classList.toggle('hidden', !state.isAdmin);
                var nextRoundHS = document.getElementById('next-round-admin-btn');
                var skipHS = document.getElementById('skip-question-btn');
                var pauseHS = document.getElementById('pause-game-btn');
                var resumeHS = document.getElementById('resume-game-btn');
                var inReveal = msg.phase === 'HOT_SEAT_REVEAL';
                if (nextRoundHS) nextRoundHS.classList.toggle('hidden', !inReveal);
                if (skipHS) skipHS.classList.toggle('hidden', inReveal);
                if (pauseHS) pauseHS.classList.toggle('hidden', inReveal);
                if (resumeHS) resumeHS.classList.add('hidden');
                break;

            case 'PAUSED':
                // #895a: the phone's own clock is a local setInterval seeded
                // at question start; the pause happens on the server and no
                // frame ever stopped it here. So behind the pause screen the
                // countdown kept running: the soft ticks kept playing, the
                // 10s/5s VoiceOver announcements kept firing, and the timer a
                // resumed round shows was rebuilt from a clock that had gone
                // on counting down a round nobody was allowed to answer.
                // ``startCountdown`` is called again with the server's
                // remaining seconds when the round resumes, so stopping it is
                // all this needs to do.
                game.stopCountdown();
                pu.showView('paused-view');
                updatePausedView(msg);
                // Admin's control bar stays visible during pause so they
                // can resume / end. Swap Pause ↔ Resume.
                var adminBarP = document.getElementById('admin-control-bar');
                if (adminBarP) adminBarP.classList.toggle('hidden', !state.isAdmin);
                var pauseBtnP = document.getElementById('pause-game-btn');
                var resumeBtnP = document.getElementById('resume-game-btn');
                if (pauseBtnP) pauseBtnP.classList.add('hidden');
                if (resumeBtnP) resumeBtnP.classList.remove('hidden');
                break;

            default:
                // Safety net (issue #227, same reasoning as #221): an unknown
                // or unmapped phase must never leave the player with zero
                // visible views (blank screen). Fall back to the lobby if we
                // already have an identity, otherwise the join screen.
                pu.showView(state.playerName ? 'lobby-view' : 'join-view');
                break;
        }
    }

    // ============================================
    // Question Started
    // ============================================

    // ============================================
    // Finale Countdown (dramatic flourish before the final question)
    // ============================================

    var _finaleCountdownTimers = [];

    // True when this question_started marks the last round. Prefer the
    // explicit server flag; fall back to round_num >= total_rounds so the
    // countdown still fires even if is_final_round is ever absent.
    function isFinalRound(msg) {
        if (!msg) return false;
        if (msg.is_final_round === true) return true;
        var rn = msg.round_num;
        var tr = msg.total_rounds;
        return typeof rn === 'number' && typeof tr === 'number' && tr > 0 && rn >= tr;
    }

    function _clearFinaleCountdown() {
        for (var i = 0; i < _finaleCountdownTimers.length; i++) {
            clearTimeout(_finaleCountdownTimers[i]);
        }
        _finaleCountdownTimers = [];
        var overlay = document.getElementById('finale-countdown-overlay');
        if (overlay) {
            overlay.classList.add('hidden');
            overlay.setAttribute('aria-hidden', 'true');
        }
    }

    // Show "Finale!" then 3 · 2 · 1 (~2.4s total), then run `done`. The reveal
    // is always invoked exactly once, even if something throws — the final
    // question must never be swallowed by this purely cosmetic flourish.
    function playFinaleCountdown(done) {
        var fired = false;
        function finish() {
            if (fired) return;
            fired = true;
            _clearFinaleCountdown();
            try { done(); } catch (e) { /* reveal already in progress */ }
        }

        var overlay = document.getElementById('finale-countdown-overlay');
        var numberEl = document.getElementById('finale-countdown-number');
        if (!overlay || !numberEl) {
            // No overlay element (older cached HTML) — skip straight to reveal.
            finish();
            return;
        }

        try {
            _clearFinaleCountdown();
            numberEl.textContent = '';
            overlay.classList.remove('hidden');
            overlay.setAttribute('aria-hidden', 'false');

            // Flourish shows alone for ~0.7s, then 3 · 2 · 1 at 0.6s each.
            var digits = [3, 2, 1];
            digits.forEach(function (d, idx) {
                _finaleCountdownTimers.push(setTimeout(function () {
                    numberEl.textContent = String(d);
                    // Re-trigger the pop animation by toggling the class.
                    numberEl.classList.remove('tick');
                    // Force reflow so the animation restarts on each digit.
                    void numberEl.offsetWidth;
                    numberEl.classList.add('tick');
                }, 700 + idx * 600));
            });

            // After the last digit finishes, reveal the question.
            _finaleCountdownTimers.push(setTimeout(finish, 700 + digits.length * 600));
        } catch (e) {
            finish();
        }
    }

    /**
     * This player's score out of a game_state snapshot's leaderboard (#656).
     * The wager slider bets against it, so a reconnect that guessed wrong
     * would show the player a bank they do not have.
     */
    function _myScore(msg) {
        // Both lists: a guest back from "out of scoring" has no leaderboard row
        // until the next reveal, but is on the roster with their points (#1150).
        var boards = [msg.leaderboard || [], msg.players || []];
        for (var b = 0; b < boards.length; b++) {
            for (var i = 0; i < boards[b].length; i++) {
                if (boards[b][i] && boards[b][i].name === state.playerName) {
                    return boards[b][i].score || 0;
                }
            }
        }
        return 0;
    }

    /**
     * A snapshot's ``question`` block, in the shape ``question_started`` has
     * (#730/#731).
     *
     * This used to be an object literal that re-listed, by hand, every field
     * worth forwarding — so every field added to the live payload had to be
     * remembered a second time here, and twice it was not. #275 caught
     * question_type / estimate / image_url only after estimate rounds had been
     * rendering as an A/B/C grid, and reveal_style (#434) was never carried at
     * all: a phone that reloaded during a progressive-reveal question got the
     * picture sharp and could read the answer off it (#731).
     *
     * So it forwards the frame instead of re-listing it. Every key the server
     * puts in ``snapshot.question`` rides along untouched, and only the fields
     * that genuinely differ between "the round just started" and "the round is
     * half over and this phone just came back" are named below. Adding a field
     * to the live path now carries it here for free — and
     * tests/test_snapshot_restore_parity_730_731.py fails if the snapshot ever
     * stops carrying one of them.
     */
    function questionStartedFromSnapshot(msg) {
        var q = msg.question || {};
        var live = {};
        for (var k in q) {
            if (Object.prototype.hasOwnProperty.call(q, k)) live[k] = q[k];
        }
        // The live event's name for the same string.
        live.question_text = q.text;
        // The clock is the one thing a restore must NOT copy: the round is
        // already running, so the countdown gets what is left of it rather
        // than a fresh full round. time_limit is the fallback for a snapshot
        // taken before the phase controller has a deadline.
        live.timer_duration = q.time_remaining || q.time_limit;
        // ...but the progressive blur is a fraction of the WHOLE round
        // (remaining / duration). Handed time_remaining it would compute 1.0
        // and restart the blur at maximum instead of resuming it two thirds
        // of the way through — which is a different bug, not a fix (#731).
        live.reveal_duration = q.time_limit || q.time_remaining;
        // Not in the question block: the snapshot carries these one level up.
        live.round_num = msg.round;
        live.total_rounds = msg.total_rounds;
        live.player_score = _myScore(msg);
        return live;
    }

    /**
     * A snapshot's ``wager`` block, in the shape ``wager_window`` has (#876).
     *
     * The betting window is the one screen a reload used to land on wrong in
     * two ways at once, and both are numbers the block now carries:
     *
     * * ``own_bank`` — the bank the slider prices the bet against. This used
     *   to be ``_myScore(msg)``, a lookup of the player's NAME in the
     *   snapshot's leaderboard; in team mode those rows are teams, so a member
     *   matched nothing, read 0, and was shown "50% of 0" on the round that
     *   pays double. Kept as the fallback for a server too old to send the
     *   field, where a solo game gets the same answer either way.
     * * ``you_wagered`` — the bet this phone has already placed, or null.
     *   Without it the window comes back as a live 25% slider over a stake
     *   the server is already holding: a second submit overwrites the first
     *   silently, and the "Wager: 50%" badge never appears once the question
     *   starts, because the phone believes it never bet.
     *
     * The window's own countdown is the room's remaining seconds, never a
     * fresh one — a reconnect must not buy extra thinking time (#656).
     */
    function wagerWindowFromSnapshot(msg) {
        var w = msg.wager || {};
        return {
            round_num: msg.round,
            total_rounds: msg.total_rounds,
            category: w.category,
            difficulty: w.difficulty,
            window_duration: w.window_remaining,
            player_score: (w.own_bank != null) ? w.own_bank : _myScore(msg),
            you_wagered: (w.you_wagered != null) ? w.you_wagered : null
        };
    }

    /**
     * The final round's betting window (#656).
     *
     * Same view as the question, minus the question: category, bank, slider,
     * and the window's own countdown. Nothing here starts the answer clock —
     * that begins with the question_started that follows.
     */
    function handleWagerWindow(msg) {
        pu.setPhase('WAGER_ACTIVE');
        pu.showView('game-view');
        game.resetSubmissionState();
        game.stopFrozenOverlay();
        if (team) team.resetRound();

        var currentRound = document.getElementById('current-round');
        var totalRounds = document.getElementById('total-rounds');
        if (currentRound) currentRound.textContent = msg.round_num || 1;
        if (totalRounds) totalRounds.textContent = msg.total_rounds || 10;

        var banner = document.getElementById('last-round-banner');
        if (banner) banner.classList.remove('hidden');

        // Admin control bar: End + Pause + Skip. Skip closes the window and
        // asks the question instead of waiting the deadline out; Pause stops
        // the window's clock (#1558), so nobody loses betting time to the
        // doorbell.
        var adminBar = document.getElementById('admin-control-bar');
        if (adminBar) adminBar.classList.toggle('hidden', !state.isAdmin);
        var nextRoundAdminBtn = document.getElementById('next-round-admin-btn');
        var skipBtn = document.getElementById('skip-question-btn');
        var pauseBtn = document.getElementById('pause-game-btn');
        var resumeBtn = document.getElementById('resume-game-btn');
        if (nextRoundAdminBtn) nextRoundAdminBtn.classList.add('hidden');
        if (skipBtn) skipBtn.classList.toggle('hidden', !state.isAdmin);
        // #1177: the skip button names what admin_skip does here, in the
        // words the host page and the Lovelace card use.
        var skipLabel = document.getElementById('skip-question-label');
        if (skipLabel && window.QuizifyI18n) {
            skipLabel.setAttribute('data-i18n', 'admin.closeBets');
            skipLabel.textContent = window.QuizifyI18n.t('admin.closeBets');
        }
        if (pauseBtn) pauseBtn.classList.toggle('hidden', !state.isAdmin);
        if (resumeBtn) resumeBtn.classList.add('hidden');

        var reactionBar = document.getElementById('reaction-bar');
        if (reactionBar) reactionBar.classList.add('hidden');

        game.renderWagerWindow(msg);
    }

    /**
     * @param {Object} msg - question_started, or one rebuilt from a snapshot
     * @param {number} [receivedAt] - when the live frame arrived (#941); a
     *     snapshot's timer_duration is already what is left, so it omits this
     */
    function handleQuestionStarted(msg, receivedAt) {
        pu.setPhase('QUESTION_ACTIVE');
        currentQuestion = msg;

        pu.showView('game-view');

        // Render question and answers
        game.renderQuestion(msg);
        game.resetSubmissionState();
        // The standing team answer does not carry over into the next round.
        if (team) team.resetRound();

        // #322: a new question always clears any lingering freeze overlay.
        // Guards the edge case where the lockout outlives the round (admin
        // skip / fast round) — without this the player could land on the next
        // question still behind the Ice Card. stopFrozenOverlay is a no-op if
        // it isn't showing, and it clears the countdown interval (no leak).
        game.stopFrozenOverlay();

        // Round indicator
        var currentRound = document.getElementById('current-round');
        var totalRounds = document.getElementById('total-rounds');
        if (currentRound) currentRound.textContent = msg.round_num || 1;
        if (totalRounds) totalRounds.textContent = msg.total_rounds || 10;

        // #706: the wager window raises the "Final Round!" pill and the only
        // line that lowered it again lived in a view updater nothing had
        // called since #619 (deleted in #894). Play again keeps the phones on
        // this page, so round 1 of game 2 — and every round after it — wore
        // the pill until somebody reloaded.
        //
        // #870: a toggle, not a one-way hide. Raising it used to belong to the
        // wager window alone — a frame a reconnecting phone never receives —
        // so a guest who reloaded on the final round came back to a screen
        // that no longer said it was the final round, next to neighbours whose
        // phones still did. The snapshot carries round and total_rounds, which
        // is what isFinalRound reads, so the restore path can now raise it for
        // itself; a game played without the wager gets the pill too, which is
        // the same fact stated by the same element.
        var lastRoundBanner = document.getElementById('last-round-banner');
        if (lastRoundBanner) {
            lastRoundBanner.classList.toggle('hidden', !isFinalRound(msg));
        }

        // Timer
        if (msg.timer_duration) {
            // #941: from the frame's arrival, not from now. On the final round
            // now is 2.5 s later, and updateTimer (server ticks) and this
            // countdown wrote two different digits into #timer every second.
            var startedAt = (typeof receivedAt === 'number') ? receivedAt : Date.now();
            var deadline = startedAt + (msg.timer_duration * 1000);
            game.startCountdown(deadline);
        }

        // Power-up
        game.renderPowerUp(myPowerUp);

        // Admin control bar during QUESTION_ACTIVE: End + Pause (no Next)
        var adminBar = document.getElementById('admin-control-bar');
        if (adminBar) {
            adminBar.classList.toggle('hidden', !state.isAdmin);
        }
        var nextRoundAdminBtn = document.getElementById('next-round-admin-btn');
        var skipBtn = document.getElementById('skip-question-btn');
        var pauseBtn = document.getElementById('pause-game-btn');
        var resumeBtn = document.getElementById('resume-game-btn');
        if (nextRoundAdminBtn) nextRoundAdminBtn.classList.add('hidden');
        // QUESTION_ACTIVE → the admin (admin-as-player) can skip a live or
        // broken question. The backend (#318) now evaluates the round on
        // admin_skip during QUESTION_ACTIVE, so this path is reachable.
        // Stays hidden for non-admins and outside an active question.
        if (skipBtn) skipBtn.classList.toggle('hidden', !state.isAdmin);
        // #1177: the skip button names what admin_skip does here, in the
        // words the host page and the Lovelace card use.
        var skipLabel = document.getElementById('skip-question-label');
        if (skipLabel && window.QuizifyI18n) {
            skipLabel.setAttribute('data-i18n', 'admin.reveal');
            skipLabel.textContent = window.QuizifyI18n.t('admin.reveal');
        }
        // QUESTION_ACTIVE → Pause is the relevant CTA, Resume hidden.
        if (pauseBtn) pauseBtn.classList.remove('hidden');
        if (resumeBtn) resumeBtn.classList.add('hidden');

        // Hide reaction bar during game
        var reactionBar = document.getElementById('reaction-bar');
        if (reactionBar) reactionBar.classList.add('hidden');
    }

    // ============================================
    // Round Summary
    // ============================================

    function handleRoundSummary(msg) {
        pu.setPhase('ANSWER_REVEAL');
        game.stopCountdown();
        // #322: reveal ends the answering window — drop the freeze overlay
        // (and its timer) so it can never bleed onto the result screen.
        game.stopFrozenOverlay();
        _clearFinaleCountdown();
        // #434: the round is over, so the picture stops hiding. The reveal
        // view reuses the banner element, so leaving the blur on would show
        // the correct answer next to an image nobody can read.
        if (game.clearRevealBlur) game.clearRevealBlur();
        pu.showView('reveal-view');
        // #952: the power-up picker is a page-level modal showView() does not
        // hide; left open, it sat on top of the reveal.
        if (game.closeTargetPicker) game.closeTargetPicker();

        // Pass question context to reveal
        if (currentQuestion) {
            msg.question_text = currentQuestion.question_text;
            msg.question = { text: currentQuestion.question_text };
        }

        // Enrich all_answers with last answer result (speed/streak breakdown) for current player
        var lastResult = game.getLastAnswerResult ? game.getLastAnswerResult() : null;
        if (lastResult && msg.all_answers) {
            msg.all_answers = msg.all_answers.map(function(a) {
                if (a.player_name === state.playerName) {
                    return Object.assign({}, a, {
                        speed_bonus: lastResult.speed_bonus || 0,
                        streak_bonus: lastResult.streak_bonus || 0,
                        difficulty_multiplier: lastResult.difficulty_multiplier || 1.0,
                        difficulty_bonus: lastResult.difficulty_bonus || 0,
                        double_bonus: lastResult.double_bonus || 0,
                        // #1118: the server's row already holds the settled
                        // round score (Steal included); the submit-time
                        // answer_result predates it. Only fall back to that
                        // frame when the row carries no score of its own.
                        round_score: (typeof a.points_earned === 'number')
                            ? a.points_earned
                            : (lastResult.points_earned || 0),
                        streak: lastResult.new_streak || 0,
                        streak_active: lastResult.streak_active === true,
                    });
                }
                return a;
            });
        }

        reveal.updateRevealView(msg);

        game.clearLastAnswerResult();
        myPowerUp = null;

        // Show reaction bar during reveal
        var reactionBar = document.getElementById('reaction-bar');
        if (reactionBar) reactionBar.classList.remove('hidden');

        // Hide the global admin-control-bar (Pause + Ende) on ANSWER_REVEAL.
        // The redesigned result page owns its own sticky bar with Ende +
        // Nächste Runde — Pause makes no sense between rounds, and having
        // two stacked sticky bars covered the standings.
        var adminBar = document.getElementById('admin-control-bar');
        if (adminBar) adminBar.classList.add('hidden');
        var nextRoundAdminBtn2 = document.getElementById('next-round-admin-btn');
        var skipBtn2 = document.getElementById('skip-question-btn');
        if (nextRoundAdminBtn2) nextRoundAdminBtn2.classList.add('hidden');
        if (skipBtn2) skipBtn2.classList.add('hidden');
    }

    // ============================================
    // Leaving the game view for good (#838)
    // ============================================

    // The reaction bar, the admin bar and the toast are fixed to the page and
    // sit OUTSIDE the view stack, so showView() cannot take them with it. A
    // reset therefore returned the phone to the join screen with five live
    // reaction buttons under the Join button, the last in-game toast ("3 in a
    // row!", "Time expired") still on screen, and — invisible but read aloud —
    // the timer's polite region still holding "5 seconds left" (#839).
    //
    // handleFinale has always torn the first two down by hand; this is that
    // teardown in one place, for every exit that is not the finale.
    function clearGameChrome() {
        var reactionBar = document.getElementById('reaction-bar');
        if (reactionBar) reactionBar.classList.add('hidden');
        var adminBar = document.getElementById('admin-control-bar');
        if (adminBar) adminBar.classList.add('hidden');
        if (pu.clearToast) pu.clearToast();
        if (game && game.clearTimeAnnouncement) game.clearTimeAnnouncement();
        // The game is over for this phone: a hatch armed on the screen we just
        // left must not fire a minute later on the join screen, and the roster
        // it was judged against belongs to a game that no longer exists.
        setResetStage(null);
        _lastRoster = [];
        // #1032: the answered row belongs to that game too.
        if (game && game.resetSubmissionRoster) game.resetSubmissionRoster();
        _hostSeenInRoster = false;
        _hostConnectedFlag = null;
    }

    // ============================================
    // Finale
    // ============================================

    function handleFinale(msg) {
        pu.setPhase('FINALE');
        // #782: updatePageTitle has always known the FINALE case, but the two
        // paths that reach the end screen — the live `finale` event and a
        // FINALE game_state — both routed straight here, so nothing ever
        // called it. The tab kept "Quizify — Question 5" while the screen said
        // Game Over, which is the one place the phone still claimed a game was
        // running: it is what a player reads in the tab strip and in the app
        // switcher.
        updatePageTitle('FINALE', msg);
        game.stopCountdown();
        _clearFinaleCountdown();
        if (game.closeTargetPicker) game.closeTargetPicker();  // #952
        // #803: the game is over — the end screen has its own New game button,
        // and a hatch armed on the stage we just left must not surface here a
        // minute later.
        setResetStage(null);
        pu.showView('end-view');

        end.updateEndView(msg);
        end.setupNewGameButton();

        // Hide bars
        var reactionBar = document.getElementById('reaction-bar');
        if (reactionBar) reactionBar.classList.add('hidden');
        var adminBar = document.getElementById('admin-control-bar');
        if (adminBar) adminBar.classList.add('hidden');
    }

    // ============================================
    // Pause outside a normal question (#1558)
    // ============================================

    /** Show or hide the host bar's Pause, with Resume hidden. */
    function setHostPause(on) {
        var pauseBtn = document.getElementById('pause-game-btn');
        var resumeBtn = document.getElementById('resume-game-btn');
        if (pauseBtn) pauseBtn.classList.toggle('hidden', !(on && state.isAdmin));
        if (resumeBtn) resumeBtn.classList.add('hidden');
    }

    /**
     * The host bar on the settled Hot Seat: End and Next question, the button
     * the hint names and the one a reload here shows (#1577).
     */
    function setSettledHotSeatHostBar() {
        var bar = document.getElementById('admin-control-bar');
        if (bar) bar.classList.toggle('hidden', !state.isAdmin);
        var next = document.getElementById('next-round-admin-btn');
        if (next) next.classList.toggle('hidden', !state.isAdmin);
        var skip = document.getElementById('skip-question-btn');
        if (skip) skip.classList.add('hidden');
        // #1558: no clock left to pause.
        setHostPause(false);
    }

    /**
     * The host bar in the Lightning Round: End and Pause while a question
     * runs, the same bar a normal question has, and nothing on the intro or
     * the recap (the recap has its own Continue). Skip and Next do nothing in
     * the round, so they stay away.
     */
    function setLightningHostBar(live) {
        var bar = document.getElementById('admin-control-bar');
        if (bar) bar.classList.toggle('hidden', !(live && state.isAdmin));
        ['next-round-admin-btn', 'skip-question-btn'].forEach(function (id) {
            var btn = document.getElementById(id);
            if (btn) btn.classList.add('hidden');
        });
        setHostPause(live);
    }

    // ============================================
    // Paused View
    // ============================================

    function updatePausedView(data) {
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        var titleEl = document.getElementById('pause-title');
        var messageEl = document.getElementById('pause-message');
        var isDisconnect = data.pause_reason === 'admin_disconnected';
        var titleKey = isDisconnect ? 'admin.pausedHostDisconnected' : 'admin.pausedTitle';
        var hintKey = isDisconnect ? 'admin.pausedHostHint' : 'admin.pausedHint';
        if (titleEl) titleEl.textContent = t(titleKey);
        if (messageEl) messageEl.textContent = t(hintKey);
        // #1558: where the game stands and where the clock stopped.
        var whereEl = document.getElementById('pause-where');
        if (whereEl) {
            var shared = window.QuizifyRenderShared;
            var where = (shared && shared.pauseWhereText)
                ? shared.pauseWhereText(data.pause_where) : '';
            whereEl.textContent = where;
            whereEl.hidden = !where;
        }

        // #299: host-permanently-gone escape hatch. When the admin device
        // dies for good, the server lets ANY client reset after 5 min (#207,
        // #1417),
        // but until now no non-admin view exposed a button → the game was a
        // dead-end. Arm the timer on an admin_disconnected pause that
        // reveals the reset button; a non-admin then has a way out. Admins
        // already have their own resume/end bar, so skip it for them.
        if (isDisconnect && !state.isAdmin) {
            armResetAffordance('paused-reset-btn');
        } else {
            disarmResetAffordance('paused-reset-btn');
        }
    }

    // ============================================
    // Host-permanently-gone reset affordance (#299)
    // ============================================

    // #1417: the server's GUEST_RESET_AFTER_HOST_GONE (300 s, host_identity.py)
    // plus 5 s, so a guest's tap never lands a moment before the server would
    // take it. A wifi blip or a locked host phone ends long before this. The
    // server's clock starts with the host_presence frame that starts this one.
    // Before #1417: ~60s, mirroring the #207 grace window before it authorized a
    // reset_game from any client.
    var RESET_AFFORDANCE_DELAY_MS = 305000;
    var _resetAffordanceTimers = {};

    // wrapperId (optional) is an extra container revealed alongside the
    // button — used by the reveal view so its bordered slot stays hidden
    // until the timer actually fires.
    function armResetAffordance(btnId, wrapperId) {
        // Already armed/shown for this view — don't restart the clock (a
        // repeated PAUSED/REVEAL push shouldn't reset the wait).
        if (_resetAffordanceTimers[btnId]) return;
        var btn = document.getElementById(btnId);
        if (btn && !btn.classList.contains('hidden')) return;
        _resetAffordanceTimers[btnId] = setTimeout(function () {
            _resetAffordanceTimers[btnId] = null;
            var b = document.getElementById(btnId);
            if (b) {
                b.disabled = false;
                b.classList.remove('hidden');
            }
            if (wrapperId) {
                var w = document.getElementById(wrapperId);
                if (w) w.classList.remove('hidden');
            }
        }, RESET_AFFORDANCE_DELAY_MS);
    }

    function disarmResetAffordance(btnId, wrapperId) {
        if (_resetAffordanceTimers[btnId]) {
            clearTimeout(_resetAffordanceTimers[btnId]);
            _resetAffordanceTimers[btnId] = null;
        }
        var btn = document.getElementById(btnId);
        if (btn) btn.classList.add('hidden');
        if (wrapperId) {
            var w = document.getElementById(wrapperId);
            if (w) w.classList.add('hidden');
        }
        // A confirm dialog opened from this button must not outlive it: the
        // host came back or the stage moved on, so there is nothing left to
        // confirm (#1131).
        if (_guestResetTrigger && _guestResetTrigger.id === btnId) {
            closeGuestResetModal();
        }
    }

    // ------------------------------------------------------------------
    // Between-round stages that wait for a host tap (#299, #803)
    // ------------------------------------------------------------------
    //
    // Each of these phases ends only when the host advances it: the reveal and
    // the two detour results are all left by `next_question`. If the host's
    // phone dies while one is on screen, nothing on the wire will ever move
    // again — the server's grace pause refuses every phase but QUESTION_ACTIVE
    // — so every one of them needs the #207 escape hatch.
    //
    // #299 gave it to the reveal only. The lightning recap and the Hot Seat
    // result arrived later and inherited the hole: the server would have
    // accepted `reset_game` from any of the guests sitting there, but no view
    // offered it, so a whole room sat on a results screen forever. Listing the
    // stages in one table is what stops the next between-round phase
    // inheriting it a third time.
    var STAGE_RESET_AFFORDANCES = {
        'ANSWER_REVEAL': ['reveal-reset-btn', 'reveal-reset-controls'],
        'REVEAL': ['reveal-reset-btn', 'reveal-reset-controls'],
        'LIGHTNING_RECAP': ['lightning-recap-reset-btn', 'lightning-recap-reset-controls'],
        'HOT_SEAT_REVEAL': ['hotseat-reset-btn', 'hotseat-reset-controls']
    };

    // Which LIVE frame opens which waiting stage (#858).
    //
    // The snapshot half of this decision is one line in handleGameState:
    // `setResetStage(STAGE_RESET_AFFORDANCES[msg.phase] ? msg.phase : null)`.
    // A phone only ever receives a snapshot when it joins, reconnects or asks
    // for one — so a guest who reaches a stage by LIVING THROUGH the round
    // gets there with `_resetStage` still null, `refreshStageReset` returns at
    // its first line, and a perfectly correct `host_connected:false` has
    // nothing to arm.
    //
    // #803 patched that per case, and got two of the three: `lightning_recap`
    // and `hot_seat_result` each said their own stage out loud, `round_summary`
    // said nothing, and the reveal — the screen every single round ends on, and
    // the one a host-less room waits on most — was the one left with no way
    // out (#858, found on real hardware after 137 seconds of four phones
    // showing `reveal-reset-controls: none`).
    //
    // So the live half is a table too, applied once at the bottom of
    // handleMessage. A between-round stage is now added by writing two rows —
    // its controls below, its opening frame here — and forgetting the second
    // is a failing test rather than a stranded room
    // (tests/test_stage_entry_parity_858.py).
    var STAGE_ENTERED_BY = {
        'round_summary': 'ANSWER_REVEAL',
        'lightning_recap': 'LIGHTNING_RECAP',
        'hot_seat_result': 'HOT_SEAT_REVEAL'
    };

    // Enter the stage this frame opens, if it opens one. Reads `type || event`
    // for the same reason the dispatcher does.
    function enterStageFor(msg) {
        var stage = msg && STAGE_ENTERED_BY[msg.type || msg.event];
        if (stage) setResetStage(stage);
    }

    // ------------------------------------------------------------------
    // …and the teardown half (#864)
    // ------------------------------------------------------------------
    //
    // The table above says which frame RAISES a between-round screen. Nothing
    // said which frame takes one down, and #862 is what that asymmetry costs:
    // it gave `hot_seat_result` a render where RC3 had a `reset()`, and the
    // only two functions that hide `#hotseat-panel` — `hotSeat.reset()` and
    // the next auction's bid stage — are called by the NEXT auction. The Hot
    // Seat fires once per game (`_hot_seat_fired`), so the next auction never
    // comes. From the settlement to the podium, every remaining question was
    // played behind the previous chair's result card.
    //
    // It is not a cosmetic leftover, because of WHERE these panels sit: each
    // one is a direct child of `.game-container` ABOVE `#answers-container`,
    // so a visible one does not overlap the answer grid, it pushes the grid
    // down the page. On the 390x844 phone the live test measured, the grid
    // starts at 545 with none of them up — 91 px of slack — and at 1017 with
    // the Hot Seat panel up, which is 173 px below the fold. A guest who does
    // not think to scroll past a card about the last round has no visible way
    // to answer this one.
    //
    // One row per panel:
    //   raisedBy — the frames that can put it on screen
    //   phases   — the snapshot phases that OWN it (the reconnect half)
    //   clear    — the teardown this table runs when the game moves on
    //   owner    — the module that already owns the teardown, when it is not
    //              this table's job. Exactly one of `clear` / `owner` is set.
    //
    // A panel with neither, and a panel the page grows that has no row here at
    // all, both fail tests/test_panel_teardown_parity_864.py — which is the
    // guard tests/test_stage_entry_parity_858.py does not have, and the reason
    // #864 walked straight past it.
    var GAME_VIEW_PANELS = {
        'last-round-banner': {
            raisedBy: ['wager_window'],
            phases: ['WAGER_ACTIVE'],
            clear: null,
            owner: 'handleQuestionStarted, which lowers it on any round that is not the last (#706)'
        },
        'wager-panel': {
            raisedBy: ['wager_window'],
            phases: ['WAGER_ACTIVE'],
            clear: null,
            owner: 'game.renderQuestion via _showWagerBadge, which hides it or collapses it to a badge (#656)'
        },
        'hotseat-panel': {
            raisedBy: [
                'hot_seat_auction_you',
                'hot_seat_question',
                'hot_seat_result'
            ],
            phases: ['HOT_SEAT_AUCTION', 'HOT_SEAT', 'HOT_SEAT_REVEAL'],
            clear: function () { if (hotSeat) hotSeat.reset(); },
            owner: null
        },
        'hotseat-reset-controls': {
            raisedBy: ['hot_seat_result'],
            phases: ['HOT_SEAT_REVEAL'],
            clear: null,
            owner: 'setResetStage, which disarms every stage but the one being entered (#803/#858)'
        },
        'estimate-container': {
            raisedBy: ['question_started'],
            phases: ['QUESTION_ACTIVE', 'PLAYING'],
            clear: null,
            owner: 'game.renderQuestion, which swaps the two input sections per round type (#275)'
        }
    };

    // The frames that put the phone back on a playable `#game-view` screen —
    // the moments at which "the game has moved on" is true.
    //
    // `round_summary` and `finale` are deliberately absent: they switch to
    // another view, so nothing here is on screen, and tearing down from there
    // would only move the bug to whichever frame brings `#game-view` back.
    var MOVED_PAST_DETOUR = [
        'question_started',
        'wager_window',
        'lightning_splash'
    ];

    function _clearPanels(keep) {
        Object.keys(GAME_VIEW_PANELS).forEach(function (id) {
            var row = GAME_VIEW_PANELS[id];
            if (!row.clear || keep(row)) return;
            row.clear();
        });
    }

    // Live half: a frame that opens the next screen leaves no detour panel
    // standing — except the one it is itself raising.
    function clearStalePanels(msg) {
        var type = msg && (msg.type || msg.event);
        if (MOVED_PAST_DETOUR.indexOf(type) === -1) return;
        _clearPanels(function (row) {
            return row.raisedBy.indexOf(type) !== -1;
        });
    }

    // Snapshot half, and the same parity #858 is about: a phone that
    // reconnects into a phase no longer owning a panel must find it gone,
    // exactly as a phone that lived through the frames does. `restoreFromSnapshot`
    // returns at its first line when the snapshot has no `hot_seat` block, so
    // without this a reload did not clear the card either.
    function clearStalePanelsForPhase(phase) {
        _clearPanels(function (row) {
            return (row.phases || []).indexOf(phase) !== -1;
        });
    }

    // The roster from the most recent frame that carried one.
    //
    // "Is a host still connected" is the whole decision, and the events that
    // OPEN two of these stages — `lightning_recap`, `hot_seat_result` — carry
    // no player list at all, while the frame that says the host just vanished
    // (`player_left`) carries nothing else. Remembering the last roster lets
    // both kinds of frame ask the same question.
    var _lastRoster = [];

    // What the SERVER says about the host (#842), or null when it has not
    // said anything: an older integration that does not send the flag, or a
    // phone that has not received a frame carrying it yet. The roster reading
    // below is the fallback for exactly that case, so a phone from this
    // version and a server from the last one still behave the way they did.
    //
    // When it IS present it wins outright, because it is the only reading that
    // can see a host at /quizify/admin who never joined as a player — the
    // room's most common shape, and the one the roster is blind to.
    var _hostConnectedFlag = null;

    // Whether any roster this game has ever named the host (#834). A host who
    // runs the evening from /quizify/admin without ever taking a player slot
    // is in no roster at all, so their absence from one proves nothing; a host
    // who WAS a player and has since been dropped by the disconnect grace
    // period is absent from the same roster and proves everything. This flag
    // is the only thing that tells the two apart. Cleared with the game.
    var _hostSeenInRoster = false;

    // Which stage the phone is sitting on, or null. Deliberately not
    // state.currentPhase: the two detour results are announced by one-shot
    // events that must not be allowed to rewrite the phase everything else
    // reads.
    var _resetStage = null;

    // Any frame may carry the flag; only a frame that actually does may
    // change it. The leaderboard-refresh `game_state` (#221) is built by a
    // different builder and carries no host key at all, so testing for the
    // key rather than its truthiness is what stops it wiping the answer.
    function _rememberHostFlag(msg) {
        if (msg && typeof msg.host_connected === 'boolean') {
            _hostConnectedFlag = msg.host_connected;
        }
    }

    function _rememberRoster(msg) {
        if (!msg || !Array.isArray(msg.players)) return;
        _lastRoster = msg.players;
        if (_lastRoster.some(function (p) { return p && p.is_admin; })) {
            _hostSeenInRoster = true;
        }
    }

    // Three answers, not two (#834). "No connected host in this roster" and
    // "the host is gone" are different statements, and reading the first as
    // the second is what put a red Reset button on every guest phone during
    // the lightning recap while the host sat looking at that same recap: the
    // host was hosting from /quizify/admin without joining as a player, so no
    // roster all evening carried an `is_admin` row and the hatch read the
    // silence as a death. It is the same blind spot #726 closed on the server,
    // where a live `?role=admin` socket now refuses a guest `reset_game` —
    // the phone has no equivalent signal on the wire, so the honest answer
    // here is 'unknown', and 'unknown' never arms anything.
    //
    // Returns 'connected' | 'gone' | 'unknown'.
    function _hostPresence() {
        if (_hostConnectedFlag !== null) {
            return _hostConnectedFlag ? 'connected' : 'gone';
        }
        var named = false;
        for (var i = 0; i < _lastRoster.length; i++) {
            var p = _lastRoster[i];
            if (!p || !p.is_admin) continue;
            named = true;
            if (p.connected !== false) return 'connected';
        }
        // A host row that has vanished from the roster entirely is the removal
        // that follows the disconnect grace period, not a host who never was a
        // player — so a host we have seen once stays "gone" rather than
        // decaying into "unknown" and taking the armed hatch with it.
        return (named || _hostSeenInRoster) ? 'gone' : 'unknown';
    }

    // Enter (or leave) a waiting stage. Leaving takes the escape hatch with
    // it — a hatch left armed across a phase change would pop up minutes later on
    // a screen where it means nothing.
    function setResetStage(stage) {
        _resetStage = stage || null;
        var mine = _resetStage ? STAGE_RESET_AFFORDANCES[_resetStage][0] : null;
        Object.keys(STAGE_RESET_AFFORDANCES).forEach(function (key) {
            var ids = STAGE_RESET_AFFORDANCES[key];
            // ANSWER_REVEAL and REVEAL are two names for one control, so
            // compare the button, not the phase — otherwise the alias would
            // disarm the stage we are standing on.
            if (ids[0] === mine) return;
            disarmResetAffordance(ids[0], ids[1]);
        });
        refreshStageReset();
    }

    // Re-decide the current stage's hatch against the latest roster. Called
    // again on every roster frame, so a host who dies *during* the stage is
    // caught, not just one who was already gone when it opened.
    function refreshStageReset() {
        var ids = _resetStage && STAGE_RESET_AFFORDANCES[_resetStage];
        if (!ids) return;
        // The admin has their own bar with Next Round on every one of these
        // screens; a reset button next to it is an invitation to a misfire.
        // Everything else needs POSITIVE evidence that the host is gone
        // (#834) — an unknown host is treated exactly like a present one.
        if (state.isAdmin || _hostPresence() !== 'gone') {
            disarmResetAffordance(ids[0], ids[1]);
        } else {
            // The wrapper is kept hidden until the timer fires — see
            // armResetAffordance's wrapperId reveal — so a host-gone stage
            // doesn't show an empty bordered slot while it waits.
            armResetAffordance(ids[0], ids[1]);
        }
    }

    // ------------------------------------------------------------------
    // Guest reset confirmation (#1131)
    // ------------------------------------------------------------------
    //
    // `reset_game` from a guest wipes every player, score and socket, and the
    // buttons that send it sit right where a guest is already tapping. The
    // host's own reset has always gone through #reset-game-modal; a guest
    // tap now goes through the same kind of dialog (#guest-reset-modal), and
    // only its confirm button sends anything.
    //
    // #1183: the same sheet now asks before every message that cannot be
    // taken back — the host's End (bar and reveal), New game on the end
    // screen, and a guest's reset. One dialog, its texts swapped per kind,
    // all of them the admin console's own words, so the phone has one rule
    // for the one kind of action instead of three.
    var CONFIRM_KINDS = {
        reset: { title: 'admin.resetGameConfirm', text: 'game.resetGuestWarning',
            confirm: 'admin.resetGame', cancel: 'common.cancel' },
        end: { title: 'admin.endGameConfirm', text: 'admin.endGameWarning',
            confirm: 'admin.endGame', cancel: 'common.cancel' },
        newGame: { title: 'admin.resetGameConfirm', text: 'admin.resetGameWarning',
            confirm: 'admin.resetGame', cancel: 'common.cancel' },
        // #1183 draft ③: the back gesture mid-game. Staying is the safe and
        // the likely answer, so it is the primary button and comes first.
        leave: { title: 'game.leaveConfirm', text: 'game.leaveWarning',
            confirm: 'game.leave', cancel: 'game.keepPlaying',
            confirmClass: 'btn-secondary', cancelClass: 'btn-primary', sheet: 'modal--leave' },
        // #1560: the host strikes a wrong question. "Also report" is ticked
        // by default and rides the confirm as `report`.
        void: { title: 'admin.voidConfirm', text: 'admin.voidWarning',
            confirm: 'admin.voidBtn', cancel: 'common.cancel', check: true },
        voidHotSeat: { title: 'hotSeat.voidConfirm', text: 'hotSeat.voidWarning',
            confirm: 'admin.voidBtn', cancel: 'common.cancel', check: true }
    };
    var _guestResetTrigger = null;
    var _guestResetKeyHandler = null;
    // { kind, run } for the open sheet; run is null for the guest reset,
    // whose send lives on the confirm button itself.
    var _confirmPending = null;

    function _focus(el) {
        if (el && typeof el.focus === 'function') el.focus();
    }

    function _paintConfirmKind(kind, params) {
        var keys = CONFIRM_KINDS[kind] || CONFIRM_KINDS.reset;
        var t = window.QuizifyI18n && window.QuizifyI18n.t;
        [
            ['guest-reset-modal-title', keys.title],
            ['guest-reset-modal-text', keys.text],
            ['guest-reset-confirm-btn', keys.confirm],
            ['guest-reset-cancel-btn', keys.cancel]
        ].forEach(function (pair) {
            var el = document.getElementById(pair[0]);
            if (!el) return;
            el.setAttribute('data-i18n', pair[1]);
            if (t) el.textContent = t(pair[1], params || undefined);
        });
        // #1560: the "also report" box, on the void sheet only, ticked
        // afresh every time it opens.
        var check = document.getElementById('guest-reset-modal-check');
        if (check && check.classList) check.classList.toggle('hidden', !keys.check);
        var box = document.getElementById('void-also-flag');
        if (box) box.checked = true;
        var yes = document.getElementById('guest-reset-confirm-btn');
        var no = document.getElementById('guest-reset-cancel-btn');
        if (yes) yes.className = 'btn ' + (keys.confirmClass || 'btn-danger');
        if (no) no.className = 'btn ' + (keys.cancelClass || 'btn-secondary');
        var modal = document.getElementById('guest-reset-modal');
        if (modal && modal.classList) modal.classList.toggle('modal--leave', keys.sheet === 'modal--leave');
    }

    // Open the sheet for `kind`; `run` fires only from its confirm button,
    // `onCancel` on every other way out (Cancel, backdrop, Esc, back).
    function confirmThen(triggerBtn, kind, run, onCancel, params) {
        var modal = document.getElementById('guest-reset-modal');
        if (!modal) return false;
        _confirmPending = { kind: kind, run: run || null, onCancel: onCancel || null };
        _paintConfirmKind(kind, params);
        return _openConfirmSheet(modal, triggerBtn);
    }

    function openGuestResetModal(triggerBtn) {
        var modal = document.getElementById('guest-reset-modal');
        if (!modal) return false;
        _confirmPending = { kind: 'reset', run: null };
        _paintConfirmKind('reset');
        return _openConfirmSheet(modal, triggerBtn);
    }

    function _openConfirmSheet(modal, triggerBtn) {
        _guestResetTrigger = triggerBtn || null;
        modal.classList.remove('hidden');
        var cancelBtn = document.getElementById('guest-reset-cancel-btn');
        setTimeout(function () { _focus(cancelBtn); }, 0);

        if (_guestResetKeyHandler) {
            document.removeEventListener('keydown', _guestResetKeyHandler, true);
        }
        _guestResetKeyHandler = function (e) {
            if (e.key === 'Escape') {
                e.preventDefault();
                closeGuestResetModal();
                return;
            }
            if (e.key !== 'Tab') return;
            // Two buttons, so the trap is the pair itself.
            var first = document.getElementById('guest-reset-confirm-btn');
            var last = cancelBtn;
            if (!first || !last) return;
            var active = document.activeElement;
            if (e.shiftKey) {
                if (active === first || !modal.contains(active)) {
                    e.preventDefault();
                    _focus(last);
                }
            } else if (active === last || !modal.contains(active)) {
                e.preventDefault();
                _focus(first);
            }
        };
        document.addEventListener('keydown', _guestResetKeyHandler, true);
        return true;
    }

    function closeGuestResetModal() {
        var modal = document.getElementById('guest-reset-modal');
        if (modal) modal.classList.add('hidden');
        var pending = _confirmPending;
        _confirmPending = null;
        if (pending && pending.onCancel) pending.onCancel();
        if (_guestResetKeyHandler) {
            document.removeEventListener('keydown', _guestResetKeyHandler, true);
            _guestResetKeyHandler = null;
        }
        var trigger = _guestResetTrigger;
        _guestResetTrigger = null;
        _focus(trigger);
    }

    function setupResetAffordance() {
        [
            'paused-reset-btn',
            'reveal-reset-btn',
            'lightning-recap-reset-btn',
            'hotseat-reset-btn'
        ].forEach(function (id) {
            var btn = document.getElementById(id);
            if (btn) {
                btn.addEventListener('click', function () {
                    openGuestResetModal(btn);
                });
            }
        });
        var confirmBtn = document.getElementById('guest-reset-confirm-btn');
        if (confirmBtn) {
            confirmBtn.addEventListener('click', function () {
                // Only a trigger that is still on screen may fire: the
                // dialog closes with its button, but a tap can race that.
                var trigger = _guestResetTrigger;
                var pending = _confirmPending;
                if (pending && pending.run) {
                    // A host action (#1183). End is valid in every phase, so
                    // a bar that hid behind the sheet (the round closed
                    // meanwhile) does not swallow the host's answer.
                    _confirmPending = null;   // confirmed: no onCancel
                    closeGuestResetModal();
                    pending.run();
                    return;
                }
                if (!trigger || trigger.classList.contains('hidden')) {
                    closeGuestResetModal();
                    return;
                }
                trigger.disabled = true;
                send('reset_game', {});
                closeGuestResetModal();
            });
        }
        var cancelBtn = document.getElementById('guest-reset-cancel-btn');
        if (cancelBtn) cancelBtn.addEventListener('click', closeGuestResetModal);
        var modal = document.getElementById('guest-reset-modal');
        var backdrop = modal && modal.querySelector('.modal-backdrop');
        if (backdrop) backdrop.addEventListener('click', closeGuestResetModal);
    }

    // ============================================
    // Power-ups
    // ============================================

    function handlePowerUpApplied(msg) {
        if (msg.powerup_type === 'joker' && msg.joker_remove_index != null) {
            // Private send to source with the removed-answer index.
            game.applyJoker(msg.joker_remove_index);
        } else if (msg.powerup_type === 'joker' && msg.source_player !== state.playerName) {
            // Public broadcast — surface opponent's joker use to other
            // players (no removed-index since shuffle is per-player).
            var tJk = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
            pu.showToast(tJk('game.opponentUsedJoker', { name: msg.source_player }), 2000, 'game.opponentUsedJoker');
        } else if (msg.powerup_type === 'steal') {
            var tPwr = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
            var pts = msg.stolen_points || 0;
            if (msg.source_player === state.playerName) {
                pu.showToast(tPwr('game.stoleFromOpponent', { points: pts, name: msg.target_player || tPwr('lobby.you') }), 2500, 'game.stoleFromOpponent');
            } else if (msg.target_player === state.playerName) {
                pu.showToast(tPwr('game.stoleFromYou', { name: msg.source_player || tPwr('lobby.you'), points: pts }), 2500, 'game.stoleFromYou');
            }
        } else if (msg.powerup_type === 'freeze' && msg.target_player === state.playerName) {
            // #322: full blocking "Ice Card" overlay + live countdown instead
            // of the old 2s toast. The server carries freeze_duration only to
            // the target (effect_data in websocket.py ~L1045). Fall back to a
            // sane default if it's somehow missing so the overlay still tears
            // itself down rather than hanging forever.
            var freezeSecs = Number(msg.freeze_duration) || 5;
            game.startFrozenOverlay(freezeSecs);
        }
        // Only the source's local power-up button needs clearing. Previously
        // this was unconditional — for STEAL/FREEZE that meant a third party
        // who happened to hold a power-up would lose their UI state when an
        // unrelated event broadcasted. Now the only player whose myPowerUp
        // gets reset is the one who just used theirs.
        if (msg.source_player === state.playerName) {
            myPowerUp = null;
            var powerupBtn = document.getElementById('powerup-btn');
            if (powerupBtn) {
                powerupBtn.classList.add('used');
            }
        }
    }

    // ============================================
    // Reactions
    // ============================================

    var MAX_FLOATING_REACTIONS = 12;

    function showFloatingReaction(emoji, playerName) {
        var container = document.getElementById('reaction-container');
        if (!container) return;

        var el = document.createElement('div');
        el.className = 'floating-reaction';
        el.textContent = emoji;
        el.style.left = (20 + Math.random() * 60) + '%';
        // #1340: cap concurrent floaters; drop the oldest so fresh ones show.
        while (container.children.length >= MAX_FLOATING_REACTIONS) {
            container.removeChild(container.firstChild);
        }
        container.appendChild(el);

        setTimeout(function () {
            if (el.parentNode) el.parentNode.removeChild(el);
        }, 2000);
    }

    // ============================================
    // Error Handler
    // ============================================

    function handleError(msg) {
        console.warn('[Quizify] Error:', msg.code, msg.message);
        // Translate via i18n so the player's chosen locale wins. Previous
        // inline map was German-only \u2014 English-speaking players saw "Aktion
        // nicht erlaubt" regardless of language setting. Lookup pattern:
        //   t('errors.<CODE>') returns the localized string OR the key
        //   itself if missing. We treat key-as-result as "no translation"
        //   and fall back to server message, then to errors.UNKNOWN.
        var t = _t();
        var code = msg.code || 'UNKNOWN';

        // #729: a join is in flight — the error is a refusal, and the join
        // form owns it. This used to be gated on `!state.playerName`, which
        // handleJoinClick sets BEFORE the join goes out, so the branch was
        // dead for every single refusal: the guest was left with a disabled
        // button reading "Joining…", no reason and no way back.
        // The old `!state.playerName` condition is kept as a second trigger —
        // it still catches an error that lands on the join form outside a
        // tracked join — but `joinPending` is the one that actually fires.
        if (state.joinPending || (!state.playerName && els.joinBtn)) {
            pu.showToast(showJoinRefusal(code, msg.message));
            return;
        }

        var key = 'errors.' + code;
        var translated = t(key);
        var userMsg;
        if (translated && translated !== key) {
            userMsg = translated;
        } else if (msg.message) {
            userMsg = msg.message;
        } else {
            userMsg = t('errors.UNKNOWN');
        }
        pu.showToast(userMsg);

        // #1445: a refused host command; the Start button is still on
        // "Starting..." from the tap, so give it back.
        if (code === 'ADMIN_REQUIRED' && lobby && lobby.rearmStartButton) {
            lobby.rearmStartButton();
        }

        // #750: an estimate guess that was refused must give the slider back.
        // Only for the codes where a second try can actually succeed —
        // ALREADY_SUBMITTED / ROUND_EXPIRED / NOT_IN_GAME mean the round is
        // gone for us, and re-enabling there would just invite a second
        // refusal.
        if (game && game.releaseGuess) game.releaseGuess(msg.code);

        // A refused team action is not a generic failure — the lobby has an
        // answer for it (teams are set / that team dissolved), and showing it
        // there is what keeps the player from asking the host (#365).
        if (msg.code === 'TEAM_CLOSED' && team) team.handleTeamError();
        if (msg.code === 'TEAM_GONE' && team) team.handleTeamError(true);
    }

    // ============================================
    // Join Refusals (#729)
    // ============================================

    // How long a join may sit unanswered before we tell the guest something
    // is wrong. A refusal comes back in milliseconds; this only fires when
    // nothing comes back at all — the per-IP connection cap answers the
    // upgrade with a plain HTTP 429 (server/websocket.py), so the socket
    // never opens and no `error` frame is ever sent. Before #729 that left
    // the button on "Joining…" with nothing else on screen.
    var JOIN_ANSWER_TIMEOUT_MS = 10000;
    var _joinTimeout = null;

    // Refusals that invalidate the name we hold. Without clearing it, the
    // reconnect loop in player-utils keeps firing (it is gated on
    // state.playerName) and re-sends the very name the server just refused,
    // so the guest watches a silent retry storm instead of a join form.
    var JOIN_REFUSALS_CLEARING_NAME = [
        'NAME_TAKEN', 'NAME_INVALID', 'GAME_FULL', 'GAME_ENDED', 'ALREADY_JOINED'
    ];

    function _t() {
        return (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
    }

    // Prefer the join-specific wording (`join.refused.<CODE>`), which tells
    // the guest what to DO. `errors.<CODE>` is the terse label used for
    // in-game toasts ("Name already taken") and is only a fallback here.
    function joinRefusalText(code, serverMessage) {
        var t = _t();
        var candidates = ['join.refused.' + code, 'errors.' + code];
        for (var i = 0; i < candidates.length; i++) {
            var value = t(candidates[i]);
            if (value && value !== candidates[i]) return value;
        }
        if (serverMessage) return serverMessage;
        return t('join.refused.UNKNOWN');
    }

    function beginJoinPending() {
        state.joinPending = true;
        if (_joinTimeout) clearTimeout(_joinTimeout);
        _joinTimeout = setTimeout(function () {
            _joinTimeout = null;
            if (state.joinPending) showJoinRefusal('NO_CONNECTION', null);
        }, JOIN_ANSWER_TIMEOUT_MS);
    }

    function endJoinPending() {
        state.joinPending = false;
        if (_joinTimeout) { clearTimeout(_joinTimeout); _joinTimeout = null; }
    }

    // #1018: the phone was put out of a game it did not leave — the host
    // reset it, or the server would not take the stored session back. The
    // bare form looked like a fresh page, so every guest had to be told out
    // loud to type their name again. Say why, and hand the name back.
    function lastPlayerName() {
        var stored = pu.getSession ? pu.getSession() : null;
        return state.playerName || (stored && stored.name) || '';
    }

    function returnToJoin(reasonKey, lastName) {
        var t = _t();
        var hint = document.getElementById('join-hint');
        if (hint) {
            // data-i18n so a language switch on the form re-translates it.
            hint.setAttribute('data-i18n', reasonKey);
            hint.textContent = t(reasonKey);
            hint.classList.remove('hidden');
        }
        if (lastName && els.nameInput) els.nameInput.value = lastName;
        if (els.joinBtn) {
            // The button still reads "Joining…" from the last join.
            els.joinBtn.textContent = t('join.joinButton');
            els.joinBtn.disabled = !(els.nameInput &&
                pu.validateName(els.nameInput.value).valid);
        }
        pu.showView('join-view');
    }

    function hideJoinHint() {
        var hint = document.getElementById('join-hint');
        if (hint) hint.classList.add('hidden');
    }

    // ============================================
    // Seat elsewhere (#1193)
    // ============================================

    // A newer tab of this browser took the seat (the server rebinds a player
    // to the newest socket). This tab used to keep the broadcasts but not
    // its own question, and sat on an empty skeleton.
    function handleSessionMoved() {
        endJoinPending();
        state.movedName = state.playerName;
        dropIdentity();
        state.sessionMoved = true;
        if (state.reconnectTimer) { clearTimeout(state.reconnectTimer); state.reconnectTimer = null; }
        _releaseWakeLock();
        if (game && game.stopFrozenOverlay) game.stopFrozenOverlay();
        if (pu.hideReconnectingOverlay) pu.hideReconnectingOverlay();
        clearGameChrome();
        pu.updateConnectionIndicator('disconnected', { noRetry: true });
        if (state.ws) {
            state.intentionalLeave = true;
            try { state.ws.close(); } catch (e) { /* already gone */ }
        }
        showSessionChoice('moved', '');
    }

    var SESSION_CHOICES = {
        moved: { title: 'session.movedTitle', primary: 'session.playHere' },
        stale: { title: 'session.continueAs', primary: 'session.continue' }
    };
    var _sessionChoice = null;

    function showSessionChoice(kind, name) {
        var keys = SESSION_CHOICES[kind];
        var t = _t();
        var params = kind === 'stale' ? { name: name } : null;
        _sessionChoice = kind;
        var title = document.getElementById('session-title');
        if (title) {
            title.setAttribute('data-i18n', keys.title);
            if (params) title.setAttribute('data-i18n-params', JSON.stringify(params));
            else title.removeAttribute('data-i18n-params');
            title.textContent = t(keys.title, params || undefined);
        }
        var primary = document.getElementById('session-primary-btn');
        if (primary) {
            primary.setAttribute('data-i18n', keys.primary);
            primary.textContent = t(keys.primary);
        }
        pu.showView('session-view');
    }

    function _sessionPrimary() {
        var stored = pu.getSession();
        if (_sessionChoice === 'moved') {
            // Take the seat back: a fresh page reconnects by the stored
            // token, and the other tab is told in turn. Only while the
            // stored seat is still the one this tab had.
            if (stored.token && stored.name === state.movedName) {
                location.reload();
            } else {
                _sessionSomeoneElse();
            }
            return;
        }
        // 'stale': the guest is who the phone remembers.
        _sessionChoice = null;
        state.staleConfirmed = true;
        if (!stored.token) { _showEmptyJoin(); return; }
        pu.showView('loading-view');
        if (state.ws && state.ws.readyState === WebSocket.OPEN) {
            send('reconnect', { session_token: stored.token, name: stored.name });
        } else {
            connect();
        }
    }

    function _sessionSomeoneElse() {
        if (_sessionChoice === 'moved') {
            // The stored seat is the other tab's; leave it alone and stop
            // this tab from reading it on its next connect.
            state.sessionMoved = false;
            state.ignoreStoredSession = true;
            pu.updateConnectionIndicator('connecting');
        } else {
            pu.clearSession();
            dropIdentity();
        }
        _sessionChoice = null;
        _showEmptyJoin();
        connect();
    }

    function _showEmptyJoin() {
        hideJoinHint();
        if (els.nameInput) els.nameInput.value = '';
        if (els.joinBtn) {
            els.joinBtn.textContent = _t()('join.joinButton');
            els.joinBtn.disabled = true;
        }
        pu.showView('join-view');
        if (els.nameInput && typeof els.nameInput.focus === 'function') els.nameInput.focus();
    }

    function setupSessionChoice() {
        var primary = document.getElementById('session-primary-btn');
        var other = document.getElementById('session-other-btn');
        if (primary) primary.addEventListener('click', _sessionPrimary);
        if (other) other.addEventListener('click', _sessionSomeoneElse);
    }

    // Put the join form back in a usable state AND leave the reason on
    // screen. The toast alone fades after three seconds and takes the reason
    // with it (#426); the button alone says nothing at all (#729).
    // Returns the text shown so the caller can reuse it for the toast.
    function showJoinRefusal(code, serverMessage) {
        endJoinPending();
        var t = _t();
        var text = joinRefusalText(code, serverMessage);

        if (JOIN_REFUSALS_CLEARING_NAME.indexOf(code) !== -1) {
            forgetIdentity();
            // A refusal can arrive on an auto-rejoin, with the guest sitting
            // behind the reconnecting overlay or on the lobby. Put them back
            // on the form the message belongs to.
            if (pu.hideReconnectingOverlay) pu.hideReconnectingOverlay();
            state.isReconnecting = false;
            state.reconnectAttempts = 0;
            pu.showView('join-view');
        }

        if (els.joinBtn) {
            els.joinBtn.disabled = false;
            els.joinBtn.textContent = code === 'NO_CONNECTION'
                ? t('connection.retryConnection')
                : t('join.joinButton');
        }
        if (els.nameInput) els.nameInput.style.borderColor = 'var(--color-error)';
        // The input's aria-describedby target: persistent and announced to
        // screen readers, cleared on the next keystroke (setupJoinForm).
        var vmsg = document.getElementById('name-validation-msg');
        if (vmsg) {
            vmsg.textContent = text;
            vmsg.classList.remove('hidden');
        }
        return text;
    }

    // ============================================
    // Join Form
    // ============================================

    function setupJoinForm() {
        if (!els.nameInput || !els.joinBtn) return;

        els.nameInput.addEventListener('input', function () {
            var result = pu.validateName(this.value);
            els.joinBtn.disabled = !result.valid;
            // Clear a stale join-error reason (#426) once the user edits the
            // name again, and drop the red border set by handleError.
            var vmsg = document.getElementById('name-validation-msg');
            if (vmsg && vmsg.textContent) {
                vmsg.textContent = '';
                vmsg.classList.add('hidden');
            }
            this.style.borderColor = '';
        });

        els.joinBtn.addEventListener('click', handleJoinClick);

        els.nameInput.addEventListener('keydown', function (e) {
            if (e.key === 'Enter' && !els.joinBtn.disabled) {
                els.joinBtn.click();
            }
        });
    }

    function handleJoinClick() {
        var result = pu.validateName(els.nameInput.value);
        if (!result.valid) return;

        // Setting the name here is load-bearing: the onOpen handler below
        // auto-sends the join off state.playerName when the socket wasn't
        // open at click time, and player-utils gates its whole reconnect
        // loop on it. So the ordering stays; what changes (#729) is that the
        // refusal path no longer *infers* "we are joining" from the absence
        // of a name — beginJoinPending() says so outright.
        beginJoinPending();
        state.playerName = result.name;
        els.joinBtn.disabled = true;
        els.joinBtn.textContent = t('join.joining');

        if (state.ws && state.ws.readyState === WebSocket.OPEN) {
            var joinMsg = { name: result.name };
            // Admin self-join: server trusts `is_admin: true` in the
            // join message (Beatify pattern). No token validation in
            // this path — see player-core.js connect() for rationale.
            var isAdminSelfJoin = new URLSearchParams(location.search).get('admin') === 'true';
            if (isAdminSelfJoin) {
                state.isAdmin = true;
            }
            if (state.isAdmin) {
                joinMsg.is_admin = true;
                // #358: attach the admin session token (fail-soft) so a crown
                // transfer from a stale admin slot can be authorised.
                var _at = QuizifyUtils.readAdminToken();
                if (_at) joinMsg.admin_token = _at;
            }
            send('join', joinMsg);
        } else {
            // WS not open at click time (initial connect still pending, or
            // dropped) — kick off a (re)connect. state.playerName is now
            // set, so the onOpen handler auto-sends the join. Without this
            // the join button would hang on "Joining…" forever.
            connect();
        }
    }

    // ============================================
    // Retry Connection
    // ============================================

    function retryConnection() {
        // #1182: "Connect now" cuts the pending backoff short. The screen
        // stays where it is: the snapshot that follows a successful
        // reconnect routes to the right view by itself.
        if (state.reconnectTimer) {
            clearTimeout(state.reconnectTimer);
            state.reconnectTimer = null;
        }
        state.reconnectAttempts = 0;
        connect();
    }

    function setupRetryConnection() {
        var retryBtn = document.getElementById('retry-connection-btn');
        if (retryBtn) {
            retryBtn.addEventListener('click', retryConnection);
        }
        // #983: the connection dot offers the same action the host's has had
        // since #290. Same function, so the two entry points cannot drift.
        pu.setConnectionRetry(retryConnection);
    }

    // ============================================
    // Admin Controls Wiring
    // ============================================

    // ============================================
    // Back gesture (#1183)
    // ============================================
    //
    // Android's back button (or the edge swipe) left the page — open sheets
    // and all — and for a guest who came by QR camera it closed the tab: the
    // game was gone. Now one history entry stands in front of the page while
    // this phone is in a game. Back closes the topmost sheet first; mid-game
    // it asks "Leave the game?" (the session stays, so a new scan brings the
    // guest back by token); in the lobby or on the end screen it leaves as
    // before.
    var BACK_SHEETS = ['guest-reset-modal', 'powerup-target-modal', 'image-zoom-overlay',
        'invite-modal', 'qr-modal'];
    var MID_GAME_PHASES = {
        WAGER_ACTIVE: true, QUESTION_ACTIVE: true, PLAYING: true, ANSWER_REVEAL: true,
        PAUSED: true, LIGHTNING: true, LIGHTNING_RECAP: true, HOT_SEAT_AUCTION: true,
        HOT_SEAT: true, HOT_SEAT_REVEAL: true
    };
    var _backGuard = false;
    // Set by "Leave": from then on back belongs to the browser, so the next
    // press closes a QR tab that has no page behind this one.
    var _leaving = false;

    function armBackGuard() {
        if (_backGuard || _leaving || !state.playerName) return;
        if (!window.history || typeof window.history.pushState !== 'function') return;
        try {
            window.history.pushState({ quizifyBack: true }, '');
            _backGuard = true;
        } catch (e) { /* a sandboxed frame: back stays the browser's */ }
    }

    function _openBackSheet() {
        for (var i = 0; i < BACK_SHEETS.length; i++) {
            var el = document.getElementById(BACK_SHEETS[i]);
            if (el && !el.classList.contains('hidden')) return el;
        }
        return null;
    }

    function handleBack() {
        _backGuard = false;   // the browser just took the guard entry away
        if (_openBackSheet()) {
            // Every sheet already closes on Esc; back is the same request.
            document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
            armBackGuard();
            return;
        }
        if (state.playerName && MID_GAME_PHASES[state.currentPhase]) {
            var asked = confirmThen(null, 'leave', function () {
                _leaving = true;
                window.history.back();
            }, armBackGuard);
            if (asked) return;
        }
        // Lobby, end screen, or no game: back means back.
        window.history.back();
    }

    function setupBackGesture() {
        window.addEventListener('popstate', handleBack);
    }

    function setupAdminControls() {
        // Skip question
        var skipBtn = document.getElementById('skip-question-btn');
        if (skipBtn) {
            skipBtn.addEventListener('click', function () {
                pu.hostStep(skipBtn, send, 'admin_skip');
            });
        }

        // Next round (from admin bar)
        var nextRoundAdminBtn = document.getElementById('next-round-admin-btn');
        if (nextRoundAdminBtn) {
            nextRoundAdminBtn.addEventListener('click', function () {
                pu.hostStep(nextRoundAdminBtn, send, 'next_round');
            });
        }

        // End game
        // #1183: End reaches every guest and nothing brings the game back,
        // so it asks first, in the console's words.
        var endGameBtn = document.getElementById('end-game-btn');
        if (endGameBtn) {
            endGameBtn.addEventListener('click', function () {
                confirmThen(endGameBtn, 'end', function () { send('end_game', {}); });
            });
        }

        // Pause / resume — toggled by handleGameState based on phase.
        var pauseBtn = document.getElementById('pause-game-btn');
        if (pauseBtn) {
            pauseBtn.addEventListener('click', function () { pu.hostStep(pauseBtn, send, 'pause_game'); });
        }
        var resumeBtn = document.getElementById('resume-game-btn');
        if (resumeBtn) {
            resumeBtn.addEventListener('click', function () { pu.hostStep(resumeBtn, send, 'resume_game'); });
        }

        // Next round (from reveal view)
        var nextRoundBtn = document.getElementById('next-round-btn');
        if (nextRoundBtn) {
            nextRoundBtn.addEventListener('click', function () {
                pu.hostStep(nextRoundBtn, send, 'next_round');
            });
        }

        // #1558: "Hold" on a reveal that counts down. The server's
        // auto_advance frame takes the button away and says "On hold".
        var holdBtn = document.getElementById('hold-auto-advance-btn');
        if (holdBtn) {
            holdBtn.addEventListener('click', function () { send('hold_auto_advance', {}); });
        }

        // #1560: "Void question" under the answer, on the normal reveal and
        // on the Hot Seat settlement. Opening the sheet holds the reveal's
        // countdown; closing it without voiding starts it over.
        [['void-question-btn', 'void'], ['hotseat-void-btn', 'voidHotSeat']].forEach(function (pair) {
            var voidBtn = document.getElementById(pair[0]);
            if (!voidBtn) return;
            voidBtn.addEventListener('click', function () {
                send('void_question', { stage: 'hold' });
                confirmThen(voidBtn, pair[1], function () {
                    var box = document.getElementById('void-also-flag');
                    send('void_question', { stage: 'confirm', report: !!(box && box.checked) });
                }, function () {
                    send('void_question', { stage: 'release' });
                }, { n: voidBtn.getAttribute('data-round') || '' });
            });
        });

        // End game from the reveal page's sticky admin bar. Same server
        // semantics as end-game-btn — added because the redesign moved
        // the admin actions to a bottom-sticky bar on the reveal page.
        var endFromReveal = document.getElementById('end-game-from-reveal-btn');
        if (endFromReveal) {
            endFromReveal.addEventListener('click', function () {
                confirmThen(endFromReveal, 'end', function () { send('end_game', {}); });
            });
        }
    }

    // ============================================
    // Reaction Bar Wiring
    // ============================================

    function setupReactionBar() {
        var reactionBtns = document.querySelectorAll('.reaction-btn');
        reactionBtns.forEach(function (btn) {
            btn.addEventListener('click', function () {
                var emoji = btn.dataset.emoji;
                if (emoji) {
                    send('reaction', { emoji: emoji });
                    btn.classList.add('reaction-btn--sent');
                    setTimeout(function () {
                        btn.classList.remove('reaction-btn--sent');
                    }, 500);
                }
            });
        });
    }

    // ============================================
    // Initialization
    // ============================================

    // ============================================
    // Sound Toggle (header speaker button)
    // ============================================

    // Header toggles paint their own aria-label from JS, so they are invisible
    // to initPageTranslations() (which only walks data-i18n* attributes). i18n
    // loads asynchronously and init() runs first, so at first paint both
    // buttons announce the raw key — a screen reader literally says
    // "game dot sound mute". These refs let _flushToggleLabels() repaint them
    // once translations land, the same way _flushPendingTitle() repairs the
    // page title. (#372)
    var _renderSoundToggle = null;
    var _renderA11yToggle = null;

    // ============================================
    // Per-player UI language (#492)
    // ============================================

    // Set only when the player taps a flag chip. Its presence — not its value
    // — is what marks the language as *chosen* rather than *detected*, and
    // that distinction is the whole feature: see _syncServerLanguage below.
    var PLAYER_LANG_KEY = 'quizify-player-lang';

    function _storedPlayerLang() {
        try {
            return window.localStorage.getItem(PLAYER_LANG_KEY) || null;
        } catch (e) {
            return null;
        }
    }

    function _markActiveLangChip() {
        var group = document.getElementById('player-lang-chips');
        if (!group || !window.QuizifyI18n) return;
        var active = QuizifyI18n.getLanguage();
        group.querySelectorAll('.chip').forEach(function (chip) {
            chip.classList.toggle('active', chip.dataset.value === active);
            chip.setAttribute('aria-pressed', chip.dataset.value === active ? 'true' : 'false');
        });
    }

    // Apply the server's game language to this phone — unless the player has
    // picked one. Before #492 this was unconditional, with the reasoning that
    // "a German game shows German labels even if the player's browser is
    // English". That is still the right default, but it also meant every
    // incoming game_state would stamp over a deliberate choice within
    // milliseconds, so a picker without this guard would look broken rather
    // than absent.
    function _syncServerLanguage(msg) {
        if (!msg.language || !window.QuizifyI18n) return false;
        if (_storedPlayerLang()) return false;
        if (QuizifyI18n.getLanguage() === msg.language) return false;
        QuizifyI18n.setLanguage(msg.language).then(function () {
            QuizifyI18n.initPageTranslations();
            _markActiveLangChip();
            // #1055: the two header toggles paint their own aria-label and
            // title, out of the sweep's reach. The picker below has always
            // repainted them; the game language arriving did not, so a
            // German browser in an English game kept announcing
            // "Soundeffekte stummschalten" for the whole evening.
            _flushToggleLabels();
            updatePageTitle(msg.phase, msg);
        });
        return true;
    }

    function setupLanguagePicker() {
        var group = document.getElementById('player-lang-chips');
        if (!group) return;
        // An unsubstituted token means the page was served by something that
        // doesn't know about {{UI_LANGUAGE_CHIPS}}; hide the row rather than
        // showing the raw braces.
        if (group.textContent.indexOf('{{') !== -1) {
            group.classList.add('hidden');
            return;
        }
        if (!group.querySelector('.chip') || !window.QuizifyI18n) {
            group.classList.add('hidden');
            return;
        }

        group.addEventListener('click', function (e) {
            var chip = e.target.closest('.chip');
            if (!chip || !chip.dataset.value) return;
            var code = chip.dataset.value;
            if (code === QuizifyI18n.getLanguage()) return;
            try {
                window.localStorage.setItem(PLAYER_LANG_KEY, code);
            } catch (_e) { /* private mode: choice holds for this page view */ }
            QuizifyI18n.setLanguage(code).then(function () {
                QuizifyI18n.initPageTranslations();
                _markActiveLangChip();
                _flushToggleLabels();
            });
        });
    }

    function _flushToggleLabels() {
        if (_renderSoundToggle) _renderSoundToggle();
        if (_renderA11yToggle) _renderA11yToggle();
    }

    function setupSoundToggle() {
        var btn = document.getElementById('sound-toggle-btn');
        var snd = window.QuizifyPlayerSound;
        if (!btn) return;
        if (!snd) { btn.classList.add('hidden'); return; }

        function render() {
            var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
            var muted = snd.isMuted();
            btn.textContent = muted ? '🔇' : '🔊';
            btn.classList.toggle('is-muted', muted);
            btn.setAttribute('aria-pressed', muted ? 'true' : 'false');
            var label = muted ? t('game.soundUnmute') : t('game.soundMute');
            btn.setAttribute('aria-label', label);
            btn.setAttribute('title', label);
        }

        btn.addEventListener('click', function () {
            snd.toggleMute();
            render();
        });
        _renderSoundToggle = render;
        render();
    }

    // Accessibility mode (#372). Mirrors setupSoundToggle above: same header
    // furniture, same aria-pressed contract, preference owned by the module.
    function setupA11yToggle() {
        var btn = document.getElementById('a11y-toggle-btn');
        var a11y = window.QuizifyA11y;
        if (!btn) return;
        if (!a11y) { btn.classList.add('hidden'); return; }

        function render() {
            var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
            var on = a11y.isEnabled();
            btn.classList.toggle('is-on', on);
            btn.setAttribute('aria-pressed', on ? 'true' : 'false');
            var label = on ? t('a11y.modeOff') : t('a11y.modeOn');
            btn.setAttribute('aria-label', label);
            btn.setAttribute('title', label);
        }

        btn.addEventListener('click', function () {
            a11y.toggle();
            render();
        });
        _renderA11yToggle = render;
        render();
    }

    function init() {
        pu.paintUiIcons();
        setupJoinForm();
        lobby.init(send);
        if (team) team.setupLobby(send);
        setupRetryConnection();
        setupAdminControls();
        setupBackGesture();
        setupReactionBar();
        setupSoundToggle();
        setupA11yToggle();
        setupLanguagePicker();
        setupResetAffordance();
        pu.setupCollapsibles();
        if (lightning) { lightning.setSend(send); lightning.init(); }

        // Answer button clicks
        var answerButtons = document.getElementById('answer-buttons');
        if (answerButtons) {
            answerButtons.addEventListener('click', function (e) {
                var btn = e.target.closest('.answer-btn');
                if (!btn || btn.disabled) return;
                var index = parseInt(btn.dataset.index, 10);
                if (isNaN(index)) return;
                // #696: while the seat holder is answering, the same grid
                // means hot_seat_answer. This used to be an inline onclick on
                // replacement buttons, which shadowed this handler and left
                // the grid unusable for every later round.
                if (hotSeat && hotSeat.handleSeatAnswerClick &&
                    hotSeat.handleSeatAnswerClick(index)) {
                    return;
                }
                game.handleAnswerClick(index, send);
            });
        }

        // Power-up button — freeze/steal open a target picker; the rest fire
        // immediately. Server still falls back to a random opponent if
        // target_player_id is null, so even older clients keep working.
        var powerupBtn = document.getElementById('powerup-btn');
        if (powerupBtn) {
            powerupBtn.addEventListener('click', function () {
                if (!myPowerUp || (game && game.isTimeUp && game.isTimeUp())) return;  // #1174
                if (game && game.powerupNeedsTarget && game.powerupNeedsTarget(myPowerUp)) {
                    game.openTargetPicker(myPowerUp, function (targetName) {
                        send('use_powerup', { target_player_id: targetName });
                    }, _lastRoster);
                } else {
                    send('use_powerup', { target_player_id: null });
                }
            });
        }

        // Auto-fill name from URL param ?name=... (admin self-join)
        var urlParams = new URLSearchParams(location.search);
        var prefilledName = urlParams.get('name');
        if (prefilledName && els.nameInput) {
            els.nameInput.value = prefilledName;
            els.joinBtn.disabled = false;
            // Set state.playerName so the auto-join path fires on WS open
            // (otherwise the user has to click the button manually).
            state.playerName = prefilledName;
        }

        // Check if admin via URL param
        if (urlParams.get('admin') === 'true') {
            state.isAdmin = true;
            // #1212: the host's seat stays in this tab, never in the
            // session every tab of the browser shares.
            if (window.QuizifyClientCore && window.QuizifyClientCore.useHostSeat) {
                window.QuizifyClientCore.useHostSeat();
            }
        }

        // i18n init. A stored per-player choice (#492) wins over browser
        // detection — init() falls back to detectBrowserLanguage() when given
        // nothing, which is what every player without a choice still gets.
        if (window.QuizifyI18n) {
            QuizifyI18n.init(_storedPlayerLang() || undefined).then(function () {
                QuizifyI18n.initPageTranslations();
                _markActiveLangChip();
                // game_state may have already arrived before i18n loaded;
                // re-fire the title update so we don't sit on the stale
                // "— Beitreten" forever (see updatePageTitle for the why).
                _flushPendingTitle();
                // Same race for the header toggles, whose accessible names are
                // set from JS rather than data-i18n attributes (#372).
                _flushToggleLabels();
            });
        }

        // Always show join-view immediately — don't wait for WS.
        // For pre-filled names (admin self-join), the form is visible but
        // auto-submit fires once WS opens. Prevents a blank screen on slow
        // connections such as Nabu Casa remote access.
        pu.showView('join-view');
        if (els.joinBtn) els.joinBtn.disabled = true;

        // Connect WebSocket. #1182 L9: 'connecting', not 'reconnecting' —
        // nothing can be re-established before the first connection.
        pu.updateConnectionIndicator('connecting');
        connect();

        // Fallback: if WS hasn't opened after 10s, re-enable join button with error hint
        _wsOpenTimeout = setTimeout(function () {
            if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
                // #729: say WHY, persistently. The per-IP connection cap
                // refuses the upgrade with an HTTP 429 the WebSocket API
                // never surfaces, so a relabelled button was the guest's
                // only clue that anything had gone wrong.
                var vmsgConn = document.getElementById('name-validation-msg');
                if (vmsgConn) {
                    vmsgConn.textContent = joinRefusalText('NO_CONNECTION', null);
                    vmsgConn.classList.remove('hidden');
                }
                if (els.joinBtn) {
                    var tRetry = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
                    els.joinBtn.disabled = false;
                    els.joinBtn.textContent = tRetry('connection.retryConnection');
                    els.joinBtn.addEventListener('click', function retryOnce() {
                        els.joinBtn.removeEventListener('click', retryOnce);
                        els.joinBtn.disabled = true;
                        els.joinBtn.textContent = tRetry('join.joinButton');
                        state.reconnectAttempts = 0;
                        connect();
                    }, { once: true });
                }
                pu.updateConnectionIndicator('disconnected');
            }
        }, 10000);

        // Auto-join if name was pre-filled
        if (prefilledName) {
            var autoJoinInterval = setInterval(function () {
                if (state.ws && state.ws.readyState === WebSocket.OPEN) {
                    clearInterval(autoJoinInterval);
                    els.joinBtn.click();
                }
            }, 200);
            setTimeout(function () { clearInterval(autoJoinInterval); }, 5000);
        }

        // #1182 L11: the network coming back is as good a moment as the page
        // coming back. Without this the phone sat out up to 30 s of backoff
        // after the wifi had already returned.
        window.addEventListener('online', function () {
            if (document.visibilityState === 'hidden') return;
            var ws = state.ws;
            if (pu.hasSeatToResume() && (!ws || ws.readyState === WebSocket.CLOSING ||
                    ws.readyState === WebSocket.CLOSED)) {
                retryConnection();
            }
        });

        // iOS Safari reconnect on foreground
        document.addEventListener('visibilitychange', function () {
            if (document.visibilityState === 'visible') {
                var ws = state.ws;
                if (!ws || ws.readyState === WebSocket.CLOSING || ws.readyState === WebSocket.CLOSED) {
                    if (pu.hasSeatToResume()) {
                        console.log('[Quizify] Page visible, WS dead \u2014 reconnecting.');
                        retryConnection();
                    }
                }
                // The OS releases wake locks when the tab hides \u2014 re-acquire
                // when the player tabs back in mid-question.
                if (state.currentPhase === 'QUESTION_ACTIVE' || state.currentPhase === 'PLAYING') {
                    _acquireWakeLock();
                }
            }
        });

        // #750: back to a usable join screen after a kick. A full reload, not
        // showView('join-view') — the server closed our socket, so the join
        // button on a re-shown form would have nothing to send on. The query
        // string is dropped on purpose: a leftover ?name=/?reconnect=1 would
        // aim the fresh page straight back at the identity we just discarded.
        setupSessionChoice();

        var kickedRejoinBtn = document.getElementById('kicked-rejoin-btn');
        if (kickedRejoinBtn) {
            kickedRejoinBtn.addEventListener('click', function () {
                location.href = location.pathname;
            });
        }

        // Safety watchdog against a blank screen. Several edges can leave the
        // player with no visible view: a dead-reconnect URL
        // (?name=X&admin=true&reconnect=1) whose join yields no game_state
        // (neither reconnect_failed #227 nor the game_state default #228 fire),
        // OR a reconnect into a live LIGHTNING round where the lightning view
        // is never shown (game_state phase is set but every .view stays
        // hidden). A few seconds after boot, if NO real view has rendered
        // (still on loading or nothing) — regardless of phase — fall back to
        // the join screen so there's always a way forward instead of blank.
        setTimeout(function () {
            var visible = [].slice.call(document.querySelectorAll('.view'))
                .find(function (e) { return e.offsetParent !== null; });
            var stuck = !visible || visible.id === 'loading-view';
            if (stuck) {
                pu.showView('join-view');
            }
        }, 4000);
    }

    // ============================================
    // Boot
    // ============================================

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    // ============================================
    // Export
    // ============================================

    window.QuizifyPlayer = {
        init: init,
        send: send,
        // #981: player-end.js's "New game" is the fifth place that drops this
        // phone's identity, and it lives in another module. Exported so there
        // is still only one spelling of it.
        forgetIdentity: forgetIdentity,
        // #1183: player-end.js's "New game" asks through the same sheet.
        confirmThen: confirmThen
    };

    // #215: hook for sw-update.js — is the player screen idle enough that a
    // service-worker-triggered reload won't interrupt anything? Idle = join,
    // lobby, the per-round reveal, the lightning recap, and the finale end
    // screen. NOT idle during a live question, a live lightning round, or a
    // paused game (resuming reloads straight back into a question).
    window.quizifyIsIdleForReload = function () {
        switch (state.currentPhase) {
            case 'QUESTION_ACTIVE':
            case 'PLAYING':
            case 'LIGHTNING':
            case 'HOT_SEAT_AUCTION':
            case 'HOT_SEAT':
            case 'PAUSED':
                return false;
            default:
                // LOBBY, ANSWER_REVEAL/REVEAL, LIGHTNING_RECAP, FINALE/END,
                // and the pre-join state.
                return true;
        }
    };

})();
