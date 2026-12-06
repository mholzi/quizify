/**
 * Quizify — Admin panel: house panel (#1344). TTS narration, House Plays
 * Along presets, volume / quiet evening and the room matrix.
 */

(function () {
    'use strict';

    // Wired by admin.js through bind(): the core owns this and hands it over.
    var _sendLobbyPush;
    var _t;
    var _adminFetch;
    var on;
    var send;


    // TTS narration toggles (#281). Master switch defaults OFF; the per-event
    // toggles default ON. Persisted across reloads in localStorage so the host
    // keeps their preference. The values ride start_game (_readTtsConfig).
    // NB: these constants must be assigned BEFORE _initTtsToggles() runs — the
    // init call executes here at top-level, ahead of the helper block below, so
    // a later `var TTS_DEFAULTS = …` would still read as undefined here (#281).
    // #1185 P10: the room matrix's state. Which channels exist is learnt from
    // the entity lists; a missing one greys its column.
    var _roomChannels = { voice: true, light: true, sound: true };
    var VOICE_CELLS = ['question', 'reveal', 'standings', 'join', 'countdown', 'milestone', 'options'];
    var HOUSE_CELLS = ['light_question', 'light_countdown', 'light_reveal', 'light_streak',
        'light_winner', 'sfx_correct', 'sfx_streak', 'sfx_winner'];
    var TTS_STORAGE_KEY = 'quizify_tts';
    var TTS_DEFAULTS = {
        enabled: false,
        announce_question: true,
        announce_options: true,
        announce_reveal: true,
        announce_standings: true,
        announce_join: true,
        // #1185: off out of the box — the phones tick and the lights breathe
        // in the last seconds already; a third countdown was one too many.
        announce_countdown: false,
        announce_milestone: true,
        // Per-game entity overrides (#281). Empty string → fall back to the
        // integration-options default entities on the server.
        tts_entity: '',
        media_player: '',
    };
    var _ttsEls = {};
    // Guard for the #281 tts-entities fetch: the endpoint is admin-token gated
    // (#356), but the panel first loads at page-init before the admin session
    // token arrives over the WebSocket — that first fetch 401s and the
    // dropdowns fall back to "None found". We refetch once the token lands
    // (handleGameState) and flip this flag on the first successful load so we
    // never refetch again.
    var _ttsEntitiesLoaded = false;

    function run1() {
        _initTtsToggles();
        // #1185 P6: the quiet evening. Lights only for the resting colour and the
        // winner run, the fanfare as the one sound; the voice says the question
        // and the reveal and nothing else; volume 30 %, lights at most 60 %.
        HOUSE_PRESETS.quiet_evening = {
            light_question: false, light_countdown: false, light_reveal: false,
            light_streak: false, light_winner: true, winner_scene: false,
            sfx_correct: false, sfx_wrong: false, sfx_streak: false, sfx_winner: true,
            lights_follow: true,
        };
        _initHouseToggles();
        _initRoomMatrix();
    }


    // House Plays Along (#494), Variant D "Presets". Master switch defaults OFF
    // (silent until the host opts in); the ten per-effect toggles default to the
    // "game_show" preset. Persisted in localStorage, pushed to the server on
    // every change + on ws.onopen (configure_house), and it also rides
    // start_game (_readHouseConfig → _buildStartGamePayload → house).
    // NB (same trap as TTS above): these constants must be assigned BEFORE
    // _initHouseToggles() runs — the init call executes here at top-level, ahead
    // of the helper block further down, so a later `var HOUSE_DEFAULTS = …` would
    // hoist but still read as undefined at this point.
    var HOUSE_STORAGE_KEY = 'quizify_house';
    // The ten per-effect booleans, in DOM order. `preset` is frontend-only —
    // the backend only ever receives resolved booleans.
    var HOUSE_EFFECT_KEYS = [
        'light_question', 'light_countdown', 'light_reveal', 'light_streak',
        'light_winner', 'winner_scene',
        'sfx_correct', 'sfx_wrong', 'sfx_streak', 'sfx_winner',
        // #1185: the resting colour has its own switch — "house off" and
        // "events only" leave the lights exactly as they are.
        'lights_follow',
    ];
    // preset → the exact effect-toggle set it writes. `events_only` turns every
    // effect off on purpose: the quizify_* HA events still fire, so the host can
    // drive their own automations.
    // #1185 P10: "Cozy glow" made way for the quiet evening; a stored cozy
    // setup simply reads as "custom" now. "Off" is handled on its own — it
    // switches both masters off and writes no cell.
    var HOUSE_PRESETS = {
        game_show: {
            light_question: true, light_countdown: true, light_reveal: true,
            light_streak: true, light_winner: true, winner_scene: true,
            sfx_correct: true, sfx_wrong: true, sfx_streak: true, sfx_winner: true,
            lights_follow: true,
        },
        events_only: {
            light_question: false, light_countdown: false, light_reveal: false,
            light_streak: false, light_winner: false, winner_scene: false,
            sfx_correct: false, sfx_wrong: false, sfx_streak: false, sfx_winner: false,
            lights_follow: false,
        },
    };
    var QUIET_EVENING_TTS = {
        question: true, options: false, reveal: true, standings: false,
        join: false, countdown: false, milestone: false,
    };
    // The game show's voice: everything but the spoken countdown (#1185 P4).
    var GAME_SHOW_TTS = {
        question: true, options: true, reveal: true, standings: true,
        join: true, countdown: false, milestone: true,
    };
    var QUIET_EVENING_VOLUME = 30;
    var QUIET_EVENING_BRIGHTNESS = 60;
    // From this hour on (host device clock) the setup suggests it.
    var QUIET_EVENING_FROM_HOUR = 21;
    // preset id → the i18n key of the one-line hint under the segmented control.
    var HOUSE_PRESET_HINTS = {
        off: 'setup.house.hintOff',
        quiet_evening: 'setup.house.hintQuiet',
        game_show: 'setup.house.hintGameShow',
        events_only: 'setup.house.hintEvents',
        custom: 'setup.house.hintCustom',
    };
    var HOUSE_DEFAULTS = {
        enabled: false,
        preset: 'game_show',
        light_question: true, light_countdown: true, light_reveal: true,
        light_streak: true, light_winner: true, winner_scene: true,
        sfx_correct: true, sfx_wrong: true, sfx_streak: true, sfx_winner: true,
        lights_follow: true,
        // #1185 P6: null until the host moves the slider — then Quizify sets
        // the speaker to it before each line. The brightness ceiling is only
        // set by the quiet evening.
        volume: null,
        light_max_brightness: null,
        // Per-game entity overrides. [] / '' → fall back to the config-entry
        // values on the server; never send a placeholder string.
        light_entities: [],
        media_player: '',
        winner_scene_entity: '',
    };
    var _houseEls = {};
    // Currently selected preset ('cozy_glow' | 'game_show' | 'events_only' |
    // 'custom'). 'custom' = no segment highlighted.
    var _housePreset = HOUSE_DEFAULTS.preset;
    // Last known-good config. The entity pickers populate asynchronously (the
    // lists arrive on the admin-connect frame), so until they have rendered,
    // _readHouseConfig() must fall back to the persisted entity selection
    // instead of reporting an empty one and silently wiping it.
    var _houseSaved = null;
    var _houseLightsRendered = false;
    var _houseEntitiesLoaded = false;

    // TTS narration (#281) state (TTS_STORAGE_KEY / TTS_DEFAULTS / _ttsEls) is
    // declared earlier — before _initTtsToggles() runs at init.

    function _loadTtsConfig() {
        var cfg = {
            enabled: TTS_DEFAULTS.enabled,
            announce_question: TTS_DEFAULTS.announce_question,
            announce_options: TTS_DEFAULTS.announce_options,
            announce_reveal: TTS_DEFAULTS.announce_reveal,
            announce_standings: TTS_DEFAULTS.announce_standings,
            announce_join: TTS_DEFAULTS.announce_join,
            announce_countdown: TTS_DEFAULTS.announce_countdown,
            announce_milestone: TTS_DEFAULTS.announce_milestone,
            tts_entity: TTS_DEFAULTS.tts_entity,
            media_player: TTS_DEFAULTS.media_player,
        };
        try {
            var raw = localStorage.getItem(TTS_STORAGE_KEY);
            if (raw) {
                var saved = JSON.parse(raw);
                if (saved && typeof saved === 'object') {
                    if (typeof saved.enabled === 'boolean') cfg.enabled = saved.enabled;
                    if (typeof saved.announce_question === 'boolean') cfg.announce_question = saved.announce_question;
                    if (typeof saved.announce_options === 'boolean') cfg.announce_options = saved.announce_options;
                    if (typeof saved.announce_reveal === 'boolean') cfg.announce_reveal = saved.announce_reveal;
                    if (typeof saved.announce_standings === 'boolean') cfg.announce_standings = saved.announce_standings;
                    if (typeof saved.announce_join === 'boolean') cfg.announce_join = saved.announce_join;
                    if (typeof saved.announce_countdown === 'boolean') cfg.announce_countdown = saved.announce_countdown;
                    if (typeof saved.announce_milestone === 'boolean') cfg.announce_milestone = saved.announce_milestone;
                    if (typeof saved.tts_entity === 'string') cfg.tts_entity = saved.tts_entity;
                    if (typeof saved.media_player === 'string') cfg.media_player = saved.media_player;
                }
            }
        } catch (e) { /* malformed/unavailable storage — fall back to defaults */ }
        return cfg;
    }

    function _saveTtsConfig() {
        var cfg = _readTtsConfig();
        try {
            localStorage.setItem(TTS_STORAGE_KEY, JSON.stringify(cfg));
        } catch (e) { /* storage unavailable — preference is session-only */ }
        // Push to the server too so the announcer is configured during the
        // pre-game lobby (player-join narration fires before start_game) (#281).
        _pushTtsConfig(cfg);
        _syncTtsChildState();
    }

    // Send the current TTS config to the server (no-op until the server has
    // confirmed this socket as the host — the confirmation replays it, #1201).
    function _pushTtsConfig(cfg) {
        _sendLobbyPush('configure_tts', cfg || _readTtsConfig());
    }

    // Variant B (#281): dim + disable the child event toggles when the master
    // switch is off, so the master→child hierarchy is unmistakable.
    // #1185 P10: the voice column dims while the voice is off, but its cells
    // stay tappable — turning one on is how the host turns the voice back on.
    function _syncTtsChildState() {
        _syncRoomMatrix();
    }

    function _readTtsConfig() {
        return {
            enabled: _ttsEls.enable ? !!_ttsEls.enable.checked : TTS_DEFAULTS.enabled,
            announce_question: _ttsEls.question ? !!_ttsEls.question.checked : TTS_DEFAULTS.announce_question,
            announce_options: _ttsEls.options ? !!_ttsEls.options.checked : TTS_DEFAULTS.announce_options,
            announce_reveal: _ttsEls.reveal ? !!_ttsEls.reveal.checked : TTS_DEFAULTS.announce_reveal,
            announce_standings: _ttsEls.standings ? !!_ttsEls.standings.checked : TTS_DEFAULTS.announce_standings,
            announce_join: _ttsEls.join ? !!_ttsEls.join.checked : TTS_DEFAULTS.announce_join,
            announce_countdown: _ttsEls.countdown ? !!_ttsEls.countdown.checked : TTS_DEFAULTS.announce_countdown,
            announce_milestone: _ttsEls.milestone ? !!_ttsEls.milestone.checked : TTS_DEFAULTS.announce_milestone,
            tts_entity: _ttsEls.engine ? _ttsEls.engine.value : TTS_DEFAULTS.tts_entity,
            media_player: _ttsEls.speaker ? _ttsEls.speaker.value : TTS_DEFAULTS.media_player,
        };
    }

    // Fill a <select> with entity options, preserving (and restoring) the saved
    // selection. Graceful empty/error fallback: a single disabled "no entities"
    // option so the host knows to configure entities in HA (Beatify pattern).
    // `noneKey` overrides the i18n key of that fallback option (the House panel
    // (#494) passes its own); it defaults to the TTS key so the #281 callers
    // keep working unchanged.
    function _populateEntitySelect(sel, entities, savedValue, noneKey) {
        if (!sel) return;
        // The leading "Use default" option is authored in admin.html; keep it
        // and rebuild only the entity options after it.
        while (sel.options.length > 1) sel.remove(1);
        if (!entities || !entities.length) {
            var none = document.createElement('option');
            none.value = '';
            none.disabled = true;
            // #1182 L6: null is a failed fetch, [] is a host with none. A
            // host with 72 lights used to read "none found" and go looking
            // for the fault in Home Assistant.
            none.textContent = entities === null
                ? _t('states.listError')
                : _t(noneKey || 'setup.tts.noentities');
            sel.appendChild(none);
            sel.value = '';
            return;
        }
        entities.forEach(function (ent) {
            var opt = document.createElement('option');
            opt.value = ent.entity_id;
            opt.textContent = ent.friendly_name || ent.entity_id;
            sel.appendChild(opt);
        });
        // Restore the saved selection if it still exists; else fall to default.
        if (savedValue && Array.prototype.some.call(sel.options, function (o) {
            return o.value === savedValue;
        })) {
            sel.value = savedValue;
        } else {
            sel.value = '';
        }
    }

    function _loadTtsEntities(cfg) {
        // #356: the tts-entities endpoint is admin-token gated. Send the
        // session token the admin page already holds.
        _adminFetch('/api/quizify/tts-entities')
            .then(function (resp) {
                // #1182: a 401 before the token lands is "not yet", not an
                // error; handleGameState refetches once the token is here.
                if (resp.status === 401) return 'auth';
                return resp.ok ? resp.json() : null;
            })
            .then(function (data) {
                if (data === 'auth') return;
                if (!data) {
                    // No token yet (401) or an error. Show the "None found"
                    // fallback WITHOUT marking loaded, so the refetch in
                    // handleGameState retries once the admin token arrives —
                    // but never over a list that already loaded (#524). A
                    // request that failed learned nothing about the host's
                    // entities and must not overwrite an answer that did.
                    if (_ttsEntitiesLoaded) return;
                    _populateEntitySelect(_ttsEls.engine, null, cfg.tts_entity);
                    _populateEntitySelect(_ttsEls.speaker, null, cfg.media_player);
                    return;
                }
                _ttsEntitiesLoaded = true;
                _populateEntitySelect(_ttsEls.engine, data.tts, cfg.tts_entity);
                _populateEntitySelect(_ttsEls.speaker, data.media_players, cfg.media_player);
            })
            .catch(function (e) {
                console.warn('[quizify] tts-entities fetch failed:', e);
                if (_ttsEntitiesLoaded) return;   // #524, see above
                _populateEntitySelect(_ttsEls.engine, null, cfg.tts_entity);
                _populateEntitySelect(_ttsEls.speaker, null, cfg.media_player);
            });
    }

    function _initTtsToggles() {
        _ttsEls = {
            enable: document.getElementById('tts-enable-toggle'),
            question: document.getElementById('tts-announce-question'),
            options: document.getElementById('tts-announce-options'),
            reveal: document.getElementById('tts-announce-reveal'),
            standings: document.getElementById('tts-announce-standings'),
            join: document.getElementById('tts-announce-join'),
            countdown: document.getElementById('tts-announce-countdown'),
            milestone: document.getElementById('tts-announce-milestone'),
            engine: document.getElementById('tts-engine-select'),
            // #525: one speaker for the whole game. The control moved out of
            // #tts-children (that container goes pointer-events:none when
            // narration is off, and this speaker also carries the House sound
            // effects), but it is still stored as quizify_tts.media_player —
            // the single source of truth both panels resolve against.
            speaker: document.getElementById('game-speaker-select'),
        };
        var cfg = _loadTtsConfig();
        if (_ttsEls.enable) _ttsEls.enable.checked = cfg.enabled;
        if (_ttsEls.question) _ttsEls.question.checked = cfg.announce_question;
        if (_ttsEls.options) _ttsEls.options.checked = cfg.announce_options;
        if (_ttsEls.reveal) _ttsEls.reveal.checked = cfg.announce_reveal;
        if (_ttsEls.standings) _ttsEls.standings.checked = cfg.announce_standings;
        if (_ttsEls.join) _ttsEls.join.checked = cfg.announce_join;
        if (_ttsEls.countdown) _ttsEls.countdown.checked = cfg.announce_countdown;
        if (_ttsEls.milestone) _ttsEls.milestone.checked = cfg.announce_milestone;
        ['enable', 'question', 'options', 'reveal', 'standings', 'join', 'countdown', 'milestone', 'engine', 'speaker'].forEach(function (k) {
            if (_ttsEls[k]) on(_ttsEls[k], 'change', _saveTtsConfig);
        });
        // Reflect the master→child enabled/dimmed state (Variant B, #281).
        _syncTtsChildState();
        // NO entity fetch here (#524). The endpoint is admin-token gated and
        // the token only arrives over the WebSocket, so a fetch at page-init
        // can never carry one — sessionStorage is per-tab and empty on every
        // fresh tab, making the 401 a certainty rather than a risk. Its late
        // failure handler then repainted the "None found" fallback OVER the
        // lists the admin-connect frame had already delivered. The lists ride
        // that frame (#502); handleGameState populates them, and only an
        // older server without them falls back to the HTTP fetch — by which
        // point the token exists.
    }

    // ---- House Plays Along (#494), Variant D "Presets" ----
    // State (HOUSE_STORAGE_KEY / HOUSE_PRESETS / HOUSE_DEFAULTS / _houseEls / …)
    // is declared earlier — before _initHouseToggles() runs at init.

    function _loadHouseConfig() {
        var cfg = {
            enabled: HOUSE_DEFAULTS.enabled,
            preset: HOUSE_DEFAULTS.preset,
            light_entities: HOUSE_DEFAULTS.light_entities.slice(),
            media_player: HOUSE_DEFAULTS.media_player,
            winner_scene_entity: HOUSE_DEFAULTS.winner_scene_entity,
            volume: HOUSE_DEFAULTS.volume,
            light_max_brightness: HOUSE_DEFAULTS.light_max_brightness,
        };
        HOUSE_EFFECT_KEYS.forEach(function (k) { cfg[k] = HOUSE_DEFAULTS[k]; });
        try {
            var raw = localStorage.getItem(HOUSE_STORAGE_KEY);
            if (raw) {
                var saved = JSON.parse(raw);
                if (saved && typeof saved === 'object') {
                    if (typeof saved.enabled === 'boolean') cfg.enabled = saved.enabled;
                    HOUSE_EFFECT_KEYS.forEach(function (k) {
                        if (typeof saved[k] === 'boolean') cfg[k] = saved[k];
                    });
                    if (Array.isArray(saved.light_entities)) {
                        cfg.light_entities = saved.light_entities.filter(function (e) {
                            return typeof e === 'string' && e;
                        });
                    }
                    // #525: `media_player_override` is authoritative once it
                    // exists. A setup written before this change only has the
                    // legacy `media_player`, which held a resolved speaker —
                    // read it as the candidate override and let
                    // _migrateSpeakerSplit decide whether it means anything.
                    if (typeof saved.media_player_override === 'string') {
                        cfg.media_player = saved.media_player_override;
                    } else if (typeof saved.media_player === 'string') {
                        cfg.media_player = saved.media_player;
                    }
                    if (typeof saved.winner_scene_entity === 'string') {
                        cfg.winner_scene_entity = saved.winner_scene_entity;
                    }
                    if (typeof saved.volume === 'number') cfg.volume = saved.volume;
                    if (typeof saved.light_max_brightness === 'number') {
                        cfg.light_max_brightness = saved.light_max_brightness;
                    }
                }
            }
        } catch (e) { /* malformed/unavailable storage — fall back to defaults */ }
        // The stored `preset` is never trusted: it is derived from the toggles,
        // so a hand-edited storage entry can't show a preset that doesn't match.
        cfg.preset = _detectHousePreset(cfg);
        return cfg;
    }

    function _saveHouseConfig() {
        var cfg = _readHouseConfig();
        _houseSaved = cfg;
        try {
            // #525: persist the OVERRIDE, not the resolved speaker. Storing the
            // resolved value would look like a deliberate second speaker on the
            // next page load: change the game speaker afterwards and the two
            // stored values diverge, so the migration would resurrect a split
            // the host never asked for. `media_player` stays in the object for
            // the server payload; `media_player_override` is what survives.
            var stored = {};
            Object.keys(cfg).forEach(function (k) { stored[k] = cfg[k]; });
            stored.media_player_override = _rawHouseSpeakerOverride();
            localStorage.setItem(HOUSE_STORAGE_KEY, JSON.stringify(stored));
        } catch (e) { /* storage unavailable — preference is session-only */ }
        // Push to the server too, so the effects are configured during the
        // pre-game lobby (before start_game) (#494).
        _pushHouseConfig(cfg);
        _syncHouseChildState();
    }

    // Send the current house config to the server (no-op until the server has
    // confirmed this socket as the host — the confirmation replays it, #1201).
    function _pushHouseConfig(cfg) {
        _sendLobbyPush('configure_house', cfg || _readHouseConfig());
    }

    // Dim + disable everything below the master switch when it is off (same
    // .is-disabled pattern as _syncTtsChildState): presets, the advanced
    // section and the entity pickers.
    function _syncHouseChildState() {
        _syncRoomMatrix();
        var on = _houseEls.enable ? !!_houseEls.enable.checked : false;
        var sub = _houseEls.children;
        if (sub) {
            sub.classList.toggle('is-disabled', !on);
            sub.querySelectorAll('input, select, button').forEach(function (el) {
                el.disabled = !on;
            });
        }
    }

    // Which preset (if any) does this exact set of effect toggles match?
    // Returns 'custom' when it matches none.
    function _detectHousePreset(cfg) {
        var voiceOn = _ttsEls && _ttsEls.enable ? !!_ttsEls.enable.checked : !!_loadTtsConfig().enabled;
        if (!cfg.enabled && !voiceOn) return 'off';
        var names = Object.keys(HOUSE_PRESETS);
        for (var i = 0; i < names.length; i++) {
            var map = HOUSE_PRESETS[names[i]];
            var hit = HOUSE_EFFECT_KEYS.every(function (k) {
                return !!cfg[k] === !!map[k];
            });
            if (hit) return names[i];
        }
        return 'custom';
    }

    // Highlight the segment for `preset` ('custom' → none highlighted) and
    // swap the one-line hint under the control. The hint keeps a live
    // data-i18n attribute so a mid-session language switch re-translates it.
    function _setHousePresetActive(preset) {
        _housePreset = preset;
        if (_houseEls.presets) {
            _houseEls.presets.querySelectorAll('.setup-house-preset').forEach(function (btn) {
                var isOn = btn.dataset.preset === preset;
                btn.classList.toggle('is-active', isOn);
                btn.setAttribute('aria-pressed', isOn ? 'true' : 'false');
            });
        }
        _syncEveningChip();
        var hintKey = HOUSE_PRESET_HINTS[preset] || HOUSE_PRESET_HINTS.custom;
        if (_houseEls.presetHint) {
            _houseEls.presetHint.setAttribute('data-i18n', hintKey);
            _houseEls.presetHint.textContent = _t(hintKey);
        }
    }

    // Tapping a preset writes the WHOLE effect-toggle set. The entity pickers
    // are untouched — a preset only ever decides which effects fire.
    function _applyHousePreset(preset) {
        if (preset === 'off') {
            // Off means off (#1185 P3): voice, lights, sound and events.
            if (_ttsEls.enable) _ttsEls.enable.checked = false;
            if (_houseEls.enable) _houseEls.enable.checked = false;
            _saveTtsConfig();
            _setHousePresetActive('off');
            _saveHouseConfig();
            return;
        }
        var map = HOUSE_PRESETS[preset];
        if (!map) return;
        HOUSE_EFFECT_KEYS.forEach(function (k) {
            if (_houseEls[k]) _houseEls[k].checked = !!map[k];
        });
        if (_houseEls.enable) _houseEls.enable.checked = true;
        if (preset === 'quiet_evening') {
            // The voice and the volume belong to the quiet evening too.
            _applyPresetVoice(QUIET_EVENING_TTS);
            _setHouseVolume(QUIET_EVENING_VOLUME);
        } else if (preset === 'game_show') {
            _applyPresetVoice(GAME_SHOW_TTS);
        }
        _setHousePresetActive(preset);
        _saveHouseConfig();
    }

    // Any manual toggle in the advanced section re-derives the preset — which
    // is 'custom' unless the host happened to land exactly on a preset's map.
    // We never write toggles back here, so a manual choice is never overwritten.
    function _onHouseEffectChange() {
        var effects = {};
        HOUSE_EFFECT_KEYS.forEach(function (k) {
            effects[k] = _houseEls[k] ? !!_houseEls[k].checked : !!HOUSE_DEFAULTS[k];
        });
        _setHousePresetActive(_detectHousePreset(effects));
        _saveHouseConfig();
    }

    // #525: resolve the House speaker. An empty override follows the game-wide
    // speaker (step 7); a non-empty one wins. Kept as a function rather than an
    // inline `||` because both _readHouseConfig and the migration need the same
    // rule, and getting the two out of step is precisely the class of bug this
    // issue was about.
    function _resolveHouseSpeaker(override) {
        if (override) return override;
        return _ttsEls && _ttsEls.speaker
            ? _ttsEls.speaker.value
            : (_loadTtsConfig().media_player || '');
    }

    // The RAW override, before _resolveHouseSpeaker folds in the game speaker.
    // Restoring the picker must use this: feeding it the resolved value would
    // pre-select the game speaker as an explicit override and turn "follow"
    // into a split on the next save — the very divergence this issue removed.
    function _rawHouseSpeakerOverride() {
        if (_houseEntitiesLoaded && _houseEls.speaker) return _houseEls.speaker.value;
        return (_houseSaved && _houseSaved.media_player) || '';
    }

    // #525 migration. Before this change the host answered the speaker question
    // twice, so a stored setup can legitimately hold two different values.
    // Folding the question into one control must not silently reassign one of
    // them: an existing divergence is kept as the override AND the disclosure
    // holding it is opened, so the split is visible rather than inherited in
    // the dark. A stored value that merely repeats the game speaker carries no
    // intent and is normalised to "follow".
    function _migrateSpeakerSplit() {
        if (!_houseEls.speaker) return;
        var ttsSpeaker = _loadTtsConfig().media_player || '';
        var houseSpeaker = (_houseSaved && _houseSaved.media_player) || '';
        if (!houseSpeaker || houseSpeaker === ttsSpeaker) {
            if (_houseSaved) _houseSaved.media_player = '';
            return;
        }
        _toggleHouseAdvanced(true);
    }

    function _toggleHouseAdvanced(force) {
        var btn = _houseEls.advBtn;
        var panel = _houseEls.advanced;
        if (!btn || !panel) return;
        var open = (force === undefined)
            ? btn.getAttribute('aria-expanded') !== 'true'
            : !!force;
        btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        panel.hidden = !open;
    }

    function _readHouseConfig() {
        var saved = _houseSaved || HOUSE_DEFAULTS;
        var cfg = {
            enabled: _houseEls.enable ? !!_houseEls.enable.checked : HOUSE_DEFAULTS.enabled,
            // Frontend-only — the backend ignores it.
            preset: _housePreset,
            // Until the pickers have been populated from the server they hold
            // no options yet, so read through to the persisted selection rather
            // than reporting an empty one (which would mean "use the
            // config-entry default" and silently drop the host's choice).
            light_entities: _houseLightsRendered
                ? _readHouseLightEntities()
                : (saved.light_entities || []).slice(),
            // #525: quizify_house.media_player is now an *override*, not a
            // second speaker question — empty means "follow the game speaker
            // from step 7". The server keeps receiving one resolved entity id,
            // so the wire format is unchanged; only the UI collapsed.
            media_player: _resolveHouseSpeaker(
                _houseEntitiesLoaded && _houseEls.speaker
                    ? _houseEls.speaker.value
                    : saved.media_player
            ),
            winner_scene_entity: _houseEntitiesLoaded && _houseEls.scene
                ? _houseEls.scene.value
                : saved.winner_scene_entity,
        };
        HOUSE_EFFECT_KEYS.forEach(function (k) {
            cfg[k] = _houseEls[k] ? !!_houseEls[k].checked : !!HOUSE_DEFAULTS[k];
        });
        cfg.volume = _houseVolume;
        cfg.light_max_brightness = _housePreset === 'quiet_evening' ? QUIET_EVENING_BRIGHTNESS : null;
        return cfg;
    }

    // ---- Volume + quiet evening (#1185 P6) ----
    // null = the host never moved the slider: the server leaves the speaker's
    // volume alone. Any number = set before each line, restored after.
    var _houseVolume = null;

    function _renderHouseVolume() {
        var el = _houseEls.volume;
        var out = _houseEls.volumeValue;
        if (el && _houseVolume !== null) el.value = String(_houseVolume);
        if (out) {
            if (_houseVolume === null) {
                out.setAttribute('data-i18n', 'setup.audio.volumeUntouched');
                out.textContent = _t('setup.audio.volumeUntouched');
            } else {
                out.removeAttribute('data-i18n');
                out.textContent = _houseVolume + ' %';
            }
        }
        if (_houseEls.volumeReset) _houseEls.volumeReset.hidden = _houseVolume === null;
    }

    function _setHouseVolume(value) {
        _houseVolume = value === null ? null : Math.max(0, Math.min(100, Math.round(Number(value) || 0)));
        _renderHouseVolume();
    }

    // The suggestion chip: after 21:00 on the host's own clock, while the
    // quiet evening is not already chosen. It suggests; only a tap switches.
    function _syncEveningChip() {
        var chip = _houseEls.eveningChip;
        if (!chip) return;
        var hour = new Date().getHours();
        var late = hour >= QUIET_EVENING_FROM_HOUR || hour < 5;
        chip.hidden = !(late && _housePreset !== 'quiet_evening');
    }

    function _applyPresetVoice(map) {
        Object.keys(map).forEach(function (k) {
            if (_ttsEls[k]) _ttsEls[k].checked = map[k];
        });
        if (_ttsEls.enable) _ttsEls.enable.checked = true;
        _saveTtsConfig();
    }

    // ---- The room matrix (#1185 P10) ----
    // Moment × channel over the same keys as before (state declared up top,
    // next to TTS_DEFAULTS, because the init calls run before this block).

    function _syncRoomMatrix() {
        var m = document.getElementById('room-matrix');
        if (!m) return;
        var voiceOn = _ttsEls.enable ? !!_ttsEls.enable.checked : false;
        var houseOn = _houseEls && _houseEls.enable ? !!_houseEls.enable.checked : false;
        m.classList.toggle('is-voice-off', !voiceOn);
        m.classList.toggle('is-house-off', !houseOn);
        m.classList.toggle('no-voice', !_roomChannels.voice);
        m.classList.toggle('no-light', !_roomChannels.light);
        m.classList.toggle('no-sound', !_roomChannels.sound);
    }

    function _setRoomChannel(col, available) {
        _roomChannels[col] = !!available;
        _syncRoomMatrix();
    }

    function _initRoomMatrix() {
        // A cell turned on wakes its column: the voice master for the voice,
        // the house master for light and sound. Attached after the save
        // handlers of the two init functions, so it saves again with the
        // master on.
        VOICE_CELLS.forEach(function (k) {
            if (!_ttsEls[k]) return;
            on(_ttsEls[k], 'change', function () {
                if (_ttsEls[k].checked && _ttsEls.enable && !_ttsEls.enable.checked) {
                    _ttsEls.enable.checked = true;
                    _saveTtsConfig();
                }
                _onHouseEffectChange();
            });
        });
        HOUSE_CELLS.forEach(function (k) {
            if (!_houseEls[k]) return;
            on(_houseEls[k], 'change', function () {
                if (k === 'sfx_correct' && _houseEls.sfx_wrong) {
                    // One cell for both stings.
                    _houseEls.sfx_wrong.checked = _houseEls.sfx_correct.checked;
                }
                if (_houseEls[k].checked && _houseEls.enable && !_houseEls.enable.checked) {
                    _houseEls.enable.checked = true;
                }
                _onHouseEffectChange();
            });
        });
        var m = document.getElementById('room-matrix');
        if (m) {
            m.querySelectorAll('.setup-matrix-setup').forEach(function (btn) {
                on(btn, 'click', function () {
                    _toggleHouseAdvanced(true);
                    if (_houseEls.advanced && _houseEls.advanced.scrollIntoView) {
                        _houseEls.advanced.scrollIntoView({ block: 'nearest' });
                    }
                });
            });
        }
        var probe = document.getElementById('house-probe-btn');
        if (probe) {
            on(probe, 'click', function () {
                // Plays one reveal with the settings above — voice, light and
                // sound — without a game. The server never fires bus events
                // for it, so no automation reacts to a probe.
                send('house_probe', {}, { quiet: true });
            });
        }
        _syncRoomMatrix();
    }

    function _readHouseLightEntities() {
        var box = _houseEls.lightList;
        if (!box) return [];
        var out = [];
        box.querySelectorAll('input[type="checkbox"]').forEach(function (cb) {
            if (cb.checked) out.push(cb.value);
        });
        return out;
    }

    // Multi-choice light picker: a scrollable checkbox list (a native
    // <select multiple> is miserable on a phone). Uses the shared
    // .toggle-compact / .toggle-switch-compact switch markup so it reads as
    // part of the same panel.
    function _renderHouseLightList(lights, savedValue) {
        var box = _houseEls.lightList;
        if (!box) return;
        var selected = savedValue || [];
        var on_ = _houseEls.enable ? !!_houseEls.enable.checked : false;
        box.textContent = '';
        if (lights === null) {
            // #1182 L6: the fetch failed. Say so, with a way to try again,
            // instead of "no lights found".
            var failed = document.createElement('div');
            failed.className = 'setup-house-empty';
            failed.setAttribute('role', 'alert');
            var msg = document.createElement('span');
            msg.setAttribute('data-i18n', 'states.listError');
            msg.textContent = _t('states.listError');
            var again = document.createElement('button');
            again.type = 'button';
            again.className = 'btn btn-secondary setup-house-retry';
            again.setAttribute('data-i18n', 'common.retry');
            again.textContent = _t('common.retry');
            on(again, 'click', function () {
                _loadHouseEntities(_readHouseConfig());
                if (!_ttsEntitiesLoaded) _loadTtsEntities(_readTtsConfig());
            });
            failed.appendChild(msg);
            failed.appendChild(again);
            box.appendChild(failed);
            return;
        }
        if (!lights.length) {
            var empty = document.createElement('div');
            empty.className = 'setup-house-empty';
            empty.setAttribute('data-i18n', 'setup.house.nolights');
            empty.textContent = _t('setup.house.nolights');
            box.appendChild(empty);
            // A real (if empty) list is "rendered": the host has no lights, so
            // an empty selection is the truth. A failed fetch passes null and
            // leaves the flag alone, so the saved selection survives.
            _houseLightsRendered = Array.isArray(lights);
            return;
        }
        lights.forEach(function (ent, i) {
            var cbId = 'house-light-cb-' + i;
            var label = document.createElement('label');
            label.className = 'toggle-compact setup-house-toggle setup-house-light';
            label.setAttribute('for', cbId);
            var cb = document.createElement('input');
            cb.type = 'checkbox';
            cb.id = cbId;
            cb.value = ent.entity_id;
            cb.checked = selected.indexOf(ent.entity_id) !== -1;
            cb.disabled = !on_;
            var sw = document.createElement('span');
            sw.className = 'toggle-switch-compact';
            sw.setAttribute('aria-hidden', 'true');
            var txt = document.createElement('span');
            txt.className = 'toggle-label';
            txt.textContent = ent.friendly_name || ent.entity_id;
            txt.title = ent.entity_id;
            label.appendChild(cb);
            label.appendChild(sw);
            label.appendChild(txt);
            on(cb, 'change', _saveHouseConfig);
            box.appendChild(label);
        });
        _houseLightsRendered = true;
    }

    // payload = {lights, media_players, scenes}, each item {entity_id,
    // friendly_name} — straight off the admin-connect frame or the HTTP
    // fallback endpoint.
    function _populateHouseEntities(payload, cfg) {
        var data = payload || {};
        // #1185 P10: a channel the house does not have greys its column.
        if (Array.isArray(data.lights)) _setRoomChannel('light', data.lights.length > 0);
        if (Array.isArray(data.media_players)) _setRoomChannel('sound', data.media_players.length > 0);
        _renderHouseLightList(data.lights || [], cfg.light_entities);
        _houseEntitiesLoaded = true;
        // #525: restore the raw override, never the resolved value.
        _populateEntitySelect(_houseEls.speaker, data.media_players || [], _rawHouseSpeakerOverride(), 'setup.house.noentities');
        _populateEntitySelect(_houseEls.scene, data.scenes || [], cfg.winner_scene_entity, 'setup.house.noentities');
        _syncHouseChildState();
    }

    // HTTP fallback for an older server that doesn't put house_entities on the
    // admin frame. Admin-token gated like /api/quizify/tts-entities (#356).
    function _loadHouseEntities(cfg) {
        _adminFetch('/api/quizify/house-entities')
            .then(function (resp) {
                if (resp.status === 401) return 'auth';   // #1182, see _loadTtsEntities
                return resp.ok ? resp.json() : null;
            })
            .then(function (data) {
                if (data === 'auth') return;
                if (!data) {
                    // No token yet (401) or an error — show the "none found"
                    // fallbacks WITHOUT marking loaded, so the refetch in
                    // handleGameState retries once the admin token arrives.
                    // Never over an already-loaded list (#524/#527): a failed
                    // fetch wiping the rendered light list is exactly how the
                    // party-light picker came up empty on a host with 72
                    // lights.
                    if (_houseEntitiesLoaded) return;
                    _renderHouseLightList(null, cfg.light_entities);
                    _populateEntitySelect(_houseEls.speaker, null, _rawHouseSpeakerOverride(), 'setup.house.noentities');
                    _populateEntitySelect(_houseEls.scene, null, cfg.winner_scene_entity, 'setup.house.noentities');
                    return;
                }
                _populateHouseEntities(data, cfg);
            })
            .catch(function (e) {
                console.warn('[quizify] house-entities fetch failed:', e);
                if (_houseEntitiesLoaded) return;   // #524/#527, see above
                _renderHouseLightList(null, cfg.light_entities);
                _populateEntitySelect(_houseEls.speaker, null, _rawHouseSpeakerOverride(), 'setup.house.noentities');
                _populateEntitySelect(_houseEls.scene, null, cfg.winner_scene_entity, 'setup.house.noentities');
            });
    }

    function _initHouseToggles() {
        _houseEls = {
            enable: document.getElementById('house-enable-toggle'),
            children: document.getElementById('house-children'),
            presets: document.getElementById('house-presets'),
            presetHint: document.getElementById('house-preset-hint'),
            advBtn: document.getElementById('house-advanced-btn'),
            advanced: document.getElementById('house-advanced'),
            lightList: document.getElementById('house-light-list'),
            speaker: document.getElementById('house-speaker-select'),
            scene: document.getElementById('house-scene-select'),
            light_question: document.getElementById('house-light-question'),
            light_countdown: document.getElementById('house-light-countdown'),
            light_reveal: document.getElementById('house-light-reveal'),
            light_streak: document.getElementById('house-light-streak'),
            light_winner: document.getElementById('house-light-winner'),
            winner_scene: document.getElementById('house-winner-scene'),
            sfx_correct: document.getElementById('house-sfx-correct'),
            sfx_wrong: document.getElementById('house-sfx-wrong'),
            sfx_streak: document.getElementById('house-sfx-streak'),
            sfx_winner: document.getElementById('house-sfx-winner'),
            lights_follow: document.getElementById('house-lights-follow'),
            volume: document.getElementById('house-volume'),
            volumeValue: document.getElementById('house-volume-value'),
            volumeReset: document.getElementById('house-volume-reset'),
            eveningChip: document.getElementById('house-evening-chip'),
        };
        if (!_houseEls.enable) return;  // panel not on this page
        var cfg = _loadHouseConfig();
        _houseSaved = cfg;
        _houseEls.enable.checked = cfg.enabled;
        HOUSE_EFFECT_KEYS.forEach(function (k) {
            if (_houseEls[k]) _houseEls[k].checked = !!cfg[k];
        });
        _houseVolume = typeof cfg.volume === 'number' ? cfg.volume : null;
        _renderHouseVolume();
        // Restore the preset the stored toggles resolve to (else 'custom').
        _setHousePresetActive(cfg.preset);
        if (_houseEls.volume) {
            on(_houseEls.volume, 'input', function () { _setHouseVolume(_houseEls.volume.value); });
            on(_houseEls.volume, 'change', _saveHouseConfig);
        }
        if (_houseEls.volumeReset) {
            on(_houseEls.volumeReset, 'click', function () { _setHouseVolume(null); _saveHouseConfig(); });
        }
        if (_houseEls.eveningChip) {
            on(_houseEls.eveningChip, 'click', function () {
                // The tap is the consent: switch the house on and take it.
                _houseEls.enable.checked = true;
                _syncHouseChildState();
                _applyHousePreset('quiet_evening');
            });
        }

        on(_houseEls.enable, 'change', _saveHouseConfig);
        HOUSE_EFFECT_KEYS.forEach(function (k) {
            if (_houseEls[k]) on(_houseEls[k], 'change', _onHouseEffectChange);
        });
        if (_houseEls.presets) {
            _houseEls.presets.querySelectorAll('.setup-house-preset').forEach(function (btn) {
                on(btn, 'click', function () { _applyHousePreset(btn.dataset.preset); });
            });
        }
        if (_houseEls.advBtn) {
            on(_houseEls.advBtn, 'click', function () { _toggleHouseAdvanced(); });
            _toggleHouseAdvanced(false);  // collapsed by default
        }
        [_houseEls.speaker, _houseEls.scene].forEach(function (sel) {
            if (sel) on(sel, 'change', _saveHouseConfig);
        });
        // #525: decide what a stored two-speaker setup means BEFORE the state
        // sync, and open the disclosure if it holds a real divergence.
        _migrateSpeakerSplit();
        // Reflect the master→children enabled/dimmed state.
        _syncHouseChildState();
        // NO entity fetch here — same reasoning as the TTS panel (#524/#527):
        // the token-gated fetch cannot succeed at page-init, and its failure
        // handler wiped the light list the admin-connect frame had already
        // rendered. The lists ride that frame (#502/#494 Phase 4).
    }

    function bind(core) {
        _sendLobbyPush = core._sendLobbyPush;
        _t = core._t;
        _adminFetch = core._adminFetch;
        on = core.on;
        send = core.send;
    }

    window.QuizifyAdminHouse = {
        bind: bind,
        run1: run1,
        _pushTtsConfig: _pushTtsConfig,
        _pushHouseConfig: _pushHouseConfig,
        get _ttsEls() { return _ttsEls; },
        set _ttsEls(v) { _ttsEls = v; },
        _readTtsConfig: _readTtsConfig,
        _populateEntitySelect: _populateEntitySelect,
        _setRoomChannel: _setRoomChannel,
        get _ttsEntitiesLoaded() { return _ttsEntitiesLoaded; },
        set _ttsEntitiesLoaded(v) { _ttsEntitiesLoaded = v; },
        _loadTtsEntities: _loadTtsEntities,
        get _houseEls() { return _houseEls; },
        set _houseEls(v) { _houseEls = v; },
        _populateHouseEntities: _populateHouseEntities,
        _readHouseConfig: _readHouseConfig,
        get _houseEntitiesLoaded() { return _houseEntitiesLoaded; },
        set _houseEntitiesLoaded(v) { _houseEntitiesLoaded = v; },
        _loadHouseEntities: _loadHouseEntities,
    };
})();
