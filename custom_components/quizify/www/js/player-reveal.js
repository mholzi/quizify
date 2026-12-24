/**
 * Quizify Player - Reveal Module
 * Reveal phase: fun fact, estimate reveal, result hero, answer strip, standings
 */

(function () {
    'use strict';

    var pu = window.QuizifyPlayerUtils;
    var game = window.QuizifyPlayerGame;
    var state = pu.state;

    // Translation helper — falls back to the key if i18n hasn't loaded yet.
    // window.t is wired in i18n.js. The QuizifyUtils.t reference used to live
    // here didn't exist (QuizifyUtils only has escapeHtml), which is why
    // every "Final Results" / "Next Round" stayed in English on a German
    // game even though the keys existed in de.json.
    function t(key, params) {
        if (typeof window.t === 'function') return window.t(key, params);
        return key;
    }

    // Track the current question id so the 🚩 flag button knows what to send.
    var _currentQuestionId = '';
    var _flaggedThisRound = false;
    // #1560: what this phone was shown for the round before the host voided
    // it, so the struck reveal can say "+120 → ±0" instead of only "±0".
    var _scored = { round: null, points: 0 };

    // ============================================
    // Reveal View Update
    // ============================================

    /**
     * Update reveal view with round results
     * @param {Object} data - State data from server
     */
    // Memo of the previous round's leaderboard so we can compute rank deltas
    // ("↑1", "↓1", "—") without server help. Keyed by entrant id (#1015).
    var _prevRanks = null;
    // The ranks the deltas on screen are measured against, kept apart from
    // `_prevRanks` so a repaint for the host's buttons (#1150) does not turn
    // every arrow into a dash.
    var _deltaBase = null;
    var _lastStandings = null;
    var _scoringStatus = null;

    // Clear the rank-delta memo on game_reset (issue #257) — otherwise the
    // first reveal of the next game computes deltas against the previous
    // game's final ranks.
    function resetRankMemo() {
        _prevRanks = null;
        _deltaBase = null;
        _shownScores = {};
    }

    // #1169: the total each standings row was last shown with — the digit
    // roll runs only on a number that moved.
    var _shownScores = {};

    function updateRevealView(data) {
        var players = data.players || [];
        var allAnswers = data.all_answers || [];

        // Remember the question id and reset per-round flag state so the
        // 🚩 button knows what to POST and can be clicked again next round.
        _currentQuestionId = data.question_id || '';
        _flaggedThisRound = false;
        _resetFlagButton();

        // Find current player's entry in all_answers
        var myAnswerEntry = null;
        for (var i = 0; i < allAnswers.length; i++) {
            if (allAnswers[i].player_name === state.playerName) {
                myAnswerEntry = allAnswers[i];
                break;
            }
        }

        // #1560: remember what this round paid, until the host voids it.
        var voided = data.voided === true;
        if (!voided) {
            _scored = {
                round: data.round,
                points: (myAnswerEntry && myAnswerEntry.points_earned) || 0
            };
        }

        // Find current player in the leaderboard (has is_admin)
        var currentPlayer = null;
        for (var j = 0; j < players.length; j++) {
            if (players[j].name === state.playerName) {
                currentPlayer = players[j];
                break;
            }
        }

        // Round indicator — now lives inline next to the wordmark in
        // .player-header (moved from .pl-result-crown 2026-05-27).
        // Visibility is toggled by showView() in player-utils.js.
        var roundEl = document.getElementById('header-round-num');
        var totalEl = document.getElementById('header-round-total');
        if (roundEl) roundEl.textContent = data.round || 1;
        if (totalEl) totalEl.textContent = data.total_rounds || 10;

        // Fun fact
        renderFunFact(data.fun_fact);

        // #275: estimate rounds render a number-line reveal instead of the
        // answer-tile flash + distribution + answer strip. Build it and skip
        // the MC reveal body below.
        var estimateEl = document.getElementById('reveal-estimate');
        var answerStripEl = document.getElementById('reveal-answer-strip');
        if (data.question_type === 'estimate' && data.estimate) {
            if (estimateEl) estimateEl.classList.remove('hidden');
            if (answerStripEl) answerStripEl.classList.add('hidden');
            renderEstimateReveal(data);
            // #951: an estimate round ships no all_answers — the guess lives
            // in data.estimate.guesses. Without this the hero read the
            // players row, which never has an answer, and said "Time's up".
            var estimateEntry = _estimateResultFor(data) || currentPlayer;
            if (!voided && estimateEntry) _scored.points = estimateEntry.points_earned || 0;
            renderResultHero(estimateEntry, data);
            renderStandings(data.leaderboard || players);
            if (!voided) playResultCue(estimateEntry);
            _renderRevealAdminControls(data, currentPlayer);
            return;
        }
        if (estimateEl) estimateEl.classList.add('hidden');
        if (answerStripEl) answerStripEl.classList.remove('hidden');

        // Flash answer buttons correct/wrong. Per-player shuffle means the
        // server's `correct_answer_index` is in the CANONICAL shuffle and
        // doesn't match this player's button positions. flashAnswerButtons
        // prefers the per-player `correct_button_index` the server now ships
        // in this player's all_answers entry (#308 follow-up), falling back to
        // a local index/text heuristic — correct even with duplicate answer
        // texts (#308).
        flashAnswerButtons(data.correct_answer, myAnswerEntry);

        // New result page: hero + answer strip + standings (with medals)
        var resultPlayer = myAnswerEntry || currentPlayer;
        renderResultHero(resultPlayer, data);
        renderAnswerStrip(myAnswerEntry, data.correct_answer, voided);
        renderStandings(data.leaderboard || players);

        // Audio cue on the player's own device: a chime when they got it
        // right, a buzzer when wrong. Skipped for players who joined late /
        // missed the round (no per-player result). Honours the mute toggle.
        // #1560: and for a voided question, which has no verdict to cue.
        if (!voided) playResultCue(resultPlayer);

        // Admin controls — sticky bottom bar
        _renderRevealAdminControls(data, currentPlayer);
    }

    // Sticky admin bar (Next Round / Final Results). Extracted so both the MC
    // and the #275 estimate reveal paths share it.
    function _renderRevealAdminControls(data, currentPlayer) {
        var adminControls = document.getElementById('reveal-admin-controls');
        var nextRoundBtn = document.getElementById('next-round-btn');
        var isAdmin = !!(currentPlayer && currentPlayer.is_admin);
        if (document.body) document.body.classList.toggle('is-admin', isAdmin);
        // #1560: "Answer wrong? Void question" under the answer, host only,
        // until the question is voided.
        var voidRow = document.getElementById('reveal-void-row');
        if (voidRow) voidRow.classList.toggle('hidden', !isAdmin || data.voided === true);
        var voidBtn = document.getElementById('void-question-btn');
        if (voidBtn) voidBtn.setAttribute('data-round', String(data.round || ''));
        if (adminControls) {
            if (isAdmin) adminControls.classList.remove('hidden');
            else adminControls.classList.add('hidden');
        }
        if (nextRoundBtn) {
            var nextLabel = nextRoundBtn.querySelector('[data-i18n]');
            if (data.last_round) {
                if (nextLabel) {
                    nextLabel.setAttribute('data-i18n', 'reveal.finalResults');
                    nextLabel.textContent = t('reveal.finalResults');
                }
                nextRoundBtn.classList.add('is-final');
            } else {
                if (nextLabel) {
                    nextLabel.setAttribute('data-i18n', 'admin.nextQuestion');
                    nextLabel.textContent = t('admin.nextQuestion');
                }
                nextRoundBtn.classList.remove('is-final');
            }
            nextRoundBtn.disabled = false;
        }
    }

    // ============================================
    // Estimate number-line reveal (#275)
    // ============================================

    /**
     * Whether a guess row is this phone's own entry (#962). In team mode the
     * row is the team's — named after the team, carrying its ``members`` — so
     * the name alone cannot say it: two teams may share one (#759).
     */
    function _isMyEstimateRow(g, me) {
        if (g.members && g.members.length) return g.members.indexOf(me) !== -1;
        return g.player_name === me;
    }

    /**
     * This phone's result on an estimate round, in the shape the result hero
     * reads (#951). In team mode the row is the team's (#962); an older
     * server sent one row per member with the team's guess carried by one of
     * them (#602), so a teammate's scored row still stands in for mine.
     * Every ranked guess earns points, so a guess is never the "wrong" state.
     * Returns null when this phone has no row at all (joined late).
     */
    function _estimateResultFor(data) {
        var guesses = (data.estimate && data.estimate.guesses) || [];
        var me = state.playerName;
        var team = window.QuizifyPlayerTeam;
        var mine = team && team.myTeam && team.myTeam();
        var members = (mine && mine.members) || [];
        var own = null;
        var scored = null;
        for (var i = 0; i < guesses.length; i++) {
            var g = guesses[i];
            var hasGuess = !g.no_guess && g.guess !== null && g.guess !== undefined;
            var isMine = _isMyEstimateRow(g, me);
            if (isMine) own = g;
            if (hasGuess && (isMine || members.indexOf(g.player_name) !== -1)) {
                if (!scored || isMine) scored = g;
            }
        }
        var row = scored || own;
        if (!row) return null;
        if (!scored) {
            return { player_name: me, no_answer: true, correct: false, points_earned: 0 };
        }
        return {
            player_name: me,
            guess: row.guess,
            correct: true,
            // No base/speed/streak split on closeness scoring — the estimate
            // card below carries the distance. Without this the hero's
            // breakdown invents "Base score 10".
            base_score: 0,
            points_earned: row.points || 0
        };
    }

    /** No answer and no estimate guess this round (#951). */
    function _gaveNoAnswer(player) {
        return player.missed_round === true || player.no_answer === true ||
            ((player.answer_index === null || player.answer_index === undefined) &&
             (player.guess === null || player.guess === undefined));
    }

    /** "A & B", "A, B & C" — the co-winners of a tied estimate (#966). */
    function _joinNames(names) {
        if (names.length < 2) return names.join('');
        return names.slice(0, -1).join(', ') + ' & ' + names[names.length - 1];
    }

    function _fmtEstimate(val, unit) {
        if (val === null || val === undefined) return '—';
        var n = Math.round(val * 1000) / 1000;
        // #1177: digits in the game language ("384.400", "3,5").
        var I = window.QuizifyI18n;
        var text = (I && I.formatNumber)
            ? I.formatNumber(n)
            : ((n === Math.round(n)) ? String(Math.round(n)) : String(n));
        return unit ? (text + ' ' + unit) : text;
    }

    /**
     * Render the horizontal number line from data.estimate: every connected
     * player's guess as a labelled marker positioned along the visual range,
     * the current player tagged "Du", the true value marked with a coral pin,
     * the winner highlighted, and a ranked result list (guess · ±distance ·
     * points). Mirrors /tmp/qz275-reveal.html.
     */
    function renderEstimateReveal(data) {
        var container = document.getElementById('reveal-estimate');
        if (!container) return;
        var est = data.estimate || {};
        var unit = est.unit || '';
        var answer = Number(est.answer);
        var guesses = (est.guesses || []).filter(function (g) { return !g.no_guess && g.guess !== null && g.guess !== undefined; });
        var noGuessCount = (est.guesses || []).length - guesses.length;

        // Visual range: zoom to the span of the actual data (all guesses +
        // the true answer) rather than the full question min/max, so clustered
        // guesses spread out across the axis instead of bunching in the middle
        // (mirrors the mockup, which zoomed 100..260 around guesses of 150..240).
        // Clamp the zoomed window to the question range so we never imply a
        // value outside [min, max] is possible.
        // #967: the ends snap to a round tick and stay inside [min, max];
        // the arithmetic lives in render-shared so the TV prints the same.
        var dataVals = guesses.map(function (g) { return Number(g.guess); }).concat([answer]);
        var range = window.QuizifyRenderShared.numberLineRange(dataVals, est.min, est.max, est.step);
        var lo = range.lo;
        var hi = range.hi;
        var span = range.span;

        function pct(v) {
            return Math.max(0, Math.min(100, ((v - lo) / span) * 100));
        }

        // Winners = every rank-1 guesser. A tie shares rank 1 (and the
        // points), so the banner has to name all of them, not the first (#966).
        var winners = guesses.filter(function (g) { return g.rank === 1; });
        var winner = winners.length ? winners[0] : null;

        var me = state.playerName;

        // Build markers. Sort by guess position first, then alternate label
        // above/below in that order so adjacent markers never share a side
        // (reduces label overlap when guesses cluster).
        var sortedForMarkers = guesses.slice().sort(function (a, b) {
            return Number(a.guess) - Number(b.guess);
        });
        var markersHtml = '';
        sortedForMarkers.forEach(function (g, idx) {
            var left = pct(Number(g.guess));
            var isWinner = g.rank === 1;
            var isMe = _isMyEstimateRow(g, me);
            var labelPos = (idx % 2 === 0) ? 'below' : 'above';
            var dotStyle = 'background:' + (g.color || 'var(--sky)') + ';';
            if (isWinner) dotStyle += 'width:18px;height:18px;border-color:var(--color-gold);';
            var nameLabel = isMe ? t('estimate.you') : g.player_name;
            var star = isWinner ? ' ★' : '';
            markersHtml +=
                '<div class="nl-tick" style="left:' + left.toFixed(1) + '%;">' +
                    '<div class="nl-dot" style="' + dotStyle + '"></div>' +
                    '<div class="nl-lbl nl-lbl--' + labelPos + (isWinner ? ' is-winner' : '') + '">' +
                        '<span class="nl-nm">' + pu.escapeHtml(nameLabel) + star + '</span> ' +
                        pu.escapeHtml(_fmtEstimate(Number(g.guess), '')) +
                    '</div>' +
                '</div>';
        });

        var truthLeft = pct(answer);

        var truthHtml =
            '<div class="nl-truth-line" style="left:' + truthLeft.toFixed(1) + '%;"></div>' +
            '<div class="nl-truth-flag" style="left:' + truthLeft.toFixed(1) + '%;">' +
                pu.escapeHtml(_fmtEstimate(answer, '')) + ' ✓</div>';

        // Ranked result list, sorted by rank then distance.
        var ranked = guesses.slice().sort(function (a, b) {
            if (a.rank !== b.rank) return a.rank - b.rank;
            return a.distance - b.distance;
        });
        var rowsHtml = '';
        ranked.forEach(function (g) {
            var isMe = _isMyEstimateRow(g, me);
            var swatch = '<span class="res-swatch" style="background:' + (g.color || 'var(--sky)') + '"></span>';
            var youTag = isMe ? '<span class="res-you-tag">' + pu.escapeHtml(t('estimate.you')) + '</span>' : '';
            rowsHtml +=
                '<div class="res-row' + (isMe ? ' is-you' : '') + (g.rank === 1 ? ' is-winner' : '') + '">' +
                    swatch +
                    '<span class="res-name">' + pu.escapeHtml(g.player_name) + youTag + '</span>' +
                    '<span class="res-guess">' + pu.escapeHtml(_fmtEstimate(Number(g.guess), '')) + '</span>' +
                    '<span class="res-off">±' + pu.escapeHtml(_fmtEstimate(g.distance, '')) + '</span>' +
                    '<span class="res-pts">+' + (g.points || 0) + '</span>' +
                '</div>';
        });

        var winnerBanner = '';
        if (winner) {
            var winnerName;
            if (winners.length > 1) {
                winnerName = t('estimate.sharedWin', { names: _joinNames(winners.map(function (g) { return g.player_name; })) });
            } else if (_isMyEstimateRow(winner, me)) {
                winnerName = t('estimate.youWon');
            } else {
                winnerName = t('estimate.playerWon', { name: winner.player_name });
            }
            // Tied entrants can sit on either side of the answer (100 and 460
            // around 280): one "Guess X" would be wrong for the other, so the
            // sub-line only shows when every winner guessed the same number.
            var sameGuess = winners.every(function (g) { return Number(g.guess) === Number(winner.guess); });
            var winnerSub = sameGuess
                ? '<div class="est-winner-sub">' + pu.escapeHtml(t('estimate.guessOff', { guess: _fmtEstimate(Number(winner.guess), ''), off: _fmtEstimate(winner.distance, '') })) + '</div>'
                : '';
            winnerBanner =
                '<div class="est-winner">' +
                    '<span class="est-winner-medal" aria-hidden="true">🏆</span>' +
                    '<div class="est-winner-text">' +
                        '<div class="est-winner-name">' + pu.escapeHtml(winnerName) + '</div>' +
                        winnerSub +
                    '</div>' +
                    '<div class="est-winner-pts">+' + (winner.points || 0) + '</div>' +
                '</div>';
        }

        var noGuessNote = '';
        if (noGuessCount > 0) {
            noGuessNote = '<div class="est-noguess">' + pu.escapeHtml(t('estimate.noGuessNote', { count: noGuessCount })) + '</div>';
        }

        container.innerHTML =
            '<div class="est-truth">' +
                '<div class="est-truth-label">' + pu.escapeHtml(t('estimate.correctAnswer')) + '</div>' +
                '<div class="est-truth-value">' + pu.escapeHtml(_fmtEstimate(answer, '')) +
                    (unit ? '<span class="est-truth-unit">' + pu.escapeHtml(unit) + '</span>' : '') +
                '</div>' +
            '</div>' +
            '<div class="numberline-card">' +
                '<div class="nl-axis">' + markersHtml + truthHtml + '</div>' +
                '<div class="nl-scale-ends">' +
                    '<span>' + pu.escapeHtml(_fmtEstimate(lo, '')) + '</span>' +
                    '<span>' + pu.escapeHtml(_fmtEstimate(hi, '')) + '</span>' +
                '</div>' +
            '</div>' +
            winnerBanner +
            '<div class="est-results">' + rowsHtml + '</div>' +
            noGuessNote;
    }

    // ============================================
    // Fun Fact
    // ============================================

    /**
     * Render fun fact slide-in card
     * @param {string|null} text - Fun fact text
     */
    function renderFunFact(text) {
        var container = document.getElementById('fun-fact-container');
        var funFactEl = document.getElementById('fun-fact');

        if (!container) return;

        if (text && text.trim()) {
            if (funFactEl) funFactEl.textContent = text;
            container.classList.remove('hidden');
        } else {
            container.classList.add('hidden');
        }
    }

    // ============================================
    // Result Hero — picks 1 of 4 states (Soft Parlor redesign, 2026-05-24):
    //   X = streak hero (this round correct + the server says the streak scores)
    //   Y = big +N points (correct, no scoring streak yet)
    //   Z = wrong  (soft brick verdict + the round's points, 0 or a lost wager)
    //   W = missed (muted clock + Zeit abgelaufen + the round's points)
    // ============================================

    // #1066: which of X and Y it is comes from the server (`streak_active` on
    // the row, set from the same constant the multiplier uses). The threshold
    // used to live here as a constant of its own and had drifted one below
    // the multiplier, so the headline announced a streak that did not score.

    /**
     * Fire the correct/wrong audio cue for this player's round result.
     * Mirrors the verdict logic in renderResultHero (missed → no cue).
     * @param {Object} player - this player's result entry
     */
    function playResultCue(player) {
        var snd = window.QuizifyPlayerSound;
        if (!snd || !player) return;
        if (_gaveNoAnswer(player)) return;
        if (player.correct === true) snd.playCorrect();
        else snd.playWrong();
    }

    /**
     * The round's points as the wrong / missed states print them (#1031).
     * Usually 0, but a lost final-round wager books a negative round score
     * (a wrong answer and, since #653, no answer both cost the stake), and a
     * steal (#472) can fold points into a round that was otherwise lost. A
     * literal 0 there contradicted the standings on the same screen.
     */
    function _signedPoints(points) {
        var n = Number(points) || 0;
        if (n < 0) return '\u2212' + Math.abs(n);
        if (n > 0) return '+' + n;
        return '0';
    }

    // #1173: the bank is not on screen at the reveal (the wager panel is a
    // one-line badge), so the stake's outcome plays in the hero's own number:
    // a win rolls up in sage, a loss fades in. Once per bet, never on a repaint.
    function _wagerReveal(hero, score) {
        var game = window.QuizifyPlayerGame;
        var stake = game && game.takeWagerStake ? game.takeWagerStake() : 0;
        var shared = window.QuizifyRenderShared;
        if (!stake || !score || !shared || shared.prefersReducedMotion()) return;
        var num = hero.querySelector('.pl-result-big-points, .pl-result-pts, .pl-result-zero');
        if (!num) return;
        if (score < 0) {
            num.classList.add('hs-settle--lose');
            return;
        }
        var first = num.firstChild;
        if (!first || first.nodeType !== 3) return;
        var span = document.createElement('span');
        span.className = 'wager-win';
        span.textContent = score;
        num.replaceChild(span, first);
        num.insertBefore(document.createTextNode('+'), span);
        shared.rollDigits(span, 0, score);
    }

    function renderResultHero(player, data) {
        if (data && data.voided === true) {
            _buildVoidedHero(data);
            return;
        }
        _buildResultHero(player, data);
        var hero = document.getElementById('reveal-hero');
        if (hero && player) _wagerReveal(hero, player.round_score || player.points_earned || 0);
    }

    // #1560: the host voided the question. Same result page, one verdict for
    // everybody; what the round had paid this phone is shown struck through
    // so nobody wonders where their points went.
    function _buildVoidedHero(data) {
        var hero = document.getElementById('reveal-hero');
        if (!hero) return;
        hero.className = 'pl-result-hero pl-result-hero--void';
        var was = (_scored.round === data.round) ? (_scored.points || 0) : 0;
        hero.innerHTML =
            '<span class="pl-result-verdict-circle pl-result-verdict-circle--void" aria-hidden="true">\u2013</span>' +
            '<div class="pl-result-verdict">' + pu.escapeHtml(t('reveal.voided')) + '</div>' +
            '<div class="pl-result-sub">' + pu.escapeHtml(t('reveal.voidedHint', { n: data.round || '' })) + '</div>' +
            '<div class="pl-result-zero">' +
                (was ? '<s class="pl-result-void-was">' + _signedPoints(was) + '</s> ' : '') +
                '\u00b10<span class="pl-result-zero-unit">' + pu.escapeHtml(t('game.points')) + '</span></div>';
    }

    function _buildResultHero(player, data) {
        var hero = document.getElementById('reveal-hero');
        if (!hero) return;

        hero.className = 'pl-result-hero';
        hero.innerHTML = '';

        // Joined late: server returns no per-player entry. Show a friendly note.
        if (!player) {
            hero.classList.add('pl-result-hero--missed');
            hero.innerHTML =
                '<span class="pl-result-verdict-circle pl-result-verdict-circle--missed" aria-hidden="true">👋</span>' +
                '<div class="pl-result-verdict">' + pu.escapeHtml(t('reveal.joinedLate')) + '</div>' +
                '<div class="pl-result-sub">' + pu.escapeHtml(t('reveal.joinedLateHint')) + '</div>';
            return;
        }

        var missed = _gaveNoAnswer(player);
        var correct = player.correct === true;
        var streak = player.streak || player.new_streak || 0;
        var roundScore = player.round_score || player.points_earned || 0;
        var correctAnswer = (data && data.correct_answer) || '';

        // Score breakdown (used by states X and Y)
        var BASE_POINTS = 10;
        var baseScore = (typeof player.base_score === 'number') ? player.base_score : (correct ? BASE_POINTS : 0);
        var speedBonus = player.speed_bonus || 0;
        var streakBonus = player.streak_bonus || 0;
        // #1005: the difficulty uplift and the Double power-up arrive as their
        // own points. They used to sit inside streak_bonus, so a first correct
        // answer read "1-streak bonus! +9" (mostly the 1.5x) and a doubled
        // round showed its doubling nowhere. Each part is the points that
        // factor added, and base + all parts is the round score.
        var difficultyBonus = player.difficulty_bonus || 0;
        var doubleBonus = player.double_bonus || 0;
        var breakdownBits = [];
        if (baseScore) breakdownBits.push(t('reveal.baseScore') + ' <b>' + baseScore + '</b>');
        if (speedBonus) breakdownBits.push(pu.feedbackLabel('reveal.speedBonus', pu.escapeHtml(t('reveal.speedBonus'))) + ' <b>+' + speedBonus + '</b>');
        if (difficultyBonus) breakdownBits.push(pu.feedbackLabel('reveal.difficulty', pu.escapeHtml(t('reveal.difficulty'))) + ' <b>+' + difficultyBonus + '</b>');
        if (streakBonus) breakdownBits.push(pu.feedbackLabel('reveal.streakBonus', pu.escapeHtml(t('reveal.streakBonus', { count: streak }))) + ' <b>+' + streakBonus + '</b>');
        if (doubleBonus) breakdownBits.push('\u2728 ' + pu.escapeHtml(t('powerups.double_points')) + ' <b>+' + doubleBonus + '</b>');
        var breakdownHtml = breakdownBits.length
            ? '<div class="pl-result-breakdown">' + breakdownBits.join(' &middot; ') + '</div>'
            : '';

        if (missed) {
            // State W — muted clock + Zeit abgelaufen
            hero.classList.add('pl-result-hero--missed');
            hero.innerHTML =
                '<span class="pl-result-verdict-circle pl-result-verdict-circle--missed" aria-hidden="true">⏱</span>' +
                '<div class="pl-result-verdict">' + pu.escapeHtml(t('reveal.timeUp')) + '</div>' +
                '<div class="pl-result-sub">' + pu.escapeHtml(t('reveal.correctAnswerWas')) + ' <b>' + pu.escapeHtml(correctAnswer) + '</b></div>' +
                '<div class="pl-result-zero">' + _signedPoints(roundScore) + '<span class="pl-result-zero-unit">' + pu.escapeHtml(t('game.points')) + '</span></div>';
            return;
        }

        if (!correct) {
            // State Z — wrong. Show "Serie verloren" only if a streak was active.
            var prevStreak = player.previous_streak || 0;
            hero.classList.add('pl-result-hero--wrong');
            hero.innerHTML =
                '<span class="pl-result-verdict-circle pl-result-verdict-circle--wrong" aria-hidden="true">✗</span>' +
                '<div class="pl-result-verdict">' + pu.escapeHtml(t('reveal.wrongHeadline')) + '</div>' +
                '<div class="pl-result-sub">' + pu.escapeHtml(t('reveal.correctAnswerWas')) + ' <b>' + pu.escapeHtml(correctAnswer) + '</b></div>' +
                '<div class="pl-result-zero">' + _signedPoints(roundScore) + '<span class="pl-result-zero-unit">' + pu.escapeHtml(t('game.points')) + '</span></div>' +
                (prevStreak >= 2 ? '<div class="pl-result-streak-lost">' + pu.feedbackLabel('reveal.streakLost', pu.escapeHtml(t('reveal.streakLost', { count: prevStreak }))) + '</div>' : '');
            return;
        }

        // Correct: pick X (streak) or Y (big)
        if (player.streak_active) {
            // State X — flame headline
            hero.classList.add('pl-result-hero--streak');
            hero.innerHTML =
                '<div class="pl-result-flame qz-icon qz-icon--sun" aria-hidden="true">' + (window.QuizifyIcons && window.QuizifyIcons.uiIcon ? window.QuizifyIcons.uiIcon('flame') : '🔥') + '</div>' +
                '<div class="pl-result-headline">' + pu.escapeHtml(t('reveal.streakHeadline', { count: streak })) + '</div>' +
                '<div class="pl-result-pts">+' + roundScore + '<span class="pl-result-pts-unit">' + pu.escapeHtml(t('game.points')) + '</span></div>' +
                breakdownHtml;
            return;
        }

        // State Y — big +N. Skip the green ✓ circle on correct answers:
        // the "+N PUNKTE" already reads as the positive verdict, and the
        // extra tick competes for attention with the points number.
        // Wrong answers (state Z) keep their ✗ so the negative outcome
        // is still unmistakable.
        hero.classList.add('pl-result-hero--big');
        hero.innerHTML =
            '<div class="pl-result-big-points">+' + roundScore + '</div>' +
            '<div class="pl-result-pts-unit">' + pu.escapeHtml(t('game.points').toUpperCase()) + '</div>' +
            breakdownHtml;
    }

    // ============================================
    // Answer strip — single line under the hero showing the correct answer
    // and a ✓/✗/— mark relative to what the player picked.
    // ============================================
    function renderAnswerStrip(myAnswer, correctAnswer, voided) {
        var strip = document.getElementById('reveal-answer-strip');
        if (!strip) return;

        strip.className = 'pl-result-answer-strip';

        var ans = correctAnswer || '';
        if (voided) {
            // #1560: no ✓ or ✗ on a question that counts for nobody; the
            // pack's answer stays readable so the room sees what was wrong.
            strip.classList.add('pl-result-answer-strip--void');
            strip.innerHTML =
                '<span>' + pu.escapeHtml(t('reveal.voidedAnswer')) + ' <b>' + pu.escapeHtml(ans) + '</b></span>';
            return;
        }
        var hasAnswer = myAnswer && myAnswer.answer_index !== null && myAnswer.answer_index !== undefined;
        var isCorrect = myAnswer && myAnswer.correct === true;

        if (!hasAnswer) {
            strip.classList.add('pl-result-answer-strip--missed');
            strip.innerHTML =
                '<span>' + pu.escapeHtml(t('reveal.noAnswerShort')) + '</span>' +
                '<span class="pl-result-answer-mark">—</span>';
            return;
        }

        if (isCorrect) {
            strip.innerHTML =
                '<span>' + pu.escapeHtml(t('reveal.answerLabel')) + ': <b>' + pu.escapeHtml(ans) + '</b></span>' +
                '<span class="pl-result-answer-mark">✓</span>';
            return;
        }

        // Wrong — show YOUR answer + the correct one in the sub area (already in hero), strip says "Deine Antwort"
        strip.classList.add('pl-result-answer-strip--wrong');
        var myText = myAnswer.answer_text || myAnswer.answer || '';
        strip.innerHTML =
            '<span>' + pu.escapeHtml(t('reveal.yourAnswer')) + ': <b>' + pu.escapeHtml(myText) + '</b></span>' +
            '<span class="pl-result-answer-mark">✗</span>';
    }

    // ============================================
    // Standings — top 3 with medal tints, "me" row with coral left border,
    // rank-delta arrows computed from the previous round's snapshot.
    // ============================================
    // Fallback when a standings row carries no server colour: the generated
    // palette, the same list the server assigns from (#1178). Read on use, so
    // the module does not depend on tokens.js having run first.
    function _colorFor(name, idx) {
        var palette = (window.QuizifyTokens && window.QuizifyTokens.players) || ['var(--color-text-light)'];
        // Stable color per name: hash first char, fall back to position.
        if (!name) return palette[idx % palette.length];
        var c = name.charCodeAt(0) || 0;
        return palette[(c + idx) % palette.length];
    }

    /**
     * The host's `scoring_status` (#1150). Only a host who plays along ever
     * gets one, so for every other phone the standings stay the room's.
     */
    function updateScoringStatus(msg) {
        _scoringStatus = msg;
        if (_lastStandings) renderStandings(_lastStandings, true);
    }

    function renderStandings(leaderboard, isRepaint) {
        var container = document.getElementById('reveal-standings');
        if (!container) return;
        _lastStandings = leaderboard;
        if (!isRepaint) _deltaBase = _prevRanks;
        var shared = window.QuizifyRenderShared;
        leaderboard = shared.scoringHostRows(leaderboard, _scoringStatus);

        // Normalize: leaderboard may be an array of player objects with
        // {name, score} or {player_name, total_score}. The server sends the
        // leaderboard already sorted with a competition `rank` (#308); the
        // local sort only orders the `players` fallback, and is stable so a
        // server-sorted list keeps its order.
        var rows = (Array.isArray(leaderboard) ? leaderboard : []).map(function(p, idx) {
            var name = p.name || p.player_name || '';
            var score = (typeof p.score === 'number') ? p.score
                      : (typeof p.total_score === 'number') ? p.total_score
                      : (typeof p.points === 'number') ? p.points : 0;
            var color = p.color || null;
            return {
                source: p,
                // Keyed by entrant, not by the printed name (#1015, as #759
                // did for the in-game leaderboard): rows are teams in team
                // mode, and two teams may share a name.
                key: pu.entrantKey({ entrant_id: p.entrant_id, name: name }),
                name: name, score: score, color: color,
                rank: (typeof p.rank === 'number') ? p.rank : null,
                idx: idx
            };
        });
        rows.sort(function(a, b) { return (b.score - a.score) || (a.idx - b.idx); });

        // The printed place is the server's tied rank — the same "1, 1, 3"
        // every other leaderboard shows. Without one (the `players`
        // fallback), rank the same way: equal scores share a place.
        rows.forEach(function(r, i) {
            if (r.rank !== null) return;
            r.rank = (i > 0 && rows[i - 1].score === r.score) ? rows[i - 1].rank : i + 1;
        });

        // Build new rank map for next round's delta computation.
        var newRanks = {};
        rows.forEach(function(r) { newRanks[r.key] = r.rank; });

        // Compute delta vs. previous round's snapshot (if any).
        function deltaFor(key) {
            if (!_deltaBase) return null;
            var prev = _deltaBase[key];
            var now = newRanks[key];
            if (typeof prev !== 'number' || typeof now !== 'number') return null;
            return prev - now;  // positive = moved up
        }

        var medalClass = { 1: 'pl-result-srow--gold', 2: 'pl-result-srow--silver', 3: 'pl-result-srow--bronze' };
        var youLabel = t('lobby.you') !== 'lobby.you' ? t('lobby.you') : 'Du';
        var me = pu.myEntrant();

        container.innerHTML = rows.map(function(r, i) {
            var isMe = r.key === me;
            var classes = ['pl-result-srow'];
            if (medalClass[r.rank]) classes.push(medalClass[r.rank]);
            if (isMe) classes.push('pl-result-srow--me');
            var scoringNote = shared.scoringNoteHtml(r.source, _scoringStatus);
            var initial = (r.name || '?').charAt(0).toUpperCase();
            var bg = r.color || _colorFor(r.name, i);
            var displayName = isMe ? youLabel : (r.name || '');
            var d = deltaFor(r.key);
            var deltaHtml = '<span class="pl-result-delta pl-result-delta--flat">—</span>';
            if (d !== null) {
                if (d > 0) deltaHtml = '<span class="pl-result-delta pl-result-delta--up">↑' + d + '</span>';
                else if (d < 0) deltaHtml = '<span class="pl-result-delta pl-result-delta--down">↓' + Math.abs(d) + '</span>';
            }
            return '<div class="' + classes.join(' ') + '">' +
                '<span class="pl-result-pos">' + r.rank + '.</span>' +
                '<span class="pl-result-av" style="background:' + pu.escapeHtml(bg) + '">' + pu.escapeHtml(initial) + '</span>' +
                '<span class="pl-result-nm">' + pu.escapeHtml(displayName) + '</span>' +
                deltaHtml +
                '<span class="pl-result-sc">' + r.score + '</span>' +
                scoringNote +
            '</div>';
        }).join('') + shared.scoringOutHtml(_scoringStatus);
        if (shared.rollScores && container.querySelectorAll) {
            shared.rollScores(
                container.querySelectorAll('.pl-result-sc'),
                rows.map(function (r) { return { key: r.key, score: r.score }; }),
                _shownScores
            );
        }
        if (_scoringStatus) {
            shared.bindScoringButtons(container, function (entrantId, out) {
                if (state.ws && state.ws.readyState === WebSocket.OPEN) {
                    state.ws.send(JSON.stringify({ type: 'set_scoring', entrant_id: entrantId, out: out }));
                }
            });
        }

        // Store snapshot for the NEXT round's delta computation.
        _prevRanks = newRanks;
    }

    // ============================================
    // Answer Button Flash
    // ============================================

    function flashAnswerButtons(correctAnswerText, myEntry) {
        var answerButtons = document.getElementById('answer-buttons');
        if (!answerButtons) return;
        // #1169: the lock-in's 40 % dim is for the wait; the reveal's own
        // marks decide what stands out from here.
        if (answerButtons.classList) answerButtons.classList.remove('is-locked');

        var buttons = answerButtons.querySelectorAll('.answer-btn');
        if (!buttons.length) return;

        var mySubmittedIndex = game && game.getLastSubmittedIndex ? game.getLastSubmittedIndex() : -1;

        // Highlight the correct answer by INDEX, not by text (#308).
        //
        // The old code matched the button whose *text* equalled
        // correct_answer — but a question with two identical answer texts
        // would highlight the wrong (first-matching) button. We resolve a
        // single correct *button index* instead.
        //
        // Per-player shuffle subtlety: answer buttons are in THIS player's
        // own shuffled order. The server's `correct_answer_index` is in the
        // CANONICAL shuffle (not this player's), and `all_answers[].answer_index`
        // is the ORIGINAL question index — neither maps to a button position
        // on the client. We resolve the correct button index in priority order:
        //
        //   0. PREFERRED — `myEntry.correct_button_index`: the server now
        //      computes the correct answer's position in THIS player's own
        //      shuffled order (#308 follow-up) and ships it in the player's
        //      `all_answers` entry on both the live reveal broadcast and the
        //      reconnect snapshot. This is exact even when the player answered
        //      wrong / didn't answer AND two answers share the same text.
        //      Absent (older server) → fall through to the local heuristic.
        //   1. If this player answered CORRECTLY, their own submitted button
        //      position IS the correct button — exact, immune to duplicate
        //      texts. (`mySubmittedIndex` is the button position the player
        //      tapped; `myEntry.correct` confirms it was right.)
        //   2. Otherwise we fall back to text, but skip the player's own
        //      wrong button when it shares the correct text (the common
        //      duplicate-text collision), and on a remaining tie pick the
        //      first match.
        function _buttonAnswerText(btn) {
            var span = btn.querySelector('.answer-btn-text, .answer-text, span');
            return (span ? span.textContent : btn.textContent || '').trim();
        }
        var correctText = (correctAnswerText || '').trim();

        var correctIndex = -1;
        var serverBtnIdx = (myEntry && typeof myEntry.correct_button_index === 'number')
            ? myEntry.correct_button_index : -1;
        if (serverBtnIdx >= 0 && serverBtnIdx < buttons.length) {
            // (0) Server told us the exact correct button in our own order.
            correctIndex = serverBtnIdx;
        } else if (myEntry && myEntry.correct && mySubmittedIndex >= 0 && mySubmittedIndex < buttons.length) {
            // (1) We answered right → our tapped button is the correct one.
            correctIndex = mySubmittedIndex;
        } else if (correctText) {
            // (2) Resolve by text, preferring a match that isn't our own
            //     known-wrong button (resolves the duplicate-text trap for
            //     the wrong-answerer case); else first match.
            var firstMatch = -1;
            for (var bi = 0; bi < buttons.length; bi++) {
                if (_buttonAnswerText(buttons[bi]) === correctText) {
                    if (firstMatch === -1) firstMatch = bi;
                    if (bi !== mySubmittedIndex) { correctIndex = bi; break; }
                }
            }
            if (correctIndex === -1) correctIndex = firstMatch;
        }

        buttons.forEach(function(btn, i) {
            btn.classList.remove('is-selected');

            if (i === correctIndex) {
                btn.classList.add('correct');
            } else if (i === mySubmittedIndex && (!myEntry || !myEntry.correct)) {
                btn.classList.add('wrong');
            } else {
                btn.classList.add('dimmed');
            }
        });

        if (myEntry && !myEntry.correct && mySubmittedIndex >= 0 && mySubmittedIndex !== correctIndex) {
            var wrongBtn = buttons[mySubmittedIndex];
            if (wrongBtn) { wrongBtn.classList.remove('dimmed', 'correct'); wrongBtn.classList.add('wrong'); }
        }
    }

    // ============================================
    // Flag question (🚩)
    // ============================================
    //
    // POSTs the current question's id to /api/quizify/flag-question so the
    // pack maintainer can triage ambiguous or wrong answers later. Reset
    // each round so a player can't spam-flag.

    function _resetFlagButton() {
        var btn = document.getElementById('flag-question-btn');
        if (btn) {
            btn.disabled = false;
            btn.textContent = '🚩';
            btn.classList.remove('is-flagged');
        }
    }

    function _wireFlagButton() {
        var btn = document.getElementById('flag-question-btn');
        if (!btn || btn._wired) return;
        btn._wired = true;
        btn.addEventListener('click', function () {
            if (_flaggedThisRound || !_currentQuestionId) return;
            _flaggedThisRound = true;
            btn.disabled = true;
            btn.textContent = '✓';
            btn.classList.add('is-flagged');
            fetch('/api/quizify/flag-question', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    question_id: _currentQuestionId,
                    player_name: state.playerName || '',
                    reason: '',
                }),
            }).then(function (r) {
                if (!r.ok) throw new Error('flag failed: ' + r.status);
                pu.showToast(t('reveal.flagThanks'), 1800);
            }).catch(function (err) {
                console.warn('[Quizify] flag error', err);
                // Re-enable so the user can retry.
                _flaggedThisRound = false;
                _resetFlagButton();
            });
        });
    }

    // Wire once the module loads — the button lives in player.html.
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', _wireFlagButton);
    } else {
        _wireFlagButton();
    }

    // ============================================
    // Export
    // ============================================

    // ============================================
    // Auto-advance countdown (#1249)
    // ============================================
    // The server starts the next question when the pause runs out and tells
    // every phone how many seconds are left; the phone only draws them. Two
    // rings: one in the header next to "Q 6/10", and for the host a mini one
    // in the Next button in place of the arrow.
    var _aaHeader = null;
    var _aaButton = null;

    function _aaRings() {
        var shared = window.QuizifyRenderShared;
        if (!shared) return [];
        if (!_aaHeader) {
            var headEl = document.getElementById('header-auto-advance');
            if (headEl) {
                _aaHeader = shared.createCountdownRing(headEl, {
                    label: function (secs) {
                        var key = 'reveal.autoAdvanceAria';
                        var text = t(key, { seconds: secs });
                        return text === key ? 'Next question in ' + secs + ' seconds' : text;
                    }
                });
            }
        }
        if (!_aaButton) {
            var btnEl = document.getElementById('next-round-ring');
            if (btnEl) {
                _aaButton = shared.createCountdownRing(btnEl, {
                    onShow: function (on) {
                        var arrow = document.getElementById('next-round-arrow');
                        if (arrow) arrow.hidden = on;
                    }
                });
            }
        }
        return [_aaHeader, _aaButton].filter(Boolean);
    }

    /**
     * Draw ``status`` ({seconds, remaining}) or take the rings down.
     *
     * #1558: ``held`` — the host stopped the countdown for this reveal. The
     * header says "On hold" where the ring was, and the host reads how to go
     * on. While the countdown runs the host's bar offers "Hold"; End shrinks
     * to its icon so three buttons fit.
     */
    function syncAutoAdvance(status, held) {
        _aaRings().forEach(function (ring) {
            if (status) ring.start(status); else ring.stop();
        });
        var isHeld = !!held && !status;
        var isHost = !!state.isAdmin;
        var heldTag = document.getElementById('header-auto-advance-held');
        if (heldTag) heldTag.hidden = !isHeld;
        var heldHint = document.getElementById('reveal-held-hint');
        if (heldHint) heldHint.hidden = !(isHeld && isHost);
        var holdBtn = document.getElementById('hold-auto-advance-btn');
        var canHold = !!status && isHost;
        if (holdBtn) holdBtn.hidden = !canHold;
        var bar = document.getElementById('reveal-admin-controls');
        if (bar) bar.classList.toggle('has-hold', canHold);
    }

    /** Take the rings down once the reveal is no longer on screen. */
    function stopAutoAdvanceUnlessRevealing() {
        var view = document.getElementById('reveal-view');
        if (view && !view.classList.contains('hidden')) return;
        var heldTag = document.getElementById('header-auto-advance-held');
        if ((_aaHeader && _aaHeader.running()) || (_aaButton && _aaButton.running()) ||
            (heldTag && !heldTag.hidden)) {
            syncAutoAdvance(null);
        }
    }

    window.QuizifyPlayerReveal = {
        syncAutoAdvance: syncAutoAdvance,
        stopAutoAdvanceUnlessRevealing: stopAutoAdvanceUnlessRevealing,
        updateRevealView: updateRevealView,
        updateScoringStatus: updateScoringStatus,
        resetRankMemo: resetRankMemo,
        renderFunFact: renderFunFact
    };

})();
