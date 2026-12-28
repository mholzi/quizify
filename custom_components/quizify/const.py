"""Constants for Quizify."""

DOMAIN = "quizify"
TV_ZOOM_STORE = f"{DOMAIN}.tv_zoom"
LAST_DISPLAY_STORE = f"{DOMAIN}.last_display"

# The languages the UI, the question packs and the spoken phrases ship in (#1451).
# Python reads this one tuple; the JS copies (``www/js/i18n.js``, the host card)
# are pinned to it by ``tests/test_supported_languages_1451.py``.
SUPPORTED_LANGUAGES = ("de", "en", "es", "fr", "nl")

# Game configuration
MAX_PLAYERS = 20
# Host-settable limits for a game's length (#1426). One source for the WS
# commands, the quizify.start_game service schema and the preset store.
MIN_NUM_ROUNDS = 1
MAX_NUM_ROUNDS = 50
DEFAULT_NUM_ROUNDS = 10
MIN_TIMER_DURATION = 5  # seconds per question
MAX_TIMER_DURATION = 300
# Solo play is allowed: a single player can run a full game (great for practice
# / a quick round on the couch with one phone), so there is no minimum player
# count. Comparative end-of-game awards gate on MIN_PLAYERS_FOR_AWARDS below.
# Comparative end-of-game awards ("Comeback King", "Fastest Finger", …) only
# make sense with at least two players to compare. Solo games skip these and
# just show the personal stats card.
MIN_PLAYERS_FOR_AWARDS = 2
DEFAULT_ROUND_DURATION = 30  # seconds
# How long the final round's betting window stays open before the question is
# revealed and the round clock starts (#656). Until v1.10.0 the wager UI was
# rendered from ``question_started`` — so the answer clock was already draining
# while the table discussed its bet, and the question was readable while
# betting, which made a high wager risk-free. The window is its own phase now:
# category only, no answer timer. It closes early as soon as every connected
# player has locked a bet, so a quick table never waits out the full 20s.
WAGER_WINDOW_DURATION = 20  # seconds
# Auto-advance after the answer reveal (#1249). The host picks Off or one of
# these pauses in the custom setup; the server then starts the next question by
# itself once the pause has run out. 0 means Off, which is today's behaviour
# and the default. Any other value on the wire is read as Off: three choices
# the setup offers, nothing in between that a client would have to render.
AUTO_ADVANCE_CHOICES = (30, 60, 90)
MAX_NAME_LENGTH = 20
MIN_NAME_LENGTH = 1
LOBBY_DISCONNECT_GRACE_PERIOD = 5  # seconds before removing disconnected player

# Default difficulty (use Difficulty enum from game.types for type-safe comparisons)
DIFFICULTY_DEFAULT = "medium"

# Group-level adaptive difficulty (#40). When the host picks this instead of a
# fixed easy/medium/hard, the game starts at medium and nudges the difficulty of
# upcoming questions up/down based on the whole table's recent correct-rate.
# Per-player adaptive difficulty is a separate, deferred feature (#186).
DIFFICULTY_AUTO = "auto"
# Where "auto" starts before any group signal has accumulated.
DIFFICULTY_AUTO_START = "medium"

