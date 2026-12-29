/**
 * Quizify — Admin panel: game setup (#1344). Hero pack picker, presets,
 * setup chips, lobby roster, the join modal and the start-game payload.
 */

(function () {
    'use strict';

    // Wired by admin.js through bind(): the core owns this and hands it over.
    // Wired by admin.js through bind(): the core owns this and hands it over.
    // One context object, checked once in bind(); until then every read of a
    // collaborator throws a clear error instead of a TypeError deep inside.
    var REQUIRED = [
        'els', '_t', '_adminFetch', '_applyLanguage',
        'openConfirmModal', 'closeConfirmModal', 'showErrorToast',
        '_pushDifficulty', '_sendLobbyPush', 'on', 'kickWithUndo',
        'pendingKickName', 'dropPendingKick', 'flushPendingKick',
        'house', 'send', 'redirectToPlayer'
    ];
    var _c = new Proxy({}, {
        get: function (target, prop) { throw _notBound(String(prop)); },
        set: function (target, prop) { throw _notBound(String(prop)); }
    });
    var _bound = false;
    function _notBound(what) {
        return new Error('QuizifyAdminSetup: bind(ctx) has not run yet (read "' + what + '")');
    }
    function _guarded(fn) {
        return function () {
            if (!_bound) throw new Error('QuizifyAdminSetup: ' + (fn.name || 'function') + '() called before bind(ctx)');
            return fn.apply(this, arguments);
        };
    }



    // Settings (from chips)
    let selectedCategory = 'mixed';
    let selectedCategories = [];
    let selectedDifficulty = 'medium';
    let selectedRounds = 10;
    let selectedTimer = 30;  // seconds per question (5-300; chips 20 / 30 / 45 / 180 or Custom, #506, #1328)
    // Auto Lightning Round toggle (#285), default ON. The surprise fast round
    // fires once at a random mid-game round; the host opts out via the setup
    // toggle. Read live from the checkbox at start_game time.
    let selectedLightning = true;
    let selectedHotSeat = true;
    // Power-ups (#340) and the final-round wager (#656), reachable by the host
    // since #742. Same shape as the two above: default ON, read live from the
    // checkbox at start_game time.
    let selectedPowerups = true;
    let selectedWager = true;
    // Auto-advance after the reveal (#1249), in seconds; 0 = Off (default,
    // the reveal waits for Next). _autoAdvanceChoice is the chip the host
    // last picked, so switching the toggle off and on keeps it (60 s first).
    let selectedAutoAdvance = 0;
    var _autoAdvanceChoice = 60;
    let playerCount = 0;

    // ---- Chip selectors ----
    function setupChips(container, onSelect) {
        if (!container) return;
        container.addEventListener('click', function (e) {
            var chip = e.target.closest('.chip');
            if (!chip) return;
            container.querySelectorAll('.chip').forEach(function (c) { c.classList.remove('active'); });
            chip.classList.add('active');
            onSelect(chip.dataset.value);
        });
    }

    function setupCategoryChips(container) {
        if (!container) return;
        container.addEventListener('click', function (e) {
            var chip = e.target.closest('.chip');
            if (!chip) return;
            var val = chip.dataset.value;

            if (val === 'mixed') {
                container.querySelectorAll('.chip').forEach(function (c) { c.classList.remove('active'); });
                chip.classList.add('active');
                selectedCategory = 'mixed';
                selectedCategories = [];
            } else {
                var mixedChip = container.querySelector('.chip[data-value="mixed"]');
                if (mixedChip) mixedChip.classList.remove('active');
                chip.classList.toggle('active');
                _settleChip(chip);
                selectedCategories = Array.from(container.querySelectorAll('.chip.active'))
                    .map(function (c) { return c.dataset.value; });
                if (selectedCategories.length === 0) {
                    if (mixedChip) mixedChip.classList.add('active');
                    selectedCategory = 'mixed';
                } else if (selectedCategories.length === 1) {
                    selectedCategory = selectedCategories[0];
                } else {
                    selectedCategory = 'multi';
                }
            }
            updateCategorySummary();
        });
    }

    // ---- Hero pack picker (variant C) ----
    // The hero chips are a thin proxy over #category-chips, which stays the
    // single source of truth for selection + the start payload. Building from
    // it means we never hand-maintain a second pack list. The featured pack
    // (World Cup / Weltmeisterschaft) is excluded — it has the spotlight card.
    // #335: exclusion is now theme-driven (data-theme="worldcup") instead of a
    // hardcoded slug list, so a World Cup pack in any language (incl. a future
    // Spanish one) is correctly surfaced via the hero feature card, not the
    // grid. Languages without a World Cup pack (e.g. es today) simply have
    // nothing to exclude and the hero feature card hides itself.
    var _FEATURED_PACK_THEME = 'worldcup';

    // #1415: the hero card follows /api/quizify/featured-pack for the active
    // language: the in-season pack (Christmas 1-26 Dec, New Year's Eve 27 Dec -
    // 6 Jan, ...) when one exists, otherwise the endpoint's regular pick, which
    // never lands on a pack whose season window is closed. `_heroPick` holds
    // the answer per language ({value, label}; label is '' outside a season);
    // until it arrives the card stays hidden rather than recommending a pack
    // that may be out of season. `_seasonLabels` maps every pack that is in
    // season today to its badge label, for the tiles under the hero.
    var _heroPick = {};
    var _seasonLabels = {};

    function _heroPackSlug() {
        var pick = _heroPick[_c.selectedLanguage];
        return (pick && pick.value) || '';
    }

    function _heroSeasonLabel(slug) {
        return _seasonLabels[slug] || '';
    }

    // The pack the hero card stands for: kept off the tile grid so it is not
    // listed twice. Before the answer arrives that is the World Cup pack, as
    // it always was.
    function _isHeroPack(chip) {
        var slug = _heroPackSlug();
        if (slug) return chip.dataset.value === slug;
        return chip.dataset.theme === _FEATURED_PACK_THEME;
    }

    // SVG line icons + accent tints now live in the shared module
    // (www/js/icons.js, loaded before admin.js) so both admin and player
    // JS reuse one glyph set (issue #212). These thin aliases keep the
    // existing call-sites unchanged.
    var _CATEGORY_TINT = window.QuizifyIcons.CATEGORY_TINT;

    function _categoryIconSvg(theme) {
        return window.QuizifyIcons.icon(theme);
    }

    // #1435: a pack names its own glyph (data-icon-key, from the pack JSON's
    // `icon`) when it shares a theme with others; otherwise the theme's icon.
    function _packIconKey(chip) {
        var key = chip && chip.dataset.iconKey;
        if (key && window.QuizifyIcons.has(key)) return key;
        return (chip && chip.dataset.theme) || 'mixed';
    }

    // Hero category grid: color-tinted SVG tiles (Direction A "Categories-
    // forward"). Built from #category-chips so it stays the single source of
    // truth for selection + the start payload. The featured pack (World Cup /
    // Weltmeisterschaft) is excluded — it has the spotlight card above.
    // #335 (AC2): count the grid-selectable packs (excludes Mixed + the
    // World-Cup hero pack) for the active language. When there is exactly one,
    // "Mixed" is degenerate (it equals that single pack) so we hide the Mixed
    // tile and auto-select the lone pack instead.
    function _gridPackChipsForLang() {
        if (!_c.els.categoryChips) return [];
        var out = [];
        _c.els.categoryChips.querySelectorAll('.chip[data-lang]').forEach(function (c) {
            if (_isHeroPack(c)) return;
            if (c.dataset.lang === _c.selectedLanguage) out.push(c);
        });
        return out;
    }

    // #866: copy a `data-i18n` key from the chip a hero tile was built from
    // onto the tile itself, so the page-wide language sweep owns the tile's
    // text from then on. Silent when the source has no key — a pack name is
    // data, not a bundle string, and must not be handed one.
    function _carryI18nKey(source, target) {
        if (!source || !target) return;
        var key = source.getAttribute('data-i18n');
        if (key) target.setAttribute('data-i18n', key);
    }

    // #1562: a host pack the server could not load used to vanish with only a
    // log line. The server ships the skipped files (host folder only) as JSON
    // in #broken-packs-data; each becomes a dashed tile at the end of the grid,
    // just before "Ask for a pack". It is never selectable (no data-value, no
    // proxy chip) and shows in every language, because a broken file often
    // has no readable `language`. Tapping it opens it across both columns
    // with the full reason, the fix and the folder.
    var _BROKEN_REASON_KEYS = {
        invalid_json: 'brokenPack.reason.invalidJson',
        unreadable: 'brokenPack.reason.unreadable',
        too_large: 'brokenPack.reason.tooLarge',
        not_object: 'brokenPack.reason.notObject',
        no_questions: 'brokenPack.reason.noQuestions',
        no_name: 'brokenPack.reason.noName',
        no_valid_questions: 'brokenPack.reason.noValidQuestions'
    };
    var _BROKEN_ICON_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true">' +
        '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/>' +
        '<path d="M14 3v5h5"/><path d="M12 11v4"/>' +
        '<circle class="d" cx="12" cy="17.6" r="1"/></svg>';

    function _brokenPacks() {
        var node = document.getElementById('broken-packs-data');
        if (!node) return [];
        try {
            var list = JSON.parse(node.textContent || '[]');
            return Array.isArray(list) ? list : [];
        } catch (_e) {
            return [];
        }
    }

    // Write a bundle string onto a node and leave its key (and params) on it,
    // so the page-wide sweep repaints it on a language switch (#866).
    function _setI18nText(node, key, params) {
        node.setAttribute('data-i18n', key);
        if (params) node.setAttribute('data-i18n-params', JSON.stringify(params));
        else node.removeAttribute('data-i18n-params');
        var text = _c._t(key, params || undefined);
        node.textContent = text === key ? '' : text;
    }

    function _brokenPackReason(entry) {
        var key = _BROKEN_REASON_KEYS[entry.code];
        if (!key) return { key: 'brokenPack.tile', params: null };
        var params = entry.params && typeof entry.params === 'object' ? entry.params : null;
        if (entry.code === 'invalid_json' && !(params && params.line)) {
            return { key: 'brokenPack.reason.unreadable', params: null };
        }
        return { key: key, params: params };
    }

    function _setBrokenTileOpen(tile, entry, open) {
        tile.classList.toggle('open', open);
        tile.setAttribute('aria-expanded', open ? 'true' : 'false');
        var why = tile.querySelector('.hct-why');
        var full = tile.querySelector('.hct-full');
        if (open) {
            var reason = _brokenPackReason(entry);
            _setI18nText(why, reason.key, reason.params);
        } else {
            _setI18nText(why, 'brokenPack.tile', null);
        }
        if (full) {
            if (open) full.removeAttribute('hidden');
            else full.setAttribute('hidden', '');
        }
    }

    function _brokenPackTile(entry) {
        var tile = document.createElement('button');
        tile.type = 'button';
        tile.className = 'hero-cat-tile hero-broken-tile';
        tile.setAttribute('aria-disabled', 'true');
        tile.setAttribute('aria-expanded', 'false');
        tile.dataset.brokenFile = String(entry.file || '');
        var folder = String(entry.folder || '');
        if (folder && folder.charAt(folder.length - 1) !== '/') folder += '/';
        tile.innerHTML = '<span class="hct-icon">' + _BROKEN_ICON_SVG + '</span>' +
            '<span class="hct-name"></span>' +
            '<span class="hct-why"></span>' +
            '<span class="hct-full" hidden>' +
            (entry.code === 'invalid_json'
                ? '<span class="hct-hint" data-i18n="brokenPack.jsonHint"></span> '
                : '') +
            '<span class="hct-fix" data-i18n="brokenPack.fix"></span>' +
            '<span class="hct-folder"></span>' +
            '</span>';
        tile.querySelector('.hct-name').textContent = String(entry.file || '');
        tile.querySelector('.hct-folder').textContent = folder;
        var hint = tile.querySelector('.hct-hint');
        if (hint) _setI18nText(hint, 'brokenPack.jsonHint', null);
        _setI18nText(tile.querySelector('.hct-fix'), 'brokenPack.fix', null);
        _setBrokenTileOpen(tile, entry, false);
        tile.addEventListener('click', function () {
            _setBrokenTileOpen(tile, entry, tile.getAttribute('aria-expanded') !== 'true');
        });
        return tile;
    }

    function appendBrokenPackTiles(container) {
        if (!container) return;
        _brokenPacks().forEach(function (entry) {
            if (!entry || !entry.file) return;
            container.appendChild(_brokenPackTile(entry));
        });
    }

    // #1565: the credit line under a pack's question count, "by <name>". The
    // key and the name ride on the node so a language sweep repaints the
    // "by" without help (#866); the name itself is data and never translated.
    // Only pack chips get it: a broken tile (#1562) is built from the file
    // entry, shows the reason instead, and never carries an author.
    function _appendAuthorSpan(parent, author, className) {
        var line = document.createElement('span');
        line.className = className;
        line.setAttribute('data-i18n', 'admin.packAuthor');
        line.setAttribute('data-i18n-params', JSON.stringify({ author: author }));
        var text = _c._t('admin.packAuthor', { author: author });
        line.textContent = text === 'admin.packAuthor' ? author : text;
        parent.appendChild(line);
        return line;
    }

    function _addAuthorLine(chip, tile) {
        var author = chip && chip.dataset.author;
        if (!author) return;
        var line = _appendAuthorSpan(tile, author, 'hct-author');
        // The tile cuts a long name with "…"; the full one is a hover away.
        line.title = author;
    }

    function buildHeroPackChips() {
        if (!_c.els.heroPackChips || !_c.els.categoryChips) return;
        _c.els.heroPackChips.innerHTML = '';
        var singlePack = _gridPackChipsForLang().length === 1;
        // #1415: in-season packs lead the grid (stable: the rest keep their order).
        var seasonTiles = [];
        var otherTiles = [];
        _c.els.categoryChips.querySelectorAll('.chip').forEach(function (cat) {
            var value = cat.dataset.value;
            // The hero pack lives on the hero feature card, not the grid.
            if (_isHeroPack(cat)) return;
            // AC2: with only one pack for this language, the "Mixed" tile is
            // redundant — skip it (the lone pack auto-selects below).
            if (value === 'mixed' && singlePack) return;
            // Language filter: Mixed (no data-lang) plus the active language.
            var lang = cat.dataset.lang;
            if (lang && lang !== _c.selectedLanguage) return;

            var nameEl = cat.querySelector('.pack-card-name');
            var name = nameEl ? nameEl.textContent : value;
            var countEl = cat.querySelector('.pack-card-count');
            var count = countEl ? countEl.textContent : '';
            var theme = _packIconKey(cat);

            var tile = document.createElement('button');
            tile.type = 'button';
            tile.className = 'hero-cat-tile hpt-' + (_CATEGORY_TINT[theme] || 'mix') +
                (cat.classList.contains('active') ? ' active' : '');
            tile.dataset.value = value;
            tile.innerHTML = '<span class="hct-icon">' + _categoryIconSvg(theme) + '</span>' +
                '<span class="hct-name"></span>' +
                '<span class="hct-count"></span>';
            var tileName = tile.querySelector('.hct-name');
            var tileCount = tile.querySelector('.hct-count');
            tileName.textContent = name;
            tileCount.textContent = count;
            // #866: every other tile on this grid carries a pack's own name,
            // which arrives already native to the pack's language and is
            // replaced wholesale when the grid is rebuilt for a new language.
            // The Mixed tile is the only one whose two lines come from the UI
            // bundle, and this function runs BEFORE `setLanguage()` resolves —
            // so the text copied out of the source chip is still the language
            // the host just left, and the sweep that follows skips a node with
            // no key on it. Carrying the source chip's `data-i18n` across is
            // the same answer #776, #809 and #851 gave: the element says which
            // string it is, and `initPageTranslations` repaints it like every
            // other label on the page.
            _carryI18nKey(nameEl, tileName);
            _carryI18nKey(countEl, tileCount);
            _addAuthorLine(cat, tile);
            var seasonLabel = _heroSeasonLabel(value);
            if (seasonLabel) _applySeasonalBadge(tile, seasonLabel);
            tile.addEventListener('click', function () {
                // Proxy to the real category chip so all existing selection
                // logic (mixed/single/multi + summary) runs unchanged.
                var target = _c.els.categoryChips.querySelector('.chip[data-value="' + value + '"]');
                if (target) target.click();
                _settleChip(tile);
                syncHeroPackChips();
                syncHeroFeatureCardState();
            });
            (seasonLabel ? seasonTiles : otherTiles).push(tile);
        });
        seasonTiles.concat(otherTiles).forEach(function (tile) {
            _c.els.heroPackChips.appendChild(tile);
        });
        // AC2: when the language has a single pack and Mixed is still the
        // active selection, auto-select the lone pack so the (now hidden) Mixed
        // tile isn't the implicit choice. Guard against the World-Cup-only edge
        // by reusing the same grid-pack set.
        if (singlePack && selectedCategory === 'mixed') {
            var lone = _gridPackChipsForLang()[0];
            if (lone) {
                _c.els.categoryChips.querySelectorAll('.chip').forEach(function (c) {
                    c.classList.remove('active');
                });
                lone.classList.add('active');
                selectedCategory = lone.dataset.value;
                selectedCategories = [lone.dataset.value];
                if (typeof updateCategorySummary === 'function') updateCategorySummary();
                syncHeroPackChips();
            }
        }
        // #1562: host packs that could not be loaded, right before the wish tile.
        appendBrokenPackTiles(_c.els.heroPackChips);
        // #1127: the "Missing a topic? / Ask for a pack" tile closes the grid.
        // pack-submit.js owns it and adds it only while pack requests are
        // enabled; it is re-added here because the grid was just emptied.
        if (window.QuizifyPackSubmit && typeof window.QuizifyPackSubmit.appendWishTile === 'function') {
            window.QuizifyPackSubmit.appendWishTile(_c.els.heroPackChips);
        }
        syncHeroFeatureCardState();
    }

    function syncHeroPackChips() {
        if (!_c.els.heroPackChips || !_c.els.categoryChips) return;
        _c.els.heroPackChips.querySelectorAll('.hero-cat-tile').forEach(function (tile) {
            var cat = _c.els.categoryChips.querySelector('.chip[data-value="' + tile.dataset.value + '"]');
            tile.classList.toggle('active', !!(cat && cat.classList.contains('active')));
        });
    }

    // #335: derive the World Cup pack chip for the active language from the
    // data-driven grid (any pack with data-theme="worldcup" + matching
    // data-lang) instead of a hardcoded de→weltmeisterschaft / *→world-cup map.
    // Returns null when the active language has no World Cup pack (e.g. es), so
    // callers can hide the static hero feature card cleanly.
    function _worldCupChipForLang() {
        if (!_c.els.categoryChips) return null;
        var chips = _c.els.categoryChips.querySelectorAll('.chip[data-theme="worldcup"]');
        for (var i = 0; i < chips.length; i++) {
            if (chips[i].dataset.lang === _c.selectedLanguage) return chips[i];
        }
        return null;
    }

    // #1415: the pack chip behind the hero card for the active language: the
    // featured-pack answer once it is in, the World Cup chip before that.
    function _heroFeatureChipForLang() {
        if (!_c.els.categoryChips) return null;
        var slug = _heroPackSlug();
        if (!slug) return _worldCupChipForLang();
        var chip = _c.els.categoryChips.querySelector('.chip[data-value="' + slug + '"]');
        return (chip && chip.dataset.lang === _c.selectedLanguage) ? chip : null;
    }

    // Repaint the existing hero card from a pack chip: same elements, new
    // words. The season label takes the place of the "New" tag; without a
    // season the tag and its separator are dropped. The i18n keys come off
    // the texts so a language sweep cannot put World Cup back.
    function _paintHeroFeatureCard(chip, label) {
        var card = _c.els.heroFeatureCard;
        var nameEl = chip.querySelector('.pack-card-name');
        var countEl = chip.querySelector('.pack-card-count');
        var titleEl = card.querySelector('.hero-feature-title');
        var descEl = card.querySelector('.hero-feature-desc');
        var eyebrow = card.querySelector('.hero-feature-eyebrow');
        var badge = card.querySelector('.hero-feature-badge');
        card.dataset.feature = chip.dataset.value;
        if (titleEl) {
            titleEl.removeAttribute('data-i18n');
            titleEl.textContent = nameEl ? nameEl.textContent : chip.dataset.value;
        }
        if (descEl) {
            descEl.removeAttribute('data-i18n');
            var desc = countEl ? countEl.textContent : '';
            // #1565: "144 questions · by <name>" for a credited pack. The
            // credit is its own keyed span so a language sweep repaints it.
            var author = chip.dataset.author;
            descEl.textContent = (desc && author) ? desc + ' \u00b7 ' : desc;
            if (author) _appendAuthorSpan(descEl, author, 'hero-feature-author');
        }
        if (eyebrow && eyebrow.children.length > 1) {
            var tag = eyebrow.children[1];
            var sep = tag.previousSibling;
            tag.removeAttribute('data-i18n');
            tag.textContent = label;
            tag.classList.toggle('hidden', !label);
            if (sep && sep.nodeType === 3) sep.nodeValue = label ? ' \u00b7 ' : '';
        }
        if (badge && window.QuizifyIcons) {
            badge.innerHTML = window.QuizifyIcons.icon(_packIconKey(chip));
        }
    }

    // Reflect the hero pack's selected state on the featured card (active
    // border + checkmark), mirroring the category chip for the active language.
    // With no hero pack for the language (or none yet) the card is hidden, so
    // a language like Spanish never shows a non-functional tile and no
    // out-of-season pack is recommended while the answer is in flight.
    function syncHeroFeatureCardState() {
        if (!_c.els.heroFeatureCard || !_c.els.categoryChips) return;
        var cat = _heroFeatureChipForLang();
        var pick = _heroPick[_c.selectedLanguage];
        if (!cat || !pick || !pick.value) {
            _c.els.heroFeatureCard.classList.add('hidden');
            _c.els.heroFeatureCard.classList.remove('active');
            _c.els.heroFeatureCard.setAttribute('aria-pressed', 'false');
            return;
        }
        _paintHeroFeatureCard(cat, pick.label || '');
        _c.els.heroFeatureCard.classList.remove('hidden');
        var active = cat.classList.contains('active');
        _c.els.heroFeatureCard.classList.toggle('active', active);
        _c.els.heroFeatureCard.setAttribute('aria-pressed', active ? 'true' : 'false');
    }

    // ---- Seasonal pack badges (#276) ----
    // Packs may carry a recurring season window (e.g. Christmas). The
    // /api/quizify/packs endpoint resolves which packs are in-season *today*
    // (server-side date math) and returns is_seasonal + season_label per slug.
    // For each in-season pack we badge its picker card with that label. Purely
    // additive: packs that aren't seasonal are untouched, and a failed fetch
    // just means no badges (the picker still works).
    function _applySeasonalBadge(chip, label) {
        if (!chip) return;
        // Idempotent: never stack badges across re-renders / lang toggles.
        var existing = chip.querySelector('.pack-card-season-badge');
        if (existing) existing.remove();
        var badge = document.createElement('span');
        badge.className = 'pack-card-season-badge';
        badge.textContent = label;
        chip.appendChild(badge);
    }

    function applySeasonalBadges() {
        if (!_c.els.categoryChips) return;
        fetch('/api/quizify/packs')
            .then(function (resp) { return resp.ok ? resp.json() : null; })
            .then(function (packs) {
                if (!packs) return;
                var labels = {};
                Object.keys(packs).forEach(function (slug) {
                    var meta = packs[slug];
                    if (!meta || !meta.is_seasonal || !meta.season_label) return;
                    labels[slug] = meta.season_label;
                    var chip = _c.els.categoryChips.querySelector(
                        '.chip[data-value="' + slug + '"]');
                    _applySeasonalBadge(chip, meta.season_label);
                    // #1435: the Holidays & more tab lists these first.
                    if (chip) chip.dataset.inSeason = '1';
                });
                // #1415: the first-screen tiles carry the badge too, and the
                // in-season ones lead the grid.
                _seasonLabels = labels;
                buildHeroPackChips();
            })
            .catch(function (e) {
                console.warn('[quizify] applySeasonalBadges failed:', e);
            });
    }

    // ---- Phase 2: Pack-UI (Featured-Spotlight + Theme-Tabs) ----
    // Always-on per the approved mockup
    // (~/.gstack/designs/pack-ui-2026-05-27/phase2-themes.html). The
    // spotlight + tabs render regardless of pack count; Markus made the
    // call on 2026-05-27 to drop the threshold gating after seeing the
    // first cut with 3 packs and asking for "genauso wie in den Mockups".

    // Fallback Featured Pack — used while the /api/quizify/featured-pack
    // fetch is in flight, and as a hard fallback if the endpoint errors.
    // Real selection comes from the backend (most-played on even days,
    // most-difficult on odd days). Markus 2026-05-29 (msg 283).
    // Count is NOT hardcoded — it's read from the matching pack card's
    // data-count at paint time (see _featuredFallback) so the fallback can
    // never drift from the real pack size the way a literal "47" did.
    var FEATURED_PACK = {
        de: { value: 'geographie',  title: '🌍 Geographie',  unit: 'Fragen',    sub: 'Familienfreundlich' },
        en: { value: 'geography',   title: '🌍 Geography',   unit: 'questions', sub: 'Family-friendly' },
    };

    // Build the fallback spotlight object, pulling the live question count
    // from the matching pack card in the DOM (same source the grid shows).
    function _featuredFallback(lang) {
        var base = FEATURED_PACK[lang];
        if (!base) return null;
        var meta = base.sub;
        if (_c.els.categoryChips) {
            var chip = _c.els.categoryChips.querySelector('.chip[data-value="' + base.value + '"]');
            var count = chip ? parseInt(chip.dataset.count || '0', 10) : 0;
            if (count > 0) meta = count + ' ' + base.unit + ' · ' + base.sub;
        }
        return { value: base.value, title: base.title, meta: meta };
    }

    // Cache resolved featured packs by language so a quick lang-toggle
    // doesn't double-fetch. Cleared on a real page reload.
    var _featuredCache = {};

    // #335: a language can have zero featured-eligible packs (e.g. a brand-new
    // language with a single pack, or one where the backend returned {}). In
    // that case the spotlight must hide cleanly rather than show stale or
    // wrong-language content. _hideSpotlight collapses it out of layout; any
    // valid paint re-shows it.
    function _hideSpotlight() {
        if (!_c.els.featuredSpotlight) return;
        _c.els.featuredSpotlight.classList.add('hidden');
        _c.els.featuredSpotlight.dataset.value = '';
    }

    function _paintFeatured(lang, data) {
        if (!_c.els.featuredSpotlight) return;
        if (!data || !data.value || !data.title) { _hideSpotlight(); return; }
        _c.els.featuredSpotlight.classList.remove('hidden');
        if (_c.els.spotlightTitle) _c.els.spotlightTitle.textContent = data.title;
        if (_c.els.spotlightMeta)  _c.els.spotlightMeta.textContent  = data.meta || '';
        // Remember selection for the spotlight-click handler.
        _c.els.featuredSpotlight.dataset.value = data.value;
    }

    function _fetchFeatured(lang) {
        if (_featuredCache[lang]) {
            _paintFeatured(lang, _featuredCache[lang]);
            return;
        }
        fetch('/api/quizify/featured-pack?lang=' + encodeURIComponent(lang))
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                if (data && data.value && data.title) {
                    _featuredCache[lang] = data;
                    _paintFeatured(lang, data);
                    // #1415: the hero card follows the same answer.
                    _heroPick[lang] = {
                        value: data.value,
                        label: (data.is_seasonal && data.season_label) ? data.season_label : ''
                    };
                    buildHeroPackChips();
                } else {
                    // Backend has nothing to feature for this language — only
                    // hide if the synchronous fallback didn't already paint a
                    // valid spotlight (i.e. dataset.value is empty).
                    if (!_c.els.featuredSpotlight ||
                        !_c.els.featuredSpotlight.dataset.value) {
                        _hideSpotlight();
                    }
                }
            })
            .catch(function () { /* paint already showed fallback (or hid) */ });
    }

    function updatePackUIScaling(lang) {
        // Paint fallback synchronously so the spotlight is never blank for a
        // language with a known fallback (de/en). For languages without one
        // (#335, e.g. es), hide the spotlight up-front so a prior language's
        // content never lingers while the live fetch is in flight — the fetch
        // either re-shows it with a real pack or leaves it hidden.
        var fallback = _featuredFallback(lang);
        if (_c.els.featuredSpotlight) {
            if (fallback) {
                _paintFeatured(lang, fallback);
            } else if (!_featuredCache[lang]) {
                _hideSpotlight();
            }
        }
        _fetchFeatured(lang);
        // Re-apply the "all" theme filter so a language switch clears any
        // leftover hidden-by-theme state on chips that just became
        // visible for the new language.
        applyThemeFilter('all');
    }

    function applyThemeFilter(theme) {
        if (!_c.els.categoryChips) return;
        if (_c.els.themeTabs) {
            _c.els.themeTabs.querySelectorAll('.theme-tab').forEach(function (t) {
                var isActive = t.dataset.theme === theme;
                t.classList.toggle('active', isActive);
                // #463: these filter buttons expose aria-pressed (role="group",
                // not a tablist) so screen readers announce the active filter.
                t.setAttribute('aria-pressed', isActive ? 'true' : 'false');
            });
        }
        // #1435: CSS lists in-season packs first inside the Holidays & more tab.
        _c.els.categoryChips.dataset.themeFilter = theme;
        _c.els.categoryChips.querySelectorAll('.chip[data-theme]').forEach(function (chip) {
            var matches = (theme === 'all') || (chip.dataset.theme === theme);
            chip.classList.toggle('hidden-by-theme', !matches);
        });
    }

    function setupThemeTabs() {
        if (!_c.els.themeTabs) return;
        _c.els.themeTabs.addEventListener('click', function (e) {
            var tab = e.target.closest('.theme-tab');
            if (!tab) return;
            applyThemeFilter(tab.dataset.theme || 'all');
        });
    }

    // P1 of #212: replace emoji UI-icons with the shared SVG line-icon set
    // (Option 2 "Rounded Duotone"). Two surfaces:
    //  - theme filter tabs  → fill the empty .qz-icon span per data-theme
    //  - detail-view pack cards → swap the emoji glyph in .pack-card-icon
    // Selection wiring is untouched — we only paint icon markup; the chip
    // data-value/data-theme/data-lang/.active contract is preserved.
    function paintP1Icons() {
        var Icons = window.QuizifyIcons;
        if (!Icons) return;
        // Theme filter tabs: each themed tab has an empty .qz-icon span.
        if (_c.els.themeTabs) {
            _c.els.themeTabs.querySelectorAll('.theme-tab[data-theme]').forEach(function (tab) {
                var theme = tab.dataset.theme;
                if (!theme || theme === 'all') return;
                var slot = tab.querySelector('.qz-icon');
                if (slot) slot.innerHTML = Icons.icon(theme);
            });
        }
        // Detail-view pack cards: swap emoji for the themed SVG. Mixed (no
        // data-theme) falls back to the mixed glyph. The duotone backing
        // disc + tint come from CSS keyed off the qz-icon--<tint> class.
        if (_c.els.categoryChips) {
            _c.els.categoryChips.querySelectorAll('.pack-card-icon').forEach(function (slot) {
                var chip = slot.closest('.chip');
                var theme = _packIconKey(chip);
                slot.classList.add('qz-icon', 'qz-icon--' + Icons.tint(theme));
                slot.innerHTML = Icons.icon(theme);
            });
        }
    }

    // P4 of #225: paint the static UI emoji-icon spans (admin lobby
    // cast/join/start) with the shared Rounded Duotone set. Any element
    // carrying both `.qz-icon` and `data-ui-icon="<name>"` gets its emoji
    // swapped for the matching window.QuizifyIcons.uiIcon() <svg>. Existing
    // layout classes (.btn-icon etc.) + the qz-icon--<tint> class stay put.
    function paintUiIcons() {
        var Icons = window.QuizifyIcons;
        if (!Icons || !Icons.uiIcon) return;
        document.querySelectorAll('.qz-icon[data-ui-icon]').forEach(function (slot) {
            var svg = Icons.uiIcon(slot.getAttribute('data-ui-icon'));
            if (svg) slot.innerHTML = svg;
        });
    }

    function setupFeaturedSpotlight() {
        if (!_c.els.featuredSpotlight || !_c.els.categoryChips) return;
        _c.els.featuredSpotlight.addEventListener('click', function () {
            var lang = (typeof _c.selectedLanguage === 'string') ? _c.selectedLanguage : 'de';
            // Prefer the dynamically resolved spotlight pack (data-value
            // set by _paintFeatured); fall back to the static map if the
            // fetch hadn't landed yet.
            var packValue = _c.els.featuredSpotlight.dataset.value
                || (FEATURED_PACK[lang] && FEATURED_PACK[lang].value);
            if (!packValue) return;
            // Featured click = pick exactly this pack. Clears Mixed + any
            // multi-select from prior interactions.
            _c.els.categoryChips.querySelectorAll('.chip').forEach(function (c) {
                c.classList.remove('active');
            });
            var target = _c.els.categoryChips.querySelector('.chip[data-value="' + packValue + '"]');
            if (target) {
                target.classList.add('active');
                selectedCategory = packValue;
                selectedCategories = [packValue];
                updateCategorySummary();
            }
        });
    }

    // #1584: a toggled pack settles with a short press, replayed on every tap.
    function _settleChip(el) {
        if (!el || !el.classList) return;
        el.classList.remove('chip-settle');
        void el.offsetWidth;
        el.classList.add('chip-settle');
    }

    // #1584: the question count rolls to its new value instead of swapping in
    // place. ``_shownQuestionCount`` is what the line showed last; null while
    // the line is hidden, so the first count after Mixed is painted, not rolled.
    var _shownQuestionCount = null;
    var _COUNT_MARK = '\u0001';

    function _paintQuestionCount(countEl, key, params, total) {
        var prev = _shownQuestionCount;
        _shownQuestionCount = total;
        var full = {};
        Object.keys(params).forEach(function (k) { full[k] = params[k]; });
        full.questions = total;
        // #1596: `n` picks singular/plural. `questions` cannot, because the
        // roll below swaps it for a mark that is not a number.
        full.n = total;
        var RS = window.QuizifyRenderShared;
        var wasShown = !countEl.classList.contains('hidden');
        var marked = _c._t(key, Object.assign({}, params, { questions: _COUNT_MARK, n: total }));
        var at = marked.indexOf(_COUNT_MARK);
        if (!wasShown || typeof prev !== 'number' || prev === total || at === -1 ||
                !RS || typeof RS.rollDigits !== 'function') {
            countEl.textContent = _c._t(key, full);
            return;
        }
        var before = marked.slice(0, at);
        var after = marked.slice(at + _COUNT_MARK.length);
        var text = _c._t(key, full);
        // The number as the language writes it ("1.240" in German); the roll
        // itself runs on plain digits and hands back to this when it lands.
        var shown = text.slice(before.length, text.length - after.length);
        var num = document.createElement('span');
        num.className = 'question-count-num';
        num.textContent = shown;
        countEl.textContent = '';
        countEl.appendChild(document.createTextNode(before));
        countEl.appendChild(num);
        countEl.appendChild(document.createTextNode(after));
        RS.rollDigits(num, prev, total);
        if (shown !== String(total)) {
            setTimeout(function () {
                if (num.parentNode === countEl) num.textContent = shown;
            }, 600 + 60 * String(total).length);
        }
    }

    function updateCategorySummary() {
        // Keep the ready-screen topics line in sync with every category
        // change (chips, spotlight click, language switch).
        updateHeroSummary();
        // #890: every one of those paths can turn the selection into an
        // estimate-only one (or back), so the gate is re-evaluated here rather
        // than wired onto each handler separately.
        applyEstimateOnlyModeGate();
        var countEl = document.getElementById('question-count-summary');
        if (selectedCategory === 'mixed') {
            if (countEl) countEl.classList.add('hidden');
            _shownQuestionCount = null;
        } else if (selectedCategory === 'multi') {
            if (countEl) {
                var total = 0;
                selectedCategories.forEach(function (val) {
                    var chip = _c.els.categoryChips.querySelector('.chip[data-value="' + val + '"]');
                    if (chip) total += parseInt(chip.dataset.count || '0', 10);
                });
                _paintQuestionCount(countEl, 'admin.packsAndQuestions', {
                    packs: selectedCategories.length,
                }, total);
                countEl.classList.remove('hidden');
            }
        } else {
            var activeChip = _c.els.categoryChips.querySelector('.chip.active');
            if (countEl) {
                var count = activeChip ? parseInt(activeChip.dataset.count || '0', 10) : 0;
                if (count > 0) {
                    _paintQuestionCount(countEl, 'admin.questionsOnly', {}, count);
                    countEl.classList.remove('hidden');
                } else {
                    countEl.classList.add('hidden');
                    _shownQuestionCount = null;
                }
            }
        }
    }

    function updateSettingsSummary() {
        updateHeroSummary();
        markActivePreset();
    }

    // Hero summary line: "Klassiker · 10 Runden · Mittel · 30 s · 🇩🇪"
    // Mirrors the preset name when one matches the current settings,
    // otherwise just lists the values. Drives the variant-A hero state.
    function updateHeroSummary() {
        var heroEl = document.getElementById('setup-summary');
        if (!heroEl) return;
        var preset = _matchingPreset();
        var diffLabel = (_c.els.difficultyChips && _c.els.difficultyChips.querySelector('.chip.active'))
            ? _c.els.difficultyChips.querySelector('.chip.active').textContent.trim()
            : _c._t('difficulties.medium');
        // Map, not a ternary (#625): "English or else German" flew a German
        // flag over every Spanish game. An unknown code falls back to the
        // globe rather than to some language's flag — wrong-but-plausible is
        // worse here than visibly neutral.
        var LANG_FLAGS = { en: '🇬🇧', de: '🇩🇪', es: '🇪🇸', fr: '🇫🇷', nl: '🇳🇱' };
        var langFlag = LANG_FLAGS[_c.selectedLanguage] || '🌐';
        var parts = [];
        if (preset) parts.push(preset.label);
        // #1177: "10 questions", one key with a plural, lower case mid-line
        // (the old unit key was a capitalised heading word: "10 Rondas").
        parts.push(_c._t('game.questionsCount', { count: selectedRounds }));
        parts.push(diffLabel);
        parts.push(selectedTimer + '\u00a0s');
        // The flag never wraps onto a line of its own.
        heroEl.textContent = parts.join(' · ') + '\u00a0·\u00a0' + langFlag;

        // Topics line below the summary row: list the manually-chosen packs
        // so the ready screen reflects a custom topic selection. Hidden for
        // 'mixed' (no specific topics) since that needs no callout.
        var topicsEl = document.getElementById('setup-topics');
        if (topicsEl) {
            var names = _selectedCategoryNames();
            if (names.length === 0) {
                topicsEl.classList.add('hidden');
                topicsEl.textContent = '';
            } else {
                topicsEl.textContent = '🎯 ' + names.join(' · ');
                topicsEl.classList.remove('hidden');
            }
        }
    }

    // Display names of the manually-selected topic packs, read from the
    // pack cards in the DOM. Returns [] for the 'mixed' (all-packs) case.
    function _selectedCategoryNames(slugs) {
        if (selectedCategory === 'mixed' && !slugs || !_c.els.categoryChips) return [];
        var values = slugs || (selectedCategory === 'multi'
            ? selectedCategories
            : [selectedCategory]);
        var names = [];
        values.forEach(function (val) {
            var chip = _c.els.categoryChips.querySelector('.chip[data-value="' + val + '"]');
            if (!chip) return;
            var nameEl = chip.querySelector('.pack-card-name');
            names.push(nameEl ? nameEl.textContent.trim() : val);
        });
        return names;
    }

    // #1326: the "Next game: <packs>" card in the lobby, shown after the
    // finale's "Next game". It reads the settings the setup form holds, which
    // is exactly what Start will send, so card and game cannot disagree.
    // The card's own `hidden` class is the flag (no page state to forget).
    function _renderNextGameCard(on) {
        var card = document.getElementById('lobby-next-game');
        if (!card) return;
        if (on === undefined) on = !card.classList.contains('hidden');
        card.classList.toggle('hidden', !on);
        if (!on) { delete card.dataset.packsEdited; return; }
        // #1395: last_settings win for a start; the snapshot's packs beat the form.
        var names = _selectedCategoryNames(JSON.parse(card.dataset.packs || 'null'));
        var packs = names.length ? names.join(' · ') : _c._t('admin.mixedAllPacks');
        var textEl = document.getElementById('lobby-next-game-text');
        if (textEl) {
            var params = { packs: packs };
            textEl.setAttribute('data-i18n-params', JSON.stringify(params));
            textEl.textContent = _c._t('lobby.nextGame', params);
        }
    }

    // #1402: the snapshot's packs are what a phone-lobby start replays, but
    // once the host re-picks packs on the setup form ("Change packs") the
    // admin Start sends that form, so the form must win from then on.
    // `data-packs-edited` on the card is that flag: handleGameState stops
    // refreshing `data-packs` while it is set and clears it outside the lobby;
    // _renderNextGameCard(false) (a reset) clears it too.
    function _packsEditedByHost() {
        var card = document.getElementById('lobby-next-game');
        if (!card) return;
        card.dataset.packsEdited = '1';
        card.dataset.packs = 'null';
    }

    // ---- #890: the three modes that need a multiple-choice pool ----
    // Lightning (game/lightning.py), the Hot Seat auction (game/hot_seat.py)
    // and the final wager (game/state.py `_needs_wager_window`) all skip
    // estimate questions by construction. Pick "Schätzfragen" on its own —
    // fifteen estimates out of fifteen — and all three quietly do nothing while
    // their toggles still read ON, so the host has no way to learn the evening
    // cannot have them. The setup screen says so instead: the rows grey out and
    // each carries one line of explanation.
    var _MC_ONLY_MODES = [
        { toggle: 'lightning-enabled-toggle', row: 'lightning-toggle-row', note: 'lightning-mc-note' },
        { toggle: 'hot-seat-enabled-toggle',  row: 'hot-seat-toggle-row',  note: 'hot-seat-mc-note' },
        { toggle: 'wager-enabled-toggle',     row: 'wager-toggle-row',     note: 'wager-mc-note' }
    ];

    // The pack cards the current selection will actually draw from: the named
    // packs, or — for "Mixed" — every pack of the active language, which is the
    // set the language filter leaves visible.
    function _selectedPackChips() {
        if (!_c.els.categoryChips) return [];
        var values = null;
        if (selectedCategory !== 'mixed') {
            values = (selectedCategory === 'multi')
                ? (selectedCategories || [])
                : [selectedCategory];
        }
        var out = [];
        _c.els.categoryChips.querySelectorAll('.chip[data-lang]').forEach(function (chip) {
            if (values === null) {
                if (chip.dataset.lang === _c.selectedLanguage) out.push(chip);
            } else if (values.indexOf(chip.dataset.value) !== -1) {
                out.push(chip);
            }
        });
        return out;
    }

    // Whether the selection carries any question with an answer grid.
    //
    // `data-mc-count` is served per pack card from the bank metadata
    // (views.py `_render_category_chips`). A *missing* attribute means the
    // server did not report one, which is not the same as "zero": an unknown
    // count must never grey out a working toggle, so both that and an
    // unresolvable selection answer true.
    function _selectionHasMultipleChoice() {
        var chips = _selectedPackChips();
        if (!chips.length) return true;
        var total = 0;
        for (var i = 0; i < chips.length; i++) {
            var raw = chips[i].getAttribute('data-mc-count');
            if (raw === null) return true;
            total += parseInt(raw, 10) || 0;
        }
        return total > 0;
    }

    // Grey the three rows (and unhide their one-line note) when the selection
    // has no multiple-choice pool; restore them the moment one is added again.
    // Purely presentational: the checkboxes keep the host's own choice, so the
    // settings they had before picking an estimate-only pack come back with it.
    function applyEstimateOnlyModeGate() {
        var ok = _selectionHasMultipleChoice();
        _MC_ONLY_MODES.forEach(function (mode) {
            var input = document.getElementById(mode.toggle);
            if (input) input.disabled = !ok;
            var row = document.getElementById(mode.row);
            if (row) row.classList.toggle('is-disabled', !ok);
            var note = document.getElementById(mode.note);
            if (note) note.classList.toggle('hidden', ok);
        });
    }

    // `lightning` mirrors data-lightning on the cards in admin.html (1/0) and
    // arms or disarms the auto Lightning Round (#285) for the bundle.
    var _PRESETS = [
        { id: 'schnellrunde', rounds: 5,  difficulty: 'easy',   timer: 20, lightning: true,  hotSeat: true,  powerups: true,  wager: true, autoAdvance: 0,  labelKey: 'setup.preset.fastName'     },
        { id: 'klassiker',    rounds: 10, difficulty: 'medium', timer: 30, lightning: true,  hotSeat: true,  powerups: true,  wager: true, autoAdvance: 0,  labelKey: 'setup.preset.classicName'  },
        // #506: the long-timer bundle for hosts playing with small kids. Its
        // timer must stay one of the #timer-chips values — _applyPreset calls
        // _activateChip, which silently highlights nothing otherwise.
        // #513: Lightning off — 5 questions at 15 s each would undo the long
        // timer this preset exists for, right in the middle of the game.
        // #616: Hot Seat off for the same family of reasons as Lightning —
        // the auction is built on losing points, which is the mechanic
        // children like least about the game.
        // #742: power-ups and the final-round wager off, which is the same
        // call a third and fourth time. Steal and Freeze take points off
        // another child, and the last question staked "no answer costs you the
        // stake" against a score a seven-year-old spent the evening building.
        { id: 'kinder',       rounds: 5,  difficulty: 'easy',   timer: 180, lightning: false, hotSeat: false, powerups: false, wager: false, autoAdvance: 0, labelKey: 'setup.preset.kidsName'   },
        { id: 'marathon',     rounds: 20, difficulty: 'hard',   timer: 45, lightning: true,  hotSeat: true,  powerups: true,  wager: true, autoAdvance: 0,  labelKey: 'setup.preset.marathonName' },
    ];

    // #433: the host's own saved presets, loaded from the server so a preset
    // saved on the tablet exists on the phone too.
    var _customPresets = [];
    var _presetsLoaded = false;

    function _sameBundle(p) {
        // Lightning is part of the bundle (#513) — flipping the toggle by
        // hand makes the run "Eigene" again, same as picking own topics.
        return p.rounds === selectedRounds && p.difficulty === selectedDifficulty
            && p.timer === selectedTimer && p.lightning === selectedLightning
            // #616: the Hot Seat rides the bundle for the same reason — a kids
            // run with the auction switched back on is no longer "Mit Kindern".
            && p.hotSeat === selectedHotSeat
            // #742: and neither is one with Steal and the final bet back on.
            && p.powerups === selectedPowerups
            && p.wager === selectedWager
            // #1249: and the pace. Every built-in preset is Off; a saved one
            // carries its own value, or none (saved before #1249) = Off.
            && _presetAutoAdvance(p) === selectedAutoAdvance;
    }

    function _presetAutoAdvance(p) {
        var v = p.autoAdvance != null ? p.autoAdvance : p.auto_advance;
        return _coerceAutoAdvance(v);
    }

    // The three paces the setup offers; anything else is Off, as on the server.
    function _coerceAutoAdvance(v) {
        var n = parseInt(v, 10);
        return (n === 30 || n === 60 || n === 90) ? n : 0;
    }

    function _samePacks(packs) {
        var mine = selectedCategories || [];
        var theirs = packs || [];
        if (mine.length !== theirs.length) return false;
        var a = mine.slice().sort(), b = theirs.slice().sort();
        for (var i = 0; i < a.length; i++) { if (a[i] !== b[i]) return false; }
        return true;
    }

    function _matchingPreset() {
        // A built-in preset (Schnellrunde / Klassiker / Marathon) is a full
        // bundle that implies mixed topics. Once the host picks specific
        // topics it is no longer that preset — it's custom (Eigene). So a
        // non-mixed category selection never matches a BUILT-IN preset, which
        // stops the ready screen from mislabelling a custom topic run as
        // "Klassiker".
        if (selectedCategory === 'mixed') {
            for (var i = 0; i < _PRESETS.length; i++) {
                var p = _PRESETS[i];
                if (_sameBundle(p)) return { id: p.id, label: _c._t(p.labelKey) };
            }
        }
        // #433: saved presets CAN express a pack choice, so they are matched
        // on packs as well — checked after the built-ins so a saved preset
        // that happens to equal Klassiker still reads as Klassiker.
        for (var j = 0; j < _customPresets.length; j++) {
            var c = _customPresets[j];
            if (_sameBundle(c) && _samePacks(c.packs)) {
                return { id: c.id, label: c.name, custom: true };
            }
        }
        return null;
    }

    function markActivePreset() {
        var match = _matchingPreset();
        document.querySelectorAll('.preset-card[data-preset]').forEach(function (card) {
            var id = card.getAttribute('data-preset');
            // "Eigene" is active when no built-in preset matches — including
            // when a SAVED preset does (#433). A saved preset has no card of
            // its own, so without this branch the whole card row ends up with
            // nothing highlighted, which reads as "no mode selected".
            var active = (match && !match.custom)
                ? (id === match.id)
                : (id === 'eigene');
            card.classList.toggle('is-active', active);
        });
        // The chips answer the same question as the cards, so they have to be
        // repainted from the same place. Rendering them only on load/save/apply
        // left a chip lit after the host changed a setting afterwards.
        _renderCustomPresets();
    }

    function _presetFetch(opts) {
        var init = opts || {};
        return _c._adminFetch('/api/quizify/presets' + (init._q || ''), init);
    }

    function _loadCustomPresets() {
        return _presetFetch({ method: 'GET' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                _customPresets = (data && data.presets) || [];
                _renderCustomPresets();
            })
            .catch(function () { /* no presets is a fine steady state */ });
    }

    function _renderCustomPresets() {
        var wrap = document.getElementById('my-presets');
        var row = document.getElementById('my-presets-row');
        if (!wrap || !row) return;

        row.innerHTML = '';
        var match = _matchingPreset();

        _customPresets.forEach(function (p) {
            var chip = document.createElement('button');
            chip.type = 'button';
            chip.className = 'preset-chip'
                + (match && match.custom && match.id === p.id ? ' is-active' : '');
            chip.setAttribute('data-preset-id', p.id);

            var label = document.createElement('span');
            label.textContent = p.name;
            chip.appendChild(label);

            var del = document.createElement('button');
            del.type = 'button';
            del.className = 'preset-chip-remove';
            del.textContent = '×';
            del.setAttribute('aria-label', _c._t('setup.deletePreset') + ' ' + p.name);
            del.addEventListener('click', function (ev) {
                ev.stopPropagation();   // deleting must never also select
                _deleteCustomPreset(p, del);
            });
            chip.appendChild(del);

            chip.addEventListener('click', function () { _applyCustomPreset(p); });
            row.appendChild(chip);
        });

        var add = document.createElement('button');
        add.type = 'button';
        add.className = 'preset-chip preset-chip--add';
        add.textContent = '+ ' + _c._t('setup.savePreset');
        // Pass the button, not the event: addEventListener hands the handler an
        // Event, and openConfirmModal stores its argument to restore focus on
        // close (#479). An Event there has no .focus() and the restore silently
        // does nothing — the keyboard user lands back at the top of the page.
        add.addEventListener('click', function () { _saveCurrentPreset(add); });
        row.appendChild(add);

        // Hidden entirely while nothing is saved: the label plus a lone
        // "save" chip would be furniture explaining nothing. The save chip
        // still needs a home, so the row shows as soon as the host has
        // anything — and before that it lives in the Eigene panel's flow.
        wrap.hidden = _customPresets.length === 0;
    }

    function _applyCustomPreset(p) {
        // The built-in presets above use hotSeat; a preset that came back from
        // the server carries hot_seat, because that is the wire name the store
        // persists. Read both rather than renaming one of them: the JS side
        // stays camelCase and the payload stays snake_case, and the boundary
        // is the one place that has to know.
        var hotSeat = p.hotSeat != null ? p.hotSeat : p.hot_seat;
        // #742: powerups/wager need no such translation — the JS name and the
        // wire name are already the same word.
        // #1249: the built-ins say autoAdvance, the store says auto_advance.
        var autoAdvance = p.autoAdvance != null ? p.autoAdvance : p.auto_advance;
        _applyPreset(
            p.rounds, p.difficulty, p.timer, p.lightning, hotSeat,
            p.powerups, p.wager, autoAdvance
        );
        // #889: the language first, and only then the packs. _applyLanguage
        // hides the chips of every other language and drops an active chip
        // that no longer belongs — run it afterwards and it would throw away
        // the very packs the preset just chose. A preset saved before the
        // store carried the field has no language: leave the room's current
        // one alone rather than guessing one for it.
        if (p.language) _c._applyLanguage(String(p.language));
        _applyPacks(p.packs || []);
        // markActivePreset repaints the chips too, so no separate call here.
        markActivePreset();
    }

    function _applyPacks(packs) {
        var container = document.getElementById('category-chips');
        if (!container) return;
        var wanted = packs.slice();
        container.querySelectorAll('.chip').forEach(function (c) {
            var v = c.dataset.value;
            c.classList.toggle('active',
                wanted.length ? wanted.indexOf(v) !== -1 : v === 'mixed');
        });
        selectedCategories = wanted;
        selectedCategory = wanted.length === 0 ? 'mixed'
            : (wanted.length === 1 ? wanted[0] : 'multi');
        if (typeof updateCategorySummary === 'function') updateCategorySummary();
    }

    function _saveCurrentPreset(triggerEl) {
        // #626: themed modal instead of window.prompt. The dialog stays open on
        // a server refusal so the typed name survives — an alert() throws it
        // away and the host retypes from memory.
        var modal = document.getElementById('save-preset-modal');
        var input = document.getElementById('save-preset-input');
        var errorEl = document.getElementById('save-preset-error');
        if (!modal || !input) {
            // Markup drift must not cost the host the feature entirely.
            var fallbackName = window.prompt(_c._t('setup.savePresetPrompt'));
            if (fallbackName === null) return;
            fallbackName = fallbackName.trim();
            if (fallbackName) _postPreset(fallbackName, null, null);
            return;
        }

        input.value = '';
        if (errorEl) {
            errorEl.textContent = '';
            errorEl.classList.add('hidden');
        }

        var confirmBtn = document.getElementById('save-preset-confirm-btn');
        if (confirmBtn && !confirmBtn._presetWired) {
            confirmBtn._presetWired = true;
            confirmBtn.addEventListener('click', function () {
                var name = (input.value || '').trim();
                if (!name) {
                    input.focus();
                    return;
                }
                _postPreset(name, errorEl, 'save-preset-modal');
            });
        }
        if (!input._presetWired) {
            input._presetWired = true;
            // Enter submits: this dialog has one field and one obvious action.
            input.addEventListener('keydown', function (e) {
                if (e.key === 'Enter' && confirmBtn) {
                    e.preventDefault();
                    confirmBtn.click();
                }
            });
        }

        _c.openConfirmModal('save-preset-modal', 'save-preset-cancel-btn', triggerEl);
        setTimeout(function () { input.focus(); }, 0);
    }

    // #1332: server error code -> i18n key. The server's English text is never
    // shown; a code missing from this table (a newer server, a validation added
    // later) falls back to the generic key. Add new codes here and in the
    // setup.preset.* bundles.
    var _PRESET_ERROR_KEYS = {
        invalid_json: 'setup.preset.errGeneric',
        invalid: 'setup.preset.errGeneric',
        invalid_number: 'setup.preset.errGeneric',
        timer_out_of_range: 'setup.preset.errTimerRange',
        name_required: 'setup.preset.errNameRequired',
        name_too_long: 'setup.preset.errNameTooLong',
        limit_reached: 'setup.preset.errLimitReached',
        unknown_id: 'setup.preset.errUnknown',
        id_required: 'setup.preset.errUnknown'
    };

    function _presetErrorText(code) {
        var key = (code && Object.prototype.hasOwnProperty.call(_PRESET_ERROR_KEYS, code))
            ? _PRESET_ERROR_KEYS[code] : 'setup.preset.errGeneric';
        return _c._t(key);
    }

    function _postPreset(name, errorEl, modalId) {
        _presetFetch({
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name: name,
                rounds: selectedRounds,
                difficulty: selectedDifficulty,
                timer: selectedTimer,
                lightning: selectedLightning,
                hot_seat: selectedHotSeat,
                powerups: selectedPowerups,
                wager: selectedWager,
                auto_advance: selectedAutoAdvance,
                category: selectedCategory,
                // #889: the packs a preset names belong to one language, so
                // the language is part of the preset, not of the session that
                // saved it.
                language: _c.selectedLanguage,
                packs: selectedCategories || []
            })
        })
            .then(function (r) {
                return r.json().then(function (body) {
                    if (!r.ok) {
                        var failure = new Error('save failed');
                        failure.presetCode = body && body.code;
                        throw failure;
                    }
                    return body;
                }, function () {
                    // A non-JSON reply (proxy error page) is a failed save too.
                    var failure = new Error('save failed');
                    if (r.ok) return {};
                    throw failure;
                });
            })
            .then(function (body) {
                if (modalId) _c.closeConfirmModal(modalId);
                return body;
            })
            .then(_loadCustomPresets)
            .catch(function (err) {
                // Stay open, show why, keep the name. Falls back to the toast
                // when the modal is not the surface in play. #1332: always a
                // localized sentence - never the server's English text or the
                // browser's own "Failed to fetch".
                var text = _presetErrorText(err && err.presetCode);
                if (errorEl) {
                    errorEl.textContent = text;
                    errorEl.classList.remove('hidden');
                } else {
                    _c.showErrorToast(text);
                }
            });
    }

    function _deleteCustomPreset(p, triggerEl) {
        // #626: the themed danger modal, the same one kicks have used since
        // #480. The name goes in the sentence — "delete preset?" alone makes
        // the host guess which one they tapped.
        var modal = document.getElementById('delete-preset-modal');
        var textEl = document.getElementById('delete-preset-modal-text');
        var confirmBtn = document.getElementById('delete-preset-confirm-btn');

        function doDelete() {
            _presetFetch({ method: 'DELETE', _q: '?id=' + encodeURIComponent(p.id) })
                .then(_loadCustomPresets)
                .catch(function () { /* stays on screen; next load reconciles */ });
        }

        if (!modal || !confirmBtn) {
            // #1177: one sentence that names the preset, not a prefix
            // glued to hard-coded German quotes.
            if (window.confirm(_c._t('setup.deletePresetBody', { name: p.name }))) {
                doDelete();
            }
            return;
        }

        if (textEl) {
            var tmpl = _c._t('setup.deletePresetBody') || '"{name}" will be removed for good.';
            textEl.textContent = tmpl.replace('{name}', p.name);
        }
        // Re-wired per open: the closure carries THIS preset, and a stale
        // listener from a previous open would delete the wrong one.
        confirmBtn.onclick = function () {
            _c.closeConfirmModal('delete-preset-modal');
            doDelete();
        };
        _c.openConfirmModal('delete-preset-modal', 'delete-preset-cancel-btn', triggerEl);
    }

    // Apply preset: write to the active-chip state AND to the typed vars
    // so the existing chip group serialization works unchanged.
    function _applyPreset(rounds, difficulty, timer, lightning, hotSeat, powerups, wager, autoAdvance) {
        if (rounds != null) {
            _setRounds(rounds);
        }
        if (difficulty != null) {
            selectedDifficulty = difficulty;
            _activateChip(_c.els.difficultyChips, difficulty);
        }
        if (timer != null) {
            _setTimer(timer);
        }
        // #513: the Lightning Round rides the bundle. Write the checkbox too,
        // not just the variable — _buildStartGamePayload reads the DOM first,
        // and the host opening "Eigene" must see the state that will ship.
        if (lightning != null) {
            selectedLightning = lightning;
            var lightningEl = document.getElementById('lightning-enabled-toggle');
            if (lightningEl) lightningEl.checked = lightning;
        }
        // #616: same treatment — write the checkbox, not only the variable,
        // because _buildStartGamePayload reads the DOM first.
        if (hotSeat != null) {
            selectedHotSeat = hotSeat;
            var hotSeatEl = document.getElementById('hot-seat-enabled-toggle');
            if (hotSeatEl) hotSeatEl.checked = hotSeat;
        }
        // #742: the same again for both new toggles — the checkbox is what
        // _buildStartGamePayload reads, so writing only the variable would
        // ship the DOM's stale value.
        if (powerups != null) {
            selectedPowerups = powerups;
            var powerupsEl = document.getElementById('powerups-enabled-toggle');
            if (powerupsEl) powerupsEl.checked = powerups;
        }
        if (wager != null) {
            selectedWager = wager;
            var wagerEl = document.getElementById('wager-enabled-toggle');
            if (wagerEl) wagerEl.checked = wager;
        }
        // #1249: the toggle and the chips, for the same DOM-first reason.
        if (autoAdvance != null) _setAutoAdvance(_coerceAutoAdvance(autoAdvance));
        // #851: a preset is the other way the difficulty changes, and the one
        // the live test used — "Schnellrunde" sets easy without the chip
        // handler ever running.
        _c._pushDifficulty();
        updateSettingsSummary();
    }

    // #1249: one writer for the setting, the toggle and the chips, so a
    // preset, a reload and a tap can never leave them disagreeing.
    function _setAutoAdvance(seconds) {
        selectedAutoAdvance = seconds;
        if (seconds > 0) _autoAdvanceChoice = seconds;
        var toggle = document.getElementById('auto-advance-toggle');
        if (toggle) toggle.checked = seconds > 0;
        var chips = document.getElementById('auto-advance-chips');
        if (chips) {
            chips.hidden = seconds <= 0;
            _activateChip(chips, String(_autoAdvanceChoice));
        }
    }

    // #1328: the timer is any whole second from 5 to 300 (what the server
    // accepts). Out-of-range input is clamped, junk keeps the fallback.
    var TIMER_MIN = 5;
    var TIMER_MAX = 300;
    function _clampTimer(raw, fallback) {
        var n = parseInt(raw, 10);
        if (isNaN(n)) n = fallback;
        return Math.min(TIMER_MAX, Math.max(TIMER_MIN, n));
    }

    // #1446: mark the custom field while the typed number is outside 5-300
    // (the field's invalid styling, no new text); cleared once it is in range,
    // empty, or corrected on 'change'.
    function _flagTimerRange(input) {
        var n = parseInt(input.value, 10);
        var bad = input.value !== '' && !(n >= TIMER_MIN && n <= TIMER_MAX);
        input.classList.toggle('invalid', bad);
        input.setAttribute('aria-invalid', bad ? 'true' : 'false');
    }

    // #1434: the round count is any whole number from 1 to 50 (what the
    // server accepts), same Custom-chip pattern as the timer above.
    var ROUNDS_MIN = 1;
    var ROUNDS_MAX = 50;
    function _clampRounds(raw, fallback) {
        var n = parseInt(raw, 10);
        if (isNaN(n)) n = fallback;
        return Math.min(ROUNDS_MAX, Math.max(ROUNDS_MIN, n));
    }

    function _flagRoundsRange(input) {
        var n = parseInt(input.value, 10);
        var bad = input.value !== '' && !(n >= ROUNDS_MIN && n <= ROUNDS_MAX);
        input.classList.toggle('invalid', bad);
        input.setAttribute('aria-invalid', bad ? 'true' : 'false');
    }

    // One writer for the round count: a value with a chip lights that chip,
    // anything else (or an explicit Custom pick) lights Custom + the field.
    function _setRounds(v, forceCustom) {
        selectedRounds = _clampRounds(v, selectedRounds);
        var chip = _c.els.roundsChips
            ? _c.els.roundsChips.querySelector('.chip[data-value="' + selectedRounds + '"]') : null;
        var custom = !!forceCustom || !chip;
        _activateChip(_c.els.roundsChips, custom ? 'custom' : String(selectedRounds));
        var row = document.getElementById('rounds-custom-row');
        var input = document.getElementById('rounds-custom-input');
        if (row) row.hidden = !custom;
        if (input && custom) input.value = String(selectedRounds);
        updateSettingsSummary();
    }

    // One writer for the timer: a preset value with a chip lights that chip,
    // anything else (or an explicit Custom pick) lights Custom + the field.
    function _setTimer(v, forceCustom) {
        selectedTimer = _clampTimer(v, selectedTimer);
        var chip = _c.els.timerChips
            ? _c.els.timerChips.querySelector('.chip[data-value="' + selectedTimer + '"]') : null;
        var custom = !!forceCustom || !chip;
        _activateChip(_c.els.timerChips, custom ? 'custom' : String(selectedTimer));
        var row = document.getElementById('timer-custom-row');
        var input = document.getElementById('timer-custom-input');
        if (row) row.hidden = !custom;
        if (input && custom) input.value = String(selectedTimer);
        updateSettingsSummary();
    }

    function _activateChip(container, value) {
        if (!container) return;
        container.querySelectorAll('.chip').forEach(function (c) {
            c.classList.toggle('active', c.dataset.value === value);
        });
    }

    // Hero ↔ detail toggle.
    function _setSetupMode(mode) {
        var screen = document.getElementById('setup-screen');
        if (screen) screen.setAttribute('data-mode', mode === 'detail' ? 'detail' : 'hero');
    }

    function _wireSetupHeroAndPresets() {
        var tweakBtn = document.getElementById('setup-tweak-btn');
        var backBtn  = document.getElementById('setup-back-btn');
        var applyBtn = document.getElementById('setup-apply-btn');
        var custom   = document.getElementById('setup-custom');

        if (tweakBtn) tweakBtn.addEventListener('click', function () {
            _setSetupMode('detail');
            markActivePreset();
        });
        if (backBtn)  backBtn.addEventListener('click', function () { _setSetupMode('hero'); });
        if (applyBtn) applyBtn.addEventListener('click', function () { _setSetupMode('hero'); });

        document.querySelectorAll('.preset-card[data-preset]').forEach(function (card) {
            card.addEventListener('click', function () {
                var id = card.getAttribute('data-preset');
                if (id === 'eigene') {
                    if (custom) custom.classList.remove('hidden');
                    markActivePreset();
                    return;
                }
                if (custom) custom.classList.add('hidden');
                var rounds = parseInt(card.getAttribute('data-rounds'), 10);
                var difficulty = card.getAttribute('data-difficulty');
                var timer = parseInt(card.getAttribute('data-timer'), 10);
                var lightningAttr = card.getAttribute('data-lightning');
                var lightning = lightningAttr == null ? null : lightningAttr === '1';
                var hotSeatAttr = card.getAttribute('data-hot-seat');
                var hotSeat = hotSeatAttr == null ? null : hotSeatAttr === '1';
                var powerupsAttr = card.getAttribute('data-powerups');
                var powerups = powerupsAttr == null ? null : powerupsAttr === '1';
                var wagerAttr = card.getAttribute('data-wager');
                var wager = wagerAttr == null ? null : wagerAttr === '1';
                var autoAdvanceAttr = card.getAttribute('data-auto-advance');
                var autoAdvance = autoAdvanceAttr == null ? null : parseInt(autoAdvanceAttr, 10);
                _applyPreset(
                    rounds, difficulty, timer, lightning, hotSeat, powerups, wager,
                    autoAdvance
                );
            });
        });
    }

    // #1406: a phone-lobby start replays the server's last_settings (#1329),
    // but the "Next game" card reads this form (#1402). So when the host goes
    // back to the lobby ("Open lobby" or the return button) the form's packs,
    // rounds and rules are pushed: the same fields start_game carries, minus
    // the tts/house blocks the lobby pushes own. Any start then runs what the
    // card shows.
    function _pushLobbySettings() {
        var payload = _buildStartGamePayload();
        delete payload.tts;
        delete payload.house;
        _c._sendLobbyPush('set_lobby_settings', payload);
    }

    function run1() {
        _c.on(_c.els.startGameBtn, 'click', _pushLobbySettings);
        _c.on(_c.els.setupLobbyReturnBtn, 'click', _pushLobbySettings);
        _wireSetupHeroAndPresets();
        // Initial hero summary paint
        updateHeroSummary();
        markActivePreset();

        setupCategoryChips(_c.els.categoryChips);
        setupThemeTabs();
        paintP1Icons();
        paintUiIcons();
        setupFeaturedSpotlight();
        // Initial scaling pass — paints spotlight/tabs once we know the
        // visible-pack-count for the default language.
        updatePackUIScaling(typeof _c.selectedLanguage === 'string' ? _c.selectedLanguage : 'de');
        buildHeroPackChips();
        // #890: first paint — the restored selection may already be estimate-only.
        applyEstimateOnlyModeGate();
        setupChips(_c.els.difficultyChips, function (v) {
            selectedDifficulty = v;
            // Carry the pick to the game right away so the lobby the guests are
            // sitting in re-renders, instead of showing the last game's until
            // start_game (#851).
            _c._pushDifficulty();
            updateSettingsSummary();
        });
        setupChips(_c.els.roundsChips, function (v) {
            if (v === 'custom') {
                var roundsInput = document.getElementById('rounds-custom-input');
                _setRounds(_clampRounds(roundsInput && roundsInput.value, selectedRounds), true);
                if (roundsInput) roundsInput.focus();
            } else {
                _setRounds(parseInt(v, 10));
            }
        });
        if (roundsCustomInput) {
            _c.on(roundsCustomInput, 'input', function () {
                var n = parseInt(roundsCustomInput.value, 10);
                _flagRoundsRange(roundsCustomInput);
                if (n >= ROUNDS_MIN && n <= ROUNDS_MAX) {
                    selectedRounds = n;
                    updateSettingsSummary();
                }
            });
            _c.on(roundsCustomInput, 'change', function () {
                _setRounds(_clampRounds(roundsCustomInput.value, selectedRounds), true);
                _flagRoundsRange(roundsCustomInput);
            });
        }
        // #1328: the Custom chip reveals a number field; presets and a lobby
        // restore go through _setTimer so a value without a chip lights Custom.
        setupChips(_c.els.timerChips, function (v) {
            if (v === 'custom') {
                var customInput = document.getElementById('timer-custom-input');
                _setTimer(_clampTimer(customInput && customInput.value, selectedTimer), true);
                if (customInput) customInput.focus();
            } else {
                _setTimer(parseInt(v, 10));
            }
        });
        if (timerCustomInput) {
            _c.on(timerCustomInput, 'input', function () {
                var n = parseInt(timerCustomInput.value, 10);
                _flagTimerRange(timerCustomInput);
                if (n >= TIMER_MIN && n <= TIMER_MAX) {
                    selectedTimer = n;
                    updateSettingsSummary();
                }
            });
            _c.on(timerCustomInput, 'change', function () {
                _setTimer(_clampTimer(timerCustomInput.value, selectedTimer), true);
                _flagTimerRange(timerCustomInput);
            });
        }
        if (lightningToggle) {
            selectedLightning = !!lightningToggle.checked;
            _c.on(lightningToggle, 'change', function () {
                selectedLightning = !!lightningToggle.checked;
                // #513: Lightning is part of a preset bundle now, so flipping it
                // by hand has to re-run the match — otherwise a kids run with
                // Lightning switched back on still reads "Mit Kindern".
                updateSettingsSummary();
            });
        }
        if (hotSeatToggle) {
            selectedHotSeat = !!hotSeatToggle.checked;
            _c.on(hotSeatToggle, 'change', function () {
                selectedHotSeat = !!hotSeatToggle.checked;
                updateSettingsSummary();
            });
        }
        if (powerupsToggle) {
            selectedPowerups = !!powerupsToggle.checked;
            _c.on(powerupsToggle, 'change', function () {
                selectedPowerups = !!powerupsToggle.checked;
                updateSettingsSummary();
            });
        }
        if (wagerToggle) {
            selectedWager = !!wagerToggle.checked;
            _c.on(wagerToggle, 'change', function () {
                selectedWager = !!wagerToggle.checked;
                updateSettingsSummary();
            });
        }
        if (autoAdvanceToggle) {
            _c.on(autoAdvanceToggle, 'change', function () {
                _setAutoAdvance(autoAdvanceToggle.checked ? _autoAdvanceChoice : 0);
                updateSettingsSummary();
            });
        }
        if (autoAdvanceChips) {
            autoAdvanceChips.querySelectorAll('.chip').forEach(function (chip) {
                _c.on(chip, 'click', function () {
                    _setAutoAdvance(_coerceAutoAdvance(chip.dataset.value));
                    updateSettingsSummary();
                });
            });
        }
    }

    var timerCustomInput = document.getElementById('timer-custom-input');
    var roundsCustomInput = document.getElementById('rounds-custom-input');
    // Lightning Round toggle (#285) — keep selectedLightning in sync with the
    // checkbox so the start payload reflects the host's choice.
    var lightningToggle = document.getElementById('lightning-enabled-toggle');
    // Hot Seat auction toggle (#616) — same sync, same bundle-rematch.
    var hotSeatToggle = document.getElementById('hot-seat-enabled-toggle');
    // Power-ups and the final-round wager (#742) — same sync, same
    // bundle-rematch as the two toggles above.
    var powerupsToggle = document.getElementById('powerups-enabled-toggle');
    var wagerToggle = document.getElementById('wager-enabled-toggle');
    // Auto-advance after the reveal (#1249): a toggle like the four above,
    // and the 30/60/90 s chips under it that only show while it is on.
    var autoAdvanceToggle = document.getElementById('auto-advance-toggle');
    var autoAdvanceChips = document.getElementById('auto-advance-chips');

    // ---- Renderers ----

    // Fallback for a roster entry without a server colour. The palette is
    // generated from design/tokens.json, the same list as PLAYER_COLORS in
    // game/palette.py (#1178), so the dot in the lobby card matches the dot
    // the player sees on their phone. Read on use (tokens.js leads
    // common.bundle.js, but the module should not depend on load order).
    function _lobbyPalette() {
        return (window.QuizifyTokens && window.QuizifyTokens.players) || ['var(--color-text-light)'];
    }

    // Minimum players required before "ready" — keep in sync with
    // the server (there is no server-side minimum: solo play allowed).
    // Used to flip the marquee text between "Waiting…" and "About to
    // start…" and to gate the Start Game button.
    var LOBBY_MIN_PLAYERS = 1;

    // The teams as of the last roster / snapshot / teams_update (#804). The
    // television has grouped its lobby by team since #365; the host screen
    // showed a flat name list, so the one person running the evening was the
    // only one in the room who could not see that the game is in team mode —
    // and therefore could not see why the Hot Seat and the final wager behave
    // differently. Kept beside the roster rather than derived from it, exactly
    // as dashboard.html does: a team can form or dissolve without the roster
    // changing at all.
    var _lobbyTeams = [];
    var _lastLobbyPlayers = [];

    /** True once at least one team exists — the server's ``team_mode``. */
    function isTeamMode() {
        return _lobbyTeams.length > 0;
    }

    /**
     * Adopt the teams carried by a roster/snapshot frame, then repaint (#804).
     *
     * ``player_joined`` / ``player_left`` / ``game_state`` all carry ``teams``
     * (a player leaving also leaves their team, #365), and ``teams_update``
     * fires when a team forms or dissolves with no roster change at all.
     */
    function setLobbyTeams(teams) {
        _lobbyTeams = Array.isArray(teams) ? teams : [];
        renderLobbyPlayers(_lastLobbyPlayers);
    }

    // #1213: "Settings" in the lobby keeps the server lobby (the players, the
    // phones, the TV) and only switches this page to setup. While that lobby
    // has players, the setup screen says so and offers the way back. Driven by
    // the roster, so a reload on setup with an open lobby (the back button
    // forgets the lobby view, not the lobby) shows it from the first frame.
    function _renderSetupLobbyOpen() {
        var open = _c.currentPhase === 'LOBBY' && playerCount > 0;
        _c.els.setupLobbyOpen.classList.toggle('hidden', !open);
        if (_c.els.setupLobbyOpenText) {
            // The params ride on the element so a language switch re-renders it.
            var params = { count: playerCount };
            _c.els.setupLobbyOpenText.setAttribute('data-i18n-params', JSON.stringify(params));
            _c.els.setupLobbyOpenText.textContent = _c._t('setup.lobbyStillOpen', params);
        }
    }

    function renderLobbyPlayers(players) {
        var list = window.QuizifyRenderShared.rosterList(players);
        // #1182 L8: the first roster replaces the skeleton (innerHTML below).
        if (_c.els.lobbyPlayerChips) _c.els.lobbyPlayerChips.removeAttribute('aria-busy');
        _lastLobbyPlayers = list;
        // #1585: a guest inside the 5 s undo window is already gone from this
        // page (count, marquee, teams) but still on the server. Kept in
        // _lastLobbyPlayers so Undo can paint them back without a round trip.
        // If the roster arrives without them, they left on their own: the
        // pending kick has nothing left to do, so it ends without a word.
        var pendingKick = _c.pendingKickName();
        // #1592: the team groups name their members themselves.
        var teams = _lobbyTeams;
        if (pendingKick) {
            var stillHere = list.some(function (p) {
                return (typeof p === 'string' ? p : (p && p.name)) === pendingKick;
            });
            if (stillHere) {
                list = list.filter(function (p) {
                    return (typeof p === 'string' ? p : (p && p.name)) !== pendingKick;
                });
                teams = window.QuizifyRenderShared.teamsWithout(teams, pendingKick);
            } else {
                _c.dropPendingKick();
            }
        }
        playerCount = list.length;

        var isReady = playerCount >= LOBBY_MIN_PLAYERS;

        // Marquee text — "Waiting…" until min reached, then "About to start…"
        var marqueeEl = document.getElementById('lobby-marquee');
        if (marqueeEl) {
            marqueeEl.textContent = _c._t(isReady ? 'lobby.marqueeReady' : 'lobby.marqueeWaiting');
        }

        // Countdown line under the QR row. Once we're at threshold we
        // hide it entirely — "Ready at 1 player · still need 0 more" is
        // noise once the Start button is visible.
        var countdownEl = document.getElementById('lobby-countdown');
        var missingEl = document.getElementById('lobby-missing-players');
        if (missingEl) {
            // #1177: one sentence with a plural rule, not four fragments
            // around two numbers ("noch 2 fehlt", "faltan 1 más"). The params
            // ride on the element so a language switch re-renders it.
            var missingParams = { count: Math.max(0, LOBBY_MIN_PLAYERS - playerCount) };
            missingEl.setAttribute('data-i18n-params', JSON.stringify(missingParams));
            missingEl.textContent = _c._t('lobby.missingPlayers', missingParams);
        }
        if (countdownEl) {
            countdownEl.classList.toggle('is-ready', isReady);
            // #706: at LOBBY_MIN_PLAYERS = 1 the only state that shows this
            // line is the empty lobby, where it reads "Ready at 1 players ·
            // still need 1 more" — a plural for one and a countdown for a
            // threshold nobody is waiting on. The marquee already says the
            // room is waiting. Kept in the markup for a higher threshold.
            var worthShowing = LOBBY_MIN_PLAYERS > 1 && !isReady;
            countdownEl.classList.toggle('hidden', !worthShowing);
        }

        if (_c.els.startGameplayBtn) {
            // Gated on min-players: shows as soon as we can run a round.
            _c.els.startGameplayBtn.classList.toggle('hidden', !isReady);
        }

        // Once the admin has joined as a player, swap the "Als Spieler
        // beitreten" button into a static confirmation chip so they see
        // they're registered and can't accidentally re-join under a
        // different name. We don't strictly need the server state here —
        // _adminJoinedAs is set the moment we send the join message — but
        // we double-check the roster so the chip survives a reload.
        if (_c.els.participateBtn && _c._adminJoinedAs) {
            // #244: disable the "Join as Player" control the moment the admin
            // has claimed a player slot — don't wait for the roster broadcast
            // to round-trip, otherwise there's a window where a second tap
            // creates a duplicate player. The confirmation chip ("Joined as
            // …") still requires roster confirmation so it survives a reload.
            _c.els.participateBtn.disabled = true;
            var rosterHasMe = list.some(function (p) {
                var n = typeof p === 'string' ? p : (p && p.name);
                return n === _c._adminJoinedAs;
            });
            if (rosterHasMe) {
                _c.els.participateBtn.classList.add('is-joined');
                _c.els.participateBtn.innerHTML =
                    '<span class="btn-icon" aria-hidden="true">✓</span>' +
                    '<span>' + QuizifyUtils.escapeHtml(_c._t('admin.joinedAs', { name: _c._adminJoinedAs })) + '</span>';
            }
        }
        if (_c.els.setupLobbyOpen) _renderSetupLobbyOpen();
        if (_c.els.lobbyPlayersEmpty) {
            _c.els.lobbyPlayersEmpty.classList.toggle('hidden', playerCount > 0);
        }
        if (_c.els.lobbyPlayerChips) {
            var hostBadge = '<span class="host-badge" title="'
                + QuizifyUtils.escapeHtml(_c._t('admin.hostBadge') || 'Host')
                + '" aria-label="'
                + QuizifyUtils.escapeHtml(_c._t('admin.hostBadge') || 'Host')
                + '">👑</span>';
            var card = function (p, idx) {
                    var name = typeof p === 'string' ? p : (p.name || p);
                    var isAdmin = typeof p === 'object' && p && p.is_admin;
                    var palette = _lobbyPalette();
                    var fallbackColor = palette[idx % palette.length];
                    // #312 defense-in-depth: p.color is server-provided and is
                    // injected into a style="background:..." attribute. Accept
                    // only a strict #rrggbb hex; otherwise fall back to the
                    // palette so a hostile value can't break out of the style.
                    var rawColor = (typeof p === 'object' && p && p.color) ? p.color : '';
                    var color = /^#[0-9a-fA-F]{6}$/.test(rawColor)
                        ? rawColor
                        : fallbackColor;
                    var initial = (name || '?').charAt(0).toUpperCase();
                    var kickBtn = isAdmin
                        ? ''
                        : '<button type="button" class="player-chip-kick" data-kick-name="'
                            + QuizifyUtils.escapeHtml(name)
                            + '" aria-label="'
                            + QuizifyUtils.escapeHtml(_c._t('admin.kickPlayer') || ('Remove ' + name))
                            + '" title="'
                            + QuizifyUtils.escapeHtml(_c._t('admin.kickPlayer') || ('Remove ' + name))
                            + '">&times;</button>';
                    return '<div class="lobby-e-row-card' + (isAdmin ? ' is-host' : '') + '">'
                        + '<span class="dot" style="background:' + color + '">' + QuizifyUtils.escapeHtml(initial) + '</span>'
                        + '<span class="name">' + QuizifyUtils.escapeHtml(name) + '</span>'
                        + (isAdmin ? hostBadge : '')
                        + kickBtn
                        + '</div>';
            };

            if (!teams.length) {
                _c.els.lobbyPlayerChips.innerHTML = list.map(card).join('');
            } else {
                // Same grouping the television has used since #365 — which is
                // what the comment here used to say instead of sharing it.
                // #787 moved it to render-shared.js; the card, the palette
                // index and the #312 colour validation stay this page's.
                _c.els.lobbyPlayerChips.innerHTML =
                    window.QuizifyRenderShared.teamGroupedRosterHtml(list, teams, {
                        entry: card,
                        groupClass: 'lobby-e-team',
                        nameClass: 'lobby-e-team-name',
                        sizeClass: 'lobby-e-team-size'
                    });
            }
            // Single delegated click handler — re-attaching per render is fine
            // because innerHTML wipes the previous listeners with the nodes.
            _c.els.lobbyPlayerChips.querySelectorAll('.player-chip-kick').forEach(function (btn) {
                btn.addEventListener('click', function (ev) {
                    ev.stopPropagation();
                    var name = btn.getAttribute('data-kick-name');
                    if (!name) return;
                    // #1585: gone at once, with 5 s to undo (was the #480
                    // confirm sheet).
                    _c.kickWithUndo(name, btn);
                });
            });
        }
        applyTeamModeSetupNotes();
    }

    /**
     * Explain what teams do to the two settings, before Start (#804).
     *
     * The Hot Seat and the final wager are chosen on the setup screen; the
     * teams are formed by the guests in the lobby, i.e. afterwards. So a host
     * who ticked both had no way to learn from the host screen that the room
     * had since split into teams, nor what that does to the two toggles —
     * which for the whole of #668/#669 was "switches them off", and is now
     * "the team bids and bets as one". Either way the host should read it
     * before Start rather than infer it from what does or does not happen.
     *
     * The note lives on the setup rows because that is where the promise was
     * made, and the lobby's "Settings" button leads straight back to it.
     */
    function applyTeamModeSetupNotes() {
        var on = isTeamMode();
        ['hot-seat-team-note', 'wager-team-note'].forEach(function (id) {
            var node = document.getElementById(id);
            if (node) node.classList.toggle('hidden', !on);
        });
    }

    // ---- QR Code ----
    var _qrInstance = null;
    function generateQR(url) {
        var container = document.getElementById('qr-container');
        if (!container) return;
        container.innerHTML = '';
        // #620: the address in plain text next to the code, always — not only
        // in the branch below where the QR library itself is missing. The
        // failure this covers is a phone that cannot reach the address, and
        // the code renders perfectly in that case.
        var urlEl = document.getElementById('admin-join-url');
        // location.host, not a scheme-stripping regex — see the note in
        // dashboard.html's renderLobbyQr and the #540 guard.
        if (urlEl) urlEl.textContent = window.location.host + '/quizify/player';
        if (typeof QRCode !== 'undefined') {
            _qrInstance = new QRCode(container, {
                text: url, width: 180, height: 180,
                colorDark: '#0b0e1a', colorLight: '#ffffff',
                correctLevel: QRCode.CorrectLevel.M,
            });
        } else {
            container.innerHTML = '<div style="padding:20px;word-break:break-all;font-size:var(--fs-1);">' + url + '</div>';
        }
    }

    // ---- Admin Join Modal (Start Game flow) ----

    function openAdminJoinModal() {
        // Registers the admin as a player only (game stays in LOBBY). Used by
        // the "Als Spieler beitreten" button; the title/subtitle/label come
        // from the static markup's join keys.
        var titleEl = document.getElementById('admin-join-modal-title');
        var subtitleEl = document.getElementById('admin-join-modal-subtitle');
        var btnLabelEl = document.getElementById('admin-join-btn-label');
        if (titleEl) titleEl.textContent = _c._t('admin.joinModalTitleJoin');
        if (subtitleEl) subtitleEl.textContent = _c._t('admin.joinModalSubtitleJoin');
        if (btnLabelEl) btnLabelEl.textContent = _c._t('admin.joinModalBtnJoin');
        if (_c.els.adminJoinModal) _c.els.adminJoinModal.classList.remove('hidden');
        if (_c.els.adminNameInput) {
            _c.els.adminNameInput.value = '';
            setTimeout(function() { _c.els.adminNameInput.focus(); }, 100);
        }
        if (_c.els.adminJoinBtn) _c.els.adminJoinBtn.disabled = true;
    }

    function closeAdminJoinModal() {
        if (_c.els.adminJoinModal) _c.els.adminJoinModal.classList.add('hidden');
    }


    function _readName() {
        var name = _c.els.adminNameInput ? _c.els.adminNameInput.value.trim() : '';
        if (!name) {
            if (_c.els.adminNameInput) {
                _c.els.adminNameInput.style.border = '2px solid var(--color-error)';
                setTimeout(function() { _c.els.adminNameInput.style.border = ''; }, 1500);
            }
            return null;
        }
        return name;
    }

    function _buildStartGamePayload() {
        var categoryPayload = selectedCategory === 'mixed'
            ? null
            : selectedCategory === 'multi'
                ? selectedCategories
                : selectedCategory;
        // Read the Lightning toggle live so a last-second flip is honoured even
        // if the change listener didn't fire (e.g. programmatic state).
        var lightningEl = document.getElementById('lightning-enabled-toggle');
        var lightningEnabled = lightningEl ? !!lightningEl.checked : selectedLightning;
        // Same live read for the Hot Seat auction (#616).
        var hotSeatEl = document.getElementById('hot-seat-enabled-toggle');
        var hotSeatEnabled = hotSeatEl ? !!hotSeatEl.checked : selectedHotSeat;
        // Same live read for power-ups and the final-round wager (#742).
        var powerupsEl = document.getElementById('powerups-enabled-toggle');
        var powerupsEnabled = powerupsEl ? !!powerupsEl.checked : selectedPowerups;
        var wagerEl = document.getElementById('wager-enabled-toggle');
        var wagerEnabled = wagerEl ? !!wagerEl.checked : selectedWager;
        // #1249: Off unless the toggle is on, whatever chip is lit.
        var autoAdvanceEl = document.getElementById('auto-advance-toggle');
        var autoAdvance = (autoAdvanceEl && !autoAdvanceEl.checked) ? 0 : selectedAutoAdvance;
        return {
            category: categoryPayload,
            difficulty: selectedDifficulty === 'mixed' ? null : selectedDifficulty,
            num_rounds: selectedRounds,
            language: _c.selectedLanguage,
            timer_duration: selectedTimer,
            lightning_enabled: lightningEnabled,
            hot_seat_enabled: hotSeatEnabled,
            powerups_enabled: powerupsEnabled,
            wager_enabled: wagerEnabled,
            auto_advance: autoAdvance,
            // TTS narration toggles (#281), read live from the inputs.
            tts: _c.house._readTtsConfig(),
            // House Plays Along config (#494), read live from the inputs.
            house: _c.house._readHouseConfig(),
        };
    }

    function doJoinAsPlayer() {
        // Mode "join" \u2014 register the admin as a player on the SAME
        // WebSocket the admin page already holds, then stay on the
        // admin lobby. The admin sees the QR + roster + Spiel-starten
        // button as the host; the redirect to /quizify/player only
        // happens once they press Spiel starten (handled by the
        // phase-change branch in handleGameState).
        //
        // Previous behavior redirected immediately, which surprised
        // hosts who wanted to keep monitoring the lobby (QR for
        // late-joiners) before tipping into gameplay.
        var name = _readName();
        if (!name) return;

        if (_c.els.adminJoinBtn) {
            _c.els.adminJoinBtn.disabled = true;
            var btnLabelEl = document.getElementById('admin-join-btn-label');
            if (btnLabelEl) btnLabelEl.textContent = _c._t('admin.starting');
        }

        // Mark that the admin claims this name as their player slot;
        // handleGameState reads this when the phase leaves LOBBY to
        // know it should redirect to /quizify/player so the admin can
        // actually answer questions.
        _c._adminJoinedAs = name;
        sessionStorage.setItem('quizify_admin_name', name);
        // #244: disable the trigger immediately so a fast second tap (before
        // the server's roster broadcast re-renders the lobby) can't open the
        // modal again and create a duplicate self-join.
        if (_c.els.participateBtn) _c.els.participateBtn.disabled = true;
        // #358: carry the admin session token so the server can authorise a
        // crown transfer from a stale (disconnected) admin slot — without it a
        // LAN client could seize the crown during a host reload.
        var _joinMsg = { name: name, is_admin: true };
        var _adminTok = QuizifyUtils.readAdminToken();
        if (_adminTok) _joinMsg.admin_token = _adminTok;
        _c.send('join', _joinMsg);
        closeAdminJoinModal();
    }

    function doStartGameNoJoin() {
        // Admin clicks "Spiel starten" without joining as a player.
        // Server starts the game with whichever players are in the
        // lobby; admin stays on /quizify/admin as the pure TV host
        // view. No leaderboard entry for admin.
        // #1585: a kick still inside its undo window goes out first, so the
        // guest the host removed does not start the game with everyone else.
        _c.flushPendingKick();
        _c.send('start_game', _buildStartGamePayload());
    }

    function _submitAdminModal() {
        doJoinAsPlayer();
    }

    function setupAdminJoinModal() {
        // Participate button — opens the modal in "join" mode (game
        // is in lobby, admin choosing to play along, no fresh start).
        _c.on(_c.els.participateBtn, 'click', function () {
            // #244: once the admin has self-joined as a player, re-tapping
            // must be a no-op — never open the modal again, otherwise the
            // host can create a duplicate/ghost player from one admin session.
            if (_c._adminJoinedAs) return;
            openAdminJoinModal();
        });
        _c.on(_c.els.adminCancelBtn, 'click', closeAdminJoinModal);

        var backdrop = _c.els.adminJoinModal ? _c.els.adminJoinModal.querySelector('.modal-backdrop') : null;
        if (backdrop) backdrop.addEventListener('click', closeAdminJoinModal);

        _c.on(_c.els.adminNameInput, 'input', function () {
            // Use the shared validator (utils.js) so the admin self-join
            // modal enforces the exact same name rule + limit as the player
            // join flow — no second hardcoded `length > 20` to drift.
            var result = window.QuizifyUtils.validateName(this.value);
            if (_c.els.adminJoinBtn) _c.els.adminJoinBtn.disabled = !result.valid;
            // Surface the (now localised) error in the dedicated slot —
            // only when the field is non-empty but invalid (i.e. too long);
            // an empty field just disables the button without nagging.
            var errEl = document.getElementById('admin-name-error');
            if (errEl) {
                if (!result.valid && this.value.trim()) {
                    errEl.textContent = result.error;
                    errEl.classList.remove('hidden');
                } else {
                    errEl.textContent = '';
                    errEl.classList.add('hidden');
                }
            }
        });

        _c.on(_c.els.adminNameInput, 'keydown', function (e) {
            if (e.key === 'Enter' && _c.els.adminJoinBtn && !_c.els.adminJoinBtn.disabled) {
                _submitAdminModal();
            }
        });

        _c.on(_c.els.adminJoinBtn, 'click', _submitAdminModal);
    }

    function bind(ctx) {
        if (!ctx || typeof ctx !== 'object') {
            throw new Error('QuizifyAdminSetup.bind(ctx): a context object is required');
        }
        var missing = REQUIRED.filter(function (k) { return ctx[k] === undefined || ctx[k] === null; });
        if (missing.length) {
            throw new Error('QuizifyAdminSetup.bind(ctx): missing collaborator(s): ' + missing.join(', '));
        }
        _c = ctx;
        _bound = true;
    }

    window.QuizifyAdminSetup = {
        bind: bind,
        run1: _guarded(run1),
        get selectedRounds() { return selectedRounds; },
        set selectedRounds(v) { selectedRounds = v; },
        get selectedDifficulty() { return selectedDifficulty; },
        set selectedDifficulty(v) { selectedDifficulty = v; },
        get selectedTimer() { return selectedTimer; },
        set selectedTimer(v) { selectedTimer = v; },
        get selectedLightning() { return selectedLightning; },
        set selectedLightning(v) { selectedLightning = v; },
        get selectedHotSeat() { return selectedHotSeat; },
        set selectedHotSeat(v) { selectedHotSeat = v; },
        get selectedPowerups() { return selectedPowerups; },
        set selectedPowerups(v) { selectedPowerups = v; },
        get selectedWager() { return selectedWager; },
        set selectedWager(v) { selectedWager = v; },
        get selectedAutoAdvance() { return selectedAutoAdvance; },
        set selectedAutoAdvance(v) { selectedAutoAdvance = v; },
        get selectedCategories() { return selectedCategories; },
        set selectedCategories(v) { selectedCategories = v; },
        _applyCustomPreset: _guarded(_applyCustomPreset),
        get selectedCategory() { return selectedCategory; },
        set selectedCategory(v) { selectedCategory = v; },
        updatePackUIScaling: _guarded(updatePackUIScaling),
        buildHeroPackChips: _guarded(buildHeroPackChips),
        updateSettingsSummary: _guarded(updateSettingsSummary),
        updateCategorySummary: _guarded(updateCategorySummary),
        setupChips: _guarded(setupChips),
        closeAdminJoinModal: _guarded(closeAdminJoinModal),
        get _lobbyTeams() { return _lobbyTeams; },
        set _lobbyTeams(v) { _lobbyTeams = v; },
        renderLobbyPlayers: _guarded(renderLobbyPlayers),
        rerenderLobbyPlayers: _guarded(function rerenderLobbyPlayers() { renderLobbyPlayers(_lastLobbyPlayers); }),
        setLobbyTeams: _guarded(setLobbyTeams),
        get _presetsLoaded() { return _presetsLoaded; },
        set _presetsLoaded(v) { _presetsLoaded = v; },
        _loadCustomPresets: _guarded(_loadCustomPresets),
        _renderNextGameCard: _guarded(_renderNextGameCard),
        _packsEditedByHost: _guarded(_packsEditedByHost),
        _worldCupChipForLang: _guarded(_worldCupChipForLang),
        _heroFeatureChipForLang: _guarded(_heroFeatureChipForLang),
        syncHeroFeatureCardState: _guarded(syncHeroFeatureCardState),
        syncHeroPackChips: _guarded(syncHeroPackChips),
        doStartGameNoJoin: _guarded(doStartGameNoJoin),
        generateQR: _guarded(generateQR),
        setupAdminJoinModal: _guarded(setupAdminJoinModal),
        applySeasonalBadges: _guarded(applySeasonalBadges),
    };
})();
