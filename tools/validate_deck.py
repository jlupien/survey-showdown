#!/usr/bin/env python3
"""Verify a curated deck against the raw survey data before game night.

    python3 tools/validate_deck.py data/responses.csv data/deck.json

Checks (a) the deck is structurally valid and every question builds, and
(b) every answer the deck claims is actually correct compared to the
original responses: whose-answer attribution, prediction counts,
this-or-that/wager counts, consensus tally winner, fibbage/drawing real
answers, odd-one-out intruder, majority options. Also warns about game
design issues: repeats, ordering (consensus early, wager last), pacing,
and questions that look too easy/hard.

Exit code 0 = no errors (warnings allowed), 1 = errors found.
NOTE: the report prints answers. Don't run it where players can see it.
"""

import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import game as g


def main(argv):
    if len(argv) == 2:
        data_path, deck_path = None, argv[1]
    elif len(argv) == 3:
        data_path, deck_path = argv[1], argv[2]
    else:
        print(__doc__)
        return 2
    with open(deck_path, encoding="utf-8") as f:
        deck = json.load(f)
    g.register_categories(deck)
    if data_path:
        with open(data_path, encoding="utf-8-sig") as f:
            respondents = g.load_respondents(f.read())
    else:
        respondents = g.respondents_from_deck(deck)
        if not respondents:
            print("Deck has no embedded respondents; pass a data CSV too.")
            return 2
    entries = deck.get("questions", [])
    errors, warnings = [], []

    try:
        questions = g.questions_from_deck(respondents, deck)
    except ValueError as exc:
        print("DECK INVALID: %s" % exc)
        return 1
    if len(questions) != len(entries):
        errors.append("built %d questions from %d entries"
                      % (len(questions), len(entries)))

    by_id = {r.id: r for r in respondents}
    seen_person_cat = Counter()
    kinds = Counter()
    total_seconds = 0
    for i, (entry, q) in enumerate(zip(entries, questions), 1):
        kinds[q.kind] += 1
        where = "Q%d (%s)" % (i, q.kind)
        # Pacing estimate: stage seconds + reveal/leaderboard overhead.
        if q.kind == "fibbage":
            total_seconds += 40 + 15
        elif q.kind == "drawing":
            total_seconds += 60 + 20
        elif q.kind == "wager":
            total_seconds += 40 + 15
        else:
            total_seconds += q.seconds_override or 12
        total_seconds += 8 + 4 + 3  # reveal + banter + intro + countdown

        if q.featured_id:
            seen_person_cat[(q.featured_id, q.category)] += 1
            if seen_person_cat[(q.featured_id, q.category)] > 1:
                warnings.append("%s repeats person+category %s/%s"
                                % (where, by_id[q.featured_id].name,
                                   q.category))

        if q.kind == "whose":
            featured = by_id[q.featured_id]
            actual = featured.answers.get(q.category, "")
            if g.normalize(actual) != g.normalize(q.answer_text):
                # A deck "answer" override may be an intentional rephrase,
                # but it must be eyeballed: it changes who scores.
                msg = ("%s answer %r != %s's actual %r"
                       % (where, q.answer_text, featured.name, actual))
                (warnings if "answer" in entry else errors).append(msg)
            matches = g.matching_respondents(respondents, q.category,
                                             q.answer_text)
            if len(matches) > 1:
                warnings.append("%s answer shared by %d people (%s): "
                                "any of them scores"
                                % (where, len(matches),
                                   ", ".join(r.name for r in matches)))
            if featured.id not in q.correct_ids:
                errors.append("%s featured person not in correct_ids" % where)
        elif q.kind == "consensus":
            tally = Counter()
            for r in respondents:
                named = r.answers.get(q.category, "").strip()
                matched = g._match_named_person(respondents, named)
                if matched:
                    tally[matched.id] += 1
            if tally:
                top = max(tally.values())
                winners = {rid for rid, n in tally.items() if n == top}
                if set(q.correct_ids) != winners and "correct" not in entry:
                    errors.append("%s consensus correct %s != tally "
                                  "winners %s" % (where, q.correct_ids,
                                                  sorted(winners)))
            if i > 5:
                warnings.append("%s consensus is late (Q%d); early is better"
                                % (where, i))
        elif q.kind == "prediction":
            groups = g._answer_groups(respondents, q.category)
            match = [grp for grp in groups
                     if "%d people" % grp[1] == q.answer_text]
            if not match:
                errors.append("%s prediction count %r matches no answer "
                              "group" % (where, q.answer_text))
            correct_labels = [o["label"] for o in q.options
                              if o["id"] in q.correct_ids]
            if correct_labels != [str(q.extra.get("correct_count"))]:
                errors.append("%s correct option %r != count %r"
                              % (where, correct_labels,
                                 q.extra.get("correct_count")))
            if q.extra.get("correct_count", 0) >= len(respondents) - 1:
                warnings.append("%s prediction count is nearly everyone "
                                "(too easy?)" % where)
        elif q.kind in ("this_or_that", "wager"):
            labels = [o["label"] for o in q.options]
            counts = [len(g.matching_respondents(respondents, q.category,
                                                 label))
                      for label in labels]
            if len(counts) == 2:
                if counts[0] == counts[1]:
                    errors.append("%s counts tied %s: no correct answer"
                                  % (where, counts))
                else:
                    winner = labels[0] if counts[0] > counts[1] else labels[1]
                    correct_labels = [o["label"] for o in q.options
                                      if o["id"] in q.correct_ids]
                    if [g.normalize(x) for x in correct_labels] != \
                            [g.normalize(winner)]:
                        errors.append("%s correct %r but counts %s say %r"
                                      % (where, correct_labels, counts,
                                         winner))
                if abs(counts[0] - counts[1]) >= len(respondents) * 0.6:
                    warnings.append("%s lopsided %s (too easy%s?)"
                                    % (where, counts,
                                       " for a wager" if q.kind == "wager"
                                       else ""))
            if q.kind == "wager" and i != len(entries):
                warnings.append("%s wager is not the last question" % where)
        elif q.kind == "majority":
            survey_answers = {g.normalize(grp[0]) for grp in
                              g._answer_groups(respondents, q.category)}
            for o in q.options:
                if g.normalize(o["label"]) not in survey_answers:
                    errors.append("%s majority option %r is not a survey "
                                  "answer" % (where, o["label"]))
            counts = [len(g.matching_respondents(respondents, q.category,
                                                 o["label"]))
                      for o in q.options]
            if counts and max(counts) == 1:
                warnings.append("%s majority options all said by one "
                                "person each; live vote will likely tie. "
                                "Pick a category with a clear plurality"
                                % where)
        elif q.kind == "odd_one_out":
            # Spot the real one: correct option is the featured person's
            # answer to this category; decoys answer the same question
            # (other people's answers or hand-written).
            featured = by_id[q.featured_id]
            actual = featured.answers.get(q.category, "")
            if g.normalize(actual) != g.normalize(q.answer_text):
                errors.append("%s answer %r != %s's actual %r"
                              % (where, q.answer_text, featured.name, actual))
            correct_labels = [o["label"] for o in q.options
                              if o["id"] in q.correct_ids]
            if [g.normalize(x) for x in correct_labels] != \
                    [g.normalize(actual)]:
                errors.append("%s correct option %r != %s's actual %r"
                              % (where, correct_labels, featured.name,
                                 actual))
            labels = [o["label"] for o in q.options]
            if len(labels) < 3:
                warnings.append("%s only %d options" % (where, len(labels)))
        elif q.kind == "what_is":
            featured = by_id[q.featured_id]
            actual = featured.answers.get(q.category, "")
            if g.normalize(actual) != g.normalize(q.answer_text):
                errors.append("%s answer %r != %s's actual %r"
                              % (where, q.answer_text, featured.name, actual))
            labels = [o["label"] for o in q.options]
            if g.normalize(actual) not in [g.normalize(x) for x in labels]:
                errors.append("%s correct answer not among options %r"
                              % (where, labels))
            # The built question's correct option must BE the real answer.
            # (Regression: deck options override renumbered options and
            # correct_ids pointed at a distractor; answer_text was right
            # but scoring was wrong, and this check was missing.)
            correct_labels = [o["label"] for o in q.options
                              if o["id"] in q.correct_ids]
            if [g.normalize(x) for x in correct_labels] != \
                    [g.normalize(actual)]:
                errors.append("%s correct option %r != %s's actual %r"
                              % (where, correct_labels, featured.name,
                                 actual))
            if len(labels) < 3:
                warnings.append("%s only %d options" % (where, len(labels)))
            # Distractors that are other people's real answers are fine,
            # but flag if every option is a survey answer (guessable by
            # elimination late in the game).
            survey = {g.normalize(grp[0]) for grp in
                      g._answer_groups(respondents, q.category)}
            if all(g.normalize(x) in survey for x in labels):
                warnings.append("%s all options are survey answers; "
                                "consider hand-written distractors" % where)
        elif q.kind in ("fibbage", "drawing"):
            featured = by_id[q.featured_id]
            actual = featured.answers.get(q.category, "")
            if g.normalize(actual) != g.normalize(q.answer_text):
                errors.append("%s real answer %r != %s's actual %r"
                              % (where, q.answer_text, featured.name, actual))

    if not any(q.consensus for q in questions) \
            and deck.get("include_consensus") is not False:
        warnings.append("no consensus (best cook) question in deck; the "
                        "game will insert one early")
    if not any(q.kind == "wager" for q in questions):
        warnings.append("no wager finale in deck")

    print("Deck: %d questions, kinds: %s"
          % (len(questions), dict(kinds)))
    print("Estimated runtime: ~%d minutes" % round(total_seconds / 60))
    for w in warnings:
        print("  WARN  %s" % w)
    for e in errors:
        print("  ERROR %s" % e)
    print("OK: deck valid, all answers verified against the data."
          if not errors else "FAILED: %d error(s)." % len(errors))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
