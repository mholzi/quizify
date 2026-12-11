/**
 * Quizify — Admin panel: the "This device isn't the host" page's pairing state
 * (#1443). While the first Home Assistant pairing is in flight the page says
 * "Checking your Home Assistant sign-in…" instead of giving a verdict; once a
 * pairing came back empty it shows one line saying why, with a "Try again"
 * link that runs one more pairing. Standalone: admin.js only hands it the
 * function that presents a token to the socket.
 */

(function () {
    'use strict';

    var _present = null;
    var _watched = false;
    var _bound = false;

    // state: 'checking', a reason key (not_signed_in, not_admin, expired,
    // no_answer) or 'none'.
    function render(state) {
        var checking = state === 'checking';
        var checkingEl = document.getElementById('not-host-checking');
        var hero = document.getElementById('not-host-hero');
        var line = document.getElementById('not-host-reason');
        if (checkingEl) checkingEl.hidden = !checking;
        if (hero) hero.hidden = checking;
        if (!line) return;
        line.querySelectorAll('[data-reason]').forEach(function (span) {
            span.hidden = span.dataset.reason !== state;
        });
        line.hidden = checking || state === 'none';
    }

    // One pairing attempt. The first one is the attempt watchAdminPairing
    // already runs and presents the token of; a retry presents its own.
    function attempt(presentToken) {
        var u = window.QuizifyUtils;
        if (!u || !u.pairAdmin) return;
        render('checking');
        u.pairAdmin().then(function (tok) {
            if (tok) {
                if (presentToken && _present) _present(tok);
                return;
            }
            render((u.lastPairReason && u.lastPairReason()) || 'no_answer');
        });
    }

    // Called each time the page lands on the not-host view; present(tok) hands
    // a paired token to the socket (and ignores it when no longer needed).
    function enter(present) {
        _present = present;
        var u = window.QuizifyUtils;
        var first = !_watched;
        _watched = true;
        if (u && u.watchAdminPairing) u.watchAdminPairing(present);
        attempt(!first);
        var retry = document.getElementById('not-host-retry');
        if (retry && !_bound) {
            _bound = true;
            retry.addEventListener('click', function (evt) {
                evt.preventDefault();
                attempt(true);
            });
        }
    }

    window.QuizifyAdminNotHost = {
        enter: enter
    };
})();