# Error codes
ERR_NAME_TAKEN = "NAME_TAKEN"
ERR_NAME_INVALID = "NAME_INVALID"
ERR_GAME_NOT_STARTED = "GAME_NOT_STARTED"
ERR_GAME_ALREADY_STARTED = "GAME_ALREADY_STARTED"
ERR_GAME_ENDED = "GAME_ENDED"
ERR_ROUND_EXPIRED = "ROUND_EXPIRED"
# Team mode (#365): a member changed the team answer moments ago and the
# short lock has not run out. Not an error the player did anything wrong —
# the client shows the remaining lock rather than a failure.
ERR_TEAM_LOCKED = "TEAM_LOCKED"
# Team mode (#365): a team action arrived after the game started, or
# named a team that has since dissolved. Distinct from INVALID_ACTION so
# the lobby can answer the two awkward cases itself ("teams are set —
# you play alone") instead of the player going to ask the host.
ERR_TEAM_CLOSED = "TEAM_CLOSED"
# #1444: the lobby is still open but the named team is gone (the last member
# left while this guest was tapping it). TEAM_CLOSED is reserved for
# phase != LOBBY so the phone does not claim "teams are set" in an open lobby.
ERR_TEAM_GONE = "TEAM_GONE"
ERR_ALREADY_SUBMITTED = "ALREADY_SUBMITTED"
ERR_FROZEN = "FROZEN"  # frozen player tried to submit during the freeze lockout (#300)
ERR_NOT_IN_GAME = "NOT_IN_GAME"
ERR_INVALID_ACTION = "INVALID_ACTION"
#: A command was understood but refused because the connection does not hold
#: the admin role (#586). Distinct from ERR_INVALID_ACTION on purpose: the
#: admin UI suppresses the "Admin only" INVALID_ACTION that the pre-auth
#: ``admin_connect`` handshake produces, and that filter used to swallow every
#: refused Skip/Pause/Stop with it — the buttons looked dead.
ERR_ADMIN_REQUIRED = "ADMIN_REQUIRED"
ERR_GAME_FULL = "GAME_FULL"
ERR_NO_QUESTIONS_REMAINING = "NO_QUESTIONS_REMAINING"
#: This connection already holds a connected player under a different name
#: (#244, #729). Split out of ERR_INVALID_ACTION so the join form can say
#: "you are already in this game" instead of "Invalid action" — the guest is
#: not doing anything wrong and has nothing to retype.
ERR_ALREADY_JOINED = "ALREADY_JOINED"
#: The per-IP join-flood limiter refused the join (#361, #729). Split out of
#: ERR_INVALID_ACTION so a whole room behind one NAT that trips the window is
#: told to wait, rather than being shown a generic failure it cannot act on.
ERR_JOIN_RATE_LIMITED = "JOIN_RATE_LIMITED"
#: Host-side refusals (#1333). They used to ship as ERR_INVALID_ACTION, whose
#: key is written for a guest ("Wait a moment for the next question") and read
#: wrong on the host page. ERR_INVALID_ACTION stays for the guest-facing cases.
ERR_HOST_KICK_LOBBY_ONLY = "HOST_KICK_LOBBY_ONLY"
ERR_HOST_KICK_ADMIN = "HOST_KICK_ADMIN"
ERR_HOST_PLAYER_NOT_FOUND = "HOST_PLAYER_NOT_FOUND"
ERR_HOST_SCORING_LOCKED = "HOST_SCORING_LOCKED"
ERR_HOST_CANNOT_ADVANCE = "HOST_CANNOT_ADVANCE"
#: ``back_to_lobby`` (#1326) arrived while no game was over. Host-facing: only
#: the finale offers "Next game", so this is a stale tap or a second window.
ERR_NOT_FINALE = "NOT_FINALE"
#: ``void_question`` (#1560) arrived while no reveal could be struck: the next
#: question already started, it was struck already, or it is a Lightning one.
ERR_HOST_CANNOT_VOID = "HOST_CANNOT_VOID"

#: English fallback text for every error code above (#812).
#:
#: The phone localizes off the structured ``code`` (``t('errors.<CODE>')``) and
#: only shows this ``message`` when its bundle has no key for the code — a
#: stale service worker, a language file that has not caught up yet. It used to
#: be hand-copied into three local ``error_messages`` dicts inside
#: ``server/websocket.py``, which had already drifted apart from each other and
#: from ``www/i18n/en.json`` (one map said "Time is up" where the client shows
#: "Time expired", and only one of the two submit maps carried
#: ``ERR_INVALID_ACTION`` at all). #729 was exactly that failure mode: a code
#: missing from one of the copies.
#:
#: One map, next to the codes it names, and ``ConnectionManager.send_error``
#: reads it whenever a caller passes no message. The wording tracks the
#: ``errors`` block of ``www/i18n/en.json`` — ``tests/test_error_fallback_text_812.py``
#: pins that agreement, so the two can no longer drift.
ERROR_FALLBACK_TEXT: dict[str, str] = {
    ERR_NAME_TAKEN: ("Someone is already playing under that name. Pick another one."),
    ERR_NAME_INVALID: "That name won't work. Use 1 to 20 characters.",
    ERR_GAME_NOT_STARTED: ("No game is running yet. Wait for the host to start one."),
    ERR_GAME_ALREADY_STARTED: (
        "A game is already running. End it or reset it before starting a new one."
    ),
    ERR_GAME_ENDED: "This game has finished. Ask the host to start a new one.",
    ERR_ROUND_EXPIRED: (
        "Too late — time was already up. You're back in on the next question."
    ),
    ERR_TEAM_LOCKED: "The team answer just changed — wait a moment",
    ERR_TEAM_CLOSED: "Teams are set for this game — you play on your own.",
    ERR_TEAM_GONE: "Team dissolved — you play for yourself.",
    ERR_ALREADY_SUBMITTED: (
        "You've already answered this question. Wait for the reveal."
    ),
    ERR_FROZEN: "Frozen — wait for the freeze to end",
    ERR_NOT_IN_GAME: (
        "You're not in this game right now. Reload the page to join again."
    ),
    ERR_INVALID_ACTION: (
        "That didn't work just now. Wait a moment for the next question."
    ),
    ERR_ADMIN_REQUIRED: (
        "This window isn't the host, so the command was refused. "
        "Open the host page again from Home Assistant."
    ),
    ERR_GAME_FULL: (
        "The game is full. Ask the host to make room, or watch along on the TV."
    ),
    ERR_NO_QUESTIONS_REMAINING: (
        "There are no questions for these settings. "
        "Pick other topics, another difficulty or another language."
    ),
    ERR_ALREADY_JOINED: (
        "You're already in this game on this device. "
        "Go back to the tab you joined from."
    ),
    ERR_JOIN_RATE_LIMITED: (
        "Too many join attempts. Wait about a minute, then try again."
    ),
    ERR_HOST_KICK_LOBBY_ONLY: (
        "Players can only be removed in the lobby. "
        "Once the game has started, end it first."
    ),
    ERR_HOST_KICK_ADMIN: "The host can't be removed from the game.",
    ERR_HOST_PLAYER_NOT_FOUND: (
        "That player is no longer in the game. The list is out of date."
    ),
    ERR_HOST_SCORING_LOCKED: (
        "That row's scoring can't be changed right now. The list updates in a moment."
    ),
    ERR_HOST_CANNOT_ADVANCE: (
        "You can't move on from here right now. "
        "Wait until the current question is revealed."
    ),
    ERR_NOT_FINALE: (
        "The game isn't over yet, so there is no next game to set up. "
        "Finish or end this one first."
    ),
    ERR_HOST_CANNOT_VOID: (
        "This question can't be voided any more. "
        "Only the reveal on screen right now can be."
    ),
}

