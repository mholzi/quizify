/**
 * Quizify — renderers the three surfaces genuinely share (#787).
 *
 * The television, the host page and the phone each carried their own copy of
 * the same handful of renderers: a leaderboard row, the +/- chip a steal
 * leaves behind, the power-up sentence, the progressive blur, the preload of
 * the next round's picture. Twenty function names were duplicated between the
 * dashboard and the player alone. Every one of those pairs is a place where a
 * fix lands on one screen and not the other, which is how #741 (the TV never
 * showed power-ups) and #733/#734 (TV-only i18n gaps) happened.
 *
 * The rule for what belongs here: the *markup and the arithmetic* are shared,
 * the *element references and the class names are not*. So every function
 * takes what differs as an argument and returns identical output for identical
 * input. Nothing here reads `els`, holds a surface's state, or knows which
 * page it is on.
 *
 * Loaded from `common.bundle.js`, after `utils.js` (for `escapeHtml`).
 */

(function () {
    'use strict';

    // Same escape as utils.js, resolved at call time rather than load time so
    // the module order can never make this silently stop escaping.
    function _esc(value) {
        return window.QuizifyUtils.escapeHtml(value);
    }

    /** Translate, or fall back to the caller's English when the key is unset.
     *
     * `vars` is passed through to the bundle. The `value !== key` guard is the
     * point of the wrapper: `QuizifyI18n.t` hands back the key itself when no
     * bundle is loaded, so falling back on falsiness would put
     * "hotSeat.hostSeated" on the screen instead of a sentence (#732).
     */
    function _t(key, fallback, vars) {
        var i18n = window.QuizifyI18n;
        if (i18n && typeof i18n.t === 'function') {
            var value = i18n.t(key, vars);
            if (value && value !== key) return value;
        }
        return fallback != null ? fallback : key;
    }

    // ============================================
    // Leaderboard rows
    // ============================================

    /**
     * The rows, as HTML. Every surface prints the same four spans in the same
     * order; what differs is what each hangs off them —
     *
     *   opts.nameSuffix(p) — the phone's "(you)" badge.
     *   opts.afterScore(p) — the board's +/- steal chip.
     *
     * Both default to nothing, which is exactly what the third surface wants.
     * Capping (the TV shows five in-game) and the "+N more" tail stay with the
     * caller: they are that panel's layout, not the row's shape.
     */
    function leaderboardRowsHtml(players, opts) {
        opts = opts || {};
        var nameSuffix = opts.nameSuffix;
        var afterScore = opts.afterScore;
        return players
            .map(function (p, i) {
                var rank = p.rank || i + 1;
                var rankClass = rank <= 3 ? ' rank-' + rank : '';
                var rowClass = opts.rowClass ? opts.rowClass(p) : '';
                return '<div class="leaderboard-row' + (rowClass ? ' ' + rowClass : '') + '">' +
                    '<span class="leaderboard-rank' + rankClass + '">' + rank + '</span>' +
                    '<span class="leaderboard-name">' + _esc(p.name) +
                        (nameSuffix ? nameSuffix(p) : '') + '</span>' +
                    '<span class="leaderboard-score">' + p.score + '</span>' +
                    (afterScore ? afterScore(p) : '') +
                    // #1066: the server says whether a streak scores yet
                    // (`streak_active`); no threshold lives on this side.
                    (p.streak_active ? '<span class="leaderboard-streak">' + p.streak + 'x</span>' : '') +
                    (opts.afterRow ? opts.afterRow(p) : '') +
                    '</div>';
            })
            .join('');
    }

    // ============================================
    // Out of scoring (#1150)
    // ============================================

    function _entrantOf(row) {
        return row.entrant_id || row.name;
    }

    /**
     * The ranking as the host sees it: `scoring_status` says how it differs
     * from the room's until the next reveal. Without a status (every screen
     * but the host's) the rows pass through untouched.
     */
    function scoringHostRows(leaderboard, status) {
        var board = leaderboard || [];
        if (!status) return board;
        var out = {};
        (status.out || []).forEach(function (row) { out[_entrantOf(row)] = true; });
        var seen = {};
        var rows = board.filter(function (row) {
            seen[_entrantOf(row)] = true;
            return !out[_entrantOf(row)];
        });
        (status.back || []).forEach(function (row) {
            if (!seen[_entrantOf(row)]) rows.push(row);
        });
        rows = rows.slice().sort(function (a, b) { return b.score - a.score; });
        var rank = 0;
        var previous = null;
        return rows.map(function (row, i) {
            if (row.score !== previous) { rank = i + 1; previous = row.score; }
            return Object.assign({}, row, { rank: rank });
        });
    }

    function scoringFlag(row, status) {
        var flags = status && status.flags;
        return (flags && flags[_entrantOf(row)]) || null;
    }

    function _scoringText(flag) {
        if (!flag.is_team) {
            return _t('admin.scoringMissed', 'Disconnected for ' + flag.missed + ' rounds',
                { count: flag.missed });
        }
        if (flag.present === 0) return _t('admin.scoringAllGone', 'All disconnected');
        return _t('admin.scoringSomeGone', '{names} disconnected, {present} of {total} here', {
            names: flag.absent.join(', '), present: flag.present, total: flag.total
        });
    }

    /** The line under a disconnected row: what is known, and what can be done. */
    function scoringNoteHtml(row, status) {
        var flag = scoringFlag(row, status);
        if (!flag) return '';
        return '<div class="scoring-note">' +
            '<span class="scoring-off">' + _esc(_scoringText(flag)) + '</span>' +
            (flag.can_take_out
                ? '<button type="button" class="scoring-btn btn-secondary" data-scoring-out="' + _esc(_entrantOf(row)) + '">' +
                    _esc(_t('admin.scoringOut', 'Out of scoring')) + '</button>'
                : '') +
            (flag.on_podium
                ? '<span class="scoring-podium">' +
                    _esc(_t('admin.scoringPodium', 'Otherwise on the podium')) + '</span>'
                : '') +
            '</div>';
    }

    /** Everybody the host took out, below the ranking, with the way back. */
    function scoringOutHtml(status) {
        var out = (status && status.out) || [];
        if (!out.length) return '';
        return '<div class="scoring-section">' +
            _esc(_t('admin.scoringSection', 'Not in the scoring')) + '</div>' +
            out.map(function (row) {
                return '<div class="scoring-out-row">' +
                    '<span class="scoring-out-rank" aria-hidden="true">\u2013</span>' +
                    '<span class="scoring-out-name">' + _esc(row.name) + '</span>' +
                    '<span class="scoring-out-score">' + _esc(row.score) + '</span>' +
                    '<button type="button" class="scoring-btn btn-secondary" data-scoring-back="' + _esc(_entrantOf(row)) + '">' +
                        _esc(_t('admin.scoringBack', 'Bring back')) + '</button>' +
                    '</div>';
            }).join('');
    }

    /**
     * One listener per container: the rows are repainted constantly, the
     * container is not. `send(entrantId, out)` is the page's own socket.
     */
    function bindScoringButtons(container, send) {
        if (!container || container.dataset.scoringBound) return;
        container.dataset.scoringBound = '1';
        container.addEventListener('click', function (e) {
            var button = e.target.closest && e.target.closest('[data-scoring-out],[data-scoring-back]');
            if (!button) return;
            var takeOut = button.hasAttribute('data-scoring-out');
            send(button.getAttribute(takeOut ? 'data-scoring-out' : 'data-scoring-back'), takeOut);
        });
    }

    // ============================================
    // Podium
    // ============================================

    var PODIUM_MEDALS = { 1: '\uD83E\uDD47', 2: '\uD83E\uDD48', 3: '\uD83E\uDD49' };
    var PODIUM_BAR_CLASS = { 1: 'first', 2: 'second', 3: 'third' };

    /**
     * The three planks, as HTML (#883).
     *
     * Written twice by hand until now — once on the television with a medal and
     * a `.podium-label` wrapper, once on the host page with a champion title and
     * no avatar — and the two had drifted far enough apart that
     * `05-finale.css` carried `.podium-bar` **and** `.podium-stand` (the
     * second set went with #894), plus a
     * "legacy" avatar rule whose comment pointed at the page that had stopped
     * rendering it. One stylesheet styling two DOM shapes for one feature is
     * how the bleed in #880 got its foothold.
     *
     * The order is 2 — 1 — 3 on both surfaces and is not an option: it is what
     * makes the champion the middle, tallest plank. What the callers do differ
     * on is passed in —
     *
     *   opts.pointsLabel   the translated "pts"; the two pages read it from
     *                      different i18n keys (`dashboard.pointsShort` vs
     *                      `leaderboard.pointsShort`).
     *   opts.medals        the television's medal glyph, inside the extra
     *                      `.podium-label` wrapper its layout hangs the
     *                      top-aligned block off.
     *   opts.championLabel with a winner, prepends the host page's
     *                      `.podium-title` / `.podium-champion-name` block.
     *   opts.wrap          wrap the planks in `<div class="podium">`. The TV
     *                      renders into an element that already carries the
     *                      class; the host page renders into a section.
     */
    /**
     * The step a podium entry stands on (#1078): its shared competition rank
     * from the server (`serialize_finale` — equal scores share a rank), else
     * its position. Two players tied at the top both stand on step 1, at the
     * same height, with the same medal — the standings beside the podium
     * already said "1" twice.
     */
    function podiumPlace(entry, index) {
        var rank = entry && entry.rank;
        return (typeof rank === 'number' && rank >= 1) ? rank : index + 1;
    }

    /**
     * Everyone who shares first place, by name (#1078). One name normally;
     * on a tie "Anna & Bert" — joined with a sign every language reads, so
     * the winner line needs no new string.
     */
    function winnerNames(list) {
        list = list || [];
        var top = list.filter(function (p, i) { return p && podiumPlace(p, i) === 1; });
        if (!top.length && list[0]) top = [list[0]];
        return top.map(function (p) { return p.name; }).join(' & ');
    }

    function podiumHtml(podium, opts) {
        opts = opts || {};
        var pointsLabel = opts.pointsLabel != null ? opts.pointsLabel : '';
        var ordered = [];
        [1, 0, 2].forEach(function (i) {
            if (podium[i]) {
                ordered.push({ name: podium[i].name, score: podium[i].score, place: podiumPlace(podium[i], i) });
            }
        });

        var planks = ordered
            .map(function (p) {
                var label =
                    (opts.medals
                        ? '<div class="podium-avatar">' + (PODIUM_MEDALS[p.place] || '') + '</div>'
                        : '') +
                    '<div class="podium-name">' + _esc(p.name) + '</div>' +
                    '<div class="podium-score">' + p.score + ' ' + _esc(pointsLabel) + '</div>';
                if (opts.medals) {
                    label = '<div class="podium-label">' + label + '</div>';
                }
                // #1169: `data-place` drives the 3 → 2 → 1 rise in
                // 05-finale.css. The place, not the column: the columns read
                // 2nd-1st-3rd, and a tie for first must rise together.
                return '<div class="podium-place" data-place="' + p.place + '">' + label +
                    '<div class="podium-bar ' + (PODIUM_BAR_CLASS[p.place] || '') + '">' +
                        p.place +
                    '</div>' +
                    '</div>';
            })
            .join('');

        var title = '';
        if (opts.championLabel && podium[0]) {
            title = '<div class="podium-title">' + _esc(opts.championLabel) + '</div>' +
                '<div class="podium-champion-name">' + _esc(winnerNames(podium)) + '</div>';
        }
        return title + (opts.wrap ? '<div class="podium">' + planks + '</div>' : planks);
    }

    // ============================================
    // Score deltas — the transient +/- chip after a steal
    // ============================================

    var SCORE_DELTA_MS = 4000;

    /**
     * Held in a closure rather than poked into the DOM, because `game_state`
     * repaints the leaderboard every few seconds and would wipe the chips
     * mid-stand. `repaint` is how the owner redraws its own leaderboard.
     */
    function createScoreDeltas(opts) {
        opts = opts || {};
        var holdMs = opts.holdMs != null ? opts.holdMs : SCORE_DELTA_MS;
        var repaint = opts.repaint || function () {};
        var deltas = {};
        var timer = null;

        function show(list) {
            list.forEach(function (d) {
                if (d.name) deltas[d.name] = d.points;
            });
            repaint();
            if (timer) clearTimeout(timer);
            timer = setTimeout(function () {
                deltas = {};
                timer = null;
                repaint();
            }, holdMs);
        }

        function html(name) {
            var delta = deltas[name];
            if (!delta) return '';
            return '<span class="leaderboard-delta ' + (delta < 0 ? 'is-down' : 'is-up') + '">' +
                (delta < 0 ? '\u2212' : '+') + Math.abs(delta) + '</span>';
        }

        return { show: show, html: html };
    }

    // ============================================
    // Power-ups
    // ============================================

    var POWERUP_SPECS = {
        freeze: {
            icon: '\uD83E\uDDCA',
            key: 'dashboard.powerupFreeze',
            fallback: '{source} froze {target}'
        },
        steal: {
            icon: '\uD83E\uDD77',
            key: 'dashboard.powerupSteal',
            fallback: '{source} stole {points} points from {target}'
        }
    };

    /**
     * Fills a whole-sentence template. The placeholders are substituted here
     * rather than through `i18n.t(key, vars)` for two reasons: the names and
     * the point count are marked up (gold, tabular), and German and Spanish
     * put them in a different order than English — so the unit that gets
     * translated has to be the whole sentence, never fragments concatenated in
     * English order.
     *
     * `classes` names the two spans, because the board and the host page style
     * them differently (`dashboard-powerup-name` vs `powerup-banner-name`).
     */
    function powerUpSentenceHtml(spec, vars, classes) {
        classes = classes || {};
        var nameClass = classes.name || 'powerup-banner-name';
        var pointsClass = classes.points || 'powerup-banner-points';
        return _t(spec.key, spec.fallback).replace(/\{(\w+)\}/g, function (_m, name) {
            var value = vars[name];
            if (value == null) return '';
            var cls = name === 'points' ? pointsClass : nameClass;
            return '<span class="' + cls + '">' + _esc(String(value)) + '</span>';
        });
    }

    /**
     * The `powerup_applied` reading both boards do, byte for byte: look the
     * spec up, refuse to print half a sentence, and let a steal move the two
     * rows it moved.
     *
     *   opts.showBanner(spec, vars)  — paint the strip.
     *   opts.showScoreDeltas(list)   — optional; only a steal has points.
     */
    function createPowerUpApplied(opts) {
        var showBanner = opts.showBanner;
        var showScoreDeltas = opts.showScoreDeltas;
        return function handlePowerUpApplied(msg) {
            var spec = POWERUP_SPECS[msg.powerup_type];
            if (!spec) return;
            var source = msg.source_player || '';
            var target = msg.target_player || '';
            // Both names or no sentence — "Anna froze" is worse than silence.
            if (!source || !target) return;
            var points = Math.abs(Number(msg.stolen_points) || 0);
            showBanner(spec, { source: source, target: target, points: points });
            if (msg.powerup_type === 'steal' && points > 0 && showScoreDeltas) {
                showScoreDeltas([
                    { name: source, points: points },
                    { name: target, points: -points }
                ]);
            }
        };
    }

    // ============================================
    // The lobby roster (#787)
    // ============================================

    /**
     * The roster as an array, however the frame carried it.
     *
     * `player_joined` sends a list; some snapshot paths send the players dict
     * keyed by name. The television and the host page each did this read by
     * hand and each got it right, which is exactly how long that lasts.
     */
    function rosterList(players) {
        if (Array.isArray(players)) return players;
        if (players && typeof players === 'object') return Object.values(players);
        return [];
    }

    function _rosterName(entry) {
        if (typeof entry === 'string') return entry;
        return (entry && entry.name != null) ? entry.name : '';
    }

    /**
     * The lobby grouped by team (#365, #804), as HTML.
     *
     * Written twice: the television since #365, the host page since #804, and
     * `admin.js` said so in a comment — "same grouping the television has used
     * since #365" — which is a duplicate documenting itself rather than being
     * removed. A player in no team is a team of one, not an error state, so
     * they keep their own entry below the groups instead of being swept into a
     * leftover bucket. A member named in `teams` but missing from `players`
     * still renders: a roster frame and a `teams_update` can arrive either way
     * round.
     *
     * What the two surfaces differ on is passed in —
     *
     *   opts.entry(player, index) — the chip or card itself. `index` runs
     *                     continuously across the groups AND the solo tail,
     *                     because the host page's colour fallback is
     *                     palette-indexed and must not restart per team.
     *   opts.groupClass / opts.nameClass — the two wrappers' class names.
     *   opts.membersClass — the television's inner wrapper; omit for none.
     *   opts.sizeClass — the host page's member-count badge; omit for none.
     *
     * Returns '' for an empty `teams`, so the caller keeps its own "no teams,
     * render them flat" branch — the same division of labour
     * `leaderboardRowsHtml` uses for capping.
     */
    function teamGroupedRosterHtml(players, teams, opts) {
        opts = opts || {};
        var list = rosterList(players);
        var groups = teams || [];
        if (!groups.length) return '';

        var entry = opts.entry;
        var index = 0;
        var inTeam = {};

        var html = groups.map(function (team) {
            var members = (team.members || []).map(function (name) {
                inTeam[name] = true;
                for (var i = 0; i < list.length; i++) {
                    if (_rosterName(list[i]) === name) return list[i];
                }
                return { name: name };
            });
            var size = opts.sizeClass
                ? '<span class="' + opts.sizeClass + '">' + members.length + '</span>'
                : '';
            var rendered = members.map(function (member) {
                return entry(member, index++);
            }).join('');
            if (opts.membersClass) {
                rendered = '<div class="' + opts.membersClass + '">' + rendered + '</div>';
            }
            return '<div class="' + opts.groupClass + '">' +
                '<div class="' + opts.nameClass + '">' + _esc(team.name || '') + size + '</div>' +
                rendered +
                '</div>';
        }).join('');

        var solo = list.filter(function (p) { return !inTeam[_rosterName(p)]; });
        return html + solo.map(function (p) { return entry(p, index++); }).join('');
    }

    /**
     * `teams` as it will look once `name` has been removed (#1592): the guest
     * leaves their team, and a team they were alone in goes with them, which
     * is what the server does when the kick arrives.
     */
    function teamsWithout(teams, name) {
        var out = [];
        (teams || []).forEach(function (team) {
            var members = team.members || [];
            if (members.indexOf(name) === -1) {
                out.push(team);
                return;
            }
            var rest = members.filter(function (n) { return n !== name; });
            if (rest.length) out.push(Object.assign({}, team, { members: rest }));
        });
        return out;
    }

    // ============================================
    // Hot Seat (#664, #698, #804, #832)
    // ============================================

    /**
     * "3 / 7" — how many have bid, never how much.
     *
     * The auction is sealed, so the count is its whole public half, and it is
     * also the only thing that moves on any screen while the room bids. All
     * three surfaces printed the same sentence from the same key with the same
     * fallback, character for character; only the element it lands in differs.
     */
    /**
     * The pause screen's line under the title (#1558): where the game stands
     * and where the clock stopped, "Lightning round · clock stopped at 0:09".
     *
     * ``where`` is the snapshot's ``pause_where``. '' when there is nothing to
     * say (an older server, or no pause), so the caller can hide the line.
     */
    function pauseWhereText(where) {
        if (!where || !where.phase) return '';
        var phase;
        switch (where.phase) {
            case 'QUESTION_ACTIVE':
                phase = _t('admin.questionCounter',
                    'Question ' + where.round + ' of ' + where.total_rounds,
                    { current: where.round, total: where.total_rounds });
                break;
            case 'WAGER_ACTIVE': phase = _t('game.pausedAtWager', 'Wagers'); break;
            case 'HOT_SEAT_AUCTION': phase = _t('game.pausedAtAuction', 'Auction'); break;
            case 'HOT_SEAT': phase = _t('game.pausedAtHotSeat', 'Hot seat'); break;
            case 'LIGHTNING': phase = _t('lightning.title', 'Lightning round'); break;
            default: return '';
        }
        if (typeof where.clock !== 'number') return phase;
        var secs = Math.max(0, Math.round(where.clock));
        var rest = secs % 60;
        var time = Math.floor(secs / 60) + ':' + (rest < 10 ? '0' : '') + rest;
        return _t('game.pausedWhere', phase + ' · clock stopped at ' + time,
            { phase: phase, time: time });
    }

    function hotSeatBidCountText(msg) {
        msg = msg || {};
        var count = msg.count || 0;
        var total = msg.total || 0;
        return _t('hotSeat.bidCount', count + ' / ' + total,
                  { count: count, total: total });
    }

    /**
     * The chair has been won, as the room is told it.
     *
     * #804: `winner` is the person taking the chair, `entrant` is who pays for
     * it — their team in team mode, the same person again otherwise. Every
     * screen names the payer, because that is the row the points move on.
     *
     * The seat holder's own "you won it" line (`hotSeat.won`) is not here: it
     * names nobody, and the phone is the one screen that knows it is talking to
     * the winner.
     *
     * Returns the key and vars beside the text because the phone writes them
     * into `data-i18n` / `data-i18n-params` so a mid-game language switch
     * re-translates the line rather than leaving the old one.
     */
    function hotSeatAward(msg) {
        msg = msg || {};
        var payer = msg.entrant || msg.winner || '';
        var vars = { name: payer, pct: msg.pct, pts: msg.stake };
        return {
            key: 'hotSeat.lost',
            name: payer,
            vars: vars,
            text: _t('hotSeat.lost', payer + ' \u2014 ' + msg.pct + '%', vars)
        };
    }

    /**
     * The settlement, read the same way on all three screens.
     *
     * `answered` is TRI-STATE on the server: true = right, false = wrong, null
     * = never answered. A bare falsy check collapses the last two, and since
     * #653 an unanswered chair costs exactly what a wrong one does — so "ran
     * out of time" against "got it wrong" is the entire distinction these three
     * keys exist to make.
     *
     * `deltas` is keyed by ENTRANT and a team's key is its id, which no screen
     * can construct (#804), so `winner_delta` is preferred. The `deltas[winner]`
     * read stays as the fallback for a frame that predates it — the host page
     * had quietly dropped it and printed 0 where the television and the phone
     * printed the real number. That drift is what this function exists to make
     * impossible.
     */
    function hotSeatSettlement(msg) {
        msg = msg || {};
        if (msg.voided === true) {
            // #1560: the host voided the chair's question; the stake and
            // every bet were refunded, so there is no settlement to tell.
            return {
                key: 'reveal.voided',
                noAnswer: false,
                right: false,
                voided: true,
                name: msg.entrant || msg.winner || '',
                delta: 0,
                vars: {},
                text: _t('reveal.voided', 'Question voided', {})
            };
        }
        var noAnswer = msg.answered === null || msg.answered === undefined;
        var right = msg.answered === true;
        var name = msg.entrant || msg.winner || '';
        var delta = (msg.winner_delta != null)
            ? msg.winner_delta
            : ((msg.deltas && msg.deltas[msg.winner]) || 0);
        var key = noAnswer
            ? 'hotSeat.resultTimeout'
            : (right ? 'hotSeat.resultRight' : 'hotSeat.resultWrong');
        var vars = { name: name, pts: Math.abs(delta) };
        return {
            key: key,
            noAnswer: noAnswer,
            right: right,
            name: name,
            delta: delta,
            vars: vars,
            text: _t(key, name + ' ' + (delta > 0 ? '+' : '') + delta, vars)
        };
    }

    // ============================================
    // The finale frame
    // ============================================

    /**
     * The two collections a finale frame carries.
     *
     * `all_players` is the older field name and is still on the wire from the
     * snapshot path, so both boards read the same `||` chain — the kind of
     * wire-format knowledge that has no business being written twice.
     */
    function finaleStandings(msg) {
        msg = msg || {};
        return {
            podium: msg.podium || [],
            leaderboard: msg.leaderboard || msg.all_players || []
        };
    }

    // ============================================
    // Progressive image reveal (#434)
    // ============================================

    /**
     * The picture starts blurred and sharpens as the round timer drains, so an
     * early guess is worth more than a late one. Driven entirely off the
     * countdown both surfaces already receive, so the mechanic needs no
     * message of its own.
     *
     * The blur is a CSS custom property rather than a class per step: the
     * value has to move every tick, and thirty discrete classes would fight
     * the transition instead of riding it.
     *
     *   opts.targets()  — the elements to blur, looked up per call. The phone
     *                     returns two (the banner and the zoom overlay renders
     *                     a second <img> from the same src, so one tap on the
     *                     magnifier would otherwise defeat the round); the TV
     *                     returns one. Nulls are skipped.
     *   opts.maxBlurPx  — 28 on the television, 14 on the smaller canvas.
     */
    function createProgressiveReveal(opts) {
        var targets = opts.targets;
        var maxBlurPx = opts.maxBlurPx;
        var active = false;
        var armedDuration = 0;

        function each(fn) {
            (targets() || []).forEach(function (el) {
                if (el) fn(el);
            });
        }

        return {
            isActive: function () { return active; },

            /** Start blurred. `duration` is remembered for callers that do
             *  not pass one back on every tick. */
            arm: function (duration) {
                active = true;
                armedDuration = duration || 0;
                each(function (el) {
                    el.classList.add('progressive-reveal');
                    el.style.setProperty('--reveal-blur', maxBlurPx + 'px');
                });
            },

            /** Blur for a point in the round. Full at the start, zero once the
             *  clock runs out — a question nobody answered still ends up
             *  readable, which is what the reveal needs anyway. */
            set: function (remaining, duration) {
                if (!active) return;
                var d = (duration === undefined) ? armedDuration : duration;
                var frac = (d > 0) ? Math.max(0, Math.min(1, remaining / d)) : 0;
                var px = (maxBlurPx * frac).toFixed(2) + 'px';
                each(function (el) {
                    el.style.setProperty('--reveal-blur', px);
                });
            },

            /** Drop the blur entirely. Must be called at reveal: both surfaces
             *  keep the question view's image element instead of re-rendering
             *  it, so without this the correct answer would appear next to a
             *  picture nobody can make out. */
            clear: function () {
                active = false;
                each(function (el) {
                    el.classList.remove('progressive-reveal');
                    el.style.removeProperty('--reveal-blur');
                });
            }
        };
    }

    // ============================================
    // Estimate number line scale (#967)
    // ============================================

    /** Round to 12 significant digits, so 0.1 * 3 prints as 0.3. */
    function _clean(n) {
        return parseFloat(n.toPrecision(12));
    }

    /**
     * The window the estimate number line draws, shared by the phone and the
     * television so both print the same two scale ends.
     *
     * The line zooms to the guesses and the true value, padded 18% each side so
     * the edge markers have room. Those raw bounds were printed as they came
     * out of the arithmetic — "17.84 ... 34.16" — and the clamp to the
     * question's range allowed 2% of slack past it, which put "-1.56" under a
     * question that starts at 0. The ends now snap outward to a round tick
     * (1, 2 or 5 times a power of ten, never finer than the question's step)
     * and are then clamped to the declared min/max exactly.
     *
     * @param {number[]} values  guesses plus the true answer
     * @param {number} min       question min (optional)
     * @param {number} max       question max (optional)
     * @param {number} step      question step (optional)
     * @returns {{lo: number, hi: number, span: number}}
     */
    function numberLineRange(values, min, max, step) {
        var vals = (values || []).map(Number).filter(function (v) { return isFinite(v); });
        if (!vals.length) vals = [0];
        var lo = Math.min.apply(null, vals);
        var hi = Math.max.apply(null, vals);
        if (!(hi > lo)) hi = lo + 1;
        var pad = (hi - lo) * 0.18;
        lo -= pad;
        hi += pad;

        var raw = (hi - lo) / 10;
        var mag = Math.pow(10, Math.floor(Math.log10(raw)));
        var f = raw / mag;
        var tick = (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * mag;
        var st = Number(step);
        if (isFinite(st) && st > 0 && tick < st) tick = st;

        lo = _clean(Math.floor(lo / tick) * tick);
        hi = _clean(Math.ceil(hi / tick) * tick);

        var qMin = (min === null || min === undefined) ? NaN : Number(min);
        var qMax = (max === null || max === undefined) ? NaN : Number(max);
        if (isFinite(qMin)) lo = Math.max(lo, qMin);
        if (isFinite(qMax)) hi = Math.min(hi, qMax);
        if (!(hi > lo)) hi = _clean(lo + tick);
        return { lo: lo, hi: hi, span: hi - lo };
    }

    // ============================================
    // Next-round image preload (#736)
    // ============================================

    // The reference is kept on purpose: a detached Image with no live
    // reference is collectable, and some browsers abandon its request.
    var _preloadedImage = null;

    /**
     * Warm the NEXT round's picture during the reveal, when nothing else is on
     * the wire. Without it the fetch starts on `question_started` — by which
     * point the countdown deadline is already stamped — and every client in
     * the room pulls the same file at the same instant.
     *
     * DETACHED on purpose, and never the on-screen banner: that element still
     * holds the round being revealed, so writing to it would swap the picture
     * the room is looking at for the next one — and on a progressive-reveal
     * round (#434) it would hand out the unblurred picture a round early,
     * because the blur is applied when the banner renders and that has not run
     * yet. A `new Image()` never enters the document: it only fills the HTTP
     * cache.
     *
     * The hint from the wire gets no more trust than the round's own
     * `image_url` (#536/#540) — same sanitizer.
     */
    function preloadNextImage(url) {
        var safe = (window.QuizifyUtils && window.QuizifyUtils.safeImageUrl)
            ? window.QuizifyUtils.safeImageUrl(url) : '';
        if (!safe) return null;
        var img = new Image();
        img.decoding = 'async';
        // Failure is a non-event: the banner requests it again next round and
        // runs its own onerror fallback.
        img.onerror = function () { _preloadedImage = null; };
        img.src = safe;
        _preloadedImage = img;
        return img;
    }

    // ---- Motion (#1169). Decoration only: each helper leaves the DOM as it
    // found it once done, and is a no-op without the element or API. Timings
    // live in 00-tokens.css.

    function prefersReducedMotion() {
        try {
            var root = document.documentElement;
            // Read via className: the TV never sets `a11y`, and #880's guard
            // counts a classList call as producing the class.
            if (root && (' ' + root.className + ' ').indexOf(' a11y ') !== -1) return true;
            return !!(window.matchMedia &&
                window.matchMedia('(prefers-reduced-motion: reduce)').matches);
        } catch (_e) { return false; }
    }

    // Restart a CSS animation: the reflow between remove and add is required.
    function _replayClass(el, cls) {
        if (!el || !el.classList) return;
        el.classList.remove(cls);
        void el.offsetWidth;
        el.classList.add(cls);
    }

    // Question entrance: headline, then tiles 50 ms apart; `fast` halves it
    // (Lightning, Hot Seat). The question and its clock are already live.
    function playEntrance(head, tiles, opts) {
        var fast = opts && opts.fast;
        var list = head ? [head] : [];
        Array.prototype.forEach.call(tiles || [], function (t) { list.push(t); });
        list.forEach(function (el, n) {
            if (!el || !el.classList) return;
            var isHead = head && n === 0;
            var cls = ['motion-enter'];
            if (isHead) cls.push('motion-enter--head');
            if (fast) cls.push('motion-fast');
            el.classList.remove('motion-enter', 'motion-enter--head', 'motion-fast');
            if (el.style && el.style.setProperty) {
                el.style.setProperty('--motion-i', String(head ? n - 1 : n));
            }
            void el.offsetWidth;
            cls.forEach(function (c) { el.classList.add(c); });
            if (typeof el.addEventListener !== 'function') return;
            el.addEventListener('animationend', function done(e) {
                if (e && e.target !== el) return;
                el.removeEventListener('animationend', done);
                cls.forEach(function (c) { el.classList.remove(c); });
            });
        });
    }

    // Score digit roll: one 0-9 column per digit, rolled from the old digit
    // (blank for a new column) to the new one, ones last. Screen readers get
    // the final value from an .sr-only span; the columns are aria-hidden.
    // Plain text again afterwards.
    function rollDigits(el, from, to) {
        if (!el || typeof from !== 'number' || typeof to !== 'number' ||
            !isFinite(from) || !isFinite(to) || from === to ||
            !document.createElement || prefersReducedMotion()) return;
        var toStr = String(to), fromStr = String(from);
        var pad = toStr.length - fromStr.length;
        var sr = document.createElement('span');
        sr.className = 'sr-only';
        sr.textContent = toStr;
        var digits = document.createElement('span');
        digits.className = 'digit-roll-digits';
        digits.setAttribute('aria-hidden', 'true');
        var cols = [];
        for (var i = 0; i < toStr.length; i++) {
            var ch = toStr.charAt(i);
            var span = document.createElement('span');
            if (ch < '0' || ch > '9') {
                span.className = 'digit-roll-static';
                span.textContent = ch;
            } else {
                span.className = 'digit-roll-col';
                for (var d = 0; d < 10; d++) {
                    var cell = document.createElement('span');
                    cell.textContent = String(d);
                    span.appendChild(cell);
                }
                var f = fromStr.charAt(i - pad);
                // 10 % is one cell; +10 % shows the blank above 0.
                span.style.transition = 'none';
                span.style.transform = 'translateY(' +
                    ((i - pad >= 0 && f >= '0' && f <= '9') ? -10 * f : 10) + '%)';
                cols.push({ el: span, to: -10 * ch, i: i });
            }
            digits.appendChild(span);
        }
        el.textContent = '';
        el.appendChild(sr);
        el.appendChild(digits);
        void digits.offsetWidth;
        cols.forEach(function (c) {
            c.el.style.transition = '';  // delay after: the shorthand clears it
            c.el.style.transitionDelay = 'calc(' + c.i + ' * var(--dur-roll-stagger))';
            c.el.style.transform = 'translateY(' + c.to + '%)';
        });
        // A timer, not transitionend: a background tab never fires it.
        setTimeout(function () {
            if (digits.parentNode === el) el.textContent = toStr;
        }, 500 + 60 * toStr.length);
    }

    // Roll each score whose entrant showed a different one last time. `memo`
    // ({key: score}) is the caller's and updated in place, so a repaint with
    // the same numbers rolls nothing. scoreEls[i] belongs to rows[i].
    function rollScores(scoreEls, rows, memo) {
        if (!memo) return;
        Array.prototype.forEach.call(scoreEls || [], function (el, i) {
            var row = rows[i];
            if (!row || row.key == null || typeof row.score !== 'number') return;
            var prev = memo[row.key];
            memo[row.key] = row.score;
            if (typeof prev === 'number') rollDigits(el, prev, row.score);
        });
    }

    // Streak badges (#1170). rowEls[i] belongs to rows[i] = {key, streak}
    // (streak 0 when it does not score). Bumps a badge whose streak grew and
    // keeps a broken one on screen for 500 ms, greyed out, before it goes.
    // `memo` ({key: streak}) is the caller's; an entrant seen for the first
    // time (a reload, a reconnect) never animates.
    function motionStreaks(rowEls, rows, memo) {
        if (!memo) return;
        Array.prototype.forEach.call(rowEls || [], function (row, i) {
            var r = rows[i];
            if (!r || r.key == null || !row.querySelector) return;
            var prev = memo[r.key], cur = r.streak || 0;
            memo[r.key] = cur;
            if (typeof prev !== 'number' || prev === cur || prefersReducedMotion()) return;
            var badge = row.querySelector('.leaderboard-streak');
            if (cur > prev) {
                _replayClass(badge, 'streak-bump');
            } else if (cur === 0 && !badge) {
                badge = document.createElement('span');
                badge.className = 'leaderboard-streak is-breaking';
                badge.textContent = prev + 'x';
                row.appendChild(badge);
                setTimeout(function () {
                    if (badge.parentNode) badge.parentNode.removeChild(badge);
                }, 520);
            }
        });
    }

    // Taken-out guests (#1173). Before a board repaints, captureRemoved
    // clones the rows (`sel`, keyed by data-entrant) whose key is gone from
    // `keep`; slideRemoved, after it, puts each clone back where it stood,
    // dims it, slides it to the bottom, then drops it. [] if none are left.
    function captureRemoved(box, sel, keep) {
        var out = [], kept = 0;
        if (!box || !box.querySelectorAll || prefersReducedMotion()) return out;
        Array.prototype.forEach.call(box.querySelectorAll(sel), function (el) {
            var k = el.getAttribute('data-entrant');
            if (k == null || el.classList.contains('is-removed')) return;
            if (keep.indexOf(k) !== -1) kept++;
            else out.push({ el: el.cloneNode(true), top: el.getBoundingClientRect().top });
        });
        return kept ? out : [];
    }

    function slideRemoved(box, ghosts) {
        ghosts.forEach(function (g) {
            var el = g.el;
            box.appendChild(el);
            var d = g.top - el.getBoundingClientRect().top;
            if (Math.abs(d) < 2) { box.removeChild(el); return; }
            el.style.transform = 'translateY(' + d + 'px)';
            void el.offsetWidth;
            el.classList.add('is-removed');
            el.style.transform = '';
            setTimeout(function () { el.style.opacity = 0; }, 900);
            setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 1350);
        });
    }

    // ------------------------------------------------------------------
    // Auto-advance countdown ring (#1249)
    // ------------------------------------------------------------------
    // One object on three surfaces: the TV's corner, the phone's header and
    // the host's Next button. The server owns the clock and sends the seconds
    // that remain; this only draws them, counting down locally from the
    // moment the frame arrived so a phone's wrong wall clock cannot matter.
    // ``host`` is an empty element; the caller sizes it with CSS.
    var RING_R = 25;
    var RING_C = 2 * Math.PI * RING_R;

    function createCountdownRing(host, opts) {
        opts = opts || {};
        var ns = 'http://www.w3.org/2000/svg';
        var svg = document.createElementNS(ns, 'svg');
        svg.setAttribute('viewBox', '0 0 60 60');
        svg.setAttribute('aria-hidden', 'true');
        svg.setAttribute('class', 'qz-ring-svg');
        var track = document.createElementNS(ns, 'circle');
        var prog = document.createElementNS(ns, 'circle');
        [track, prog].forEach(function (c) {
            c.setAttribute('cx', '30');
            c.setAttribute('cy', '30');
            c.setAttribute('r', String(RING_R));
        });
        track.setAttribute('class', 'qz-ring-track');
        prog.setAttribute('class', 'qz-ring-prog');
        prog.setAttribute('stroke-dasharray', RING_C.toFixed(2));
        svg.appendChild(track);
        svg.appendChild(prog);
        var num = document.createElement('span');
        num.className = 'qz-ring-num';
        host.textContent = '';
        host.classList.add('qz-ring');
        host.appendChild(svg);
        host.appendChild(num);

        var timer = null;
        var endsAt = 0;
        var total = 0;
        var shown = null;

        function paint() {
            var left = Math.max(0, (endsAt - Date.now()) / 1000);
            var frac = total > 0 ? left / total : 0;
            prog.setAttribute('stroke-dashoffset', (RING_C * (1 - frac)).toFixed(2));
            var secs = Math.ceil(left);
            if (secs !== shown) {
                shown = secs;
                num.textContent = String(secs);
                if (opts.label) host.setAttribute('aria-label', opts.label(secs));
            }
            if (left <= 0) _clear();
        }

        function _clear() {
            if (timer !== null) { clearInterval(timer); timer = null; }
        }

        return {
            /** Start (or re-sync) from ``{seconds, remaining}`` off the wire. */
            start: function (status) {
                if (!status || !(status.seconds > 0)) { this.stop(); return; }
                total = status.seconds;
                endsAt = Date.now() + Math.max(0, Number(status.remaining) || 0) * 1000;
                shown = null;
                host.hidden = false;
                if (opts.onShow) opts.onShow(true);
                paint();
                _clear();
                timer = setInterval(paint, 250);
            },
            stop: function () {
                _clear();
                shown = null;
                host.hidden = true;
                if (opts.onShow) opts.onShow(false);
            },
            running: function () { return !host.hidden; }
        };
    }

    window.QuizifyRenderShared = {
        createCountdownRing: createCountdownRing,
        captureRemoved: captureRemoved,
        slideRemoved: slideRemoved,
        motionStreaks: motionStreaks,
        prefersReducedMotion: prefersReducedMotion,
        replayClass: _replayClass,
        playEntrance: playEntrance,
        rollDigits: rollDigits,
        rollScores: rollScores,
        SCORE_DELTA_MS: SCORE_DELTA_MS,
        POWERUP_SPECS: POWERUP_SPECS,
        PODIUM_MEDALS: PODIUM_MEDALS,
        leaderboardRowsHtml: leaderboardRowsHtml,
        scoringHostRows: scoringHostRows,
        scoringFlag: scoringFlag,
        scoringNoteHtml: scoringNoteHtml,
        scoringOutHtml: scoringOutHtml,
        bindScoringButtons: bindScoringButtons,
        podiumHtml: podiumHtml,
        podiumPlace: podiumPlace,
        winnerNames: winnerNames,
        rosterList: rosterList,
        teamGroupedRosterHtml: teamGroupedRosterHtml,
        teamsWithout: teamsWithout,
        hotSeatBidCountText: hotSeatBidCountText,
        pauseWhereText: pauseWhereText,
        hotSeatAward: hotSeatAward,
        hotSeatSettlement: hotSeatSettlement,
        finaleStandings: finaleStandings,
        createScoreDeltas: createScoreDeltas,
        powerUpSentenceHtml: powerUpSentenceHtml,
        createPowerUpApplied: createPowerUpApplied,
        createProgressiveReveal: createProgressiveReveal,
        preloadNextImage: preloadNextImage,
        numberLineRange: numberLineRange
    };
})();
