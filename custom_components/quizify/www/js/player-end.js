/**
 * Quizify Player - End Module
 * End screen — Variant D "Hybrid" (#338): winner hero banner, horizontal
 * highlight chip row, ranked scoreboard with score bars + inline badges,
 * play-again / new-game controls. Renders entirely from the live finale
 * payload (leaderboard + superlatives) — no hard-coded sample data.
 */

(function () {
    'use strict';

    var pu = window.QuizifyPlayerUtils;
    var utils = window.QuizifyUtils || {};
    var state = pu.state;

    function _t(key, params) {
        if (window.QuizifyI18n && typeof window.QuizifyI18n.t === 'function') {
            return window.QuizifyI18n.t(key, params);
        }
        return key;
    }

    // _tf — translate with an English/literal fallback when the key is
    // missing (i18n.t returns the key unchanged on a miss).
    function _tf(key, fallback, params) {
        var v = _t(key, params);
        return (v === key) ? fallback : v;
    }

    // ============================================
    // End View
    // ============================================

    /**
     * Update end view with final standings and stats
     * @param {Object} data - State data with leaderboard and superlatives
     */
    function updateEndView(data) {
        window.scrollTo(0, 0);
        var leaderboard = (data.leaderboard || []).slice();

        // Match on the entrant id, not the printed name (#759): two teams may
        // carry the same name, and by name the "(du)" badge lit up on both of
        // them. The name is still what the row prints.
        var team = window.QuizifyPlayerTeam;
        var mine = team && team.myTeam && team.myTeam();
        var me = (mine && (mine.team_id || mine.name)) || state.playerName;
        leaderboard.forEach(function (entry) {
            entry.is_current = ((entry.entrant_id || entry.name) === me);
        });
        // Defensive: ensure rank order (server sends sorted, but be safe).
        leaderboard.sort(function (a, b) {
            return (a.rank || 0) - (b.rank || 0);
        });

        var superlatives = data.superlatives || [];

        // #1169: the 3 → 2 → 1 reveal, once per finished game. The end view
        // is repainted by later frames (a snapshot, the share card arriving),
        // and replaying a 2.5 s reveal on each of them would hide the winner
        // again every time.
        playEndReveal(leaderboard);

        // 1. Header meta line: "N Runden · M Spieler"
        renderEndHeader(leaderboard, data);

        // 2. Winner hero banner
        renderWinnerHero(leaderboard);

        // Build the highlight set once — shared by the chip row (3) and the
        // inline scoreboard badges (4), keyed by winner name.
        var highlights = buildHighlights(leaderboard, superlatives);

        // 3. Highlights chip row
        renderHighlightChips(highlights);

        // 4. Gesamtwertung scoreboard with bars + inline badges
        renderScoreboard(leaderboard, highlights);

        // 5. Shareable result card (#369) — the player's own run, ready to
        // send into a chat. Renders only for the viewer's own entry.
        renderShareCard(data.share, state.playerName);

        // Admin / player controls.
        //
        // Source-of-truth: trust ``state.isAdmin`` for gating the
        // host-only "Start New Game" button. Earlier versions only
        // looked at ``currentPlayer.is_admin`` from the leaderboard,
        // which created a chronic lockout: when a player joined while
        // the server was already in FINALE, the snapshot's leaderboard
        // (built by ``state.get_leaderboard()``) didn't include
        // ``is_admin`` per row, so the admin's button stayed hidden.
        // ``state.isAdmin`` is set from the URL ``?admin=true`` flag
        // and confirmed by the server's ``joined`` reply. v1.1.4 also
        // restores ``is_admin`` to the snapshot leaderboard, so either
        // signal is now sufficient — but local state is authoritative.
        var adminControls = document.getElementById('end-admin-controls');
        var playerMessage = document.getElementById('end-player-message');
        // #546: the second signal used to read a free ``currentPlayer``, which
        // only exists as a local inside player-reveal.js / player-lobby.js —
        // each module is its own IIFE, so this threw a ReferenceError and took
        // the rest of this function with it, leaving BOTH blocks hidden. The
        // viewer's own row is already marked ``is_current`` above; use that.
        var me = leaderboard.find(function (p) { return p.is_current; });
        var amAdmin = !!state.isAdmin || !!(me && me.is_admin);

        if (amAdmin) {
            if (adminControls) adminControls.classList.remove('hidden');
            if (playerMessage) playerMessage.classList.add('hidden');
        } else {
            if (adminControls) adminControls.classList.add('hidden');
            if (playerMessage) playerMessage.classList.remove('hidden');
        }

        // Broadcast Living Room: no confetti on finale.
        // The restraint is the differentiation. A single spotlight and tabular score-tick IS the effect.
        // See DESIGN.md — "The dramatic pause IS the effect. Restraint crowns louder than chaos."
    }

    var _endRevealKey = null;

    function playEndReveal(leaderboard) {
        var view = document.getElementById('end-view');
        if (!view || !view.classList) return;
        var key = leaderboard.map(function (p) {
            return (p.entrant_id || p.name) + ':' + p.score;
        }).join('|');
        if (key === _endRevealKey) return;
        _endRevealKey = key;
        view.classList.remove('is-revealing');
        // Restart the CSS animations: without a reflow between remove and
        // add, the browser coalesces the two and nothing replays.
        void view.offsetWidth;
        view.classList.add('is-revealing');
    }

    // ============================================
    // Header meta line
    // ============================================

    /**
     * Fill the "N Runden · M Spieler" meta line under the title.
     * Rounds come from total_rounds (or the max rounds_played fallback);
     * players from the people behind the rows (a team row counts its members).
     */
    function renderEndHeader(leaderboard, data) {
        var metaEl = document.getElementById('end-meta-line');
        if (!metaEl) return;

        var rounds = (data && data.total_rounds) || 0;
        if (!rounds) {
            // Fallback: the highest rounds_played across players.
            leaderboard.forEach(function (p) {
                if ((p.rounds_played || 0) > rounds) rounds = p.rounds_played;
            });
        }
        // Count people, not rows (#969): in team mode a row is a team, and
        // "2 players" for two teams of two undercounts the room by half.
        var players = 0;
        leaderboard.forEach(function (p) {
            players += Array.isArray(p.members) ? p.members.length : 1;
        });
        if (!players) players = leaderboard.length;

        // #976 / #1177: the singular comes from the bundle's plural rule
        // ({count, plural, one{…} other{…}}), not from a second `…One` key.
        var parts = [];
        if (rounds) {
            parts.push(_tf('game.questionsCount', rounds + ' questions', { count: rounds }));
        }
        parts.push(_tf('leaderboard.playersCount', players + ' players', { count: players }));
        metaEl.textContent = parts.join(' · ');
    }

    // ============================================
    // Winner hero banner (SIEGER)
    // ============================================

    function renderWinnerHero(leaderboard) {
        var nameEl = document.getElementById('end-hero-name');
        var scoreEl = document.getElementById('end-hero-score');
        var winner = leaderboard.find(function (p) { return p.rank === 1; }) || leaderboard[0];
        // #1078: a tie at the top crowns everyone on it ("Anna & Bert"),
        // not whoever the sort happened to put first.
        var shared = window.QuizifyRenderShared && window.QuizifyRenderShared.winnerNames;
        var names = winner ? (shared ? shared(leaderboard) : winner.name) : '';
        // textContent escapes already — no escapeHtml (would double-encode).
        if (nameEl) nameEl.textContent = names || '---';
        if (scoreEl) {
            scoreEl.textContent = winner
                ? _t('game.pointsLabel', { count: winner.score })
                : '';
        }
    }

    // ============================================
    // Highlights — shared model
    // ============================================

    // award_key → chip disc tint class. Keeps the chip palette stable per
    // highlight type (sun = top/score, coral = streak, sage = best round,
    // sky = fastest) — mirrors the approved Variant-D mockup.
    var CHIP_TINT = {
        'topScore': 'disc-sun',          // overall winner / highest total
        'highlights.awards.hotStreak': 'disc-coral',
        'highlights.awards.bestRound': 'disc-sage',    // best single round (#860)
        'highlights.awards.fastestFinger': 'disc-sky',
        'highlights.awards.comebackKing': 'disc-sage',
        'highlights.awards.mostAccurate': 'disc-sage',
        'highlights.awards.buzzkill': 'disc-sky',
        'highlights.awards.knowledgeExpert': 'disc-sun'
    };

    // award_key → emoji glyph for the chip disc + inline scoreboard badge.
    var CHIP_EMOJI = {
        'topScore': '🏅',
        'highlights.awards.hotStreak': '🔥',
        'highlights.awards.bestRound': '🥇',
        'highlights.awards.fastestFinger': '⚡',
        'highlights.awards.comebackKing': '🚀',
        'highlights.awards.mostAccurate': '🎯',
        'highlights.awards.buzzkill': '🧊',
        'highlights.awards.knowledgeExpert': '🧠'
    };

    /**
     * Build the highlight list rendered by the chip row + inline badges.
     * Source of truth is the server-computed ``superlatives`` payload (already
     * i18n-keyed), prepended with a derived "Höchste Punktzahl" chip for the
     * overall winner. Renders ONLY the highlights the payload provides — a
     * missing superlative simply omits its chip.
     *
     * @returns {Array<{key,emoji,tint,title,value,player,badge}>}
     */
    function buildHighlights(leaderboard, superlatives) {
        var out = [];
        var seenPlayerBadge = {};

        // Derived: overall highest total score (the winner).
        var winner = leaderboard.find(function (p) { return p.rank === 1; }) || leaderboard[0];
        if (winner && winner.score > 0) {
            out.push({
                key: 'topScore',
                emoji: CHIP_EMOJI.topScore,
                tint: CHIP_TINT.topScore,
                title: _tf('highlights.topScore', 'Höchste Punktzahl'),
                value: _t('highlights.scoreValue', { count: winner.score }),
                player: winner.name,
                badge: '🏅'
            });
        }

        // Server-computed superlatives (fastest finger, hot streak, best round,
        // comeback, etc.). Each carries award_key/detail_key + winner.
        (superlatives || []).forEach(function (award) {
            var key = award.award_key || '';
            var emoji = CHIP_EMOJI[key] || award.icon || '🏆';
            var tint = CHIP_TINT[key] || 'disc-sage';

            var title = key ? _t(key) : (award.award || '');
            if (key && title === key) title = award.award || '';

            var detailKey = award.detail_key;
            var detailParams = award.detail_params || {};
            var value = detailKey ? _t(detailKey, detailParams) : (award.detail || '');
            if (detailKey && value === detailKey) value = award.detail || '';

            out.push({
                key: key,
                emoji: emoji,
                tint: tint,
                title: title,
                value: value,
                player: award.winner || '',
                badge: emoji
            });
        });

        // Resolve inline scoreboard badges: each player gets the emoji of every
        // highlight they own (dedup per player+emoji).
        out.forEach(function (h) {
            if (!h.player) return;
            var k = h.player + '|' + h.badge;
            if (seenPlayerBadge[k]) { h._dupBadge = true; return; }
            seenPlayerBadge[k] = true;
        });

        return out;
    }

    // ============================================
    // Highlights chip row (horizontal scroll)
    // ============================================

    function renderHighlightChips(highlights) {
        var section = document.getElementById('end-highlights-section');
        var row = document.getElementById('end-chiprow');
        if (!section || !row) return;

        if (!highlights || highlights.length === 0) {
            section.classList.add('hidden');
            row.innerHTML = '';
            return;
        }

        row.innerHTML = highlights.map(function (h) {
            var who = h.player ? '<div class="rchip-who">' + pu.escapeHtml(h.player) + '</div>' : '';
            return '<div class="rchip">' +
                '<div class="rchip-disc ' + h.tint + '">' + pu.escapeHtml(h.emoji) + '</div>' +
                '<div class="rchip-main">' +
                    '<div class="rchip-title">' + pu.escapeHtml(h.title) + '</div>' +
                    '<div class="rchip-val">' + pu.escapeHtml(String(h.value)) + '</div>' +
                    who +
                '</div>' +
            '</div>';
        }).join('');
        section.classList.remove('hidden');
    }

    // ============================================
    // Gesamtwertung scoreboard (bars + inline badges)
    // ============================================

    function renderScoreboard(leaderboard, highlights) {
        var board = document.getElementById('end-scoreboard');
        if (!board) return;

        var youLabel = _tf('lobby.you', 'Du');
        var awayText = _tf('lobby.away', 'away');

        // Map player name → ordered list of badge emojis they own. The "🏅"
        // overall-winner badge is implicit (rank 1 row is gold) so skip it on
        // the rows to avoid clutter; keep the earned superlative badges
        // (⚡ fastest, 🔥 streak, 🎯 best round, etc.).
        var badgesByPlayer = {};
        (highlights || []).forEach(function (h) {
            if (!h.player || h._dupBadge) return;
            if (h.key === 'topScore') return; // implicit on the gold row
            (badgesByPlayer[h.player] = badgesByPlayer[h.player] || []).push({
                emoji: h.badge,
                title: h.title
            });
        });

        var topScore = 0;
        leaderboard.forEach(function (p) { if ((p.score || 0) > topScore) topScore = p.score; });

        var html = leaderboard.map(function (entry) {
            var rank = entry.rank || 0;
            var isYou = !!entry.is_current;
            var isWinner = (rank === 1);
            var pct = topScore > 0 ? Math.max(4, Math.round((entry.score / topScore) * 100)) : 0;

            // Rank disc: gold for #1, silver for #2, neutral otherwise.
            var discClass = 'r-neutral';
            if (rank === 1) discClass = 'r-gold';
            else if (rank === 2) discClass = 'r-silver';
            else if (rank === 3) discClass = 'r-bronze';

            var barClass = isYou ? 'bar-coral' : (isWinner ? 'bar-gold' : 'bar-sage');

            var badges = (badgesByPlayer[entry.name] || []).map(function (b) {
                return '<span class="sb-badge" title="' + pu.escapeHtml(b.title) + '">' +
                    pu.escapeHtml(b.emoji) + '</span>';
            }).join('');

            var youTag = isYou
                ? '<span class="sb-you">' + pu.escapeHtml(youLabel) + '</span>' : '';

            var away = (entry.connected === false)
                ? '<span class="sb-away">(' + pu.escapeHtml(awayText) + ')</span>' : '';

            // #1169: `data-place` puts the row on the podium's 3 → 2 → 1
            // clock (07-player.css), the same one the television runs.
            return '<div class="qz-rank-row sb-row' + (isYou ? ' sb-row--me' : '') +
                    (entry.connected === false ? ' sb-row--away' : '') +
                    '" data-place="' + rank + '">' +
                '<div class="sb-rank ' + discClass + '">' + rank + '</div>' +
                '<div class="sb-body">' +
                    '<div class="sb-nameline">' +
                        '<span class="sb-name">' + pu.escapeHtml(entry.name || '') + '</span>' +
                        away + badges + youTag +
                    '</div>' +
                    '<div class="sb-barwrap"><div class="sb-bar ' + barClass +
                        '" style="width:' + pct + '%;"></div></div>' +
                '</div>' +
                '<div class="sb-score">' + (entry.score || 0) + '</div>' +
            '</div>';
        }).join('');

        board.innerHTML = html;
    }

    // ============================================
    // Admin Actions
    // ============================================

    // Rematch button removed in v1.1.3. Hosts always start a fresh
    // game from the admin URL (which also resets player session
    // tokens). Keeping a single primary CTA on the finale screen
    // simplifies the host's mental model — there's exactly one
    // post-game action.

    /**
     * Wire up the finale CTAs.
     *
     * Three actions:
     *   - Next game (#1442): back_to_lobby, everyone stays in, packs can change.
     *   - Wieder spielen (same settings): single-tap rematch. Server keeps
     *     players + scores zeroed, reuses the cached settings. The admin
     *     stays on /quizify/player and just waits for the next round.
     *   - Neues Spiel: full reset — back to /quizify/admin setup screen.
     */
    function setupNewGameButton() {
        var nextGameBtn = document.getElementById('next-game-btn');
        var playAgainBtn = document.getElementById('play-again-same-btn');
        var newGameBtn = document.getElementById('new-game-btn');

        if (nextGameBtn) {
            // #1442: the finale's main action for the host who plays on the
            // phone — the same back_to_lobby the host page sends (#1326):
            // every guest keeps their seat and the lobby opens so the packs
            // can change. Re-armed per finale like Play again (#877).
            nextGameBtn.disabled = false;
            nextGameBtn.onclick = function () {
                var ws = state.ws;
                if (!ws || ws.readyState !== WebSocket.OPEN) {
                    // Fall back to full reset if our WS is gone.
                    if (newGameBtn) newGameBtn.click();
                    return;
                }
                nextGameBtn.disabled = true;
                try { ws.send(JSON.stringify({ type: 'back_to_lobby' })); } catch (e) { /* ignore */ }
                // The server broadcasts LOBBY; the phase router switches views.
            };
        }

        if (playAgainBtn) {
            // #877: re-arm the button on every finale, not only the first.
            // The tap disables it and swaps its label for an hourglass so it
            // cannot double-fire, and nothing ever put either back — but a
            // rematch keeps the phone on this same page, so the second finale
            // showed the first game's spent hourglass. A third game could then
            // only be started through "New game", which throws everyone back
            // to the admin setup screen. The label is re-read from i18n so it
            // comes back in the language the room is playing in.
            playAgainBtn.disabled = false;
            playAgainBtn.textContent = _tf('admin.playAgainSame', 'Play again');

            playAgainBtn.onclick = function () {
                var ws = state.ws;
                if (!ws || ws.readyState !== WebSocket.OPEN) {
                    // Fall back to full reset if our WS is gone.
                    if (newGameBtn) newGameBtn.click();
                    return;
                }
                playAgainBtn.disabled = true;
                playAgainBtn.innerHTML = '<span>⏳</span>';
                try { ws.send(JSON.stringify({ type: 'play_again' })); } catch (e) { /* ignore */ }
                // Server will broadcast game_state QUESTION_ACTIVE → the
                // phase router in player-core picks it up and switches
                // views. No navigation needed.
            };
        }

        // The manual Lightning Round finale trigger (issue #42) was retired in
        // #285 — the Lightning Round is now an automatic mid-game event.

        if (newGameBtn) {
            // #1183: New game throws every guest out of the end screen while
            // they are still sharing it, so it asks first — the sheet and the
            // words the console uses for its own reset.
            newGameBtn.onclick = function () {
                var confirmThen = window.QuizifyPlayer && window.QuizifyPlayer.confirmThen;
                if (confirmThen) confirmThen(newGameBtn, 'newGame', _startNewGame);
            };
        }
    }

    function _startNewGame() {
        // #894: the player session belongs to QuizifyClientCore —
        // spelling the two keys out here was a second owner waiting
        // to drift. `quizify_is_admin` went with it: nothing in the
        // repo has ever set that key.
        //
        // #981: and the in-memory half of the identity belongs to
        // player-core's forgetIdentity(), the same call the kick, the
        // reset and a refused join make. Resolved at click time
        // because player-core.js loads after this module.
        var forgetIdentity = window.QuizifyPlayer && window.QuizifyPlayer.forgetIdentity;
        if (forgetIdentity) forgetIdentity(); else pu.clearSession();
        try {
            sessionStorage.removeItem('quizify_admin_name');
        } catch (e) { /* ignore */ }

        var ws = state.ws;
        if (ws && ws.readyState === WebSocket.OPEN) {
            try { ws.send(JSON.stringify({ type: 'reset_game' })); } catch (e) { /* ignore */ }
        }
        window.location.href = '/quizify/admin';
    }

    // ============================================
    // Shareable result card (#369)
    // ============================================

    // One glyph per round. ``timeout`` gets its own mark instead of being
    // folded into ❌ — "I ran out of time" and "I answered wrong" are
    // different stories, and the server already tells them apart.
    var RESULT_GLYPH = { correct: '✅', wrong: '❌', timeout: '⬜' };

    /**
     * Build the text that actually leaves the phone.
     * Kept separate from rendering so it can be unit-tested and so the
     * clipboard fallback and navigator.share send byte-identical text.
     */
    function buildShareText(entry, packs) {
        if (!entry) { return ''; }
        var lines = [];
        lines.push(_tf('share.line.rank', 'Quizify — {name}, {rank} of {total}', {
            name: entry.name, rank: entry.rank, total: entry.total_players
        }));
        if (packs && packs.length) {
            lines.push(_tf('share.line.packs', 'Packs: {packs}', {
                packs: packs.join(' · ')
            }));
        }
        lines.push(_tf('share.line.score', 'Correct: {correct}/{rounds} · {score} points', {
            correct: entry.correct, rounds: entry.rounds, score: entry.score
        }));
        if (entry.powerups) {
            lines.push(_tf('share.line.powerups', '⚡ {count} power-ups', {
                count: entry.powerups
            }));
        }
        var strip = (entry.results || []).map(function (r) {
            return RESULT_GLYPH[r] || RESULT_GLYPH.wrong;
        }).join('');
        if (strip) { lines.push(strip); }
        lines.push('github.com/mholzi/quizify');
        return lines.join('\n');
    }

    function findShareEntry(share, playerName) {
        var players = (share && share.players) || [];
        for (var i = 0; i < players.length; i++) {
            if (players[i].name === playerName) { return players[i]; }
        }
        return null;
    }

    function renderShareCard(share, playerName) {
        var section = document.getElementById('end-share-section');
        if (!section) { return; }
        var entry = findShareEntry(share, playerName);
        // No entry means this viewer is a pure dashboard/spectator socket, or
        // the player never played a round. Nothing honest to share.
        if (!entry || !entry.rounds) {
            section.classList.add('hidden');
            return;
        }
        section.classList.remove('hidden');

        var packs = (share && share.packs) || [];
        var titleEl = document.getElementById('end-share-title');
        if (titleEl) {
            titleEl.textContent = _tf('share.slipTitle', '{name} — {rank} of {total}', {
                name: entry.name, rank: entry.rank, total: entry.total_players
            });
        }

        var facts = document.getElementById('end-share-facts');
        if (facts) {
            facts.innerHTML = '';
            var rows = [];
            if (packs.length) {
                rows.push([_tf('share.factPacks', 'Packs'), packs.join(' · ')]);
            }
            rows.push([_tf('share.factCorrect', 'Correct'), entry.correct + ' / ' + entry.rounds]);
            rows.push([_tf('share.factScore', 'Points'), String(entry.score)]);
            if (entry.powerups) {
                rows.push([_tf('share.factPowerups', 'Power-ups'), String(entry.powerups)]);
            }
            rows.forEach(function (row) {
                var dt = document.createElement('dt');
                dt.textContent = row[0];
                var dd = document.createElement('dd');
                dd.textContent = row[1];
                facts.appendChild(dt);
                facts.appendChild(dd);
            });
        }

        var stripEl = document.getElementById('end-share-strip');
        if (stripEl) {
            stripEl.textContent = (entry.results || []).map(function (r) {
                return RESULT_GLYPH[r] || RESULT_GLYPH.wrong;
            }).join('');
        }

        setupShareButton(buildShareText(entry, packs));
    }

    function setupShareButton(text) {
        var btn = document.getElementById('end-share-btn');
        var status = document.getElementById('end-share-status');
        if (!btn) { return; }
        btn.onclick = function () {
            function done(msgKey, fallback) {
                if (status) { status.textContent = _tf(msgKey, fallback); }
            }
            // navigator.share is the good path: it opens the OS sheet, which
            // is where "send to the family chat" actually lives. It needs a
            // user gesture and HTTPS, so the clipboard is the fallback, not
            // an afterthought — plenty of HA installs run over plain HTTP.
            if (navigator.share) {
                navigator.share({ text: text }).then(function () {
                    done('share.shared', 'Shared');
                }).catch(function (err) {
                    // AbortError = the user closed the sheet. Saying
                    // "copied" there would be a lie.
                    if (err && err.name === 'AbortError') { return; }
                    copyToClipboard(text, done);
                });
                return;
            }
            copyToClipboard(text, done);
        };
    }

    function copyToClipboard(text, done) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(function () {
                done('share.copied', 'Copied to clipboard');
            }).catch(function () {
                legacyCopy(text, done);
            });
            return;
        }
        legacyCopy(text, done);
    }

    function legacyCopy(text, done) {
        // execCommand is deprecated but still the only path on older
        // in-app browsers, which is exactly where party guests land.
        try {
            var ta = document.createElement('textarea');
            ta.value = text;
            ta.setAttribute('readonly', '');
            ta.style.position = 'fixed';
            ta.style.opacity = '0';
            document.body.appendChild(ta);
            ta.select();
            var ok = document.execCommand('copy');
            document.body.removeChild(ta);
            done(ok ? 'share.copied' : 'share.copyFailed',
                 ok ? 'Copied to clipboard' : 'Could not copy — select the card and copy it by hand');
        } catch (e) {
            done('share.copyFailed', 'Could not copy — select the card and copy it by hand');
        }
    }

    // ============================================
    // Export
    // ============================================

    window.QuizifyPlayerEnd = {
        updateEndView: updateEndView,
        buildShareText: buildShareText,
        renderShareCard: renderShareCard,
        renderWinnerHero: renderWinnerHero,
        renderScoreboard: renderScoreboard,
        renderHighlightChips: renderHighlightChips,
        buildHighlights: buildHighlights,
        setupNewGameButton: setupNewGameButton
    };

})();