# Question structure
ANSWERS_PER_QUESTION = 3

# Question bank configuration
QUESTIONS_DIR = "quizify/questions"

# Options-flow config keys. Held in ConfigEntry.options (not .data) so
# users can change them without re-creating the integration. All three
# are optional — when unset, the corresponding HA-integration feature
# (party lights / TTS announcements) silently no-ops.
CONF_PARTY_LIGHT_ENTITIES = "party_light_entities"  # list[str], domain=light
CONF_TTS_ENTITY = "tts_entity"  # str, single, domain=tts
CONF_MEDIA_PLAYER_ENTITY = "media_player_entity"  # str, single, domain=media_player
# Master toggle for the HA event backbone (#366, "The House Plays Along").
# Off by default: the integration stays silent on the event bus until the host
# opts in, so broad event-triggered automations are never surprised by a stream
# of quizify_* events. Mirrors the opt-in posture of the TTS/lights features.
CONF_HOUSE_EVENTS_ENABLED = "house_events_enabled"  # bool, single
DEFAULT_HOUSE_EVENTS_ENABLED = False
# Optional scene activated on the finale/winner alongside the party-light victory
# sweep (#280, "The House Plays Along"). Empty by default — no scene is touched
# until the host points this at one of their own HA scenes.
CONF_FINALE_SCENE = "finale_scene"  # str, single, domain=scene
# URL of an audio file to loop in the lobby while waiting for players. Empty by
# default — the lobby-music mechanism stays completely inert until the user
# points this at their own file (e.g. "/local/quizify-lobby.mp3" served from
# Home Assistant's www/ folder). No audio asset ships with the integration, so
# there is nothing to play unless the user supplies one.
CONF_LOBBY_MUSIC_URL = "lobby_music_url"  # str, single, free-text URL

# Freshness engine toggle (#436, "avoid repeating questions across recent
# sessions"). When ON, the question bank hard-excludes questions shown within a
# recent-repeat window from the game pool — but only while enough fresh
# questions remain to fill a game; otherwise it degrades gracefully to a
# freshness-decay ordering (soft-penalise) so a small/single-pack selection
# never yields an empty or too-short pool. When OFF the bank keeps the original
# never-shown-first / oldest-shown-first ordering unchanged. Default ON: the
# whole point of the feature is to make repeat sessions feel fresh out of the
# box, and the pool-size guard makes it safe even for tiny packs.
CONF_AVOID_RECENT_REPEATS = "avoid_recent_repeats"  # bool, single
DEFAULT_AVOID_RECENT_REPEATS = True

# Per-cue room-SFX override URLs (#494 Phase 3, "The House Plays Along"). Each is
# an OPTIONAL free-text URL to a short one-shot sound the integration plays on the
# shared media_player at a game milestone. Empty => the bundled CC0 default at
# www/sfx/<cue>.mp3 is used instead, IF present (none ship in the repo — the host
# supplies their own). Empty AND no bundled file => that cue stays silent.
CONF_SFX_CORRECT_URL = "sfx_correct_url"  # str, single, free-text URL
CONF_SFX_WRONG_URL = "sfx_wrong_url"  # str, single, free-text URL
CONF_SFX_STREAK_URL = "sfx_streak_url"  # str, single, free-text URL
CONF_SFX_WINNER_URL = "sfx_winner_url"  # str, single, free-text URL

