"""Localized TTS announcement phrases for Quizify (issue #281).

Spoken announcements are composed here and rendered per language. Quizify's
default game language is German; German, English, Spanish and French are all complete,
and English is the *authoritative* fallback — any missing language or key falls
back to English, and a translated template that fails to format also falls back
to English so a malformed string can never break a live game.

Spanish was added in #745: the integration already shipped twelve Spanish
question packs and a full Spanish UI, so a Spanish evening showed Spanish on
every screen and was narrated in English. The three sets are held to the same
bar — a host talking in the room, not a translated string table.

French was added in #1260 with the French UI bundle: everyone is addressed as
"tu", a single player and the group alike (#1496), and a streak is "N d'affilée".

Templates are ``str.format`` strings; placeholders like ``{name}`` are filled
by the caller. ``{names}`` may hold a single name or several joined by
``join_names`` (the language's "and" word).

Keys: question-start, answer-options readout, reveal answer, who-got-it,
standings/leader-change, player-joined, the time-running-out countdown, the
game lifecycle lines (start / final round / game over + winner), the
streak clause appended to the reveal (#1185) and the three detour openings
(#708) — the chair being sold, the betting window and the lightning round.
"""

from __future__ import annotations

from custom_components.quizify.const import (
    SUPPORTED_LANGUAGES,  # noqa: F401 (re-export)
)

DEFAULT_LANGUAGE = "en"

# Languages we ship spoken phrases for: ``const.SUPPORTED_LANGUAGES`` (#1451),
# the languages the UI and the question packs ship in, so a game is narrated in
# the language it is played in; everything else falls back to English via
# ``normalize_language``.

# Word joining names in a spoken list ("Marco and Anna" / "Marco und Anna" /
# "Marco y Anna"). Spanish swaps "y" for "e" before an i- sound — see
# ``join_names``.
_AND: dict[str, str] = {
    "en": "and",
    "de": "und",
    "es": "y",
    "fr": "et",
    "nl": "en",
}

