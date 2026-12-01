/**
 * Quizify Player - Lightning Round Module (issue #42)
 *
 * Renders the fast lightning question view + the end recap grid. The mode
 * has NO reveal between questions, fixed points per correct answer, and
 * power-ups disabled — so this module is intentionally light: show the
 * question, let the player tap once, lock the buttons, wait for the next
 * one to be pushed by the server.
 *
 * Core (player-core.js) injects its `send` function via setSend() so we
 * don't need our own WebSocket handle.
 */
(function () {
    'use strict';

    var pu = window.QuizifyPlayerUtils;
    var state = pu.state;

    var _send = function () {};
    function setSend(fn) { _send = fn; }

    function t(key, vars) {
        var fn = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        return fn(key, vars);
    }

    var _answeredIndex = -1; // shuffled button index we've answered
    var _questionIndex = -1; // #405: server question index of the live question

    // ------------------------------------------------------------------
    // Intro splash (issue #201 — "Bolt Burst")
    // ------------------------------------------------------------------

    function handleLightningSplash(msg) {
        msg = msg || {};
        pu.showView('lightning-splash-view');

        var countEl = document.getElementById('lightning-splash-count');
        if (countEl && typeof msg.num_questions === 'number') {
            countEl.textContent = msg.num_questions;
        }
        var secEl = document.getElementById('lightning-splash-seconds');
        if (secEl && typeof msg.seconds_per_question === 'number') {
            secEl.textContent = Math.round(msg.seconds_per_question) + 's';
        }

        // #285: the splash auto-advances — no host Start bar. Everyone sees
        // the "Starting…" hint while the round arms itself.
        var waitHint = document.getElementById('lightning-splash-waithint');
        if (waitHint) waitHint.classList.remove('hidden');
    }

    // ------------------------------------------------------------------
    // Question render
    // ------------------------------------------------------------------

    function handleLightningQuestion(msg) {
        pu.showView('lightning-view');

        _questionIndex = (typeof msg.index === 'number') ? msg.index : -1;

        var prog = document.getElementById('lightning-progress');
        if (prog) prog.textContent = ((msg.index || 0) + 1) + ' / ' + (msg.num_questions || 5);

        var cat = document.getElementById('lightning-category');
        if (cat) cat.textContent = msg.category || '';

        var img = document.getElementById('lightning-image');
        if (img) {
            // Same guard as player-game.js renderQuestion (issue #257),
            // now shared via QuizifyUtils.safeImageUrl (#540) — rejects
            // javascript:/data: and other schemes before they reach
            // img.src, while allowing the local static mount (#536).
            var safeImg = (window.QuizifyUtils && window.QuizifyUtils.safeImageUrl)
                ? window.QuizifyUtils.safeImageUrl(msg.image_url) : '';
            if (safeImg) {
                // #467: localized generic alt for the lightning image question.
                var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
                img.src = safeImg;
                img.alt = t('game.questionImageAlt');
                img.hidden = false;
            }
            else { img.hidden = true; img.alt = ''; img.removeAttribute('src'); }
        }

        var qtext = document.getElementById('lightning-question-text');
        if (qtext) qtext.textContent = msg.question_text || '';

        var answers = msg.answers || [];
        for (var i = 0; i < 3; i++) {
            var span = document.getElementById('lightning-answer-text-' + i);
            var btn = document.querySelector('[data-lightning-answer="' + i + '"]');
            if (span) {
                // #283/#312: answers may be objects ({text, ...}) or strings —
                // normalize before rendering.
                var a = answers[i];
                span.textContent = ((a && typeof a === 'object') ? a.text : a) || '';
            }
            if (btn) {
                btn.disabled = false;
                btn.classList.remove('answer-btn--correct', 'answer-btn--wrong', 'selected');
                btn.style.visibility = (i < answers.length) ? '' : 'hidden';
            }
        }

        var answered = document.getElementById('lightning-answered');
        if (answered) answered.classList.add('hidden');
        if (_lightningLockTimer) { clearTimeout(_lightningLockTimer); _lightningLockTimer = null; }

        var timer = document.getElementById('lightning-timer');
        if (timer) timer.textContent = Math.ceil(msg.seconds || 15);

        // #1169: the question entrance at half length — Lightning questions
        // come every few seconds. The clock above is already set.
        var shared = window.QuizifyRenderShared;
        if (shared && shared.playEntrance) {
            shared.playEntrance(qtext,
                document.querySelectorAll('[data-lightning-answer]'), { fast: true });
        }

        // #285: no host "end now" control during the auto round.

        _answeredIndex = -1;

        // #895b: a snapshot rebuild, not a fresh question. The server tells
        // this phone whether its entrant has already answered the question it
        // is being handed back — a reload otherwise came back to three live
        // buttons, and the second tap is dropped without a reply
        // (``record_answer`` refuses it, the handler stays silent), so the
        // screen offered an answer the room would never receive.
        if (msg.you_answered) {
            lockAnswered(
                (typeof msg.you_answer_index === 'number') ? msg.you_answer_index : -1
            );
        }
    }

    /**
     * Grey the three buttons and mark the one that stands (#895b).
     *
     * The same end state ``submitAnswer`` leaves behind, so a phone that
     * reloaded mid-question and one that never did read identically.
     * ``index`` is this phone's own button order; -1 means "answered, but the
     * button is unresolvable" (a shuffle the server could not map), which
     * still has to lock — the answer is in either way.
     */
    function lockAnswered(index) {
        _answeredIndex = index;
        var btns = document.querySelectorAll('[data-lightning-answer]');
        for (var i = 0; i < btns.length; i++) {
            btns[i].disabled = true;
            var idx = parseInt(btns[i].getAttribute('data-lightning-answer'), 10);
            btns[i].classList.toggle('selected', idx === index);
        }
        var row = document.getElementById('lightning-answered');
        if (row) row.classList.remove('hidden');
    }

    function handleLightningTick(msg) {
        var timer = document.getElementById('lightning-timer');
        if (timer && typeof msg.remaining === 'number') {
            timer.textContent = Math.ceil(msg.remaining);
        }
    }

    function inTeam() {
        var team = window.QuizifyPlayerTeam;
        return !!(team && team.isTeamMode());
    }

    function submitAnswer(shuffledIndex) {
        // Team mode (#552): the tap sets the TEAM's answer, which any member
        // may still change until the clock stops. So it neither locks this
        // phone nor counts as this player's final say — the server answers
        // with `lightning_team_answer`, which marks what stands and applies
        // the shared lock.
        if (inTeam()) {
            _send('lightning_answer', {
                answer_index: shuffledIndex, index: _questionIndex
            });
            return;
        }

        // One answer per question; ignore re-taps.
        if (_answeredIndex !== -1) return;
        // #405: stamp the tap with the live question index so the server can
        // drop it if the lightning loop has already advanced to the next Q.
        // #1314: send() returns false when the socket is down; then nothing
        // locks and the player can tap again.
        if (_send('lightning_answer', { answer_index: shuffledIndex, index: _questionIndex }) === false) return;
        _answeredIndex = shuffledIndex;

        // Lock buttons + mark the chosen one. No correctness shown until
        // the recap (no reveal between questions) — except the lightweight
        // ack flips a subtle state via handleLightningAnswerResult.
        var btns = document.querySelectorAll('[data-lightning-answer]');
        for (var i = 0; i < btns.length; i++) {
            btns[i].disabled = true;
            if (parseInt(btns[i].getAttribute('data-lightning-answer'), 10) === shuffledIndex) {
                btns[i].classList.add('selected');
            }
        }
        var answered = document.getElementById('lightning-answered');
        if (answered) answered.classList.remove('hidden');
    }

    var _lightningLockTimer = null;

    /**
     * The team's standing lightning answer (#552).
     *
     * ``msg.answer_index`` is already expressed in THIS phone's answer order —
     * the server remaps it per member, because every player sees the answers
     * shuffled differently. The lock belongs to the team, so all buttons go
     * quiet together for the same short moment.
     */
    function handleLightningTeamAnswer(msg) {
        if (typeof msg.index === 'number' && msg.index !== _questionIndex) return;
        var btns = document.querySelectorAll('[data-lightning-answer]');
        for (var i = 0; i < btns.length; i++) {
            var idx = parseInt(btns[i].getAttribute('data-lightning-answer'), 10);
            var isStanding = idx === msg.answer_index;
            btns[i].classList.toggle('selected', isStanding);
            btns[i].disabled = true;
            btns[i].classList.add('is-team-locked');
        }
        var answered = document.getElementById('lightning-answered');
        if (answered) {
            var who = msg.set_by || '';
            answered.textContent = who ? t('teams.standingAnswer', { name: who }) : '';
            answered.classList.remove('hidden');
        }
        if (_lightningLockTimer) clearTimeout(_lightningLockTimer);
        _lightningLockTimer = setTimeout(function () {
            var list = document.querySelectorAll('[data-lightning-answer]');
            for (var j = 0; j < list.length; j++) {
                list[j].disabled = false;
                list[j].classList.remove('is-team-locked');
            }
            _lightningLockTimer = null;
        }, (msg.lock_seconds || 2) * 1000);
    }

    function handleLightningAnswerResult(msg) {
        // Optional subtle feedback on the player's own button (still no
        // "the right answer was X" — that's reserved for the recap).
        var scoreEl = document.getElementById('lightning-score');
        if (scoreEl && typeof msg.score === 'number') scoreEl.textContent = msg.score;
    }

    // ------------------------------------------------------------------
    // Recap render
    // ------------------------------------------------------------------

    function handleLightningRecap(msg) {
        pu.showView('lightning-recap-view');
        var recap = msg.recap || (msg.lightning_recap) || {};
        renderRecap(recap);

        var adminCtl = document.getElementById('lightning-recap-admin');
        var playerMsg = document.getElementById('lightning-recap-player-msg');
        if (adminCtl) adminCtl.classList.toggle('hidden', !state.isAdmin);
        if (playerMsg) playerMsg.classList.toggle('hidden', !!state.isAdmin);

        // #877: re-arm Continue on every recap, not only the first one.
        // The tap disables the button so it cannot double-fire, and nothing
        // ever undid that — but a rematch keeps the phone on this same page
        // (play_again broadcasts a game_state, nobody navigates) and the
        // server clears _lightning_fired, so game two has a lightning round
        // of its own. Its recap used to arrive with game one's dead button,
        // and since the host is a player by default, the one person who has
        // to move the game on was the one sitting in front of it.
        var continueBtn = document.getElementById('lightning-recap-continue-btn');
        if (continueBtn) continueBtn.disabled = false;
    }

    /**
     * Whose row is "mine" in the recap (#552).
     *
     * In team mode the round scored the TEAM, so the recap is keyed by the
     * team — looking myself up by player name finds nothing and every
     * question silently renders as a miss, no matter how the team did.
     *
     * The key is the team ID since #728: two teams may carry the same name,
     * and by name they shared one recap row and one score. The name is still
     * what gets drawn — it arrives in `recap.names` and in each leaderboard
     * row — but it is no longer what anything is looked up by.
     */
    var myEntrant = pu.myEntrant;  // mine.team_id, else my name (player-utils)

    function renderRecap(recap) {
        var lb = recap.leaderboard || [];
        var lbEl = document.getElementById('lightning-recap-leaderboard');
        if (lbEl) {
            var youLabel = (t('lobby.you') && t('lobby.you') !== 'lobby.you')
                ? t('lobby.you') : 'Du';
            var meRow = myEntrant();
            var rows = lb.map(function (p) {
                return {
                    rank: p.rank,
                    name: p.name,
                    score: p.score,
                    // Match on the entrant key, not the printed name — two
                    // teams may share a name (#728), and only one of them
                    // is mine.
                    isYou: pu.entrantKey(p) === meRow
                };
            });
            pu.renderMedalStandings(lbEl, rows, { youLabel: youLabel });
        }

        // Per-question recap rows (Variant C refined): one row per question,
        // focused on THIS player. Always shows the correct answer (green);
        // when the player answered wrong, also shows their own wrong pick.
        var grid = document.getElementById('lightning-recap-grid');
        if (grid) {
            var me = myEntrant();
            var questions = recap.questions || [];
            grid.innerHTML = questions.map(function (q, qi) {
                var result = (q.results || {})[me] || 'miss';
                var ok = result === 'correct';
                var rowCls = ok ? 'lr-recap-row ok' : 'lr-recap-row no';
                var badge = ok ? '✓' : '✗'; // ✓ / ✗

                var html = '<div class="' + rowCls + '">' +
                    '<span class="lr-recap-badge">' + badge + '</span>' +
                    '<div class="lr-recap-body">' +
                        '<div class="lr-recap-q">' +
                            '<span class="lr-recap-qnum">' + (qi + 1) + '.</span> ' +
                            pu.escapeHtml(q.question_text) +
                        '</div>' +
                        '<div class="lr-recap-correct">' +
                            '<span class="lr-recap-tag" data-i18n="lightning.correctTag">' +
                            pu.escapeHtml(t('lightning.correctTag')) + '</span>' +
                            pu.escapeHtml(q.correct_answer) +
                        '</div>';

                // Player answered wrong → surface their pick.
                if (!ok && result === 'wrong') {
                    var chosen = (q.chosen || {})[me];
                    if (chosen) {
                        html += '<div class="lr-recap-yours">' +
                            '<span class="lr-recap-tag" data-i18n="lightning.youSaidTag">' +
                            pu.escapeHtml(t('lightning.youSaidTag')) + '</span>' +
                            pu.escapeHtml(chosen) +
                            '</div>';
                    }
                }

                html += '</div></div>';
                return html;
            }).join('');
        }
    }

    // ------------------------------------------------------------------
    // Wiring
    // ------------------------------------------------------------------

    function init() {
        var btns = document.querySelectorAll('[data-lightning-answer]');
        for (var i = 0; i < btns.length; i++) {
            (function (idx) {
                btns[idx].addEventListener('click', function () {
                    submitAnswer(parseInt(this.getAttribute('data-lightning-answer'), 10));
                });
            })(i);
        }
        // #285: the splash auto-advances and the round auto-ends — no host
        // start/end controls. The recap's only action resumes the paused main
        // game via the normal next_question advance.
        var continueBtn = document.getElementById('lightning-recap-continue-btn');
        if (continueBtn) {
            continueBtn.addEventListener('click', function () {
                // #1183: the shared host-step lock (≥ 1.5 s and until the
                // phase moves on) instead of a one-shot disable.
                window.QuizifyPlayerUtils.hostStep(continueBtn, _send, 'next_question');
            });
        }
    }

    window.QuizifyPlayerLightning = {
        setSend: setSend,
        init: init,
        handleLightningSplash: handleLightningSplash,
        handleLightningQuestion: handleLightningQuestion,
        handleLightningTick: handleLightningTick,
        handleLightningTeamAnswer: handleLightningTeamAnswer,
        handleLightningAnswerResult: handleLightningAnswerResult,
        handleLightningRecap: handleLightningRecap,
        renderRecap: renderRecap
    };
})();