# Endpoint a composed community question pack (or a pack request, #579) is
# POSTed to so it lands as a GitHub issue for review (#180). The option is an
# OVERRIDE since #1127: empty means the maintainer's worker at
# DEFAULT_COMMUNITY_SUBMIT_URL, so every install can ask for a pack without
# deploying anything. The token never lives in the browser or the integration;
# the worker (cf-workers/quizify-api.js) holds it.
CONF_COMMUNITY_SUBMIT_URL = "community_submit_url"  # str, single, free-text URL

# The built-in worker (#1127). Installs that leave CONF_COMMUNITY_SUBMIT_URL
# empty call it without a secret, on the worker's rate-limited anonymous path —
# a secret baked into a public repo would protect nothing. See
# cf-workers/README.md for the limits and the trade-off.
DEFAULT_COMMUNITY_SUBMIT_URL = "https://quizify-api.mholzi.workers.dev"

# Shared secret the integration sends as an ``X-Quizify-Secret`` header on every
# pack submission (#256) — for a SELF-HOSTED worker only. It travels only to the
# URL set in CONF_COMMUNITY_SUBMIT_URL, never to DEFAULT_COMMUNITY_SUBMIT_URL: a
# host's own secret is no business of the maintainer's worker (#1127). A worker
# with a matching ``SHARED_SECRET`` accepts the header; a wrong one is a 401.
# Empty by default: no header. See cf-workers/README.md.
CONF_COMMUNITY_SUBMIT_SECRET = "community_submit_secret"  # str, single, free-text

# ---------------------------------------------------------------------------
# Community pack submission (#180)
# ---------------------------------------------------------------------------
# Validation caps for a pasted/composed community pack. Kept in sync with the
# community-pack loader limits (game/questions.py) so a pack that validates in
# the browser also loads once it lands on disk.
SUBMIT_MAX_QUESTIONS = 500
SUBMIT_MIN_QUESTIONS = 1
SUBMIT_ANSWERS_PER_QUESTION = ANSWERS_PER_QUESTION
SUBMIT_MAX_PACK_BYTES = 1_048_576  # 1 MiB, mirrors MAX_COMMUNITY_PACK_BYTES
# Optional ``author`` credit in the pack header (#1565): shown as "by <name>"
# under the pack's question count, so it is capped to fit one tile line.
PACK_AUTHOR_MAX_CHARS = 40
# How many submission records we keep on disk per HA instance, and how often
# the server reconciles their status against the GitHub issue state.
SUBMIT_MAX_RECORDS = 100
SUBMIT_POLL_INTERVAL_SECONDS = 3600  # ~hourly, like Beatify's PlaylistRequestsView
SUBMIT_POLL_TIMEOUT_SECONDS = 12
SUBMIT_RECORDS_FILE = "pack_submissions.json"

# ---------------------------------------------------------------------------
# Pack *requests* (#579) — the inverse of a submission: the host describes a
# pack they want instead of authoring one. Caps are deliberately tiny; a
# request is three short fields, and the generated issue must stay readable.
REQUEST_MAX_THEME_CHARS = 80
REQUEST_MAX_NOTES_CHARS = 500
REQUEST_MAX_LANGUAGE_CHARS = 10

# Record kinds inside pack_submissions.json. Older records predate #579 and
# carry no ``kind`` at all — readers must treat a missing kind as a submission,
# never as an unknown. One store, one reconcile, two kinds of record.
RECORD_KIND_SUBMISSION = "submission"
RECORD_KIND_REQUEST = "request"

# Submission status values (issue-state derived; see pack_submission.py).
# Requests share them: a request issue closes exactly like a submission issue,
# which is why both kinds can live in one store with one reconcile pass.
SUBMIT_STATUS_PENDING = "pending"
SUBMIT_STATUS_ACCEPTED = "accepted"  # issue closed as completed
SUBMIT_STATUS_DECLINED = "declined"  # issue closed as not_planned

# Localized error codes surfaced by the submit flow (#180). The frontend maps
# these to i18n keys (errors.<CODE>) with a fallback to the raw worker message.
ERR_SUBMIT_INVALID_FORMAT = "INVALID_FORMAT"
ERR_SUBMIT_RATE_LIMITED = "RATE_LIMITED"
ERR_SUBMIT_GITHUB_ERROR = "GITHUB_ERROR"
ERR_SUBMIT_DISABLED = "SUBMIT_DISABLED"


def coerce_auto_advance(value: object) -> int:
    """Read an auto-advance setting off the wire (#1249).

    Returns one of :data:`AUTO_ADVANCE_CHOICES`, or 0 (Off) for anything else:
    a missing key, ``False``, a string that is not a number, a value the setup
    never offers. Off is the safe reading because it is what the game did
    before the setting existed.
    """
    if isinstance(value, bool) or value is None:
        return 0
    try:
        seconds = int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return 0
    return seconds if seconds in AUTO_ADVANCE_CHOICES else 0
