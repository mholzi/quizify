/**
 * Quizify — Admin panel: live control (#1344). The per-phase handlers for a
 * running game, lightning round, hot seat, scoreboard and finale.
 */

(function () {
    'use strict';

    // Wired by admin.js through bind(): the core owns this and hands it over.
    var _c = null;
    var _loadCustomPresets;
    var _readTtsConfig;
    var _populateEntitySelect;
    var _setRoomChannel;
    var _loadTtsEntities;
    var _populateHouseEntities;
    var _readHouseConfig;
    var _loadHouseEntities;
    var renderLobbyPlayers;
    var redirectToPlayer;
    var views;
    var _renderNextGameCard;
    var showView;
    var initJoinUrl;
    var _rememberLobby;
    var adminTimer;
    var els;
    var _t;
    var _tOr;
    var send;



    // ---- Phase handlers ----

    function _rosterHasName(players, name) {
        return window.QuizifyRenderShared.rosterList(players).some(function (p) {
            return (typeof p === 'string' ? p : (p && p.name)) === name;
        });
    }

    function handleGameState(msg) {
        _c.currentPhase = msg.phase;
        if (msg.admin_session_token) {
            QuizifyUtils.writeAdminToken(msg.admin_session_token);
            // #433: load the saved presets once the token exists. Doing it on
            // page load instead would race the token's arrival and 401 —
            // exactly the failure #501 chased for the entity dropdowns.
            if (!window.QuizifyAdminSetup._presetsLoaded) {
                window.QuizifyAdminSetup._presetsLoaded = true;
                _loadCustomPresets();
            }
        }
        // The admin-connect frame now carries the TTS-engine + media-player
        // lists directly (server-side, over this already-authenticated socket),
        // so the narration dropdowns (#281) populate WITHOUT the separate
        // admin-token-gated /api/quizify/tts-entities fetch racing the token's
        // arrival (#356/#501 were a fragile refetch band-aid for exactly that
        // race). Populate straight from the payload and mark loaded. An empty
        // array is still "present" (JS: [] is truthy), so a host with no
        // TTS/media_player entities correctly shows "None found".
        if ((msg.tts_entities || msg.media_players) && window.QuizifyAdminHouse._ttsEls && window.QuizifyAdminHouse._ttsEls.engine) {
            var _ttsCfg = _readTtsConfig();
            _populateEntitySelect(window.QuizifyAdminHouse._ttsEls.engine, msg.tts_entities || [], _ttsCfg.tts_entity);
            // #1185 P10: no engine anywhere → the voice column says "set up".
            if (Array.isArray(msg.tts_entities)) _setRoomChannel('voice', msg.tts_entities.length > 0);
            _populateEntitySelect(window.QuizifyAdminHouse._ttsEls.speaker, msg.media_players || [], _ttsCfg.media_player);
            window.QuizifyAdminHouse._ttsEntitiesLoaded = true;
        } else if (msg.admin_session_token && !window.QuizifyAdminHouse._ttsEntitiesLoaded && window.QuizifyAdminHouse._ttsEls && window.QuizifyAdminHouse._ttsEls.engine) {
            // Fallback for an older server that doesn't send the lists on the
            // admin frame: now that the token is stored, refetch over HTTP once.
            _loadTtsEntities(_readTtsConfig());
        }
        // House Plays Along entity lists (#494) ride the same admin-connect
        // frame — {lights, media_players, scenes}, each item {entity_id,
        // friendly_name}. Same one-shot-guard + HTTP fallback as the TTS lists.
        if (msg.house_entities && window.QuizifyAdminHouse._houseEls && window.QuizifyAdminHouse._houseEls.lightList) {
            _populateHouseEntities(msg.house_entities, _readHouseConfig());
        } else if (msg.admin_session_token && !window.QuizifyAdminHouse._houseEntitiesLoaded && window.QuizifyAdminHouse._houseEls && window.QuizifyAdminHouse._houseEls.lightList) {
            _loadHouseEntities(_readHouseConfig());
        }
        // #804: teams ride the snapshot (#365), so a host screen that connects
        // late — or reloads mid-lobby — still shows who is playing with whom.
        if (msg.teams) window.QuizifyAdminSetup._lobbyTeams = msg.teams;
        // #1156: a reload in the lobby after "Join as Player" lost
        // _adminJoinedAs while the roster still seated the host. The stored
        // name plus a roster that lists it is the proof the seat is still
        // ours, so take it back before the roster is drawn (the button state
        // depends on it).
        if (msg.phase === 'LOBBY' && !_c._adminJoinedAs && msg.players) {
            var _seat = sessionStorage.getItem('quizify_admin_name');
            if (_seat && _rosterHasName(msg.players, _seat)) _c._adminJoinedAs = _seat;
        }
        var nextGameCard = document.getElementById('lobby-next-game');
        if (nextGameCard && msg.phase !== 'LOBBY') {
            nextGameCard.classList.add('hidden');
            delete nextGameCard.dataset.packsEdited; // #1402
        }
        // #1402: once the host re-picked packs, the form beats the snapshot.
        if (nextGameCard && !nextGameCard.dataset.packsEdited) {
            nextGameCard.dataset.packs = JSON.stringify(msg.next_game_packs || null);
        }
        if (msg.players) renderLobbyPlayers(msg.players);
        // #1182 L4: a restart mid-game threw the game away; say so in the
        // lobby until the next game starts (the server clears it then).
        var restartNotice = document.getElementById('lobby-restart-notice');
        if (restartNotice) {
            restartNotice.classList.toggle('hidden',
                !(msg.phase === 'LOBBY' && msg.interrupted_game));
        }

        // If game is running and we have a stored name, redirect to player.html
        if (msg.phase !== 'LOBBY' && msg.phase !== 'FINALE') {
            var savedName = _c._adminJoinedAs || sessionStorage.getItem('quizify_admin_name');
            if (savedName && !_c._redirecting) {
                redirectToPlayer(savedName);
                return;
            }
        } else if (!_c._adminJoinedAs) {
            // Game is in lobby or over and admin hasn't actively joined as
            // a player in this session — clear any stale name so we don't
            // accidentally redirect on the next phase change. When
            // _adminJoinedAs IS set (admin clicked "Als Spieler beitreten"
            // and is waiting in the lobby), we MUST keep the name so the
            // redirect fires when they hit Spiel starten.
            sessionStorage.removeItem('quizify_admin_name');
        }

        switch (msg.phase) {
            case 'LOBBY':
                // Stay on whatever view is currently active (setup or
                // lobby) instead of forcing setup. If admin loaded the
                // page while game was running and it has since been
                // reset, leave them on setup so they can configure.
                if (views.finale && views.finale.classList.contains('active')) {
                    // #1326: "Next game" from the finale. Seats and sessions
                    // are kept server-side; show the lobby with the card and
                    // remember it, so a reload comes back here.
                    _renderNextGameCard(true);
                    showView('lobby');
                    initJoinUrl();
                    _rememberLobby();
                } else if (views.lobby.classList.contains('active') ||
                    views.game.classList.contains('active')) {
                    showView('lobby');
                }
                break;
            case 'QUESTION_ACTIVE':
                if (msg.question) {
                    handleQuestionStarted({
                        question_text: msg.question.text,
                        correct_answer: '',
                        timer_duration: msg.question.time_limit,
                        round_num: msg.round,
                        total_rounds: msg.total_rounds,
                    });
                    // #1017: resume_game (and any reconnect) arrives as this
                    // snapshot. Draw what is left of the clock, not a full
                    // bar for a question that has been running.
                    if (typeof msg.question.time_remaining === 'number') {
                        adminTimer.update(msg.question.time_remaining);
                    }
                }
                if (msg.leaderboard) renderLeaderboard(els.gameLeaderboard, msg.leaderboard);
                break;
            case 'PAUSED':
                // #1017: the pause is the host's own doing, so the host page
                // has to show the way out of it. The server stops the ticks,
                // which leaves the clock where it froze; Resume and End are
                // the two things the phase accepts.
                showView('game');
                if (els.nextQuestionBtn) els.nextQuestionBtn.classList.add('hidden');
                if (els.endGameBtn) els.endGameBtn.classList.remove('hidden');
                setLiveControls('PAUSED');
                // #1558: where the game stands and where the clock stopped —
                // a pause can now come from the betting window or a detour.
                var pausedWhere = document.getElementById('admin-paused-where');
                if (pausedWhere && window.QuizifyRenderShared) {
                    pausedWhere.textContent =
                        window.QuizifyRenderShared.pauseWhereText(msg.pause_where);
                }
                if (msg.leaderboard) renderLeaderboard(els.gameLeaderboard, msg.leaderboard);
                break;
            case 'ANSWER_REVEAL':
                // #846: this was a no-op, on the premise that "the production
                // flow always redirects the host to /quizify/player on game
                // start". That stopped being true when the lobby grew
                // start-without-joining (doStartGameNoJoin) — the same premise
                // #618 had to undo for the LIVE reveal, which is where
                // handleRoundSummary came from. The snapshot path kept it, and
                // a snapshot is what a host page gets when it reopens.
                //
                // So a host whose tab closed mid-game came back to the SETUP
                // screen while the room sat on round 7, and the room stays on
                // the reveal until somebody presses Next — which means every
                // reconnect lands here, every time. Worse, the setup screen is
                // live: Start Game from it silently destroys the running game.
                // Land on the game view and render the reveal the snapshot
                // already carries (server/serializers.py: round_summary).
                var reveal = msg.round_summary || {};
                showView('game');
                if (els.adminRound) {
                    els.adminRound.textContent = _t('admin.questionCounter', {
                        current: msg.round,
                        total: msg.total_rounds,
                    });
                }
                if (els.adminQuestion) {
                    els.adminQuestion.textContent = reveal.question_text || '';
                }
                setDetourDetail('');
                // The live frame's own renderer, so the reconnected host page
                // and the one that never left cannot drift. last_round is the
                // one field the snapshot does not carry; it is derivable, and
                // only decides the button's label.
                handleRoundSummary({
                    correct_answer: reveal.correct_answer,
                    last_round: msg.round >= msg.total_rounds,
                    voided: reveal.voided === true,
                    round: msg.round,
                });
                if (msg.leaderboard) renderLeaderboard(els.gameLeaderboard, msg.leaderboard);
                break;
            case 'WAGER_ACTIVE':
            case 'HOT_SEAT_AUCTION':
            case 'HOT_SEAT':
            case 'HOT_SEAT_REVEAL':
                // #699: this switch had no case for any of them, so a host who
                // started without joining kept looking at the previous
                // question, "Correct: …" and an enabled Next Question that
                // answers ERR_INVALID_ACTION for the ~90 seconds the detour
                // lasts. Show what phase the room is in, and only offer Next
                // where the server actually accepts it.
                showView('game');
                if (msg.hot_seat) {
                    // #879: the snapshot carries the whole detour and the host
                    // page read one field of it. Replay it through the live
                    // handlers instead, the way the television does.
                    renderHotSeatFromSnapshot(msg.hot_seat, msg.round, msg.total_rounds);
                } else {
                    // The wager window, which has no block of its own — and a
                    // Hot Seat phase without one, which the server does not
                    // send. #732: the seat holder's name so the notice can
                    // name who the room is watching, instead of the
                    // second-person hint written for that player's own phone.
                    setDetourNotice(msg.phase, msg.hot_seat && msg.hot_seat.winner);
                }
                if (msg.leaderboard) renderLeaderboard(els.gameLeaderboard, msg.leaderboard);
                break;
            case 'FINALE':
                // Land directly on finale view so the admin sees the
                // result and the "Neues Spiel starten" button without
                // first being shown the (no-op) setup screen. Fixes
                // the lockout where admin clicked Spiel starten and
                // server rejected because phase was already FINALE.
                handleFinale(msg);
                break;
            case 'LIGHTNING':
                // Admin who didn't join as a player watches the lightning
                // round here; admins-as-players were redirected to
                // player.html above (savedName branch). (issue #42)
                _c.currentPhase = 'LIGHTNING';
                showView('lightning');
                if (msg.lightning && msg.lightning.splash_pending) {
                    handleAdminLightningSplash({
                        num_questions: msg.lightning.num_questions,
                        seconds_per_question: msg.lightning.seconds_per_question,
                    });
                } else if (msg.lightning) {
                    handleAdminLightningQuestion({
                        index: msg.lightning.index,
                        num_questions: msg.lightning.num_questions,
                        question_text: msg.lightning.question ? msg.lightning.question.text : '',
                    });
                }
                break;
            case 'LIGHTNING_RECAP':
                _c.currentPhase = 'LIGHTNING_RECAP';
                showView('lightningRecap');
                if (msg.lightning_recap) handleAdminLightningRecap(msg.lightning_recap);
                break;
            default:
                // #846, generalized. Every phase above earns its landing by
                // being listed; the cost of not being listed was the setup
                // screen — offered, mid-game, with a Start Game that wipes the
                // room. (PAUSED used to be the one that reached this; it has
                // its own arm since #1017.) Whatever
                // arrives here, the room is playing, so the host page belongs
                // on the game view and not on an invitation to start over.
                showView('game');
                if (msg.leaderboard) renderLeaderboard(els.gameLeaderboard, msg.leaderboard);
                break;
        }
    }

    // ---- Lightning Round (issue #42) ----

    function _toggleAdminLightningSplash(showSplash) {
        // #285: the host no longer dismisses the splash (no Start button) — it
        // auto-advances server-side. This just swaps the splash/question panes.
        if (els.adminLightningSplash) els.adminLightningSplash.hidden = !showSplash;
        if (els.adminLightningQuestionSection) {
            els.adminLightningQuestionSection.hidden = showSplash;
        }
    }

    function handleAdminLightningSplash(msg) {
        if (_c._redirecting) return;
        msg = msg || {};
        _c.currentPhase = 'LIGHTNING';
        _c._lightningLive = false;
        showView('lightning');
        _toggleAdminLightningSplash(true);
        // #1558: no Pause on the intro; it starts by itself.
        var pauseBtn = document.getElementById('admin-lightning-pause-btn');
        if (pauseBtn) pauseBtn.classList.add('hidden');
        if (els.adminLightningSplashRules) {
            var tFn = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
            var n = (typeof msg.num_questions === 'number') ? msg.num_questions : 5;
            var s = (typeof msg.seconds_per_question === 'number')
                ? Math.round(msg.seconds_per_question) : 15;
            var hint = tFn('lightning.startHint');
            els.adminLightningSplashRules.textContent =
                (hint && hint !== 'lightning.startHint') ? hint
                : (n + ' questions · ' + s + 's each');
        }
    }

    function handleAdminLightningQuestion(msg) {
        if (_c._redirecting) return;
        _c.currentPhase = 'LIGHTNING';
        _c._lightningLive = true;
        showView('lightning');
        _toggleAdminLightningSplash(false);
        // #1558: a Lightning question pauses like any other clock.
        var pauseBtn = document.getElementById('admin-lightning-pause-btn');
        if (pauseBtn) pauseBtn.classList.remove('hidden');
        if (els.adminLightningProgress) {
            els.adminLightningProgress.textContent =
                ((msg.index || 0) + 1) + ' / ' + (msg.num_questions || 5);
        }
        if (els.adminLightningQuestion) {
            els.adminLightningQuestion.textContent = msg.question_text || '';
        }
    }

    function handleAdminLightningRecap(recap) {
        _c.currentPhase = 'LIGHTNING_RECAP';
        showView('lightningRecap');
        if (els.adminLightningRecapLeaderboard) {
            renderLeaderboard(els.adminLightningRecapLeaderboard, recap.leaderboard || []);
        }
        if (els.adminLightningRecapGrid) {
            var questions = recap.questions || [];
            // The results are keyed by entrant — a team's key is its id since
            // #728, so the chip label comes from the names map. Falling back
            // to the key keeps solo players (whose key IS their name) right.
            var names = recap.names || {};
            els.adminLightningRecapGrid.innerHTML = questions.map(function (q, qi) {
                var chips = Object.keys(q.results || {}).map(function (entrant) {
                    var r = q.results[entrant];
                    var mark = r === 'correct' ? '✓' : (r === 'wrong' ? '✗' : '–');
                    return '<span class="lr-admin-chip lr-admin-chip--' + r + '">' +
                        QuizifyUtils.escapeHtml(names[entrant] || entrant) + ' ' + mark + '</span>';
                }).join('');
                return '<div class="lr-admin-row">' +
                    '<div class="lr-admin-q"><span class="lr-admin-qnum">' + (qi + 1) +
                    '.</span> ' + QuizifyUtils.escapeHtml(q.question_text) +
                    ' <span class="lr-admin-correct">→ ' + QuizifyUtils.escapeHtml(q.correct_answer) +
                    '</span></div>' +
                    '<div class="lr-admin-chips">' + chips + '</div></div>';
            }).join('');
        }
    }

    /**
     * The final round's betting window (#656).
     *
     * The host screen shows the same thing the phones do — category, and how
     * many bets are in. Never the amounts: a tally the TV gave away would not
     * be a bet. The opening message carries ``window_duration`` and starts the
     * countdown; the refreshes that arrive with each bet leave it out, so the
     * clock keeps running instead of restarting on every tap.
     */
    /**
     * Tell the host which detour the room is in (#699).
     *
     * The admin tab has no view of its own for the auction, the seat holder's
     * question or the wager window, and it used to keep showing the previous
     * round with a live Next Question that the server refuses. This replaces
     * the stale text and only offers Next where next_round is accepted —
     * HOT_SEAT_REVEAL, which is the one phase the server leaves on it.
     *
     * #732: the host reads host strings. #699 reached for keys that read well
     * in English and happened to exist, and two of them were written for
     * somebody else's screen — `hotSeat.seatedHint` addresses the phone of the
     * person in the chair ("You answer alone; right wins your stake…"), and
     * `hotSeat.sealed` belongs to the auction, so at the *result* stage, next
     * to an enabled Next Question, the host was told the bids were still
     * hidden. The English fallbacks beside those keys said the right thing and
     * never rendered: `_t()` hands back a translation whenever the key exists,
     * so a wrong-but-present key always wins. ``seatHolder`` is the winner's
     * name out of the snapshot's ``hot_seat`` block, which is populated for
     * both HOT_SEAT and HOT_SEAT_REVEAL — the detour is only entered once the
     * chair has actually been won.
     */
    function setDetourNotice(phase, seatHolder) {
        var name = seatHolder ? String(seatHolder) : '';
        var keys = {
            WAGER_ACTIVE: ['wager.hostWindowTitle', null, 'Final round — players are betting'],
            HOT_SEAT_AUCTION: ['hotSeat.auctionTitle', null, 'The chair goes to the highest bid'],
            HOT_SEAT: name
                ? ['hotSeat.hostSeated', { name: name },
                   name + ' has the chair and is answering alone']
                : ['hotSeat.hostSeatedUnknown', null,
                   'Whoever won the chair is answering alone'],
            HOT_SEAT_REVEAL: ['hotSeat.hostSettled', null,
                              'The chair is settled — Next Question continues the game']
        };
        var entry = keys[phase];
        if (els.adminQuestion && entry) {
            // _tOr, not `|| entry[2]`: _t() returns the key itself when no
            // bundle is loaded, so a falsy check never reaches the fallback
            // and the host reads "hotSeat.hostSeated" off the screen.
            els.adminQuestion.textContent = _tOr(entry[0], entry[1], entry[2]);
        }
        if (els.adminCorrect) {
            els.adminCorrect.textContent = '';
            els.adminCorrect.style.display = 'none';
        }
        // Each stage of the detour writes its own second line afterwards; a
        // stale one (the bid count, once the auction is over) would be worse
        // than none.
        setDetourDetail('');
        var advanceable = (phase === 'HOT_SEAT_REVEAL');
        if (els.nextQuestionBtn) {
            els.nextQuestionBtn.classList.toggle('hidden', !advanceable);
        }
        if (els.endGameBtn) els.endGameBtn.classList.remove('hidden');
        setLiveControls(phase);
    }

    /** The detour's second line, under the notice. '' hides it. */
    function setDetourDetail(text) {
        if (!els.adminDetourNote) return;
        els.adminDetourNote.textContent = text || '';
        els.adminDetourNote.style.display = text ? '' : 'none';
    }

    // ---- Hot Seat, live (#832 / #830) ----------------------------------
    //
    // The detour's phase changes are announced by one-shot broadcasts, not by
    // snapshots. The server sends a full `game_state` when the auction opens
    // and not again until the round after it; the chair being won, the seat
    // question and the settlement each arrive as a `hot_seat_*` frame alone.
    // #699 taught `handleGameState` about the three phases, so the host page
    // was right for exactly as long as the snapshot was — it then sat on "The
    // chair goes to the highest bid" for the rest of the detour, and at the
    // end offered no Next Question although HOT_SEAT_REVEAL accepts
    // next_question. Only a reload, which pulls a fresh snapshot, said so
    // (#832, found on hardware during the v1.16.0-RC1 live test).
    //
    // So the host page follows the events as well as the snapshot. Both
    // routes land in `setDetourNotice`, which stays the single place that
    // decides what the notice says and whether Next Question is offered.

    function _setDetourRound(msg) {
        if (!els.adminRound || typeof msg.round_num !== 'number') return;
        els.adminRound.textContent = _t('admin.questionCounter', {
            current: msg.round_num,
            total: msg.total_rounds,
        });
    }

    /** The auction opened: the notice, the round it belongs to, the clock. */
    function handleHotSeatAuction(msg) {
        if (_c._redirecting) return;
        _c.currentPhase = 'HOT_SEAT_AUCTION';
        showView('game');
        _setDetourRound(msg);
        setDetourNotice('HOT_SEAT_AUCTION');
        if (typeof msg.seconds === 'number') adminTimer.start(msg.seconds);
    }

    /**
     * How many have bid — never how much.
     *
     * A blind auction, so the count is the public half (the amounts stay with
     * the bidder until the reveal). It is also the only thing that moves on
     * the host's screen while the room bids: without it the auction looks
     * identical to a frozen page for the whole window.
     */
    function handleHotSeatBidCount(msg) {
        if (_c._redirecting) return;
        setDetourDetail(window.QuizifyRenderShared.hotSeatBidCountText(msg));
    }

    /** Nobody bid. Not a failure — a round that does not happen. */
    function handleHotSeatNoBids() {
        if (_c._redirecting) return;
        showView('game');
        if (els.adminQuestion) {
            els.adminQuestion.textContent = _tOr(
                'hotSeat.noBids', null, 'Nobody bid — carrying on as usual.'
            );
        }
        setDetourDetail('');
        // The server resumes the normal question straight after this, and
        // question_started repaints the screen; until it lands there is
        // nothing here for the host to advance.
        if (els.nextQuestionBtn) els.nextQuestionBtn.classList.add('hidden');
    }

    /** The chair has been won. */
    function handleHotSeatAwarded(msg) {
        if (_c._redirecting) return;
        _c.currentPhase = 'HOT_SEAT';
        showView('game');
        // #804: `winner` is the PERSON in the chair, `entrant` is who pays —
        // their team in team mode. The notice names the person the room is
        // about to watch; the price is charged to the entrant.
        setDetourNotice('HOT_SEAT', msg.winner);
        setDetourDetail(window.QuizifyRenderShared.hotSeatAward(msg).text);
    }

    /**
     * The seat holder's question, on the host's screen too.
     *
     * The host is running the evening: they read the room, and for ninety
     * seconds the only question in play was one they could not see. The
     * answers are deliberately not here — the server sends them to the seat
     * holder alone, and the host page is not a player.
     */
    function handleHotSeatQuestion(msg) {
        if (_c._redirecting) return;
        _c.currentPhase = 'HOT_SEAT';
        showView('game');
        _setDetourRound(msg);
        if (els.adminQuestion) els.adminQuestion.textContent = msg.question || '';
        // The second line is left exactly as the award set it: what the chair
        // cost is what this answer is about to win or lose.
        if (typeof msg.seconds === 'number') adminTimer.start(msg.seconds);
    }

    /** Both windows tick over the same bar the normal round uses. */
    function handleHotSeatTick(msg) {
        if (_c._redirecting) return;
        if (typeof msg.remaining === 'number') adminTimer.update(msg.remaining);
    }

    /**
     * The settlement — and the reason for #832.
     *
     * This is the frame that moves the game into HOT_SEAT_REVEAL, the one
     * phase of the detour where the server accepts `next_question`. Without a
     * case here the host was left with the reset icon and End Game: both
     * throw away the rest of the evening.
     */
    function handleHotSeatResult(msg) {
        if (_c._redirecting) return;
        _c.currentPhase = 'HOT_SEAT_REVEAL';
        showView('game');
        adminTimer.stop();
        _setDetourRound(msg);
        setDetourNotice('HOT_SEAT_REVEAL', msg.winner);
        // The tri-state read of `answered` and the #804 delta lookup moved to
        // render-shared.js in #787, and not a moment too soon: this page had
        // dropped the `deltas[winner]` fallback the television and the phone
        // both kept, so a frame carrying `deltas` without `winner_delta` told
        // the host the chair had settled for 0 while the room read the real
        // number off the television.
        setDetourDetail(window.QuizifyRenderShared.hotSeatSettlement(msg).text);
        // #1560: the host may void the chair's question until it is voided.
        var voidKind = msg.voided ? null : 'hotSeat';
        var voidRow = document.getElementById('admin-void-row');
        var voidBtn = document.getElementById('admin-void-btn');
        if (voidRow) voidRow.classList.toggle('hidden', !voidKind);
        if (voidBtn && voidKind) {
            voidBtn.setAttribute('data-kind', voidKind);
            voidBtn.setAttribute('data-round', String(msg.round_num || ''));
        }
        // The stake has just moved the standings the host is looking at. The
        // frame carries them keyed by name, ranked — a leaderboard that still
        // shows the pre-settlement scores next to "the chair is settled" is
        // the same lie the notice was.
        if (msg.scores) {
            renderLeaderboard(els.gameLeaderboard, Object.keys(msg.scores)
                .map(function (name) { return { name: name, score: msg.scores[name] }; })
                .sort(function (a, b) { return b.score - a.score; }));
        }
    }

    /**
     * The whole detour out of one snapshot (#879).
     *
     * A host page that opens — or reopens — mid-detour is sent
     * ``game_state`` and nothing else until the next ``hot_seat_*`` frame,
     * and that snapshot carries the round, the bid count, the seat question
     * and the settlement (``server/serializers.py``: the ``hot_seat`` block).
     * The page read one field of it, ``winner``, and showed the notice.
     *
     * The clock is the part that could not repair itself. ``adminTimer.start``
     * never ran, so ``adminTimerDuration`` stayed 0 — and every later
     * ``hot_seat_tick`` then hit the ``adminTimerDuration > 0`` guard in
     * ``update``: the seconds counted down and the bar stayed frozen for the
     * rest of the detour. A frozen bar under a running number is worse than no
     * bar, because the host reads the bar.
     *
     * So the snapshot goes through the same handlers the live frames do,
     * which is what the television has done since #664. The window is the
     * FULL one (``auction_seconds`` / ``answer_seconds``) and the remaining
     * time is applied on top, so the bar shows the fraction of the window
     * that is actually left rather than restarting full at the moment
     * somebody happened to reconnect.
     */
    function renderHotSeatFromSnapshot(hs, round, totalRounds) {
        if (hs.stage === 'auction') {
            handleHotSeatAuction({
                round_num: round,
                total_rounds: totalRounds,
                seconds: _detourWindow(hs.auction_seconds, hs)
            });
            handleHotSeatBidCount({ count: hs.bid_count, total: hs.bidder_count });
            _resumeDetourClock(hs);
            return;
        }
        if (hs.stage === 'result') {
            // ``summary`` is the same dict the live ``hot_seat_result`` frame
            // is built from, minus the round — which the settlement line does
            // not carry and the host's counter needs.
            var summary = hs.summary || {
                winner: hs.winner, entrant: hs.entrant,
                winner_pct: hs.pct, winner_stake: hs.stake
            };
            summary.round_num = round;
            summary.total_rounds = totalRounds;
            handleHotSeatResult(summary);
            return;
        }
        // The chair has been won and the seat holder is answering. Both
        // halves, in the order the live flow sends them: the award writes the
        // notice and what the chair cost, the question writes over the notice
        // and starts the clock.
        handleHotSeatAwarded({
            winner: hs.winner, entrant: hs.entrant,
            pct: hs.pct, stake: hs.stake
        });
        if (hs.question) {
            handleHotSeatQuestion({
                round_num: round,
                total_rounds: totalRounds,
                question: hs.question.text,
                seconds: _detourWindow(hs.answer_seconds, hs)
            });
        } else {
            // The serializer withholds the question until the chair is won,
            // so this is the shape a stage the server does not send would
            // have. Keep the award's notice rather than blanking the line —
            // and start the clock anyway, because the ticks are coming.
            _setDetourRound({ round_num: round, total_rounds: totalRounds });
            adminTimer.start(_detourWindow(hs.answer_seconds, hs));
        }
        _resumeDetourClock(hs);
    }

    /** The full window, falling back to what is left of it. */
    function _detourWindow(full, hs) {
        return (typeof full === 'number' && full > 0) ? full : hs.time_remaining;
    }

    /** Put the bar where the round actually is, before the next tick. */
    function _resumeDetourClock(hs) {
        if (typeof hs.time_remaining === 'number') {
            adminTimer.update(hs.time_remaining);
        }
    }

    // ---- The frames the host page had no case for (#830) ----------------
    //
    // The submission tracker (#619) and the two analytics lines (#612 evening
    // tally, #613 head to head) are all sent to this page and were all
    // dropped by it — the host page having been treated as a control panel
    // rather than as a surface. The television's renderers build HTML; these
    // build text, because the host holds this page in one hand and because a
    // name a guest typed cannot be turned into markup if it is never parsed
    // as markup.

    /**
     * How many have answered — and who the room is waiting for.
     *
     * The count on its own is what the television shows, and it is the wrong
     * half for the host: they are the one who decides to move on early, and
     * "4 of 6" does not say whether the two missing are still thinking or
     * standing in the kitchen.
     */
    function handleAnswerProgress(msg) {
        if (_c._redirecting || !els.adminAnswerProgress) return;
        var total = msg.total || 0;
        if (!total) {
            clearAnswerProgress();
            return;
        }
        var submitted = msg.submitted || 0;
        var line = _tOr(
            'admin.answerProgress',
            { submitted: submitted, total: total },
            submitted + ' of ' + total + ' answered'
        );
        // A phone that has left the room is not somebody to wait for — the
        // other two surfaces grey those rows out for the same reason.
        var waiting = (msg.players || []).filter(function (p) {
            return !p.submitted && p.connected !== false;
        }).map(function (p) { return p.name; });
        if (waiting.length) {
            // Three names is a glance; a fourth is a list the host reads
            // instead of reading the room.
            var shown = waiting.slice(0, 3).join(', ');
            if (waiting.length > 3) shown += ' +' + (waiting.length - 3);
            line += ' — ' + _tOr(
                'admin.waitingFor', { names: shown }, 'waiting for ' + shown
            );
        }
        els.adminAnswerProgress.textContent = line;
        els.adminAnswerProgress.style.display = '';
        // #1170: the line turns sage when the last guest is in.
        els.adminAnswerProgress.style.transition = 'color var(--dur-status) var(--ease-out)';
        els.adminAnswerProgress.style.color = (submitted === total) ? 'var(--sage-ink)' : '';
    }

    /** The tracker belongs to one question; it goes with the question. */
    function clearAnswerProgress() {
        if (!els.adminAnswerProgress) return;
        els.adminAnswerProgress.textContent = '';
        els.adminAnswerProgress.style.display = 'none';
    }

    /**
     * The sitting's tally — "Tonight: Anna 2 wins · Ben 1 win" (#612).
     *
     * Broadcast to admins and dashboards once the finished game is recorded,
     * which is why it belongs on the finale view and nowhere else.
     */
    function handleEveningTally(msg) {
        if (!els.adminEveningTally) return;
        var leaders = (msg && msg.leaders) || [];
        if (!leaders.length) {
            els.adminEveningTally.textContent = '';
            els.adminEveningTally.style.display = 'none';
            return;
        }
        // Three names, the same cut the television makes: a fourth turns the
        // line into a table nobody reads mid-celebration.
        var parts = leaders.slice(0, 3).map(function (entry) {
            var wins = _tOr('dashboard.tonightWins', { wins: entry.wins },
                            entry.wins + (entry.wins === 1 ? ' win' : ' wins'));
            return entry.name + ' ' + wins;
        });
        els.adminEveningTally.textContent =
            _tOr('dashboard.tonightLabel', null, 'Tonight') + ': ' + parts.join(' · ');
        els.adminEveningTally.style.display = '';
    }

    /**
     * The duel between the two regulars in the room (#613).
     *
     * ``at`` picks the line: the lobby before the game, the finale after it,
     * where the record already includes the game just played. "last 90 days"
     * is stated rather than implied — the detailed history prunes, so calling
     * this an all-time record would be a claim the data cannot support.
     */
    function handleHeadToHead(msg) {
        var target = (msg && msg.at === 'finale')
            ? els.adminFinaleH2h
            : els.adminLobbyH2h;
        if (!target) return;
        if (!msg || !msg.left || !msg.right) {
            target.textContent = '';
            target.style.display = 'none';
            return;
        }
        target.textContent =
            _tOr('dashboard.h2hLabel', null, 'Head to head') + ': '
            + msg.left + ' ' + msg.left_wins
            + ' – ' + msg.right_wins + ' ' + msg.right
            + ' (' + _tOr('dashboard.h2hRecent', null, 'last 90 days') + ')';
        target.style.display = '';
    }

    /*
     * #1017: which live-question control the host page offers, per phase.
     *
     * The same table the Lovelace host card runs on (cards/quizify-host-card.js
     * PHASE_ACTIONS + SKIPPABLE_PHASES) and the phone's host bar
     * (player-core.js): admin_skip closes the betting window in WAGER_ACTIVE
     * and evaluates the round now in QUESTION_ACTIVE; pause_game only does
     * anything where a clock runs for the players (PAUSABLE_PHASES, #1558 —
     * the Lightning Round has its own button in its own view); resume_game
     * only in PAUSED. A phase that is not listed gets none of the three, so nothing
     * is ever offered that the server answers with ERR_INVALID_ACTION or a
     * silent no-op.
     *
     * Before this the host who started without joining (#846) had no way to
     * skip a broken question or cut a stuck bet window short: both handlers
     * below hid every control and the only thing left was the header Reset.
     */
    var LIVE_CONTROLS = {
        WAGER_ACTIVE: { skip: true, pause: true },
        QUESTION_ACTIVE: { skip: true, pause: true },
        HOT_SEAT_AUCTION: { pause: true },
        HOT_SEAT: { pause: true },
        PAUSED: { resume: true }
    };

    /** Show the controls ``LIVE_CONTROLS`` allows in ``phase``, hide the rest. */
    function setLiveControls(phase) {
        var allowed = LIVE_CONTROLS[phase] || {};
        // #1560: "Void question" is the reveal's alone; its two handlers show
        // it again after this runs.
        var voidRow = document.getElementById('admin-void-row');
        if (voidRow) voidRow.classList.add('hidden');
        if (els.skipBtn) els.skipBtn.classList.toggle('hidden', !allowed.skip);
        if (els.skipBtn && allowed.skip) {
            // #1177: one word per action on every surface, the Lovelace card
            // included — admin_skip closes the wagers in WAGER_ACTIVE and
            // reveals the answer in QUESTION_ACTIVE, and the button says so.
            var skipKey = phase === 'WAGER_ACTIVE' ? 'admin.closeBets' : 'admin.reveal';
            els.skipBtn.setAttribute('data-i18n', skipKey);
            els.skipBtn.textContent = _t(skipKey);
        }
        if (els.pauseBtn) els.pauseBtn.classList.toggle('hidden', !allowed.pause);
        if (els.resumeBtn) els.resumeBtn.classList.toggle('hidden', !allowed.resume);
        if (els.liveControls) {
            els.liveControls.classList.toggle(
                'hidden', !(allowed.skip || allowed.pause || allowed.resume)
            );
        }
        // #1024 review: a paused clock looks exactly like a stuck one. Say
        // so under it, and grey the frozen seconds so they stop reading as
        // a countdown. Every phase change runs through here, so leaving
        // PAUSED clears both.
        var paused = phase === 'PAUSED';
        if (els.pausedIndicator) els.pausedIndicator.classList.toggle('hidden', !paused);
        ['admin-timer-bar', 'admin-timer-bar-text'].forEach(function (id) {
            var el = document.getElementById(id);
            if (el) el.classList.toggle('is-paused', paused);
        });
    }

    function handleWagerProgress(msg) {
        if (_c._redirecting) return;
        _c.currentPhase = 'WAGER_ACTIVE';
        showView('game');

        els.adminRound.textContent = _t('admin.questionCounter', {
            current: msg.round_num,
            total: msg.total_rounds,
        });
        els.adminQuestion.textContent =
            _t('wager.hostWindowTitle') + ' — ' +
            _t('wager.hostProgress', {
                locked: msg.locked_in,
                total: msg.player_count,
            });
        if (els.adminCorrect) {
            els.adminCorrect.textContent = '';
            els.adminCorrect.style.display = 'none';
        }
        if (typeof msg.window_duration === 'number') {
            adminTimer.start(msg.window_duration);
        }
        // #1017: End stays reachable — the room can be ended mid-bet the same
        // way the phone's host bar and the host card always allowed.
        if (els.nextQuestionBtn) els.nextQuestionBtn.classList.add('hidden');
        if (els.endGameBtn) els.endGameBtn.classList.remove('hidden');
        setLiveControls('WAGER_ACTIVE');
    }

    function handleQuestionStarted(msg) {
        if (_c._redirecting) return;
        _c.currentPhase = 'QUESTION_ACTIVE';
        showView('game');

        els.adminRound.textContent = _t('admin.questionCounter', {
            current: msg.round_num,
            total: msg.total_rounds,
        });
        els.adminQuestion.textContent = msg.question_text;
        // Never show correct answer during active question
        if (els.adminCorrect) {
            els.adminCorrect.textContent = '';
            els.adminCorrect.style.display = 'none';
        }
        // The normal game is back; whatever the Hot Seat left under the
        // question belongs to a round that is over (#832).
        setDetourDetail('');
        // Nobody has answered this one yet, and the first frame that says so
        // arrives with the first tap (#830).
        clearAnswerProgress();

        adminTimer.start(msg.timer_duration);
        // next_question is refused while a question is live, so Next stays
        // hidden; End does not (#1017), and Skip / Pause take Next's place.
        if (els.nextQuestionBtn) els.nextQuestionBtn.classList.add('hidden');
        if (els.endGameBtn) els.endGameBtn.classList.remove('hidden');
        setLiveControls('QUESTION_ACTIVE');
    }

    // The full admin reveal view (showReveal / renderAnswerDistribution) was
    // removed in v1.1.16 because "the host always redirects to
    // /quizify/player on game start" — true then, but the lobby has since
    // grown a "start without joining" path (doStartGameNoJoin), and that host
    // stays here. For them this used to render nothing at all: both controls
    // are hidden at question start and nothing un-hid them, so the reveal was
    // a dead screen and the guests' only way on was the 60-second "host gone"
    // reset, which wipes the game (#618).
    //
    // This deliberately does NOT rebuild the old reveal view. The player tab
    // still owns the rich reveal; the admin tab needs the answer and a way
    // forward, and nothing more.
    function handleRoundSummary(msg) {
        if (_c._redirecting) return;
        _c.currentPhase = 'ANSWER_REVEAL';
        adminTimer.stop();
        // The question is over; there is nobody left to wait for (#830).
        clearAnswerProgress();

        if (els.adminCorrect && msg && msg.correct_answer) {
            var correctText = _t('admin.correctLabel', {
                answer: msg.correct_answer,
            });
            // #1560: a voided question keeps its answer on screen, marked.
            els.adminCorrect.textContent = msg.voided
                ? _t('reveal.voided') + ' \u00b7 ' + correctText
                : correctText;
            els.adminCorrect.style.display = '';
        }
        // #849: the round the host is revealing has already been scored, and
        // this frame carries the standings that came out of it — the
        // television renders exactly this field at exactly this moment. The
        // host page did not, so it kept the previous round's board until the
        // next `question_started` arrived: the one screen reading the scores
        // out to the room was the one screen a round behind. Same class as
        // #833 one surface over — the settlement had happened, only the board
        // had not been told.
        if (msg && msg.leaderboard) {
            renderLeaderboard(els.gameLeaderboard, msg.leaderboard);
        }
        // The last round advances like any other: `next_question` from
        // ANSWER_REVEAL resolves to the finale server-side (#255), which is
        // exactly what the phone's admin bar offers as "Final Results"
        // (player-reveal.js). Hiding the button here left the admin-tab host
        // with only the red End Game and its disconnect warning — warned off
        // the one step the room was waiting for (#806). So relabel it
        // instead of hiding it, and set data-i18n too so a mid-game language
        // switch re-translates the new label rather than the old one.
        if (els.nextQuestionBtn) {
            var lastRound = !!(msg && msg.last_round);
            var nextKey = lastRound ? 'reveal.finalResults' : 'admin.nextQuestion';
            var nextFallback = lastRound ? 'Final Results' : 'Next Question';
            // _t() returns the key itself when no bundle is loaded, so the
            // fallback is chosen on that rather than on falsiness.
            var nextText = _t(nextKey);
            els.nextQuestionBtn.setAttribute('data-i18n', nextKey);
            els.nextQuestionBtn.textContent =
                (nextText && nextText !== nextKey) ? nextText : nextFallback;
            els.nextQuestionBtn.classList.remove('hidden');
        }
        if (els.endGameBtn) els.endGameBtn.classList.remove('hidden');
        setLiveControls('ANSWER_REVEAL');
        // #1560: "Answer wrong? Void question", until it is voided.
        var voidKind = (msg && !msg.voided) ? 'round' : null;
        var voidRow = document.getElementById('admin-void-row');
        var voidBtn = document.getElementById('admin-void-btn');
        if (voidRow) voidRow.classList.toggle('hidden', !voidKind);
        if (voidBtn && voidKind) {
            voidBtn.setAttribute('data-kind', voidKind);
            voidBtn.setAttribute('data-round', String((msg && msg.round) || ''));
        }
    }

    function handleFinale(msg) {
        if (_c._redirecting) return;
        _c.currentPhase = 'FINALE';
        adminTimer.stop();
        showView('finale');
        setLiveControls(_c.currentPhase);

        // #787: the same two reads the television does, in one place — the
        // `all_players` alias is wire-format knowledge, not page logic.
        var standings = window.QuizifyRenderShared.finaleStandings(msg);
        renderPodium(els.adminPodium, standings.podium);
        renderLeaderboard(els.adminFinaleLeaderboard, standings.leaderboard);
        // #1185 P11: one card at a time — the install offer wins, the star
        // card waits for a later finale.
        _updateStarCard(msg && msg.game_id, _updateInstallOffer(msg && msg.game_id));
    }

    // ---- Install offer on the end screen (#1185 P11) ----
    // { games, last, state }: state 'new' → shown after game 1; 'later' →
    // shown again from game 3; 'done' → never again (added, or asked twice).
    var INSTALL_OFFER_KEY = 'quizify_install_offer';
    var INSTALL_OFFER_AGAIN_AT = 3;

    function _readInstallOffer() {
        try {
            var saved = JSON.parse(localStorage.getItem(INSTALL_OFFER_KEY) || 'null');
            if (saved && typeof saved === 'object') return saved;
        } catch (e) { /* storage unavailable */ }
        return { games: 0, last: null, state: 'new' };
    }

    function _writeInstallOffer(rec) {
        try { localStorage.setItem(INSTALL_OFFER_KEY, JSON.stringify(rec)); } catch (e) { /* session only */ }
    }

    /** Count the finished game and show the card when its turn has come.
     *  Returns whether the card is showing. */
    function _updateInstallOffer(gameId) {
        var card = document.getElementById('admin-install-card');
        if (!card) return false;
        var rec = _readInstallOffer();
        if (gameId && gameId !== rec.last) {
            rec.games = (Number(rec.games) || 0) + 1;
            rec.last = gameId;
            _writeInstallOffer(rec);
        }
        var due = (rec.state === 'new' && rec.games >= 1) ||
            (rec.state === 'later' && rec.games >= INSTALL_OFFER_AGAIN_AT);
        var show = !!(due && _c._pwaInstall && _c._pwaInstall.available());
        card.hidden = !show;
        return show;
    }

    function _answerInstallOffer(add) {
        var card = document.getElementById('admin-install-card');
        if (card) card.hidden = true;
        var rec = _readInstallOffer();
        rec.state = (add || rec.state === 'later') ? 'done' : 'later';
        _writeInstallOffer(rec);
        if (add && _c._pwaInstall) _c._pwaInstall.run();
    }

    // GitHub star card on the host finale. Shown on exactly one finale:
    // from the second finished game on this device, never next to the
    // install offer, and never for a host who dismissed the old star line
    // (#1104). Each game counts once: the last counted game_id is stored
    // with the tally, so a reload or a reconnect into the same finale (the
    // snapshot carries the same id) does not count it again. The finale it
    // first appeared on is remembered; a reload of that finale shows it
    // again, every later finale never — tapped, dismissed or ignored. Any
    // storage failure keeps the card hidden.
    var STAR_GAMES_KEY = 'quizify_finished_games';
    var STAR_DISMISSED_KEY = 'quizify_star_hint_dismissed';
    var STAR_CARD_SHOWN_KEY = 'quizify_star_card_shown';
    var STAR_CARD_MIN_GAMES = 2;

    function _updateStarCard(gameId, installShowing) {
        if (!els.starCard) return;
        var show = false;
        try {
            if (localStorage.getItem(STAR_DISMISSED_KEY) !== '1') {
                var saved = JSON.parse(localStorage.getItem(STAR_GAMES_KEY) || 'null');
                var count = (saved && typeof saved.count === 'number') ? saved.count : 0;
                var last = (saved && typeof saved.last === 'string') ? saved.last : null;
                if (gameId && gameId !== last) {
                    count += 1;
                    localStorage.setItem(STAR_GAMES_KEY,
                        JSON.stringify({ count: count, last: gameId }));
                }
                var shownOn = localStorage.getItem(STAR_CARD_SHOWN_KEY);
                if (!gameId || installShowing) {
                    show = false;
                } else if (shownOn) {
                    show = shownOn === gameId;
                } else if (count >= STAR_CARD_MIN_GAMES) {
                    localStorage.setItem(STAR_CARD_SHOWN_KEY, gameId);
                    show = true;
                }
            }
        } catch (e) { show = false; /* storage unavailable — no card */ }
        els.starCard.hidden = !show;
    }

    function _dismissStarCard() {
        if (els.starCard) els.starCard.hidden = true;
        try {
            localStorage.setItem(STAR_DISMISSED_KEY, '1');
        } catch (e) { /* storage unavailable — hidden for this view only */ }
    }

    function handleGameReset() {
        _c.currentPhase = 'LOBBY';
        sessionStorage.removeItem('quizify_admin_name');
        // The reset wiped the whole session server-side (issue #207),
        // including the admin's own player slot. Forget any "joined as"
        // name so the host starts from a truly clean lobby instead of
        // showing a stale joined-confirmation chip.
        _c._adminJoinedAs = null;
        _c._redirecting = false;
        _renderNextGameCard(false);
        // #1213: the reset emptied the lobby too; no "still open" line on
        // the setup screen it lands on.
        renderLobbyPlayers([]);
        showView('setup');
        setLiveControls(_c.currentPhase);
    }

    // ============================================
    // #741 — power-ups and reactions on the host screen
    // ============================================

    // Same strip, same rules as the television (dashboard.html): only the
    // power-ups that land on somebody *else*. JOKER, DOUBLE_POINTS and
    // TIME_BOOST touch nothing but the user's own turn, so showing them would
    // put something on screen almost constantly and none of it would mean
    // anything.
    var POWERUP_BANNER_MS = 4000;
    var POWERUP_BANNER_EXIT_MS = 260;
    var SCORE_DELTA_MS = 4000;
    // The specs, the sentence and the reading of `powerup_applied` are the
    // television's too, to the character — shared since #787. Only the two
    // span class names are the host page's own.
    var POWERUP_CLASSES = {
        name: 'powerup-banner-name',
        points: 'powerup-banner-points'
    };

    var _lastGameLeaderboard = null;

    function powerUpSentenceHtml(spec, vars) {
        return window.QuizifyRenderShared.powerUpSentenceHtml(spec, vars, POWERUP_CLASSES);
    }

    var handlePowerUpApplied = window.QuizifyRenderShared.createPowerUpApplied({
        showBanner: function (spec, vars) { showPowerUpBanner(spec, vars); },
        showScoreDeltas: function (list) { showScoreDeltas(list); }
    });

    function showPowerUpBanner(spec, vars) {
        if (!els.powerupBanners) return;
        var el = document.createElement('div');
        el.className = 'powerup-banner';
        el.innerHTML =
            '<span class="powerup-banner-icon" aria-hidden="true">' + spec.icon + '</span>' +
            '<span class="powerup-banner-text">' + powerUpSentenceHtml(spec, vars) + '</span>';
        els.powerupBanners.appendChild(el);
        // Each strip carries its own timer, so a second one arriving mid-stand
        // stacks underneath and the older one still leaves first.
        setTimeout(function () {
            el.classList.add('is-leaving');
            setTimeout(function () {
                if (el.parentNode) el.parentNode.removeChild(el);
            }, POWERUP_BANNER_EXIT_MS);
        }, POWERUP_BANNER_MS);
    }

    // Transient +/- chips on the two rows a steal moved. Kept in state because
    // game_state repaints the leaderboard every few seconds and would
    // otherwise wipe them mid-stand. The store, the hold and the chip markup
    // are the television's too, so both come from QuizifyRenderShared since
    // #787; the repaint is this page's own panel.
    var _scoreDeltas = window.QuizifyRenderShared.createScoreDeltas({
        holdMs: SCORE_DELTA_MS,
        repaint: function () {
            if (_lastGameLeaderboard) renderLeaderboard(els.gameLeaderboard, _lastGameLeaderboard);
        }
    });

    function showScoreDeltas(deltas) {
        _scoreDeltas.show(deltas);
    }

    function scoreDeltaHtml(name) {
        return _scoreDeltas.html(name);
    }

    var MAX_FLOATING_REACTIONS = 12;

    function showAdminReaction(emoji) {
        // Reveal only, same rule as the television: over a live question the
        // movement competes with reading. The server already collapses the
        // buffer to one frame per distinct player+emoji per flush window, so
        // there is nothing left to throttle here.
        if (_c.currentPhase !== 'ANSWER_REVEAL') return;
        if (!els.reactionLayer || !emoji) return;
        var el = document.createElement('div');
        el.className = 'floating-reaction-board';
        el.textContent = emoji;
        el.style.left = (6 + Math.random() * 84) + '%';
        // #1340: cap concurrent floaters; drop the oldest so fresh ones show.
        while (els.reactionLayer.children.length >= MAX_FLOATING_REACTIONS) {
            els.reactionLayer.removeChild(els.reactionLayer.firstChild);
        }
        els.reactionLayer.appendChild(el);
        setTimeout(function () {
            if (el.parentNode) el.parentNode.removeChild(el);
        }, 3200);
    }

    function handleReactionBonus(msg) {
        // The +1s are already awarded and already in this payload's
        // leaderboard — render it now instead of letting the number lag the
        // animation until the next game_state frame.
        if (msg.leaderboard) renderLeaderboard(els.gameLeaderboard, msg.leaderboard);
    }

    function renderLeaderboard(container, players) {
        if (!container) return;
        // #741: remembered so an expiring steal chip can repaint the same rows
        // without waiting for the next frame from the server.
        if (container === els.gameLeaderboard) _lastGameLeaderboard = players;
        var shared = window.QuizifyRenderShared;
        // #1150: only the running game's list shows the host's own view.
        var status = container === els.gameLeaderboard ? _scoringStatus : null;
        // Same row on all three surfaces (#787); the steal chip and the #1150
        // note are the only things this page hangs off it.
        container.innerHTML = shared.leaderboardRowsHtml(shared.scoringHostRows(players, status), {
            afterScore: function (p) { return scoreDeltaHtml(p.name); },
            rowClass: function (p) { return shared.scoringFlag(p, status) ? 'has-scoring-note' : ''; },
            afterRow: function (p) { return shared.scoringNoteHtml(p, status); }
        }) + shared.scoringOutHtml(status);
        if (status) {
            shared.bindScoringButtons(container, function (entrantId, out) {
                send('set_scoring', { entrant_id: entrantId, out: out });
            });
        }
    }

    var _scoringStatus = null;

    function handleScoringStatus(msg) {
        _scoringStatus = msg;
        if (_lastGameLeaderboard) renderLeaderboard(els.gameLeaderboard, _lastGameLeaderboard);
    }

    function renderPodium(container, podium) {
        if (!container) return;
        // Shelf row: 2 — 1 — 3, the plank showing the rank number ("numbers
        // speak" per DESIGN.md). Shared with the television since #883; the
        // champion title and the .podium wrapper are what this page adds.
        var championLabel = _t('leaderboard.champion');
        if (championLabel === 'leaderboard.champion') championLabel = 'Champion';
        container.innerHTML = window.QuizifyRenderShared.podiumHtml(podium, {
            pointsLabel: _t('leaderboard.pointsShort'),
            championLabel: championLabel,
            wrap: true
        });
    }

    function bind(core) {
        _c = core;
        _loadCustomPresets = window.QuizifyAdminSetup._loadCustomPresets;
        _readTtsConfig = window.QuizifyAdminHouse._readTtsConfig;
        _populateEntitySelect = window.QuizifyAdminHouse._populateEntitySelect;
        _setRoomChannel = window.QuizifyAdminHouse._setRoomChannel;
        _loadTtsEntities = window.QuizifyAdminHouse._loadTtsEntities;
        _populateHouseEntities = window.QuizifyAdminHouse._populateHouseEntities;
        _readHouseConfig = window.QuizifyAdminHouse._readHouseConfig;
        _loadHouseEntities = window.QuizifyAdminHouse._loadHouseEntities;
        renderLobbyPlayers = window.QuizifyAdminSetup.renderLobbyPlayers;
        redirectToPlayer = core.redirectToPlayer;
        views = core.views;
        _renderNextGameCard = window.QuizifyAdminSetup._renderNextGameCard;
        showView = core.showView;
        initJoinUrl = core.initJoinUrl;
        _rememberLobby = core._rememberLobby;
        adminTimer = core.adminTimer;
        els = core.els;
        _t = core._t;
        _tOr = core._tOr;
        send = core.send;
        // #1558: the Lightning view's own Pause (the live-control row sits in
        // the game view, which the round replaces).
        var lightningPause = document.getElementById('admin-lightning-pause-btn');
        if (lightningPause && !lightningPause._qzBound) {
            lightningPause._qzBound = true;
            lightningPause.addEventListener('click', function () { send('pause_game', {}); });
        }
    }

    window.QuizifyAdminLiveControl = {
        bind: bind,
        _rosterHasName: _rosterHasName,
        handleGameState: handleGameState,
        handleWagerProgress: handleWagerProgress,
        handleQuestionStarted: handleQuestionStarted,
        handleRoundSummary: handleRoundSummary,
        handleFinale: handleFinale,
        handleGameReset: handleGameReset,
        handleAdminLightningSplash: handleAdminLightningSplash,
        handleAdminLightningQuestion: handleAdminLightningQuestion,
        handleAdminLightningRecap: handleAdminLightningRecap,
        handleScoringStatus: handleScoringStatus,
        handlePowerUpApplied: handlePowerUpApplied,
        showAdminReaction: showAdminReaction,
        handleReactionBonus: handleReactionBonus,
        handleHotSeatAuction: handleHotSeatAuction,
        handleHotSeatBidCount: handleHotSeatBidCount,
        handleHotSeatNoBids: handleHotSeatNoBids,
        handleHotSeatAwarded: handleHotSeatAwarded,
        handleHotSeatQuestion: handleHotSeatQuestion,
        handleHotSeatTick: handleHotSeatTick,
        handleHotSeatResult: handleHotSeatResult,
        handleAnswerProgress: handleAnswerProgress,
        handleEveningTally: handleEveningTally,
        handleHeadToHead: handleHeadToHead,
        _dismissStarCard: _dismissStarCard,
        _answerInstallOffer: _answerInstallOffer,
    };
})();
