/**
 * Quizify — admin panel: "New in this update" pack-news banner (#649, #968).
 *
 * First panel split out of admin.js (#1344). It was already the one block that
 * lived outside the admin IIFE and shared no state with it; the core calls it
 * through the QuizifyAdminPackNews namespace only:
 *   show(getLanguage)   fetch the news and build the banner (once, on load)
 *   renderNames(lang)   refilter the names line when the game language changes
 * Loaded ahead of admin.js (see ADMIN_MODULES in scripts/build_bundle.py).
 */
(function () {
    'use strict';

    // The rendered update banner, its names line and the full pack list from the
    // server (#968). Module-local: admin.js reaches it only through the
    // QuizifyAdminPackNews namespace.
    var _packNews;

    /**
     * The new packs a host running the game in `lang` can actually pick (#968).
     *
     * The news endpoint reports every shipped pack of every language, and several
     * seasonal packs share a display name across languages (`halloween-de`,
     * `halloween-en`, `halloween-es` are all "Halloween"). Listing them all named
     * Halloween three times and showed an English host packs the category list
     * below hides from them. A pack without a language tag is kept — hiding it
     * would hide news with no way to see it — and names are deduplicated as a
     * second line of defence.
     */
    function forLanguage(packs, lang) {
        var want = String(lang || '').toLowerCase();
        var seen = Object.create(null);
        var out = [];
        (packs || []).forEach(function (p) {
            if (!p) return;
            var packLang = String(p.language || '').toLowerCase();
            if (packLang && want && packLang !== want) return;
            var key = String(p.name == null ? '' : p.name).toLowerCase();
            if (seen[key]) return;
            seen[key] = true;
            out.push(p);
        });
        return out;
    }

    /**
     * Fill the banner's names line for `lang`, and hide the banner while that
     * language has no new pack (#968). No-op before the banner exists.
     */
    function renderNames(lang) {
        if (!_packNews) return;
        var shown = forLanguage(_packNews.packs, lang);
        // #1185 P7: each name is a chip that picks the pack and scrolls to its
        // tile — the banner used to send the host off to look for it.
        _packNews.namesEl.innerHTML = shown.map(function (p) {
            return '<button type="button" class="pack-news-chip" data-slug="' + window.QuizifyUtils.escapeHtml(p.slug) + '">' +
                window.QuizifyUtils.escapeHtml(p.name) + ' · ' + window.QuizifyUtils.escapeHtml(p.question_count) + ' ›</button>';
        }).join('');
        // #1185 P8: the host's own packs, once each.
        var tt = function (key, params) { return window.t ? window.t(key, params) : key; };
        var yours = _packNews.yours || [];
        if (_packNews.yoursEl) _packNews.yoursEl.innerHTML = yours.map(function (y) {
            var key = y.state === 'arrived' ? 'admin.packNewsYoursArrived' : 'admin.packNewsYoursAccepted';
            return '<div class="pack-news-yours">' + window.QuizifyUtils.escapeHtml(tt(key, { name: y.name })) + '</div>';
        }).join('');
        _packNews.banner.style.display = (shown.length || yours.length) ? 'flex' : 'none';
    }

    // #1185 P7: a pack-news chip selects its pack the way a tap on the tile
    // does (the tile proxies to the hidden category chip), then shows the tile.
    function selectPack(slug) {
        if (!slug) return;
        var sel = '[data-value="' + String(slug).replace(/["\\]/g, '') + '"]';
        var tile = document.querySelector('.hero-cat-tile' + sel);
        var chip = document.querySelector('#category-chips .chip' + sel);
        var target = tile || chip;
        if (!target) return;
        if (!target.classList.contains('active')) target.click();
        if (tile && tile.scrollIntoView) tile.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }

    /**
     * Show a banner listing packs that arrived with the update the host just
     * installed (#649).
     *
     * Packs ship inside the integration, so by the time this runs the new packs
     * are already on disk and playable — the banner is an announcement, not a
     * task. Nothing is fetched from GitHub and the host is never asked to copy
     * files by hand.
     *
     * Runs once on page load; silently does nothing if the request fails.
     * `getLanguage` returns the game language the host is setting up; only that
     * language's packs are named (#968), and a language switch re-renders the
     * list through `renderNames`.
     */
    async function show(getLanguage) {
        try {
            // Wait for the language bundle before rendering (#648). This banner is
            // built as one shot of markup and is not re-rendered on its own, so
            // without the await it races the i18n fetch and whichever finishes
            // first decides whether the host reads a sentence or a translation
            // key. init() returns the in-flight promise when the page has already
            // started loading a language, so this does not kick off a second load.
            if (window.QuizifyI18n) {
                try { await window.QuizifyI18n.init(); } catch (_e) { /* fall through untranslated */ }
            }

            // #1185 P8: with the admin token the answer also names the host's own
            // submitted packs ("accepted", "it is in now").
            const newsHeaders = {};
            const newsTok = window.QuizifyUtils && window.QuizifyUtils.readAdminToken
                ? window.QuizifyUtils.readAdminToken()
                : null;
            if (newsTok) newsHeaders['X-Quizify-Token'] = newsTok;
            const resp = await fetch('/api/quizify/packs/news', { headers: newsHeaders });
            if (!resp.ok) return;
            const data = await resp.json();
            const packs = (data && data.new_packs) || [];
            const yours = (data && Array.isArray(data.your_packs)) ? data.your_packs : [];
            if (packs.length === 0 && yours.length === 0) return;

            // This panel lives outside the admin core IIFE, so the core's `_t`
            // is out of scope here — use the global window.t (i18n). Pack
            // metadata is escaped through window.QuizifyUtils.escapeHtml, the one
            // escape in the codebase (#982), before it touches innerHTML
            // (defends against a malicious pack name → stored XSS).
            const tt = (key, params) => (window.t ? window.t(key, params) : key);

            // Build banner
            const banner = document.createElement('div');
            banner.id = 'pack-news-banner';
            // Soft Parlor: white surface + coral left-accent + warm ink text on cream-ground page
            banner.style.cssText = [
                'background:var(--color-bg-surface)',
                'border:1px solid var(--color-border-light)',
                'border-left:3px solid var(--color-accent-primary)',
                'border-radius:var(--radius-md)',
                'padding:12px 16px',
                'margin:12px 0',
                'display:flex',
                'align-items:flex-start',
                'gap:10px',
                'font-size:var(--fs-2)',
                'color:var(--color-text-primary)',
                'box-shadow:var(--elevation-1)',
                'position:relative',
            ].join(';');

            // data-i18n on the two static strings so a language switch re-runs
            // initPageTranslations over them like every other element on the page.
            banner.innerHTML =
                '<span style="font-size:var(--fs-4);flex-shrink:0">🎁</span>' +
                '<div style="flex:1">' +
                    '<strong data-i18n="admin.packNewsTitle" style="color:var(--coral-ink);font-family:\'DM Sans\',sans-serif;font-weight:700">' + window.QuizifyUtils.escapeHtml(tt('admin.packNewsTitle')) + '</strong>' +
                    '<div class="pack-news-names"></div>' +
                    '<div class="pack-news-yours-list"></div>' +
                '</div>' +
                '<button type="button" id="pack-news-dismiss" ' +
                    'style="background:none;border:none;color:var(--color-text-muted);cursor:pointer;font-size:var(--fs-3);padding:0;flex-shrink:0" ' +
                    'data-i18n-title="common.close" title="' + window.QuizifyUtils.escapeHtml(tt('common.close')) + '">✕</button>';

            // Dismissing is persisted server-side: the packs stay announced across
            // reloads until the host actually acknowledges them, and stay gone
            // afterwards. The banner is removed either way — a failed POST should
            // not leave the host clicking a ✕ that does nothing.
            const dismiss = banner.querySelector('#pack-news-dismiss');
            if (dismiss) {
                dismiss.addEventListener('click', function () {
                    banner.remove();
                    _packNews = undefined;
                    const headers = {};
                    const tok = window.QuizifyUtils && window.QuizifyUtils.readAdminToken
                        ? window.QuizifyUtils.readAdminToken()
                        : null;
                    if (tok) headers['X-Quizify-Token'] = tok;
                    headers['Content-Type'] = 'application/json';
                    fetch('/api/quizify/packs/news/dismiss', {
                        method: 'POST',
                        headers: headers,
                        body: JSON.stringify({ your_packs: yours }),
                    })
                        .catch(function (e) { console.warn('[quizify] pack news dismiss failed:', e); });
                });
            }

            // Insert at top of setup screen, before first section
            const setupScreen = document.getElementById('setup-screen');
            if (setupScreen) {
                setupScreen.insertBefore(banner, setupScreen.firstChild);
            }

            _packNews = {
                banner: banner,
                namesEl: banner.querySelector('.pack-news-names'),
                yoursEl: banner.querySelector('.pack-news-yours-list'),
                packs: packs,
                yours: yours,
            };
            _packNews.namesEl.addEventListener('click', function (ev) {
                var chip = ev.target && ev.target.closest ? ev.target.closest('.pack-news-chip') : null;
                if (chip) selectPack(chip.getAttribute('data-slug'));
            });
            renderNames(typeof getLanguage === 'function' ? getLanguage() : '');
        } catch (e) {
            // Offline or HA not ready — log so a real error (e.g. a future
            // refactor reintroducing an out-of-scope reference) is visible
            // instead of being silently swallowed.
            console.warn('[quizify] showPackNews failed:', e);
        }
    }

    window.QuizifyAdminPackNews = {
        show: show,
        renderNames: renderNames,
        forLanguage: forLanguage,
        selectPack: selectPack,
    };
})();
