/**
 * Quizify Player - Game Module
 * Playing phase: question display, answer submission, timer, power-ups, leaderboard
 */

(function () {
    'use strict';

    var pu = window.QuizifyPlayerUtils;
    var utils = window.QuizifyUtils || {};
    var state = pu.state;

    // ============================================
    // Countdown Timer
    // ============================================

    var countdownInterval = null;

    // Screen-reader countdown announcements (#380). The visible #timer is
    // aria-live="off" so VoiceOver no longer reads every tick; instead we push
    // a single terse announcement into the separate #timer-sr-announce polite
    // region at meaningful moments (10s / 5s left). `lastAnnouncedSecond`
    // dedupes repeated ticks at the same whole second (server sends decimals →
    // ceil can repeat a value) and resets whenever we're back above 10s, i.e.
    // at the start of each new question, without any extra lifecycle wiring.
    var lastAnnouncedSecond = null;

    function announceTimeLeft(seconds) {
        if (seconds > 10) {
            // #852: above ten seconds there is nothing true to say, so the
            // region must be empty rather than merely un-rewritten. Resetting
            // only the dedupe left the previous clock's last sentence
            // standing for every path that keeps ticking without going
            // through stopCountdown — the Hot Seat's seat question is one
            // (the auction's countdown had just crossed ten seconds, and the
            // chair's question opened under "10 seconds left" with 24 on the
            // visible clock).
            clearTimeAnnouncement();
            return;
        }
        if (seconds !== 10 && seconds !== 5) return;
        if (seconds === lastAnnouncedSecond) return;
        lastAnnouncedSecond = seconds;
        var region = document.getElementById('timer-sr-announce');
        if (!region) return;
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        var key = seconds === 10 ? 'game.timerTenLeft' : 'game.timerFiveLeft';
        // #839: carry the key, not only the rendered sentence. The phone
        // follows the room's language (#809 / _syncServerLanguage), and every
        // other translated node is re-rendered by the initPageTranslations
        // sweep because it has a data-i18n attribute to be found by. Without
        // one this region kept the language it was written in — a German game
        // whose players had just finished an English one was reading
        // "5 seconds left" into VoiceOver.
        region.setAttribute('data-i18n', key);
        region.textContent = t(key);
    }

    /**
     * Empty the polite region (#839).
     *
     * It is a sentence, not a counter: nothing overwrites it until the timer
     * next crosses 10s or 5s, so between questions it kept telling anyone who
     * came back to the page that five seconds were left while the visible
     * clock read 43. Removing the attribute as well as the text stops the
     * next language sweep from writing the sentence back.
     */
    function clearTimeAnnouncement() {
        lastAnnouncedSecond = null;
        var region = document.getElementById('timer-sr-announce');
        if (!region) return;
        region.removeAttribute('data-i18n');
        region.textContent = '';
    }

    /**
     * Restart the timer's one-shot pulse so it begins with the digit (#650).
     *
     * The animation used to be `infinite` in CSS, which left it free-running
     * at its own rate and phase while the number changed once a second — two
     * clocks that could never agree. Retriggering it here binds the pulse to
     * the tick that writes the digit, so they start together every second and
     * cannot drift apart.
     *
     * The reflow between remove and add is required, not defensive: without
     * it the browser coalesces both class changes into no change at all and
     * the running animation simply continues.
     */
    function pulseTimer(el) {
        el.classList.remove('timer--tick');
        void el.offsetWidth;
        el.classList.add('timer--tick');
    }

    /**
     * Start countdown timer
     * @param {number} deadline - Server deadline timestamp in milliseconds
     */
    function startCountdown(deadline) {
        stopCountdown();
        if (window.QuizifyPlayerSound) window.QuizifyPlayerSound.resetTick();

        var timerElement = document.getElementById('timer');
        if (!timerElement) return;

        timerElement.classList.remove('timer--warning', 'timer--critical', 'timer--tick');

        function updateCountdown() {
            var now = Date.now();
            var remaining = Math.max(0, Math.ceil((deadline - now) / 1000));

            timerElement.textContent = remaining;
            announceTimeLeft(remaining);

            // Soft tick in the last 5 seconds (one per whole second), only
            // while this phone still has to answer (#1185).
            _tick(remaining);

            if (remaining <= 5) {
                timerElement.classList.remove('timer--warning');
                timerElement.classList.add('timer--critical');
                pulseTimer(timerElement);
            } else if (remaining <= 10) {
                timerElement.classList.remove('timer--critical', 'timer--tick');
                timerElement.classList.add('timer--warning');
            } else {
                timerElement.classList.remove('timer--warning', 'timer--critical', 'timer--tick');
            }

            var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
            timerElement.setAttribute('aria-label', t('game.timerRemainingAria', { seconds: remaining }));

            if (remaining <= 0) {
                timerElement.setAttribute('aria-label', t('game.timerUpAria'));
                stopCountdown();
                _setTimeUp(true);
            }
        }

        updateCountdown();
        countdownInterval = setInterval(updateCountdown, 1000);
    }

    /**
     * Stop countdown timer
     */
    function stopCountdown() {
        if (countdownInterval) {
            clearInterval(countdownInterval);
            countdownInterval = null;
        }
        // #839: this is every end of a question — the reveal, the finale, the
        // clock reaching zero — and it is also startCountdown's own first
        // statement, so a question STARTING clears the previous question's
        // announcement through here too. One place, four exits.
        clearTimeAnnouncement();
        _setTimeUp(false);
    }

    // #1174: clock at zero, no reveal yet. An unanswered phone gets a neutral
    // timer and dimmed tiles that refuse taps (the server answers late ones
    // with ERR_ROUND_EXPIRED). Cleared through stopCountdown.
    var _timeUp = false;

    // Has this phone (or its team) already answered the live question? The
    // time-up dimming and the countdown tick both ask (#1174, #1185).
    function _hasAnswered() {
        var grid = document.getElementById('answer-buttons');
        return !!(hasSubmitted || _guessPending ||
            (grid && grid.querySelector && grid.querySelector('.has-team-answer')));
    }

    // #1185: the last-five-seconds tick only on phones that still have to
    // answer. It ran on every phone, each on its own clock — up to 30 offset
    // ticks in five seconds at people who could no longer do anything.
    function _tick(remaining) {
        if (!window.QuizifyPlayerSound || _hasAnswered()) return;
        window.QuizifyPlayerSound.tickFromRemaining(remaining);
    }

    function _setTimeUp(on) {
        _timeUp = !!on;
        var grid = document.getElementById('answer-buttons');
        var answered = _hasAnswered();
        var dim = _timeUp && !answered;
        var timerEl = document.getElementById('timer');
        if (timerEl && timerEl.classList) timerEl.classList.toggle('timer--up', dim);
        // Variant B: the clock says game.timerUpAria (a missing bundle keeps "0").
        if (timerEl && _timeUp) {
            var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
            var upText = t('game.timerUpAria');
            timerEl.textContent = (dim && upText && upText !== 'game.timerUpAria') ? upText : '0';
        }
        if (grid && grid.classList) grid.classList.toggle('is-time-up', dim);
        var est = document.getElementById('estimate-container');
        if (est && est.classList) est.classList.toggle('is-time-up', dim);
        var pwr = document.getElementById('powerup-btn');
        if (pwr && pwr.classList) pwr.classList.toggle('is-time-up', dim);
    }

    // ============================================
    // Freeze lockout "Ice Card" overlay (#322, Variant A)
    // ============================================

    // Ring geometry: r=54 -> circumference 2*pi*54 ~= 339.29 (matches the
    // stroke-dasharray in 07-player.css). The progress stroke depletes by
    // raising stroke-dashoffset toward the full circumference as time runs.
    var FROZEN_RING_CIRC = 2 * Math.PI * 54;
    var frozenInterval = null;

    /**
     * Show the frozen overlay and run a per-second countdown ring for
     * `seconds` seconds. While shown, answer taps are blocked both visually
     * (full-scrim overlay) and interactively (handleAnswerClick early-returns
     * when the overlay is active; server also rejects via ERR_FROZEN). The
     * overlay auto-removes when the countdown hits 0, or when stopFrozenOverlay
     * is called (question advances / reveal / reset). Idempotent: a fresh call
     * tears down any in-flight timer first so we never leak intervals or stack
     * two countdowns.
     *
     * @param {number} seconds - lockout duration from effect.freeze_duration
     */
    function startFrozenOverlay(seconds) {
        var overlay = document.getElementById('frozen-overlay');
        if (!overlay) return;

        // Defensive: a non-positive/garbage duration shouldn't strand the
        // player behind a permanent overlay — just don't show it.
        var total = Math.max(0, Math.floor(Number(seconds) || 0));
        if (total <= 0) { stopFrozenOverlay(); return; }

        // Clear any previous run (e.g. a second freeze before the first
        // elapsed) so timers don't stack.
        if (frozenInterval) {
            clearInterval(frozenInterval);
            frozenInterval = null;
        }

        var numEl = document.getElementById('frozen-ring-num');
        var progEl = document.getElementById('frozen-ring-prog');

        overlay.classList.remove('hidden');

        var remaining = total;

        function paint() {
            if (numEl) numEl.textContent = remaining;
            if (progEl) {
                // fraction elapsed -> how much of the ring is "used up"
                var elapsedFrac = (total - remaining) / total;
                progEl.style.strokeDashoffset = (FROZEN_RING_CIRC * elapsedFrac).toFixed(2);
            }
        }

        // Initial frame: full ring, full number.
        paint();

        frozenInterval = setInterval(function () {
            remaining -= 1;
            if (remaining <= 0) {
                remaining = 0;
                paint();
                stopFrozenOverlay();
                return;
            }
            paint();
        }, 1000);
    }

    /**
     * Hide the frozen overlay and clear its countdown timer. Safe to call
     * unconditionally (no-op if not shown) — used both by the countdown
     * itself reaching 0 and by lifecycle teardown (new question / reveal /
     * reset) to guarantee no stuck overlay if the question changes before
     * the timer elapses.
     */
    function stopFrozenOverlay() {
        if (frozenInterval) {
            clearInterval(frozenInterval);
            frozenInterval = null;
        }
        var overlay = document.getElementById('frozen-overlay');
        if (overlay) overlay.classList.add('hidden');
    }

    /**
     * @returns {boolean} true while the frozen overlay is on screen, so the
     * answer-tap handler can hard-block submits even if a tap somehow lands.
     */
    function isFrozen() {
        var overlay = document.getElementById('frozen-overlay');
        return !!(overlay && !overlay.classList.contains('hidden'));
    }

    /**
     * Update timer from server tick
     * @param {number} remaining - Remaining seconds
     */
    function updateTimer(remaining) {
        var timerElement = document.getElementById('timer');
        if (!timerElement) return;

        // Server sends decimals (e.g. 19.5) for smoother bar animations;
        // display as a whole-second integer so the count text reads cleanly.
        var displaySeconds = Math.ceil(remaining);
        // #1174: a late zero tick keeps "Time is up!"; a tick with time left wins.
        if (_timeUp) {
            if (displaySeconds <= 0) return;
            _setTimeUp(false);
        }
        timerElement.textContent = displaySeconds;
        announceTimeLeft(displaySeconds);

        // Soft tick in the last 5 seconds (one per whole second), only while
        // this phone still has to answer (#1185).
        _tick(remaining);

        // #434: same clock, same sharpening as the board.
        setRevealBlur(remaining);

        if (remaining <= 5) {
            timerElement.classList.remove('timer--warning');
            timerElement.classList.add('timer--critical');
        } else if (remaining <= 10) {
            timerElement.classList.remove('timer--critical');
            timerElement.classList.add('timer--warning');
        } else {
            timerElement.classList.remove('timer--warning', 'timer--critical');
        }

        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        timerElement.setAttribute('aria-label', t('game.timerRemainingAria', { seconds: displaySeconds }));
    }

    // ============================================
    // Question Rendering
    // ============================================

    /**
     * Render question text and answer buttons
     * @param {Object} data - Question data with text, answers, category
     */
    // Wager state (gameplay idea #3, reworked by #656). The bet used to be
    // placed on the question screen, with the answer buttons disabled until it
    // was in — which meant the answer clock was already draining while the
    // table argued about the stake, and the question could be read before
    // betting. Betting is its own phase now (``wager_window``), so nothing
    // here gates the answer buttons; this only remembers what was locked in,
    // so the question screen can show it back.
    var _wagerState = { active: false, submitted: false, pct: 0, round: 0 };

    // #434: progressive reveal on the player's banner. The dashboard blurs
    // the picture as the timer drains; the phone has to do the same, or a
    // player simply reads the sharp copy in their hand and the mechanic on the
    // TV is decoration.
    // Shared with the television since #787: the arithmetic and the CSS custom
    // property are identical on both, only the canvas size and the element
    // list differ, so both come from
    // QuizifyRenderShared.createProgressiveReveal and the phone passes its own.
    var REVEAL_MAX_BLUR_PX = 14;   // smaller canvas than the TV, same feel

    function _revealTargets() {
        // The zoom overlay renders a SECOND <img> from the same src, so it has
        // to carry the blur too — otherwise one tap on the magnifier defeats
        // the whole round.
        return [
            document.getElementById('question-image'),
            document.getElementById('image-zoom-img'),
        ];
    }

    var _reveal = window.QuizifyRenderShared.createProgressiveReveal({
        maxBlurPx: REVEAL_MAX_BLUR_PX,
        targets: _revealTargets
    });

    function setRevealBlur(remaining) {
        _reveal.set(remaining);
    }

    function clearRevealBlur() {
        _reveal.clear();
    }

    // Issue #183: render the question image banner + wire tap-to-zoom.
    function renderQuestionImageBanner(imgUrl, revealStyle, duration) {
        var media = document.getElementById('question-media');
        var img = document.getElementById('question-image');
        if (!media || !img) return;
        // Allowed forms live in QuizifyUtils.safeImageUrl, mirroring the
        // server's sanitizer — absolute http(s) or the integration's own
        // static mount (#536/#540).
        var safeImg = (window.QuizifyUtils && window.QuizifyUtils.safeImageUrl)
            ? window.QuizifyUtils.safeImageUrl(imgUrl) : '';
        // #1182 L10: the frame keeps its height while the picture loads (a
        // skeleton, not an empty box with the clock running) and says so
        // when it fails. It used to collapse to text-only, which turned
        // "Who is in this picture?" into an unanswerable question that still
        // counted. The question still counts (decision 2a); the TV may have
        // the picture.
        var missing = document.getElementById('question-image-missing');
        media.classList.remove('is-loading', 'is-missing');
        if (missing) missing.hidden = true;
        img.onload = function() { media.classList.remove('is-loading'); };
        img.onerror = function() {
            img.removeAttribute('src');
            media.classList.remove('is-loading');
            media.classList.add('is-missing');
            if (missing) missing.hidden = false;
        };
        // Reset first — the banner element is reused every round, so a blur
        // left over from the last question must not bleed into this one.
        clearRevealBlur();
        if (safeImg) {
            // #467: populate a localized generic alt so the image question
            // isn't announced as an unlabelled graphic.
            var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
            media.classList.add('is-loading');
            img.src = safeImg;
            img.alt = t('game.questionImageAlt');
            media.hidden = false;
            if (revealStyle === 'progressive') {
                _reveal.arm(duration);
            }
        } else {
            img.removeAttribute('src');
            img.alt = '';
            media.hidden = true;
        }
    }

    // Issue #736: warm the NEXT round's picture while the reveal is on screen.
    //
    // Without this the first byte of the image is requested by
    // renderQuestionImageBanner above, i.e. after `question_started` — and
    // player-core stamps the countdown deadline from `timer_duration` in the
    // same message, so the clock is already draining while up to twenty-one
    // clients pull the same ~99 KB (worst case 331 KB) file off Home Assistant
    // at once. The reveal is dead air on the network, and the hint rides
    // `round_summary`, so the fetch moves there.
    //
    // The reference is kept on purpose: a detached Image with no live
    // reference is collectable, and some browsers abandon its request.
    // Shared with the television since #787: the sanitizer, the detached
    // `new Image()` and the reason it must never be `#question-image` are the
    // same argument on both surfaces.
    function preloadNextImage(imgUrl) {
        window.QuizifyRenderShared.preloadNextImage(imgUrl);
    }

    // Wire the fullscreen zoom overlay once. The overlay shows the current
    // banner image at full size; closing returns to the game view.
    function _initImageZoom() {
        var zoomBtn = document.getElementById('question-image-zoom');
        var overlay = document.getElementById('image-zoom-overlay');
        var closeBtn = document.getElementById('image-zoom-close');
        var overlayImg = document.getElementById('image-zoom-img');
        var bannerImg = document.getElementById('question-image');
        if (!zoomBtn || !overlay || !overlayImg) return;

        function open() {
            if (bannerImg && bannerImg.getAttribute('src')) {
                overlayImg.src = bannerImg.getAttribute('src');
                overlayImg.alt = bannerImg.getAttribute('alt') || '';
                overlay.classList.remove('hidden');
            }
        }
        function close() {
            overlay.classList.add('hidden');
            overlayImg.removeAttribute('src');
        }
        zoomBtn.addEventListener('click', open);
        if (closeBtn) closeBtn.addEventListener('click', close);
        overlay.addEventListener('click', function(e) {
            if (e.target === overlay) close();
        });
        document.addEventListener('keydown', function(e) {
            if (e.key === 'Escape' && !overlay.classList.contains('hidden')) close();
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', _initImageZoom);
    } else {
        _initImageZoom();
    }

    // Tracks whether the current round is an estimate question (#275) so the
    // shared reset/submit paths know which input is live.
    var _isEstimateRound = false;

    /**
     * The purple pill next to "Round 1 of 10" (#1006).
     *
     * ``#game-difficulty-badge`` shipped with the player.html port and nothing
     * ever wrote into it, so every question showed an empty capsule. It now
     * carries the question's own difficulty — the same icon + word the lobby
     * badge uses, built from a data-i18n span so a later language change
     * re-renders it (#809/#851). Anything we have no label for hides the pill
     * instead of drawing it hollow.
     */
    var DIFFICULTY_ICONS = { 'easy': '🌱', 'medium': '🎯', 'hard': '🔥' };

    function paintDifficultyBadge(difficulty) {
        var badge = document.getElementById('game-difficulty-badge');
        if (!badge) return;
        var diff = String(difficulty || '').toLowerCase();
        if (!DIFFICULTY_ICONS[diff]) {
            badge.textContent = '';
            badge.classList.add('hidden');
            return;
        }
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        var key = 'difficulties.' + diff;
        badge.innerHTML = DIFFICULTY_ICONS[diff] + ' <span data-i18n="' + key + '">'
            + pu.escapeHtml(t(key)) + '</span>';
        badge.classList.remove('hidden');
    }

    function renderQuestion(data) {
        var questionText = document.getElementById('question-text');
        var questionCategory = document.getElementById('question-category');
        var answerButtons = document.getElementById('answer-buttons');

        if (questionText) questionText.textContent = data.question_text || '';
        if (questionCategory) questionCategory.textContent = data.category || '';
        paintDifficultyBadge(data.difficulty);

        // Issue #25 + #183 (Variant 1): question image as a fixed-height
        // banner preview with tap-to-zoom. Only absolute http(s) URLs are
        // shown (server already sanitises; this is defence-in-depth).
        // Absent/invalid/load-error → the banner is hidden so the answer
        // pills stay reachable above the fold (graceful text-only fallback).
        // #731: the blur is a fraction of the round, not of what is left of
        // it. On the live path the two are the same number, so timer_duration
        // was fine; on a restore it is the remaining seconds, which would draw
        // full blur at the moment the phone comes back and then sharpen twice
        // as fast. reveal_duration is the full round, set by the restore path.
        renderQuestionImageBanner(
            data.image_url, data.reveal_style,
            data.reveal_duration || data.timer_duration
        );
        // Paint the blur at the position the round is actually at, rather than
        // waiting up to a second for the first timer tick to correct it — on a
        // restore that first frame would otherwise be the wrong picture. Guarded
        // because renderQuestion is reached from paths that carry no clock, and
        // a non-number here would compute a NaN blur radius.
        if (typeof data.timer_duration === 'number') {
            setRevealBlur(data.timer_duration);
        }

        // #275: branch on the question type. Estimate questions swap the 3-
        // answer grid for a slider (Variant B). Toggle the two sections and
        // render the right one. The estimate path has no wager UI.
        _isEstimateRound = (data.question_type === 'estimate');
        var estimateContainer = document.getElementById('estimate-container');
        var answersContainer = document.getElementById('answers-container');
        if (_isEstimateRound) {
            if (estimateContainer) estimateContainer.classList.remove('hidden');
            if (answersContainer) answersContainer.classList.add('hidden');
            _showWagerBadge(false);
            renderEstimateInput(data);
            _playQuestionEntrance(questionText, []);
            return;
        }
        if (estimateContainer) estimateContainer.classList.add('hidden');
        if (answersContainer) answersContainer.classList.remove('hidden');

        // #656: the bet was placed and closed before this message existed, so
        // the panel is only a reminder here. Deliberately no button gating —
        // gating on "has wagered" would lock a player who let the window lapse
        // out of answering at all.
        _showWagerBadge(!!data.is_final_round);

        if (answerButtons) {
            var answers = data.answers || [];
            var buttons = answerButtons.querySelectorAll('.answer-btn');

            for (var i = 0; i < buttons.length; i++) {
                var btn = buttons[i];
                btn.dataset.index = String(i);

                var textEl = btn.querySelector('.answer-text');
                if (textEl) {
                    // #283/#312: answers may arrive as objects ({text, ...})
                    // or plain strings — normalize before rendering.
                    var a = answers[i];
                    textEl.textContent = ((a && typeof a === 'object') ? a.text : a) || '';
                }

                // Re-apply selected state if player already submitted
                if (hasSubmitted && lastSubmittedIndex === i) {
                    btn.disabled = true;
                    btn.classList.add('is-selected');
                    btn.classList.remove('is-correct', 'is-wrong', 'is-eliminated', 'hidden');
                } else if (hasSubmitted) {
                    btn.disabled = true;
                    btn.classList.remove('is-selected', 'is-correct', 'is-wrong', 'is-eliminated', 'hidden');
                } else {
                    btn.disabled = false;
                    btn.classList.remove('is-selected', 'is-correct', 'is-wrong', 'is-eliminated', 'hidden');
                }
            }
        }

        // Show/hide submitted confirmation
        var confirmation = document.getElementById('submitted-confirmation');
        if (confirmation) confirmation.classList.toggle('hidden', !hasSubmitted);

        _playQuestionEntrance(questionText,
            answerButtons ? answerButtons.querySelectorAll('.answer-btn') : []);
    }

    // #1169: the question entrance — the headline, then the answer tiles
    // 50 ms apart. Decoration over a question that is already live: the
    // countdown is started by the caller and does not wait for it.
    function _playQuestionEntrance(head, tiles, fast) {
        var shared = window.QuizifyRenderShared;
        if (shared && shared.playEntrance) shared.playEntrance(head, tiles, { fast: !!fast });
    }

    // ============================================
    // Lock-in (#1169)
    // ============================================
    //
    // The picked tile presses in, the others step back, a check draws itself
    // in the picked tile, and the confirmation line under the grid says
    // "Sent" — "Sent · waiting for N more" while the room is still answering.
    // Styling in 07-player.css. Solo answers only: a team answer stays open
    // to change until the clock stops (#365), so it is never "sent".

    var LOCK_CHECK_PATH = 'M5 12.5l4.5 4.5L19 7.5';

    function _lockCheckSvg() {
        var ns = 'http://www.w3.org/2000/svg';
        var svg = document.createElementNS(ns, 'svg');
        svg.setAttribute('class', 'lock-in-check');
        svg.setAttribute('viewBox', '0 0 24 24');
        svg.setAttribute('aria-hidden', 'true');
        svg.setAttribute('focusable', 'false');
        var path = document.createElementNS(ns, 'path');
        path.setAttribute('d', LOCK_CHECK_PATH);
        svg.appendChild(path);
        return svg;
    }

    // #1173: the estimate's lock-in. `est-locked` dims the track and shrinks
    // the thumb; `animate` (a live ack, never a restore) also draws the check.
    function _estimateLockIn(on, animate) {
        var box = document.getElementById('estimate-container');
        var conf = document.getElementById('estimate-submitted-confirmation');
        if (box) box.classList.toggle('est-locked', on);
        if (!conf) return;
        var old = conf.querySelector('.lock-in-check');
        if (old) conf.removeChild(old);
        conf.classList.remove('est-lock-anim');
        if (on && animate && document.createElementNS &&
            window.QuizifyRenderShared && !window.QuizifyRenderShared.prefersReducedMotion()) {
            conf.insertBefore(_lockCheckSvg(), conf.firstChild);
            conf.classList.add('est-lock-anim');
        }
    }

    function _applyLockIn(selectedIndex) {
        var grid = document.getElementById('answer-buttons');
        if (grid && grid.classList) grid.classList.add('is-locked');
        if (grid && grid.querySelectorAll && selectedIndex >= 0 &&
            document.createElementNS) {
            var buttons = grid.querySelectorAll('.answer-btn');
            for (var i = 0; i < buttons.length; i++) {
                var btn = buttons[i];
                if (parseInt(btn.dataset.index, 10) !== selectedIndex) continue;
                if (btn.querySelector && btn.querySelector('.lock-in-check')) continue;
                btn.appendChild(_lockCheckSvg());
            }
        }
        _paintSentLine();
    }

    function _clearLockIn() {
        var grid = document.getElementById('answer-buttons');
        if (!grid) return;
        if (grid.classList) grid.classList.remove('is-locked');
        if (grid.querySelectorAll) {
            var checks = grid.querySelectorAll('.lock-in-check');
            for (var i = 0; i < checks.length; i++) {
                if (checks[i].parentNode) checks[i].parentNode.removeChild(checks[i]);
            }
        }
        _paintSentLine();
    }

    // How many entrants the room is still waiting on, not counting this
    // phone's own (its answer is in, even if the tracker has not caught up).
    function _stillAnswering() {
        var mine = myEntrant();
        return _latestPlayers.filter(function (p) {
            return p && !p.submitted && entrantKey(p) !== mine;
        }).length;
    }

    function _paintSentLine() {
        var line = document.getElementById('lock-in-status-text');
        if (!line) return;
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || null;
        var left = hasSubmitted ? _stillAnswering() : 0;
        var text;
        if (left > 0) {
            text = t ? t('game.sentWaiting', { count: left }) : '';
        } else {
            text = t ? t('game.sent') : '';
        }
        // A missing bundle hands the key back; keep whatever the page shows.
        if (text && text.indexOf('game.') !== 0) line.textContent = text;
    }

    // ============================================
    // Estimate question (#275, Variant B — slider)
    // ============================================

    // Current estimate range/step/unit, cached so the live value display and
    // submit can read them without re-parsing the message.
    var _estimate = { min: 0, max: 100, step: 1, unit: '' };

    function _formatEstimateValue(val) {
        // Drop a trailing .0 so integer guesses read cleanly; keep the unit.
        var n = (Math.round(val * 1000) / 1000);
        // #1177: digits in the game language ("384.400", "3,5").
        var I = window.QuizifyI18n;
        var text = (I && I.formatNumber)
            ? I.formatNumber(n)
            : ((n === Math.round(n)) ? String(Math.round(n)) : String(n));
        return _estimate.unit ? (text + ' ' + _estimate.unit) : text;
    }

    function renderEstimateInput(data) {
        var est = data.estimate || {};
        var min = Number(est.min);
        var max = Number(est.max);
        var step = Number(est.step) || 1;
        if (!isFinite(min)) min = 0;
        if (!isFinite(max) || max <= min) max = min + 100;
        _estimate = { min: min, max: max, step: step, unit: est.unit || '' };

        var slider = document.getElementById('estimate-slider');
        var valueEl = document.getElementById('estimate-value');
        var minEl = document.getElementById('estimate-scale-min');
        var midEl = document.getElementById('estimate-scale-mid');
        var maxEl = document.getElementById('estimate-scale-max');
        var submitBtn = document.getElementById('estimate-submit-btn');
        var confirmation = document.getElementById('estimate-submitted-confirmation');

        var mid = min + (max - min) / 2;

        if (minEl) minEl.textContent = _formatEstimateValue(min);
        if (midEl) midEl.textContent = _formatEstimateValue(mid);
        if (maxEl) maxEl.textContent = _formatEstimateValue(max);

        if (slider) {
            slider.min = String(min);
            slider.max = String(max);
            slider.step = String(step);
            // Default to the midpoint (snapped to step) so the thumb starts
            // centred rather than at an extreme.
            var startVal = Math.round((mid - min) / step) * step + min;
            slider.value = String(startVal);
            slider.setAttribute('aria-valuemin', String(min));
            slider.setAttribute('aria-valuemax', String(max));

            function syncValue() {
                var v = Number(slider.value);
                if (valueEl) valueEl.textContent = _formatEstimateValue(v);
                slider.setAttribute('aria-valuenow', String(v));
                slider.setAttribute('aria-valuetext', _formatEstimateValue(v));
            }
            slider.oninput = syncValue;
            syncValue();

            // Re-apply locked state on a reconnect mid-round. `_guessPending`
            // rides along (#750) so a re-render while a guess is in flight
            // can't hand the slider back mid-ack.
            slider.disabled = hasSubmitted || _guessPending;
        }

        if (submitBtn) {
            submitBtn.disabled = hasSubmitted || _guessPending;
            submitBtn.onclick = function () {
                var send = window.QuizifyPlayer && window.QuizifyPlayer.send;
                if (send) handleEstimateSubmit(send);
            };
        }

        if (confirmation) confirmation.classList.toggle('hidden', !hasSubmitted);
        _estimateLockIn(hasSubmitted, false);
    }

    // #750: a guess is in flight — sent, not yet acknowledged. The estimate
    // round is the one path with no per-answer ``answer_result``, so the
    // server's ``guess_accepted`` is the only confirmation that exists.
    var _guessPending = false;

    // Codes where handing the slider back makes sense: the guess bounced for
    // a reason a second attempt can clear. ALREADY_SUBMITTED / ROUND_EXPIRED /
    // NOT_IN_GAME are final for this round — unlocking there would only buy
    // the player a second refusal.
    var GUESS_RETRYABLE_CODES = { INVALID_ACTION: true, FROZEN: true };

    function _setEstimateLocked(locked) {
        var slider = document.getElementById('estimate-slider');
        if (slider) slider.disabled = locked;
        var submitBtn = document.getElementById('estimate-submit-btn');
        if (submitBtn) submitBtn.disabled = locked;
    }

    function _showEstimateConfirmation(show) {
        var confirmation = document.getElementById('estimate-submitted-confirmation');
        if (confirmation) confirmation.classList.toggle('hidden', !show);
    }

    /**
     * Submit the current slider value as a numeric guess (#275). Clamps to the
     * range, greys the slider + button so a second tap can't double-submit,
     * and sends the same ``submit_answer`` message the MC path uses, carrying
     * ``guess``.
     *
     * What it deliberately does NOT do any more (#750) is claim success. The
     * "Submitted!" tick and the real ``hasSubmitted`` lock wait for the
     * server's ``guess_accepted``; before that the round could still be over,
     * the player frozen, or the socket dead — and the old optimistic version
     * showed a confirmed tick in every one of those cases.
     */
    function handleEstimateSubmit(sendFn) {
        if (hasSubmitted || _guessPending || _timeUp) return;
        if (isFrozen()) return;
        var slider = document.getElementById('estimate-slider');
        if (!slider) return;
        var guess = Number(slider.value);
        if (!isFinite(guess)) return;
        // Clamp defensively (the slider already constrains this).
        guess = Math.max(_estimate.min, Math.min(_estimate.max, guess));

        _guessPending = true;
        _setEstimateLocked(true);

        // sendFn returns false when the socket is down (#621) — it already
        // toasts. Give the slider straight back rather than waiting for an
        // ack that was never asked for.
        if (sendFn('submit_answer', { guess: guess }) === false) {
            _guessPending = false;
            _setEstimateLocked(false);
        }
    }

    /**
     * The server took the guess (``guess_accepted``, #750). Now — and only
     * now — the round is spent for this player.
     */
    function confirmGuess() {
        if (!_guessPending) return;
        _guessPending = false;
        hasSubmitted = true;
        _setEstimateLocked(true);
        _showEstimateConfirmation(true);
        _estimateLockIn(true, true);
    }

    /**
     * The server refused the guess. Unlock only for the codes a retry can
     * survive; everything else stays locked with the error toast as the
     * explanation.
     */
    function releaseGuess(code) {
        if (!_guessPending) return;
        if (!GUESS_RETRYABLE_CODES[code]) return;
        _guessPending = false;
        _setEstimateLocked(false);
        _showEstimateConfirmation(false);
        _estimateLockIn(false);
    }

    /**
     * Render the final round's betting window (#656).
     *
     * The screen deliberately has no question on it: category, bank, slider.
     * Betting on a question you can already read is not betting, and the
     * countdown here is the *window's*, not the answer clock — that one does
     * not start until this screen goes away.
     *
     * @param {Object} data - wager_window payload (category, player_score,
     *                        window_duration, round_num)
     */
    function renderWagerWindow(data) {
        var panel = document.getElementById('wager-panel');
        if (!panel) return;

        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        var round = data.round_num || 0;

        // A reconnect snapshot can arrive right behind the live message.
        // Re-rendering then would snap the slider back to 25% under the
        // player's thumb, or re-open a bet they had already locked in.
        if (_wagerState.active && _wagerState.round === round) {
            // #1558: a resume after a pause. The bet stays as it was; only
            // the window's clock picks up the seconds that were left.
            var left = data.window_duration || 0;
            if (left > 0) startCountdown(Date.now() + left * 1000);
            return;
        }
        _wagerState = { active: true, submitted: false, pct: 0, round: round };

        // Clear the question furniture: no text, no image, no answers. The
        // category is the only clue the bet is placed on.
        var categoryEl = document.getElementById('question-category');
        var questionText = document.getElementById('question-text');
        var media = document.getElementById('question-media');
        var answersContainer = document.getElementById('answers-container');
        var estimateContainer = document.getElementById('estimate-container');
        var tracker = document.getElementById('submission-tracker');
        var confirmation = document.getElementById('submitted-confirmation');
        if (categoryEl) categoryEl.textContent = data.category || '';
        if (questionText) questionText.textContent = t('wager.questionPending');
        if (media) media.hidden = true;
        if (answersContainer) answersContainer.classList.add('hidden');
        if (estimateContainer) estimateContainer.classList.add('hidden');
        if (tracker) tracker.classList.add('hidden');
        if (confirmation) confirmation.classList.add('hidden');

        // The window's own countdown. Reuses the round timer element, which is
        // free: no answer clock is running yet, which is the entire point.
        var seconds = data.window_duration || 0;
        if (seconds > 0) startCountdown(Date.now() + seconds * 1000);

        panel.classList.remove('hidden', 'wager-panel--collapsed');
        _paintWagerPanel(data.player_score || 0);

        // #876: this phone has already bet — a reload, not a fresh window.
        // Painting stops at a live 25% slider, which invites a second submit
        // that silently overwrites the first, and leaves `submitted` false so
        // `_showWagerBadge` hides the badge the phone that stayed connected
        // keeps. Same shape as the Hot Seat's `lockBidUi` on a reconnect.
        if (data.you_wagered != null) _lockWagerUi(data.you_wagered);
    }

    /**
     * Put the game screen back together after the window closes (#656).
     * Called from renderQuestion, which then fills in the real question.
     */
    function _showWagerBadge(isFinal) {
        var panel = document.getElementById('wager-panel');
        var tracker = document.getElementById('submission-tracker');
        if (tracker) tracker.classList.remove('hidden');
        _wagerState.active = false;
        if (!panel) return;
        // A bet from an earlier game (rematch keeps this module alive) must
        // not surface as a badge on an ordinary round.
        if (!isFinal || !_wagerState.submitted) {
            // No bet placed — nothing to remind anybody of.
            panel.classList.add('hidden');
            return;
        }
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        panel.classList.remove('hidden');
        panel.classList.add('wager-panel--collapsed');
        var titleEl = document.getElementById('wager-panel-title');
        if (titleEl) titleEl.textContent = t('wager.locked', { pct: _wagerState.pct });
    }

    /**
     * Collapse the betting panel onto a placed bet (#876).
     *
     * The one place the "you have bet, and this is what it was" state is
     * built, so the phone that tapped Submit and the phone that reloaded onto
     * its own standing bet end up identical — the drift #858 is about, on the
     * one screen where the two halves disagreeing costs points.
     */
    function _lockWagerUi(pct, live) {
        _wagerState.submitted = true;
        _wagerState.pct = pct;

        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        var panel = document.getElementById('wager-panel');
        var slider = document.getElementById('wager-slider');
        var submitBtn = document.getElementById('wager-submit-btn');
        var titleEl = document.getElementById('wager-panel-title');
        var hintEl = document.getElementById('wager-panel-hint');
        var timeoutNoteEl = document.getElementById('wager-panel-timeout-note');

        if (slider) {
            slider.value = String(pct);
            slider.disabled = true;
        }
        if (submitBtn) submitBtn.disabled = true;
        // Collapse into a "wager: 25%" badge. The player now waits for the
        // rest of the room — the question arrives on its own once the window
        // closes, so there is nothing else to do here.
        var st = _wagerState;
        var stake = Math.floor((st.score || 0) * pct / 100);
        var RS = window.QuizifyRenderShared;
        var bankEl = document.getElementById('wager-bank');
        function collapse() {
            if (panel && st === _wagerState && st.submitted) panel.classList.add('wager-panel--collapsed');
        }
        // #1173: a fresh bet (not a restore) shows the stake leave the bank
        // before the panel collapses; the reveal rolls it back (takeWagerStake).
        if (live && stake > 0 && bankEl && bankEl.parentNode && RS && RS.rollDigits &&
            !RS.prefersReducedMotion()) {
            st.stake = stake;
            RS.rollDigits(bankEl, st.score, st.score - stake);
            var chip = document.createElement('span');
            chip.className = 'wager-stake-chip';
            chip.textContent = '\u2212' + stake;
            bankEl.parentNode.appendChild(chip);
            setTimeout(function () {
                if (chip.parentNode) chip.parentNode.removeChild(chip);
                collapse();
            }, 750);
        } else {
            collapse();
        }
        if (titleEl) titleEl.textContent = t('wager.locked', { pct: pct });
        if (hintEl) hintEl.textContent = t('wager.waitingForOthers');
        if (timeoutNoteEl) timeoutNoteEl.textContent = '';
    }

    // #1173: the stake of the bet placed on this phone, once, for the reveal.
    function takeWagerStake() {
        var n = _wagerState.stake || 0;
        _wagerState.stake = 0;
        return n;
    }

    function _paintWagerPanel(currentScore) {
        var panel = document.getElementById('wager-panel');
        if (!panel) return;

        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };

        var titleEl = document.getElementById('wager-panel-title');
        var hintEl = document.getElementById('wager-panel-hint');
        var timeoutNoteEl = document.getElementById('wager-panel-timeout-note');
        var slider = document.getElementById('wager-slider');
        var valueEl = document.getElementById('wager-value');
        var bankEl = document.getElementById('wager-bank');
        var submitBtn = document.getElementById('wager-submit-btn');

        if (titleEl) titleEl.textContent = t('wager.title');
        if (hintEl) hintEl.textContent = t('wager.hint');
        // Say plainly that silence costs the same as a wrong answer (#653).
        // This line used to promise the opposite (#301) — a stale reassurance
        // is worse than none, because the player acts on it.
        if (timeoutNoteEl) timeoutNoteEl.textContent = t('wager.timeoutNote');
        if (bankEl) bankEl.textContent = currentScore;
        _wagerState.score = currentScore;
        if (slider) {
            slider.value = '25';  // sensible default — quarter of bank
            slider.disabled = false;
        }

        function syncValue() {
            var pct = parseInt(slider.value, 10);
            var pts = Math.floor(currentScore * pct / 100);
            if (valueEl) valueEl.textContent = t('wager.valueFmt', { pct: pct, pts: pts });
        }
        if (slider && valueEl) {
            slider.oninput = syncValue;
            syncValue();
        }

        if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = t('wager.submit');
            submitBtn.onclick = function () {
                if (_wagerState.submitted) return;
                var pct = parseInt(slider.value, 10);
                // Send via the player-core send() function. It returns false
                // when the socket is down (and toasts): nothing reached the
                // server, so the panel stays open instead of locking (#1314).
                var send = window.QuizifyPlayer && window.QuizifyPlayer.send;
                if (send && send('submit_wager', { wager: pct }) === false) return;
                _lockWagerUi(pct, true);
            };
        }
    }

    // ============================================
    // Answer Submission
    // ============================================

    var hasSubmitted = false;
    var lastSubmittedIndex = -1;

    /**
     * Handle answer button click
     * @param {number} selectedIndex - Index of selected answer (0, 1, 2)
     * @param {Function} sendFn - Function to send WS messages
     */
    function handleAnswerClick(selectedIndex, sendFn) {
        if (hasSubmitted || _timeUp) return;
        // #322: while the freeze-lockout overlay is up, hard-block submits.
        // The full-scrim overlay already swallows taps, and the server
        // rejects with ERR_FROZEN regardless — this is belt-and-suspenders
        // so a stray programmatic call can't sneak an answer through.
        if (isFrozen()) return;

        // Team mode (#365): a tap sets the TEAM's answer, it does not spend
        // this player's round. Any member may change it until the clock stops,
        // so nothing is locked and no confirmation is shown here — the server
        // answers with `team_answer`, which paints the member dots and starts
        // the shared lock on every member's phone at once.
        var teamMod = window.QuizifyPlayerTeam;
        if (teamMod && teamMod.isTeamMode()) {
            if (sendFn('submit_answer', { answer_index: selectedIndex }) === false) return;
            lastSubmittedIndex = selectedIndex;
            return;
        }

        // #1314: sendFn returns false when the socket is down (it already
        // toasts). Nothing was delivered, so lock nothing and let the player
        // tap again once the connection is back.
        if (sendFn('submit_answer', { answer_index: selectedIndex }) === false) return;

        hasSubmitted = true;
        lastSubmittedIndex = selectedIndex;

        var answerButtons = document.getElementById('answer-buttons');
        if (answerButtons) {
            var buttons = answerButtons.querySelectorAll('.answer-btn');
            for (var i = 0; i < buttons.length; i++) {
                buttons[i].disabled = true;
                if (parseInt(buttons[i].dataset.index, 10) === selectedIndex) {
                    buttons[i].classList.add('is-selected');
                }
            }
        }

        var confirmation = document.getElementById('submitted-confirmation');
        if (confirmation) confirmation.classList.remove('hidden');
        _applyLockIn(selectedIndex);
    }

    /**
     * Reset submission state for new round
     */
    function getLastSubmittedIndex() {
        return lastSubmittedIndex;
    }

    /**
     * Lock the UI into the "already submitted" state.
     * Used when reconnecting mid-round (#14 in logical review): server says
     * we've already submitted, so disable all answer buttons and show the
     * confirmation.
     *
     * #875: the caller may pass the index this phone picked — the server says
     * THAT we answered and never WHICH one, so the only copy of that number is
     * the one the client remembered. Given it, the pick is re-marked; without
     * it (or with -1, from a snapshot belonging to a later round) the buttons
     * are only disabled, as before. It matters because a resume snapshot goes
     * through renderQuestion first and resetSubmissionState right after, so
     * the mark renderQuestion re-applies is wiped a line later.
     */
    function lockSubmitted(selectedIndex) {
        hasSubmitted = true;
        // #750: whatever was in flight is moot — the server has just told us
        // where we stand.
        _guessPending = false;
        var marked = (typeof selectedIndex === 'number' && selectedIndex >= 0)
            ? selectedIndex : -1;
        if (marked >= 0) lastSubmittedIndex = marked;
        var answerButtons = document.getElementById('answer-buttons');
        if (answerButtons) {
            var buttons = answerButtons.querySelectorAll('.answer-btn');
            for (var i = 0; i < buttons.length; i++) {
                buttons[i].disabled = true;
                if (marked >= 0 &&
                    parseInt(buttons[i].dataset.index, 10) === marked) {
                    buttons[i].classList.add('is-selected');
                }
            }
        }
        var confirmation = document.getElementById('submitted-confirmation');
        if (confirmation) confirmation.classList.remove('hidden');
        if (!_isEstimateRound) _applyLockIn(marked);

        // #275: lock the estimate slider too on a reconnect.
        var slider = document.getElementById('estimate-slider');
        if (slider) slider.disabled = true;
        var estSubmitBtn = document.getElementById('estimate-submit-btn');
        if (estSubmitBtn) estSubmitBtn.disabled = true;
        var estConfirm = document.getElementById('estimate-submitted-confirmation');
        if (estConfirm) estConfirm.classList.remove('hidden');
        _estimateLockIn(true, false);
        // #1174: answered phones see no time's-up dim.
        if (_timeUp) _setTimeUp(true);
    }

    function resetSubmissionState() {
        hasSubmitted = false;
        lastSubmittedIndex = -1;
        // #750: a new round, so no guess is outstanding. Without this a guess
        // sent just before the round flipped would leave the next round's
        // slider believing it was still waiting on an ack.
        _guessPending = false;

        var answerButtons = document.getElementById('answer-buttons');
        if (answerButtons) {
            var buttons = answerButtons.querySelectorAll('.answer-btn');
            for (var i = 0; i < buttons.length; i++) {
                buttons[i].disabled = false;
                buttons[i].classList.remove('is-selected', 'is-correct', 'is-wrong', 'is-eliminated', 'correct', 'wrong', 'dimmed', 'is-team-locked', 'has-team-answer');
            }
        }

        var confirmation = document.getElementById('submitted-confirmation');
        if (confirmation) confirmation.classList.add('hidden');
        _clearLockIn();

        // #275: reset the estimate input for the new round.
        var slider = document.getElementById('estimate-slider');
        if (slider) slider.disabled = false;
        var estSubmitBtn = document.getElementById('estimate-submit-btn');
        if (estSubmitBtn) estSubmitBtn.disabled = false;
        var estConfirm = document.getElementById('estimate-submitted-confirmation');
        if (estConfirm) estConfirm.classList.add('hidden');
        _estimateLockIn(false);

        // #953: nobody has answered a question that just opened. The tracker
        // is only redrawn by `answer_progress`, and none is sent at question
        // start — so the row kept the last frame's marks (after a Lightning
        // Round: everyone "answered") until the first tap of the new round.
        // Same rows, marks cleared; a snapshot restore repaints the truth
        // right after this.
        if (_latestPlayers.length) {
            renderSubmissionTracker(_latestPlayers.map(function (p) {
                return Object.assign({}, p, { submitted: false });
            }));
        }
    }

    // ============================================
    // Submission Tracker
    // ============================================

    /**
     * Get initials from player name
     * @param {string} name - Player name
     * @returns {string} Initials (1-2 characters)
     */
    function getInitials(name) {
        if (!name) return '?';
        var trimmed = name.trim();
        if (!trimmed) return '?';

        var parts = trimmed.split(/[\s-]+/).filter(Boolean);
        if (parts.length >= 2) {
            return (parts[0][0] + parts[1][0]).toUpperCase();
        }
        return trimmed.slice(0, Math.min(2, trimmed.length)).toUpperCase();
    }

    /**
     * Render submission tracker showing who has submitted
     * @param {Array} players - Array of player objects
     */
    // Latest player list from the server, cached so the freeze/steal target
    // picker can render opponents without re-requesting state.
    var _latestPlayers = [];

    function renderSubmissionTracker(players) {
        var tracker = document.getElementById('submission-tracker');
        var container = document.getElementById('submitted-players');

        var playerList = players || [];
        _latestPlayers = playerList;
        _refreshOpenStealPicker(playerList);

        if (!tracker || !container) return;
        var submittedCount = playerList.filter(function (p) {
            return p.submitted;
        }).length;
        var totalCount = playerList.length;

        var allSubmitted = submittedCount === totalCount && totalCount > 0;
        tracker.classList.toggle('all-submitted', allSubmitted);
        // #1169: "Sent · waiting for N more" follows the room.
        _paintSentLine();

        // #845: the row that is mine, by entrant rather than by name. #835
        // made these rows teams in team mode, and a player's name never equals
        // a team name — so the "this one is you" mark went out of every team
        // game. myEntrant()/entrantKey() are the same pair the leaderboard has
        // used since #759, which keeps solo games matching on the name exactly
        // as before.
        var mine = myEntrant();
        container.innerHTML = playerList.map(function (player) {
            var initials = getInitials(player.name);
            var isCurrentPlayer = entrantKey(player) === mine;
            var isDisconnected = player.connected === false;
            var classes = [
                'player-indicator',
                player.submitted ? 'is-submitted' : '',
                isCurrentPlayer ? 'is-current-player' : '',
                isDisconnected ? 'player-indicator--disconnected' : ''
            ].filter(Boolean).join(' ');

            return '<div class="' + classes + '">' +
                '<div class="player-avatar">' +
                    '<span class="player-initials">' + pu.escapeHtml(initials) + '</span>' +
                '</div>' +
                '<span class="player-name">' + pu.escapeHtml(player.name) + '</span>' +
            '</div>';
        }).join('');
    }

    // #1032: forget the room. `_latestPlayers` outlives the game it was drawn
    // from — resetSubmissionState repaints it when a question opens (#953) —
    // so after a reset the first question of the next game showed the last
    // game's entrants (a dissolved team included) until the first tap.
    function resetSubmissionRoster() {
        renderSubmissionTracker([]);
    }

    // ============================================
    // Leaderboard
    // ============================================

    /**
     * Update leaderboard display
     * @param {Object} data - State data containing leaderboard
     * @param {string} targetListId - ID of list container
     */
    var _prevLeaderboardRanks = {}; // entrant id -> rank

    // Which row is mine, and the stable key of a row (#759): shared with the
    // lightning recap and the reveal standings, so they live in player-utils.
    var myEntrant = pu.myEntrant;
    var entrantKey = pu.entrantKey;

    // Clear the rank-delta memo (issue #257). Without this a game_reset
    // leaves stale ranks behind, so the first leaderboard of the *next*
    // game shows phantom ▲/▼ deltas against the previous game's standings.
    function resetRankMemo() {
        _prevLeaderboardRanks = {};
        _shownScores = {};
        _shownStreaks = {};
    }

    // #1169: the score each row was last shown with, so the digit roll only
    // runs on a number that changed.
    var _shownScores = {};
    var _shownStreaks = {};

    function updateLeaderboard(data, targetListId) {
        var leaderboard = data.leaderboard || [];
        var listEl = document.getElementById(targetListId || 'leaderboard-list');
        if (!listEl) return;

        var me = myEntrant();
        leaderboard.forEach(function (entry) {
            entry.is_current = (entrantKey(entry) === me);
            // Calculate rank delta vs previous
            var prevRank = _prevLeaderboardRanks[entrantKey(entry)];
            if (prevRank !== undefined && prevRank !== entry.rank) {
                entry.rank_delta = prevRank - entry.rank; // positive = moved up
            } else {
                entry.rank_delta = 0;
            }
        });

        var displayList = compressLeaderboard(leaderboard, me);

        // FLIP animation: record old positions before DOM update
        var oldPositions = {};
        // Keyed by the entrant id, not the name (#759): two same-named teams
        // shared one slot here and the FLIP animation flung them at each other.
        listEl.querySelectorAll('.leaderboard-entry[data-entrant]').forEach(function(el) {
            oldPositions[el.dataset.entrant] = el.getBoundingClientRect().top;
        });

        var html = '';
        displayList.forEach(function (entry) {
            html += renderLeaderboardEntry(entry);
        });

        // #1173: a guest taken out of the scoring stays as a ghost row.
        var RS = window.QuizifyRenderShared;
        var ghosts = (RS && RS.captureRemoved)
            ? RS.captureRemoved(listEl, '.leaderboard-entry[data-entrant]',
                leaderboard.map(function (e) { return String(entrantKey(e)); }))
            : [];
        listEl.innerHTML = html;

        // #1169: roll the scores that moved since this list last showed them.
        var shared = window.QuizifyRenderShared;
        if (shared && shared.rollScores && listEl.querySelectorAll) {
            var rows = displayList.filter(function (e) { return !e.separator; });
            shared.rollScores(
                listEl.querySelectorAll('.entry-score'),
                rows.map(function (e) { return { key: entrantKey(e), score: e.score }; }),
                _shownScores
            );
            shared.motionStreaks(
                listEl.querySelectorAll('.leaderboard-entry'),
                rows.map(function (e) {
                    return { key: entrantKey(e), streak: e.streak_active ? e.streak : 0 };
                }),
                _shownStreaks
            );
        }

        // FLIP: animate from old positions to new
        var prefersReduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (!prefersReduced && Object.keys(oldPositions).length > 0) {
            // #1439: read every new top first, then write all transforms; one
            // read pass instead of a layout per row.
            var moves = [];
            listEl.querySelectorAll('.leaderboard-entry[data-entrant]').forEach(function(el) {
                var key = el.dataset.entrant;
                if (oldPositions[key] !== undefined) {
                    var delta = oldPositions[key] - el.getBoundingClientRect().top;
                    if (Math.abs(delta) > 2) moves.push({ el: el, delta: delta });
                }
            });
            moves.forEach(function(m) {
                m.el.style.transform = 'translateY(' + m.delta + 'px)';
                m.el.style.transition = 'none';
            });
            if (moves.length) {
                requestAnimationFrame(function() {
                    moves.forEach(function(m) {
                        m.el.style.transition = 'transform 0.4s cubic-bezier(0.25, 0.46, 0.45, 0.94)';
                        if (ghosts.length) m.el.style.transitionDelay = 'var(--dur-removed-lead)';
                        m.el.style.transform = '';
                    });
                });
            }
        }

        if (ghosts.length) RS.slideRemoved(listEl, ghosts);

        // Store current ranks for next update
        leaderboard.forEach(function(entry) {
            _prevLeaderboardRanks[entrantKey(entry)] = entry.rank;
        });

        if (leaderboard.length > 8) {
            scrollToCurrentPlayer(listEl);
        }

        updateLeaderboardSummary(leaderboard);
    }

    /**
     * Compress leaderboard for display when >10 players
     */
    function compressLeaderboard(players, currentEntrant) {
        if (players.length <= 10) return players;

        var top5 = players.slice(0, 5);
        var bottom3 = players.slice(-3);
        var currentIdx = -1;

        for (var i = 0; i < players.length; i++) {
            if (entrantKey(players[i]) === currentEntrant) {
                currentIdx = i;
                break;
            }
        }

        if (currentIdx < 5 || currentIdx >= players.length - 3) {
            return [].concat(top5, [{ separator: true }], bottom3);
        }

        return [].concat(
            top5,
            [{ separator: true }],
            [players[currentIdx]],
            [{ separator: true }],
            bottom3
        );
    }

    /**
     * Render a single leaderboard entry
     */
    function renderLeaderboardEntry(entry) {
        if (entry.separator) {
            return '<div class="leaderboard-separator">...</div>';
        }

        var rank = entry.rank || 0;
        var rankClass = rank <= 3 ? ' rank-' + rank : '';
        var currentClass = entry.is_current ? ' is-current' : '';
        var disconnectedClass = entry.connected === false ? ' is-disconnected' : '';
        // #625: `lobby.you` ships in all three bundles; this spot rendered a
        // literal English "(you)" on every phone for the whole game. Same
        // local-`t` shape the rest of this file uses — there is no module-wide
        // helper here, so a bare `_t` would be a ReferenceError that takes the
        // whole leaderboard render down with it.
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        // #1055: the word sits in its own data-i18n span. A row painted from
        // the first game_state after a page load is painted in the browser's
        // language (see updateLeaderboardSummary below), and only an element
        // carrying the key is repainted when the game language lands.
        var youBadge = entry.is_current
            ? '<span class="you-badge">(<span data-i18n="lobby.you">'
                + pu.escapeHtml(t('lobby.you')) + '</span>)</span>'
            : '';
        // #1066: `streak_active` is the server's verdict that the streak is
        // long enough to score. This used to be a local `> 1`, one short of
        // the multiplier, so the badge announced a streak that paid nothing.
        var streakBadge = entry.streak_active
            ? '<span class="leaderboard-streak">' + entry.streak + 'x</span>'
            : '';
        var deltaBadge = '';
        if (entry.rank_delta > 0) {
            deltaBadge = '<span class="rank-delta rank-delta--up">▲' + entry.rank_delta + '</span>';
        } else if (entry.rank_delta < 0) {
            deltaBadge = '<span class="rank-delta rank-delta--down">▼' + Math.abs(entry.rank_delta) + '</span>';
        }

        var colorDot = entry.color
            ? '<span class="player-color-dot" style="background:' + entry.color + '"></span>'
            : '';
        var colorBorder = entry.color ? ' style="border-left:3px solid ' + entry.color + '"' : '';
        return '<div class="leaderboard-entry' + currentClass + disconnectedClass + '"' + colorBorder + ' data-entrant="' + pu.escapeHtml(entrantKey(entry)) + '">' +
            '<span class="entry-rank' + rankClass + '">' + rank + '</span>' +
            colorDot +
            '<span class="entry-name">' + pu.escapeHtml(entry.name) + youBadge + '</span>' +
            deltaBadge +
            '<span class="entry-score">' + entry.score + '</span>' +
            streakBadge +
        '</div>';
    }

    /**
     * Scroll leaderboard to show current player
     */
    function scrollToCurrentPlayer(listEl) {
        var currentEntry = listEl.querySelector('.leaderboard-entry.is-current');
        if (currentEntry) {
            currentEntry.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
    }

    /**
     * Update leaderboard summary badge.
     *
     * Shows the leader plus a "+N more" hint so a player below 1st place
     * knows the list expands. Without the hint, the collapsed summary
     * just reads "Alice: 19" and players 2-N have no signal that the
     * full board exists. Singular vs plural matters in German ("1
     * weiterer" / "2 weitere").
     *
     * #1055: the hint is its own data-i18n span, not part of one composed
     * string. handleGameState paints the board BEFORE _syncServerLanguage has
     * loaded the game's bundle, so on a freshly loaded page (the host's tab
     * right after the redirect from the admin page, a phone reloading or
     * reconnecting mid-game) this line is written in the browser's language.
     * A plain textContent write left the sweep that follows the switch
     * nothing to find, and "+ 1 weiterer" stood in an English game until the
     * next round repainted it. Name and score are the same in every language
     * and stay plain text; the count rides along as data-i18n-params. Same
     * shape as #776 / #809 in player-lobby.js.
     */
    function updateLeaderboardSummary(leaderboard) {
        var summaryIds = ['leaderboard-summary', 'reveal-leaderboard-summary'];
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };

        summaryIds.forEach(function (id) {
            var summaryEl = document.getElementById(id);
            if (!summaryEl || !leaderboard || leaderboard.length === 0) return;

            var leader = leaderboard[0];
            if (!leader) return;

            var summary = leader.name + ': ' + leader.score;
            var others = leaderboard.length - 1;
            if (others < 1) {
                summaryEl.textContent = summary;
                return;
            }
            var key = 'lobby.andOthers';
            var params = { count: others };
            var more = document.createElement('span');
            more.setAttribute('data-i18n', key);
            if (params) more.setAttribute('data-i18n-params', JSON.stringify(params));
            more.textContent = t(key, params);
            // Setting textContent first drops the previous hint span with it.
            summaryEl.textContent = summary + '  ';
            summaryEl.appendChild(more);
        });
    }

    // ============================================
    // Power-up
    // ============================================

    /**
     * Handle power-up button visibility
     * @param {string|null} powerupType - Power-up type or null
     */
    // Emoji only (#623). The words used to live here too — hardcoded English,
    // shown to every player in every language, while `powerups.joker` and its
    // four siblings sat translated in all three bundles and unused.
    var POWERUP_ICONS = {
        joker: '🃏',
        double_points: '✨',
        freeze: '🧊',
        time_boost: '⏰',
        steal: '🥷',
    };

    // What each one actually does, keyed to the i18n hints (#623).
    //
    // The wording was taken from the game code, not from the issue: `steal`
    // takes half of the target's ROUND score (state.py), not half their total.
    // "Half their points" is the plausible phrasing and it is wrong — and a
    // wrong explanation is worse than none, because a player acts on it.
    var POWERUP_HINTS = {
        joker: 'powerups.jokerHint',
        double_points: 'powerups.doublePointsHint',
        freeze: 'powerups.freezeHint',
        time_boost: 'powerups.timeBoostHint',
        steal: 'powerups.stealHint2',
    };

    function renderPowerUp(powerupType) {
        var powerupBtn = document.getElementById('powerup-btn');
        if (!powerupBtn) return;
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        var hintEl = document.getElementById('powerup-hint');

        if (powerupType) {
            powerupBtn.classList.remove('hidden', 'used');
            var label = powerupBtn.querySelector('.powerup-label') || powerupBtn;
            var icon = POWERUP_ICONS[powerupType] || '';
            var name = t('powerups.' + powerupType);
            label.textContent = icon ? icon + ' ' + name : name;
            // #961: the label ships with data-i18n="game.powerup" as its
            // placeholder, and showView() re-runs the i18n sweep on the view
            // it reveals — a millisecond after powerup_assigned rendered the
            // name, the sweep wrote "Power-Up" back over it. Once the phone
            // holds a power-up the text is ours, so the sweep loses its key.
            if (label !== powerupBtn) label.removeAttribute('data-i18n');

            if (hintEl) {
                var hintKey = POWERUP_HINTS[powerupType];
                // An unknown type keeps the button and drops the line rather
                // than printing a raw i18n key under it.
                hintEl.textContent = hintKey ? t(hintKey) : '';
                hintEl.classList.toggle('hidden', !hintKey);
            }
        } else {
            powerupBtn.classList.add('hidden');
            if (hintEl) hintEl.classList.add('hidden');
        }
    }

    /**
     * Returns true for power-up types whose effect lands on another player
     * (and therefore need a target picker).
     */
    function _answeredBadgeHtml() {
        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };
        return '<span class="powerup-target-submitted">' +
            pu.escapeHtml(t('powerups.targetAnswered')) + '</span>';
    }

    // #1076: the server only lets Steal take from someone who has already
    // answered (use_powerup), so a target without the "answered" badge is
    // disabled. When an opponent answers while the picker is open, their
    // option comes alive with the badge instead of staying greyed out.
    function _setStealOptionEnabled(btn, enabled) {
        btn.disabled = !enabled;
        if (enabled) {
            btn.removeAttribute('aria-disabled');
        } else {
            btn.setAttribute('aria-disabled', 'true');
        }
    }

    function _refreshOpenStealPicker(players) {
        var modal = document.getElementById('powerup-target-modal');
        var listEl = document.getElementById('powerup-target-list');
        if (!modal || !listEl || modal.classList.contains('hidden')) return;
        if (modal.dataset.powerup !== 'steal') return;
        var submitted = {};
        (players || []).forEach(function (p) {
            if (p && p.name && p.submitted) submitted[p.name] = true;
        });
        listEl.querySelectorAll('.powerup-target-option').forEach(function (btn) {
            if (btn.disabled && submitted[btn.dataset.player]) {
                _setStealOptionEnabled(btn, true);
                btn.innerHTML += _answeredBadgeHtml();
            }
        });
    }

    function powerupNeedsTarget(powerupType) {
        return powerupType === 'freeze' || powerupType === 'steal';
    }

    /**
     * Open the target-picker modal so the player can choose who to freeze
     * or steal from. Calls onConfirm(targetPlayerName) on selection.
     *
     * #952: `roster` is the per-player list from the last roster frame. The
     * tracker's `_latestPlayers` is the wrong source twice over: it is empty
     * until the round's first `answer_progress`, and in team mode its rows are
     * teams (#835), whose names are not players the server can freeze.
     */
    function openTargetPicker(powerupType, onConfirm, roster) {
        var modal = document.getElementById('powerup-target-modal');
        var titleEl = document.getElementById('powerup-target-title');
        var hintEl = document.getElementById('powerup-target-hint');
        var listEl = document.getElementById('powerup-target-list');
        var cancelBtn = document.getElementById('powerup-target-cancel');
        if (!modal || !listEl) return;

        // If a previous picker is still open (double-open / re-entrant call),
        // tear down its listeners first — otherwise the old onBackdrop/onKey
        // handlers leak because _teardown is about to be overwritten below.
        if (typeof modal._teardown === 'function') {
            modal._teardown();
            modal._teardown = null;
        }

        var t = (window.QuizifyI18n && window.QuizifyI18n.t) || function (k) { return k; };

        // Active opponents = connected, not the local player, not a teammate.
        var me = pu.state.playerName;
        var teamApi = window.QuizifyPlayerTeam;
        var myTeam = teamApi && teamApi.myTeam && teamApi.myTeam();
        var teammates = (myTeam && myTeam.members) || [];
        // Who has answered comes from the tracker (the steal badge); outside
        // team mode its rows are players, so a name lookup is exact.
        var submittedByName = {};
        (_latestPlayers || []).forEach(function (p) {
            if (p && p.name && p.submitted) submittedByName[p.name] = true;
        });
        var source = (roster && roster.length) ? roster : (_latestPlayers || []);
        var opponents = source.filter(function (p) {
            return p && p.name && p.name !== me && p.connected !== false &&
                teammates.indexOf(p.name) === -1;
        }).map(function (p) {
            return { name: p.name, color: p.color, submitted: !!(p.submitted || submittedByName[p.name]) };
        });

        modal.dataset.powerup = powerupType;

        if (titleEl) {
            titleEl.textContent = powerupType === 'steal'
                ? t('powerups.pickStealTitle')
                : t('powerups.pickFreezeTitle');
        }

        listEl.innerHTML = '';

        if (opponents.length === 0) {
            if (hintEl) hintEl.textContent = t('powerups.noOpponents');
        } else {
            // STEAL is most effective after the target has locked in their
            // answer (target.round_score is non-zero, so half is non-zero).
            // Surface that as a hint + per-opponent "answered" badge so
            // players don't burn the power-up on someone who hasn't yet
            // earned anything to steal. FREEZE keeps the generic pickHint
            // (server v1.1.25 rejects submitted targets for FREEZE anyway).
            if (hintEl) {
                if (powerupType === 'steal') {
                    // #220 P3: bulb icon pulled out of the i18n string, rendered
                    // as an SVG beside the (now text-only) hint.
                    var hintIcon = pu.feedbackIconHtml ? pu.feedbackIconHtml('bulb', 'sun') : '';
                    if (hintIcon) {
                        hintEl.classList.add('powerup-hint--with-icon');
                        hintEl.innerHTML = hintIcon + '<span class="powerup-hint-text">' + pu.escapeHtml(t('powerups.stealHint')) + '</span>';
                    } else {
                        hintEl.textContent = t('powerups.stealHint');
                    }
                } else {
                    hintEl.classList.remove('powerup-hint--with-icon');
                    hintEl.textContent = t('powerups.pickHint');
                }
            }
            opponents.forEach(function (opp) {
                var li = document.createElement('li');
                var btn = document.createElement('button');
                btn.type = 'button';
                btn.className = 'powerup-target-option';
                btn.dataset.player = opp.name;
                var colorDot = '';
                if (opp.color) {
                    colorDot = '<span class="powerup-target-dot" style="background:' +
                        pu.escapeHtml(opp.color) + '"></span>';
                }
                var submittedBadge = '';
                if (powerupType === 'steal' && opp.submitted) {
                    submittedBadge = _answeredBadgeHtml();
                }
                btn.innerHTML = colorDot +
                    '<span class="powerup-target-name">' + pu.escapeHtml(opp.name) + '</span>' +
                    submittedBadge;
                // #1076: nothing to steal from someone who has not answered —
                // the server refuses it with a bare "Invalid action".
                if (powerupType === 'steal') _setStealOptionEnabled(btn, opp.submitted);
                btn.addEventListener('click', function () {
                    if (btn.disabled) return;
                    closeTargetPicker();
                    onConfirm(opp.name);
                });
                li.appendChild(btn);
                listEl.appendChild(li);
            });
        }

        modal.classList.remove('hidden');

        // One-shot listeners; closeTargetPicker tears them down.
        function onCancel() { closeTargetPicker(); }
        function onBackdrop(e) {
            if (e.target && e.target.classList.contains('powerup-target-backdrop')) {
                closeTargetPicker();
            }
        }
        function onKey(e) {
            if (e.key === 'Escape') closeTargetPicker();
        }
        if (cancelBtn) cancelBtn.addEventListener('click', onCancel, { once: true });
        modal.addEventListener('click', onBackdrop);
        document.addEventListener('keydown', onKey);
        modal._teardown = function () {
            modal.removeEventListener('click', onBackdrop);
            document.removeEventListener('keydown', onKey);
            if (cancelBtn) cancelBtn.removeEventListener('click', onCancel);
        };
    }

    function closeTargetPicker() {
        var modal = document.getElementById('powerup-target-modal');
        if (!modal) return;
        modal.classList.add('hidden');
        if (typeof modal._teardown === 'function') {
            modal._teardown();
            modal._teardown = null;
        }
    }

    /**
     * Handle joker power-up applied - eliminate one wrong answer
     * @param {number} removeIndex - Index of answer to eliminate
     */
    function applyJoker(removeIndex) {
        var answerButtons = document.getElementById('answer-buttons');
        if (!answerButtons) return;

        var buttons = answerButtons.querySelectorAll('.answer-btn');
        for (var i = 0; i < buttons.length; i++) {
            if (parseInt(buttons[i].dataset.index, 10) === removeIndex) {
                buttons[i].classList.add('is-eliminated');
                buttons[i].disabled = true;
                break;
            }
        }
    }

    // ============================================
    // Answer Result Storage
    // ============================================

    var lastAnswerResult = null;

    /**
     * Store answer result for reveal phase
     * @param {Object} data - Answer result data
     */
    function handleAnswerResult(data) {
        lastAnswerResult = data;
    }

    /**
     * Get stored answer result
     */
    function getLastAnswerResult() {
        return lastAnswerResult;
    }

    /**
     * Clear stored answer result
     */
    function clearLastAnswerResult() {
        lastAnswerResult = null;
    }

    // ============================================
    // Export
    // ============================================

    window.QuizifyPlayerGame = {
        startCountdown: startCountdown,
        stopCountdown: stopCountdown,
        clearTimeAnnouncement: clearTimeAnnouncement,
        isTimeUp: function () { return _timeUp; },
        startFrozenOverlay: startFrozenOverlay,
        stopFrozenOverlay: stopFrozenOverlay,
        isFrozen: isFrozen,
        updateTimer: updateTimer,
        renderQuestion: renderQuestion,
        // #802: the Hot Seat panel paints its own question into the shared
        // game view and needs the same banner. Exported rather than copied so
        // the sanitizer, the alt text and the progressive-reveal reset stay in
        // one place.
        renderQuestionImageBanner: renderQuestionImageBanner,
        // #1563: the Hot Seat question paints the same difficulty pill.
        paintDifficultyBadge: paintDifficultyBadge,
        renderWagerWindow: renderWagerWindow,
        takeWagerStake: takeWagerStake,
        clearRevealBlur: clearRevealBlur,
        preloadNextImage: preloadNextImage,
        handleAnswerClick: handleAnswerClick,
        confirmGuess: confirmGuess,
        releaseGuess: releaseGuess,
        lockSubmitted: lockSubmitted,
        resetSubmissionState: resetSubmissionState,
        renderSubmissionTracker: renderSubmissionTracker,
        resetSubmissionRoster: resetSubmissionRoster,
        updateLeaderboard: updateLeaderboard,
        resetRankMemo: resetRankMemo,
        renderLeaderboardEntry: renderLeaderboardEntry,
        updateLeaderboardSummary: updateLeaderboardSummary,
        renderPowerUp: renderPowerUp,
        powerupNeedsTarget: powerupNeedsTarget,
        openTargetPicker: openTargetPicker,
        closeTargetPicker: closeTargetPicker,
        applyJoker: applyJoker,
        handleAnswerResult: handleAnswerResult,
        getLastAnswerResult: getLastAnswerResult,
        clearLastAnswerResult: clearLastAnswerResult,
        getLastSubmittedIndex: getLastSubmittedIndex
    };

})();
