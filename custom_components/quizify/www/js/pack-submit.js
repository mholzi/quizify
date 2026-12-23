/**
 * Quizify community-pack submission (#180) — Variant C "Stepper".
 *
 * Lets a host paste/compose a community question pack and walk a guided
 * 3-step wizard: Compose → Check → Submit. A progress rail tracks the active
 * step; the Check step shows grouped ✓/✗ results (pack structure + per-question
 * checks). The submit goes to Quizify's own endpoint, which proxies to the
 * worker that holds the GitHub token; the browser never talks to GitHub
 * directly. "My submissions" renders as a status timeline.
 *
 * The whole section stays hidden until /api/quizify/pack-submit/config reports
 * enabled:true. The same rule shows the "Missing a topic? / Ask for a pack"
 * tile at the end of the hero pack picker (#1127), which jumps to this card in
 * request mode. Error codes (INVALID_FORMAT / RATE_LIMITED / GITHUB_ERROR /
 * SUBMIT_DISABLED) map to i18n keys with a fallback to the raw message.
 *
 * Self-contained IIFE on window.QuizifyPackSubmit — no coupling to admin.js.
 */
window.QuizifyPackSubmit = (function () {
    'use strict';

    var CONFIG_URL = '/api/quizify/pack-submit/config';
    var SUBMIT_URL = '/api/quizify/pack-submit';
    var REQUEST_URL = '/api/quizify/pack-submit/request';
    var SUBMISSIONS_URL = '/api/quizify/pack-submit/submissions';

    // Defaults; overwritten by the server's reported limits.
    var limits = {
        max_questions: 500,
        min_questions: 1,
        answers_per_question: 3,
        max_bytes: 1048576,
        max_theme_chars: 80,
        max_notes_chars: 500,
        max_author_chars: 40
    };

    // The pack that last passed validation — carried from Check to Submit.
    var validatedPack = null;

    // Set once the config endpoint reports enabled:true. Gates the wish tile
    // exactly like the card: no worker, no tile (#1127).
    var enabled = false;
    var WISH_TILE_CLASS = 'hero-wish-tile';

    function t(key, params) {
        if (window.QuizifyI18n && typeof window.QuizifyI18n.t === 'function') {
            return window.QuizifyI18n.t(key, params);
        }
        return key;
    }

    function el(id) { return document.getElementById(id); }

    /**
     * Validate a parsed pack object against the #179 schema.
     *
     * Returns { ok, fields, groups }:
     *   fields — flat [{label, ok, detail}] (kept for tests / back-compat).
     *   groups — [{ key, title, ok, pass, total, rows:[{label, ok, detail}] }]
     *            drives the grouped Stepper "Check" view: one "Pack structure"
     *            group and one "Per-question checks" group.
     */
    function validatePack(pack) {
        var fields = [];

        // structure group rows
        var structRows = [];
        function struct(label, ok, detail) {
            var row = { label: label, ok: ok, detail: detail || '' };
            structRows.push(row);
            fields.push(row);
        }
        // per-question group rows
        var qRows = [];
        function qcheck(label, ok, detail) {
            var row = { label: label, ok: ok, detail: detail || '' };
            qRows.push(row);
            fields.push(row);
        }

        function buildGroups() {
            function grp(key, titleKey, rows) {
                var pass = rows.filter(function (r) { return r.ok; }).length;
                return {
                    key: key,
                    title: t(titleKey),
                    ok: rows.length > 0 && pass === rows.length,
                    pass: pass,
                    total: rows.length,
                    rows: rows
                };
            }
            var groups = [grp('structure', 'packSubmit.group.structure', structRows)];
            if (qRows.length) {
                groups.push(grp('questions', 'packSubmit.group.questions', qRows));
            }
            return groups;
        }

        function result() {
            var allOk = fields.length > 0 && fields.every(function (f) { return f.ok; });
            return { ok: allOk, fields: fields, groups: buildGroups() };
        }

        if (typeof pack !== 'object' || pack === null || Array.isArray(pack)) {
            struct(t('packSubmit.field.object'), false, t('packSubmit.err.notObject'));
            return result();
        }

        struct(t('packSubmit.field.object'), true);

        var nameOk = typeof pack.name === 'string' && pack.name.trim().length > 0;
        struct(t('packSubmit.field.name'), nameOk);

        var langOk = typeof pack.language === 'string' && pack.language.trim().length > 0;
        struct(t('packSubmit.field.language'), langOk,
            langOk ? pack.language.trim() : '');

        var qs = pack.questions;
        var qsIsList = Array.isArray(qs) && qs.length > 0;
        if (!qsIsList) {
            struct(t('packSubmit.field.questions'), false, t('packSubmit.err.questionsEmpty'));
            return result();
        }
        var countOk = qs.length >= limits.min_questions && qs.length <= limits.max_questions;
        struct(t('packSubmit.field.questions'), countOk, String(qs.length));

        // ---- per-question checks (two aggregate rows: unique ids; answers shape)
        var uniqueOk = true;
        var shapeOk = true;
        var dupDetail = '';
        var shapeDetail = '';
        var seen = {};
        for (var i = 0; i < qs.length; i++) {
            var q = qs[i];
            var n = i + 1;
            if (typeof q !== 'object' || q === null) {
                shapeOk = false; if (!shapeDetail) { shapeDetail = 'Q' + n + ': ' + t('packSubmit.err.notObject'); }
                continue;
            }
            if (typeof q.id !== 'string' || !q.id.trim()) {
                uniqueOk = false; if (!dupDetail) { dupDetail = 'Q' + n + ': id'; }
            } else if (seen[q.id]) {
                uniqueOk = false; if (!dupDetail) { dupDetail = t('packSubmit.err.dupId', { id: q.id }); }
            } else { seen[q.id] = true; }
            if (typeof q.question !== 'string' || !q.question.trim()) {
                shapeOk = false; if (!shapeDetail) { shapeDetail = 'Q' + n + ': question'; }
            }
            var ans = q.answers;
            if (!Array.isArray(ans) || ans.length !== limits.answers_per_question) {
                shapeOk = false; if (!shapeDetail) { shapeDetail = 'Q' + n + ': answers'; }
                continue;
            }
            var correct = 0;
            for (var j = 0; j < ans.length; j++) {
                var a = ans[j];
                if (typeof a !== 'object' || a === null || typeof a.text !== 'string' || !a.text.trim()) {
                    shapeOk = false; if (!shapeDetail) { shapeDetail = 'Q' + n + ': answer text'; }
                }
                if (a && a.correct === true) { correct++; }
            }
            if (correct !== 1) {
                shapeOk = false; if (!shapeDetail) { shapeDetail = 'Q' + n + ': one correct'; }
            }
        }
        qcheck(t('packSubmit.field.uniqueIds'), uniqueOk, dupDetail);
        qcheck(t('packSubmit.field.answersShape', { n: limits.answers_per_question }),
            shapeOk, shapeDetail);

        return result();
    }

    /** Move the wizard to step 1/2/3 — updates rail state and pane visibility. */
    function goToStep(step) {
        var section = el('pack-submit-section');
        if (!section) { return; }
        section.querySelectorAll('.pack-step').forEach(function (s) {
            var n = parseInt(s.getAttribute('data-step'), 10);
            s.classList.remove('done', 'active', 'todo');
            if (n < step) { s.classList.add('done'); s.querySelector('.pack-step-n').textContent = '✓'; }
            else if (n === step) { s.classList.add('active'); s.querySelector('.pack-step-n').textContent = String(n); }
            else { s.classList.add('todo'); s.querySelector('.pack-step-n').textContent = String(n); }
        });
        section.querySelectorAll('.pack-step-bar').forEach(function (b) {
            var n = parseInt(b.getAttribute('data-bar'), 10);
            b.classList.toggle('fill', n < step);
        });
        section.querySelectorAll('.pack-step-pane').forEach(function (p) {
            var n = parseInt(p.getAttribute('data-pane'), 10);
            p.classList.toggle('hidden', n !== step);
        });
    }

    /** Render grouped ✓/✗ results into the Check pane. Returns res.ok. */
    function renderResult(parsed) {
        var resultEl = el('pack-submit-result');
        var continueBtn = el('pack-submit-continue-btn');
        if (!resultEl) { return false; }

        if (parsed === null) {
            resultEl.innerHTML = '<div class="pack-vgroup">' +
                '<div class="pack-vg-head bad"><span class="pack-vg-ic">✕</span>' +
                '<span>' + QuizifyUtils.escapeHtml(t('packSubmit.err.json')) + '</span></div></div>';
            if (continueBtn) { continueBtn.disabled = true; }
            return false;
        }

        var res = validatePack(parsed);
        var html = '';
        res.groups.forEach(function (g) {
            var cls = g.ok ? 'ok' : 'bad';
            var mark = g.ok ? '✓' : '✕';
            html += '<div class="pack-vgroup">' +
                '<div class="pack-vg-head ' + cls + '">' +
                '<span class="pack-vg-ic">' + mark + '</span>' +
                '<span class="pack-vg-title">' + QuizifyUtils.escapeHtml(g.title) + '</span>' +
                '<span class="pack-vg-count">' + g.pass + '/' + g.total + '</span></div>' +
                '<div class="pack-vg-body">';
            g.rows.forEach(function (r) {
                html += '<div class="pack-vrow ' + (r.ok ? 'ok' : 'bad') + '">' +
                    '<span class="pack-vrow-ic">' + (r.ok ? '✓' : '✕') + '</span>' +
                    '<span class="pack-vrow-f">' + QuizifyUtils.escapeHtml(r.label) + '</span>' +
                    (r.detail ? '<span class="pack-vrow-d">' + QuizifyUtils.escapeHtml(r.detail) + '</span>' : '') +
                    '</div>';
            });
            html += '</div></div>';
        });
        resultEl.innerHTML = html;
        if (continueBtn) { continueBtn.disabled = !res.ok; }
        validatedPack = res.ok ? parsed : null;
        return res.ok;
    }

    function parseInput() {
        var input = el('pack-submit-input');
        if (!input || !input.value.trim()) { return undefined; }
        try { return JSON.parse(input.value); } catch (_e) { return null; }
    }

    function setStatus(msg, kind) {
        var statusEl = el('pack-submit-status');
        if (!statusEl) { return; }
        statusEl.textContent = msg || '';
        statusEl.className = 'pack-submit-status' + (kind ? ' pack-submit-status--' + kind : '');
    }

    function errorText(payload, fallbackMsg) {
        var code = payload && payload.code;
        if (code) {
            var translated = t('errors.' + code);
            if (translated && translated !== 'errors.' + code) { return translated; }
        }
        return (payload && payload.message) || fallbackMsg || t('errors.UNKNOWN');
    }

    /** Step 1 → 2: parse + validate, then show the Check pane. */
    function doCheck() {
        var parsed = parseInput();
        renderResult(parsed === undefined ? null : parsed);
        goToStep(2);
    }

    // #1148: both POSTs are admin-token gated. As a header, not ?token= (#608).
    function postJson(url, payload) {
        var headers = { 'Content-Type': 'application/json' };
        var tok = QuizifyUtils.readAdminToken();
        if (tok) { headers['X-Quizify-Token'] = tok; }
        return fetch(url, {
            method: 'POST',
            headers: headers,
            body: JSON.stringify(payload)
        });
    }

    /** #1565: prefill the name field from a pasted pack's own "author", so
     *  what the field shows is what goes out. */
    function prefillAuthor(pack) {
        var input = el('pack-submit-author');
        if (!input) { return; }
        input.setAttribute('maxlength', String(limits.max_author_chars));
        // A name the host already typed wins over the JSON (Back → Continue).
        if (String(input.value || '').trim()) { return; }
        var current = pack && typeof pack.author === 'string' ? pack.author.trim() : '';
        input.value = current.slice(0, limits.max_author_chars);
    }

    /** #1565: the pack as it is sent. The name field is the one source of the
     *  credit: filled, it becomes "author" (whitespace collapsed, capped);
     *  empty, any "author" the pasted JSON carried is dropped. */
    function withAuthor(pack) {
        var out = {};
        Object.keys(pack).forEach(function (k) { out[k] = pack[k]; });
        var input = el('pack-submit-author');
        var name = input ? String(input.value || '').replace(/\s+/g, ' ').trim() : '';
        name = name.slice(0, limits.max_author_chars).trim();
        if (name) { out.author = name; } else { delete out.author; }
        return out;
    }

    async function doSubmit() {
        var parsed = validatedPack;
        if (!parsed) { goToStep(2); return; }
        parsed = withAuthor(parsed);

        var submitBtn = el('pack-submit-btn');
        if (submitBtn) { submitBtn.disabled = true; }
        setStatus(t('packSubmit.submitting'), 'pending');

        try {
            var resp = await postJson(SUBMIT_URL, { pack: parsed });
            var data = {};
            try { data = await resp.json(); } catch (_e) { /* ignore */ }
            if (!resp.ok || !data.ok) {
                setStatus(errorText(data, t('packSubmit.failed')), 'bad');
                if (submitBtn) { submitBtn.disabled = false; }
                return;
            }
            var link = data.issue_url
                ? ' (#' + (data.issue_number || '?') + ')'
                : '';
            setStatus(t('packSubmit.success') + link, 'ok');
            var input = el('pack-submit-input');
            if (input) { input.value = ''; }
            var authorInput = el('pack-submit-author');
            if (authorInput) { authorInput.value = ''; }
            validatedPack = null;
            loadSubmissions();
        } catch (err) {
            setStatus(errorText({ code: 'GITHUB_ERROR' }, String(err)), 'bad');
            if (submitBtn) { submitBtn.disabled = false; }
        }
    }

    /* ---------------- request mode (#579) ---------------- */

    /** Switch the card between "send a pack" and "ask for a pack". */
    function setMode(mode) {
        var submitPane = el('pack-submit-pane');
        var requestPane = el('pack-request-pane');
        var submitBtn = el('pack-mode-submit-btn');
        var requestBtn = el('pack-mode-request-btn');
        var isRequest = mode === 'request';
        if (submitPane) { submitPane.classList.toggle('hidden', isRequest); }
        if (requestPane) { requestPane.classList.toggle('hidden', !isRequest); }
        [[submitBtn, !isRequest], [requestBtn, isRequest]].forEach(function (pair) {
            if (!pair[0]) { return; }
            pair[0].classList.toggle('active', pair[1]);
            pair[0].setAttribute('aria-selected', pair[1] ? 'true' : 'false');
        });
    }

    /* ---------------- wish tile in the pack picker (#1127) ---------------- */

    /** Open the card in request mode from anywhere on the setup screen.
     *  The card lives in "Adjust settings" under Apply, so the hero first
     *  switches over — by pressing the real "Adjust settings…" link, so
     *  admin.js's own mode switch runs unchanged (the hero pack tiles proxy
     *  their chips the same way). */
    function openRequest() {
        var tweakBtn = el('setup-tweak-btn');
        var screen = el('setup-screen');
        if (tweakBtn && !(screen && screen.getAttribute('data-mode') === 'detail')) {
            tweakBtn.click();
        }
        setMode('request');
        var section = el('pack-submit-section');
        if (section && typeof section.scrollIntoView === 'function') {
            section.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
        var theme = el('pack-request-theme');
        if (theme && typeof theme.focus === 'function') {
            try { theme.focus({ preventScroll: true }); } catch (_e) { theme.focus(); }
        }
    }

    /** Append the dashed "Missing a topic? / Ask for a pack" tile to the hero
     *  pack grid. admin.js calls this at the end of every buildHeroPackChips()
     *  (the grid is rebuilt on each language switch), and init() calls it once
     *  the config arrives, because that answer usually lands after the first
     *  build. Idempotent, and a no-op while the feature is off. Both lines
     *  carry their data-i18n key so the page-wide sweep repaints them on a
     *  language switch, as #866 settled for the Mixed tile. */
    function appendWishTile(container) {
        if (!enabled || !container) { return null; }
        var existing = container.querySelector('.' + WISH_TILE_CLASS);
        if (existing) { return existing; }
        var tile = document.createElement('button');
        tile.type = 'button';
        tile.className = WISH_TILE_CLASS;
        tile.innerHTML = '<span class="hct-icon" aria-hidden="true">\uFF0B</span>' +
            '<span class="hct-name" data-i18n="packSubmit.wishTile.title"></span>' +
            '<span class="hct-count" data-i18n="packSubmit.wishTile.cta"></span>';
        // English until the bundle answers; the sweep repaints it after.
        [['.hct-name', 'packSubmit.wishTile.title', 'Missing a topic?'],
         ['.hct-count', 'packSubmit.wishTile.cta', 'Ask for a pack']].forEach(function (row) {
            var node = tile.querySelector(row[0]);
            if (!node) { return; }
            var text = t(row[1]);
            node.textContent = text === row[1] ? row[2] : text;
        });
        tile.addEventListener('click', openRequest);
        container.appendChild(tile);
        return tile;
    }

    function setRequestStatus(msg, kind) {
        var statusEl = el('pack-request-status');
        if (!statusEl) { return; }
        statusEl.textContent = msg || '';
        statusEl.className = 'pack-submit-status' + (kind ? ' pack-submit-status--' + kind : '');
    }

    /** The send button stays disabled until there is a theme to send. */
    function syncRequestButton() {
        var theme = el('pack-request-theme');
        var btn = el('pack-request-btn');
        if (!btn) { return; }
        btn.disabled = !(theme && theme.value.trim());
    }

    async function doRequest() {
        var themeEl = el('pack-request-theme');
        var langEl = el('pack-request-language');
        var notesEl = el('pack-request-notes');
        var btn = el('pack-request-btn');
        var theme = themeEl ? themeEl.value.trim() : '';
        if (!theme) { syncRequestButton(); return; }

        // Client-side cap check mirrors the server so an over-long field fails
        // here with a readable message instead of coming back as a 400.
        if (theme.length > limits.max_theme_chars) {
            setRequestStatus(t('packSubmit.request.tooLong'), 'bad');
            return;
        }
        var notes = notesEl ? notesEl.value.trim() : '';
        if (notes.length > limits.max_notes_chars) {
            setRequestStatus(t('packSubmit.request.tooLong'), 'bad');
            return;
        }

        if (btn) { btn.disabled = true; }
        setRequestStatus(t('packSubmit.request.sending'), 'pending');
        try {
            var resp = await postJson(REQUEST_URL, {
                request: {
                    theme: theme,
                    language: (langEl && langEl.value) || 'de',
                    notes: notes
                }
            });
            var data = {};
            try { data = await resp.json(); } catch (_e) { /* ignore */ }
            if (!resp.ok || !data.ok) {
                setRequestStatus(errorText(data, t('packSubmit.request.failed')), 'bad');
                if (btn) { btn.disabled = false; }
                return;
            }
            var link = data.issue_url ? ' (#' + (data.issue_number || '?') + ')' : '';
            setRequestStatus(t('packSubmit.request.success') + link, 'ok');
            if (themeEl) { themeEl.value = ''; }
            if (notesEl) { notesEl.value = ''; }
            syncRequestButton();
            loadSubmissions();
        } catch (err) {
            setRequestStatus(errorText({ code: 'GITHUB_ERROR' }, String(err)), 'bad');
            if (btn) { btn.disabled = false; }
        }
    }

    function statusLabel(status) {
        var key = 'packSubmit.status.' + (status || 'pending');
        var translated = t(key);
        return translated === key ? (status || 'pending') : translated;
    }

    // Maps a submission status to the timeline node class + status mark.
    function statusMeta(status) {
        if (status === 'accepted') { return { cls: 'a', mark: '✓' }; }
        if (status === 'declined') { return { cls: 'd', mark: '✕' }; }
        return { cls: 'p', mark: '●' };
    }

    async function loadSubmissions() {
        var listEl = el('pack-submit-list');
        var card = el('pack-submit-list-card');
        if (!listEl) { return; }
        try {
            // #356: submissions list is admin-token gated. #608: as a header,
            // not ?token= — the query string ends up in aiohttp's access log
            // and in any reverse proxy in front of HA.
            var _tok = QuizifyUtils.readAdminToken();
            var _init = _tok ? { headers: { 'X-Quizify-Token': _tok } } : {};
            var resp = await fetch(SUBMISSIONS_URL, _init);
            if (!resp.ok) { throw new Error('HTTP ' + resp.status); }
            var data = await resp.json();
            if (!data || !Array.isArray(data.submissions)) { throw new Error('bad body'); }
            var subs = data.submissions;
            if (!subs.length) {
                listEl.innerHTML = '';
                if (card) { card.classList.add('hidden'); }
                return;
            }
            var html = '';
            subs.slice(0, 10).forEach(function (s) {
                var meta = statusMeta(s.status);
                var name = QuizifyUtils.escapeHtml(s.name || '?');
                var title = s.issue_url
                    ? '<a href="' + QuizifyUtils.escapeHtml(s.issue_url) + '" target="_blank" rel="noopener">' + name + '</a>'
                    : name;
                // Records written before #579 carry no `kind` at all — a missing
                // kind is a submission, never an unknown.
                var kindChip = s.kind === 'request'
                    ? '<span class="pack-tli-kind">' + QuizifyUtils.escapeHtml(t('packSubmit.kind.request')) + '</span>'
                    : '';
                var sub = '';
                if (s.issue_number) { sub += '#' + QuizifyUtils.escapeHtml(s.issue_number); }
                html += '<div class="pack-tli ' + meta.cls + '">' +
                    '<div class="pack-tli-node"></div>' +
                    '<div class="pack-tli-t">' + kindChip + title + '</div>' +
                    (sub ? '<div class="pack-tli-m">' + sub + '</div>' : '') +
                    '<div class="pack-tli-stat">' + meta.mark + ' ' + QuizifyUtils.escapeHtml(statusLabel(s.status)) + '</div>' +
                    '</div>';
            });
            listEl.innerHTML = html;
            if (card) { card.classList.remove('hidden'); }
        } catch (_e) {
            // #1182 L7: a failed list (or a 401 without a token) used to hide
            // the card, which reads as "you never submitted anything". It is
            // the host's data, so the failure is shown with a retry.
            listEl.innerHTML = '<div class="pack-submit-list-error" role="alert">' +
                '<span>' + QuizifyUtils.escapeHtml(t('states.submissionsError')) + '</span> ' +
                '<button type="button" class="btn btn-secondary" id="pack-submit-list-retry">' +
                QuizifyUtils.escapeHtml(t('common.retry')) + '</button></div>';
            var again = el('pack-submit-list-retry');
            if (again) { again.addEventListener('click', loadSubmissions, { once: true }); }
            if (card) { card.classList.remove('hidden'); }
        }
    }

    // #1182 L7: the config endpoint could not be reached. Distinct from
    // `enabled: false` (which keeps the section hidden, as it should): the
    // host sees the section with one line and a retry.
    function showUnavailable(section) {
        var box = el('pack-submit-unavailable');
        if (!box) { return; }
        section.classList.remove('hidden');
        section.classList.add('is-unavailable');
        box.classList.remove('hidden');
        if (window.QuizifyI18n && window.QuizifyI18n.initPageTranslations) {
            window.QuizifyI18n.initPageTranslations(box);
        }
        var again = el('pack-submit-unavailable-retry');
        if (again) {
            again.addEventListener('click', function () {
                box.classList.add('hidden');
                section.classList.remove('is-unavailable');
                section.classList.add('hidden');
                init();
            }, { once: true });
        }
    }

    async function init() {
        var section = el('pack-submit-section');
        if (!section) { return; }
        try {
            var resp = await fetch(CONFIG_URL);
            if (!resp.ok) { showUnavailable(section); return; }
            var cfg = await resp.json();
            if (!cfg || !cfg.enabled) { return; }  // stays hidden — feature off
            if (cfg.limits) { limits = Object.assign(limits, cfg.limits); }
        } catch (_e) {
            showUnavailable(section);  // can't reach config ≠ feature off (#1182)
            return;
        }

        enabled = true;
        section.classList.remove('hidden');
        appendWishTile(el('hero-pack-chips'));
        if (window.QuizifyI18n && window.QuizifyI18n.initPageTranslations) {
            window.QuizifyI18n.initPageTranslations(section);
        }

        goToStep(1);

        var input = el('pack-submit-input');
        var checkBtn = el('pack-submit-check-btn');
        if (input) {
            input.addEventListener('input', function () {
                if (checkBtn) { checkBtn.disabled = !input.value.trim(); }
                // editing invalidates a prior pass; status clears on re-check
                validatedPack = null;
            });
        }
        if (checkBtn) { checkBtn.addEventListener('click', doCheck); }

        var continueBtn = el('pack-submit-continue-btn');
        if (continueBtn) {
            continueBtn.addEventListener('click', function () {
                setStatus('');
                prefillAuthor(validatedPack);
                goToStep(3);
            });
        }

        var submitBtn = el('pack-submit-btn');
        if (submitBtn) { submitBtn.addEventListener('click', doSubmit); }

        var backBtn = el('pack-submit-back-btn');
        if (backBtn) { backBtn.addEventListener('click', function () { goToStep(1); }); }
        var back2Btn = el('pack-submit-back2-btn');
        if (back2Btn) { back2Btn.addEventListener('click', function () { setStatus(''); goToStep(1); }); }

        // ---- request mode (#579)
        var modeSubmitBtn = el('pack-mode-submit-btn');
        var modeRequestBtn = el('pack-mode-request-btn');
        if (modeSubmitBtn) {
            modeSubmitBtn.addEventListener('click', function () { setMode('submit'); });
        }
        if (modeRequestBtn) {
            modeRequestBtn.addEventListener('click', function () { setMode('request'); });
        }
        setMode('submit');

        var themeEl = el('pack-request-theme');
        if (themeEl) {
            themeEl.addEventListener('input', function () {
                setRequestStatus('');
                syncRequestButton();
            });
        }
        var langEl = el('pack-request-language');
        // Preselect the language the admin UI is already running in — a German
        // host asking for a pack almost never wants an English one.
        if (langEl && window.QuizifyI18n && typeof window.QuizifyI18n.getLanguage === 'function') {
            var cur = window.QuizifyI18n.getLanguage();
            if (cur && langEl.querySelector('option[value="' + cur + '"]')) {
                langEl.value = cur;
            }
        }
        var requestBtn = el('pack-request-btn');
        if (requestBtn) { requestBtn.addEventListener('click', doRequest); }
        syncRequestButton();

        loadSubmissions();
    }

    return {
        init: init,
        appendWishTile: appendWishTile,  // called by admin.js buildHeroPackChips
        openRequest: openRequest,
        validatePack: validatePack,      // exported for tests
        withAuthor: withAuthor,          // exported for tests (#1565)
        prefillAuthor: prefillAuthor,    // exported for tests (#1565)
        setMode: setMode                 // exported for tests
    };
})();

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { window.QuizifyPackSubmit.init(); });
} else {
    window.QuizifyPackSubmit.init();
}