# str.format templates per language. Keys must be identical across languages;
# English is the fallback for any missing language or key.
#
# Wording follows the app's glossary (#1177): a single question is a
# "question" ("Frage", "pregunta"), "round" is only the lightning round and the
# final; a group is addressed as "ihr" / "vosotros" (es-ES), never "ustedes".
# ``final_round`` is spoken as the lead-in of the LAST QUESTION (tts.py), so it
# says so; ``wager_open`` opens the final.
_PHRASES: dict[str, dict[str, str]] = {
    "en": {
        # The setup's probe button (#1185): one reveal, as a game says it.
        "probe": (
            "The correct answer is the European eel. "
            "Lena got it right and now has 3 in a row."
        ),
        "question": "Question {round} of {total}: {text}",
        "options": "Your options are: {options}.",
        "answer": "The correct answer is {answer}.",
        "got_it_single": "{names} got it right.",
        "got_it_multi": "{names} got it right.",
        "nobody": "Nobody got this question.",
        "leader_change": "{name} takes the lead!",
        "tie_at_top": "It's a tie at the top.",
        "player_joined": "{name} joined the game.",
        "countdown": "{seconds} seconds left!",
        "game_start": "Quizify starting. Good luck!",
        "final_round": "Last question!",
        "game_over": "Game over.",
        "game_over_winner": (
            "Game over. The winner is {name} with {score} points!"
        ),
        # Streaks ride the reveal sentence (#1185), so they read as its last
        # clause rather than a shout of their own.
        "streak_now_single": "{names} now has {streak} in a row.",
        "streak_now_multi": "{names} now have {streak} in a row.",
        # The three detour modes (#708). One line each, at the moment the
        # mode opens — the rest of a detour is narrated by the ordinary
        # question / reveal lines above.
        "hot_seat_started": "The chair goes to {name} for {points} points.",
        "wager_open": "Final round. Place your wagers!",
        "lightning_started": "Lightning round! Speed decides now.",
    },
    "de": {
        # The setup's probe button (#1185): one reveal, as a game says it.
        "probe": (
            "Die richtige Antwort ist Europäischer "
            "Aal. Lena hatte recht und hat jetzt 3 in Folge."
        ),
        "question": "Frage {round} von {total}: {text}",
        "options": "Die Antwortmöglichkeiten sind: {options}.",
        "answer": "Die richtige Antwort ist {answer}.",
        "got_it_single": "{names} hatte recht.",
        "got_it_multi": "{names} hatten recht.",
        "nobody": "Diese Frage hatte niemand richtig.",
        "leader_change": "{name} übernimmt die Führung!",
        "tie_at_top": "Gleichstand an der Spitze.",
        "player_joined": "{name} ist dabei!",
        "countdown": "Noch {seconds} Sekunden!",
        "game_start": "Quizify geht los. Viel Glück!",
        "final_round": "Letzte Frage!",
        "game_over": "Das Spiel ist vorbei.",
        "game_over_winner": (
            "Das Spiel ist vorbei. Gewonnen hat {name} mit {score} Punkten!"
        ),
        "streak_now_single": "{names} hat jetzt {streak} in Folge.",
        "streak_now_multi": "{names} haben jetzt {streak} in Folge.",
        "hot_seat_started": "Der Stuhl geht an {name} für {points} Punkte.",
        "wager_open": "Finalrunde. Setzt eure Einsätze!",
        "lightning_started": "Blitzrunde! Jetzt zählt Tempo.",
    },
    "es": {
        # The setup's probe button (#1185): one reveal, as a game says it.
        "probe": (
            "La respuesta correcta es la anguila "
            "europea. Lena lo ha acertado y ya lleva 3 seguidas."
        ),
        "question": "Pregunta {round} de {total}: {text}",
        "options": "Las opciones son: {options}.",
        "answer": "La respuesta correcta es {answer}.",
        "got_it_single": "{names} lo ha acertado.",
        "got_it_multi": "{names} lo han acertado.",
        "nobody": "Esta pregunta no la ha acertado nadie.",
        "leader_change": "¡{name} se pone en cabeza!",
        "tie_at_top": "Empate en cabeza.",
        "player_joined": "¡{name} se une a la partida!",
        "countdown": "¡Quedan {seconds} segundos!",
        "game_start": "¡Empieza Quizify! ¡Mucha suerte!",
        "final_round": "¡Última pregunta!",
        "game_over": "Se acabó la partida.",
        "game_over_winner": (
            "¡Se acabó la partida! Gana {name} con {score} puntos."
        ),
        "streak_now_single": "{names} ya lleva {streak} seguidas.",
        "streak_now_multi": "{names} ya llevan {streak} seguidas.",
        "hot_seat_started": "La silla es para {name} por {points} puntos.",
        "wager_open": "Ronda final. ¡Haced vuestras apuestas!",
        "lightning_started": "¡Ronda relámpago! Ahora manda la velocidad.",
    },
    "fr": {
        # The setup's probe button (#1185): one reveal, as a game says it.
        "probe": (
            "La bonne réponse est l’anguille "
            "européenne. Lena a trouvé et enchaîne maintenant 3 bonnes réponses."
        ),
        "question": "Question {round} sur {total} : {text}",
        "options": "Les réponses possibles sont : {options}.",
        "answer": "La bonne réponse est {answer}.",
        "got_it_single": "{names} a trouvé.",
        "got_it_multi": "{names} ont trouvé.",
        "nobody": "Personne n’a trouvé cette question.",
        "leader_change": "{name} prend la tête !",
        "tie_at_top": "Égalité en tête.",
        "player_joined": "{name} rejoint la partie !",
        "countdown": "Plus que {seconds} secondes !",
        "game_start": "C’est parti pour Quizify ! Bonne chance !",
        "final_round": "Dernière question !",
        "game_over": "La partie est terminée.",
        "game_over_winner": (
            "La partie est terminée ! {name} l’emporte avec {score} points."
        ),
        "streak_now_single": "{names} enchaîne maintenant {streak} d’affilée.",
        "streak_now_multi": "{names} enchaînent maintenant {streak} d’affilée.",
        "hot_seat_started": "Le fauteuil va à {name} pour {points} points.",
        "wager_open": "Manche finale. Place tes mises !",
        "lightning_started": "Manche éclair ! Place à la vitesse.",
    },
    "nl": {
        "probe": (
            "Het goede antwoord is de Europese paling. "
            "Lena had het goed en heeft er nu 3 op rij."
        ),
        "question": "Vraag {round} van {total}: {text}",
        "options": "De mogelijkheden zijn: {options}.",
        "answer": "Het goede antwoord is {answer}.",
        "got_it_single": "{names} had het goed.",
        "got_it_multi": "{names} hadden het goed.",
        "nobody": "Niemand had deze vraag goed.",
        "leader_change": "{name} neemt de leiding!",
        "tie_at_top": "Gelijkspel aan kop.",
        "player_joined": "{name} doet mee!",
        "countdown": "Nog {seconds} seconden!",
        "game_start": "Quizify gaat beginnen. Veel succes!",
        "final_round": "Laatste vraag!",
        "game_over": "Het spel is afgelopen.",
        "game_over_winner": (
            "Het spel is afgelopen. "
            "De winnaar is {name} met {score} punten!"
        ),
        "streak_now_single": "{names} heeft er nu {streak} op rij.",
        "streak_now_multi": "{names} hebben er nu {streak} op rij.",
        "hot_seat_started": "De stoel gaat naar {name} voor {points} punten.",
        "wager_open": "Finaleronde. Zet je punten in!",
        "lightning_started": "Blitzronde! Nu telt snelheid.",
    },
}


def normalize_language(language: str | None) -> str:
    """Return a language we have phrases for, defaulting to English."""
    if language and language in _PHRASES:
        return language
    return DEFAULT_LANGUAGE


def phrase(language: str | None, key: str, **kwargs: object) -> str:
    """Render a localized announcement phrase, falling back to English.

    Falls back to the English template when the language/key is missing, and
    again if a (translated) template fails to format — a malformed string must
    never break a live game.
    """
    lang = normalize_language(language)
    template = _PHRASES.get(lang, {}).get(key)
    if template is None:
        template = _PHRASES[DEFAULT_LANGUAGE][key]
    try:
        return template.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return _PHRASES[DEFAULT_LANGUAGE][key].format(**kwargs)


def _spanish_and(next_name: str) -> str:
    """Spanish "y", or "e" when the following name starts with an i- sound.

    "Marco e Inés", not "Marco y Inés". The exception to the exception is a
    "hie-" start ("hierro"), which keeps "y" because it is pronounced /je/.
    """
    word = next_name.strip().lower()
    if word.startswith("hie"):
        return "y"
    if word.startswith(("i", "hi")):
        return "e"
    return "y"


def join_names(language: str | None, names: list[str]) -> str:
    """Join names for speech ("Marco and Anna" / "Marco und Anna")."""
    lang = normalize_language(language)
    if lang == "es":
        # The conjunction depends on the word that follows it, so Spanish is
        # joined pairwise instead of with a single separator.
        if not names:
            return ""
        joined = names[0]
        for name in names[1:]:
            joined = f"{joined} {_spanish_and(name)} {name}"
        return joined
    and_word = _AND.get(lang, _AND[DEFAULT_LANGUAGE])
    return f" {and_word} ".join(names)


def spoken_number(language: str | None, value: object) -> str:
    """Render a number for speech.

    Quizify does not ship ``num2words`` as a dependency (not in the manifest),
    so this is a plain digit rendering — neural TTS engines read Quizify's
    small round/total counts fine as digits. Test seam (#1431), kept as a
    function so a future
    num2words upgrade has a single seam to plug into.
    """
    if value is None:
        return ""
    return str(value)
