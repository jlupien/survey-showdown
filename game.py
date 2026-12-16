"""Game logic for Survey Showdown.

Pure logic, no HTTP: CSV import, question generation (balanced auto-deck,
best-cook consensus, curated deck override), players, scoring, and the
state machine (lobby -> question -> reveal -> leaderboard -> final).

server.py wraps this in HTTP; tests/test_game.py exercises it directly.
"""

import csv
import io
import random
import re
import secrets
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime

# ---------------------------------------------------------------------------
# Categories: key -> metadata. "headers" are the Google Form question texts
# (matched case/punctuation-insensitively, so column order doesn't matter).
# "prompt" is a format string with {answer}. "label" is the small heading
# shown above the question on the TV.
# ---------------------------------------------------------------------------
CATEGORIES = {
    "board_game": {
        "headers": ["Favorite board game"],
        "label": "Favorite board game",
        "prompt": "Whose favorite board game is {answer}?",
    },
    "best_cook": {
        "headers": ["Best cook in the family"],
        "label": "Best cook in the family",
        "prompt": "Who is the best cook in the family?",
        "consensus": True,
    },
    "group_chat_role": {
        "headers": ["Your role in the family group chat"],
        "label": "Family group chat role",
        "prompt": "Who described their family group chat role as \u201c{answer}\u201d?",
    },
    "breakfast": {
        "headers": ["Favorite breakfast food"],
        "label": "Favorite breakfast",
        "prompt": "Whose favorite breakfast food is {answer}?",
    },
    "dinner": {
        "headers": ["Favorite dinner"],
        "label": "Favorite dinner",
        "prompt": "Whose favorite dinner is {answer}?",
    },
    "drink": {
        "headers": ["Favorite drink"],
        "label": "Favorite drink",
        "prompt": "Whose favorite drink is {answer}?",
    },
    "holiday": {
        "headers": ["Favorite holiday"],
        "label": "Favorite holiday",
        "prompt": "Whose favorite holiday is {answer}?",
    },
    "movie": {
        "headers": ["Favorite movie"],
        "label": "Favorite movie",
        "prompt": "Whose favorite movie is {answer}?",
    },
    "show": {
        "headers": ["Favorite show"],
        "label": "Favorite show",
        "prompt": "Whose favorite show is {answer}?",
    },
    "book": {
        "headers": ["Favorite book"],
        "label": "Favorite book",
        "prompt": "Whose favorite book is {answer}?",
    },
    "store": {
        "headers": ["Store you could wander around for hours"],
        "label": "Store to wander",
        "prompt": "Who could wander around {answer} for hours?",
    },
    "obsession": {
        "headers": ["Current obsessions", "Current obsession"],
        "label": "Current obsession",
        "prompt": "Who is currently obsessed with {answer}?",
    },
    "candy": {
        "headers": ["Favorite candy"],
        "label": "Favorite candy",
        "prompt": "Whose favorite candy is {answer}?",
    },
    "dance_move": {
        "headers": ["Favorite dance move"],
        "label": "Favorite dance move",
        "prompt": "Whose favorite dance move is {answer}?",
    },
    "ice_cream": {
        "headers": ["Favorite ice cream flavor"],
        "label": "Favorite ice cream",
        "prompt": "Whose favorite ice cream flavor is {answer}?",
    },
    "dream_vacation": {
        "headers": ["Dream vacation spot"],
        "label": "Dream vacation",
        "prompt": "Whose dream vacation spot is {answer}?",
    },
    "smell": {
        "headers": ["Favorite smell"],
        "label": "Favorite smell",
        "prompt": "Whose favorite smell is {answer}?",
    },
    "emoji": {
        "headers": ["Most used emoji"],
        "label": "Most used emoji",
        "prompt": "Whose most used emoji is {answer}?",
    },
    "pizza_topping": {
        "headers": ["Favorite pizza topping"],
        "label": "Favorite pizza topping",
        "prompt": "Whose favorite pizza topping is {answer}?",
    },
    "useless_talent": {
        "headers": ["Useless talent"],
        "label": "Useless talent",
        "prompt": "Whose useless talent is \u201c{answer}\u201d?",
    },
    "fun_fact": {
        "headers": ["Anything else you want to share? (fun fact, comment, anything!)",
                    "Anything else you want to share?"],
        "label": "Fun fact",
        "prompt": "Who shared this fun fact: \u201c{answer}\u201d?",
    },
}

def respondents_from_deck(deck):
    """Respondents embedded in the deck config:
        {"respondents": [{"name": "Test Ana",
                          "answers": {"pizza_topping": "Mushrooms", ...}}]}
    Only the answers the game actually needs have to be present. This
    makes the deck a single self-contained game file; the CSV is then
    just an intermediate artifact of the curation pipeline."""
    respondents = []
    for entry in (deck or {}).get("respondents", []):
        answers = {cat: str(ans).strip()
                   for cat, ans in entry.get("answers", {}).items()
                   if str(ans).strip()}
        respondents.append(Respondent(entry["name"], answers))
    for i, r in enumerate(respondents):
        r.id = "r%d" % i
    return respondents


def register_categories(deck):
    """A deck may define its own categories, so a different form (different
    questions, different people) needs no code change:
        {"categories": {"superpower": {"label": "Superpower",
                                       "headers": ["What superpower..."],
                                       "prompt": "Whose superpower is {answer}?"}},
         "questions": [...]}
    Call before load_respondents so CSV headers map. Prompt defaults to
    "Whose {label} is {answer}?"; headers default to the label."""
    for key, meta in (deck or {}).get("categories", {}).items():
        label = meta.get("label", key.replace("_", " ").title())
        CATEGORIES[key] = {
            "label": label,
            "headers": meta.get("headers", [label]),
            "prompt": meta.get("prompt",
                               "Whose %s is {answer}?" % label.lower()),
        }
        _HEADER_TO_CATEGORY[_header_key(key)] = key
        for h in CATEGORIES[key]["headers"]:
            _HEADER_TO_CATEGORY[_header_key(h)] = key


NAME_HEADERS = ["Your name", "Name"]
TIMESTAMP_HEADERS = ["Timestamp"]


def normalize(text):
    """Normalize an answer/name for matching: lowercase, strip accents and
    punctuation, collapse whitespace, drop a leading 'the'."""
    if text is None:
        return ""
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().strip()
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip()
    if text.startswith("the "):
        text = text[4:]
    return text


def _header_key(header):
    return normalize(header)


_HEADER_TO_CATEGORY = {}
for _key, _meta in CATEGORIES.items():
    _HEADER_TO_CATEGORY[_header_key(_key)] = _key
    for _h in _meta["headers"]:
        _HEADER_TO_CATEGORY[_header_key(_h)] = _key


def category_for_header(header):
    return _HEADER_TO_CATEGORY.get(_header_key(header))


def _parse_timestamp(value, fallback):
    if not value:
        return fallback
    value = str(value).strip()
    for fmt in ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S", "%m/%d/%y %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).timestamp()
        except ValueError:
            continue
    return fallback


class Respondent:
    def __init__(self, name, answers):
        self.id = None  # assigned by loader
        self.name = name
        self.answers = answers  # category key -> raw answer text

    def __repr__(self):
        return "<Respondent %r>" % self.name


def load_respondents(csv_text):
    """Parse a Google-Form-style CSV export into Respondent objects.

    - Columns matched by header name; order doesn't matter, extra columns
      are ignored.
    - Blank answers are skipped.
    - If the same person submits more than once, the latest timestamp wins.
    """
    reader = csv.reader(io.StringIO(csv_text))
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return []
    headers = rows[0]
    col_category = {}
    name_col = None
    ts_col = None
    for i, header in enumerate(headers):
        key = _header_key(header)
        if key in [_header_key(h) for h in NAME_HEADERS]:
            name_col = i
        elif key in [_header_key(h) for h in TIMESTAMP_HEADERS]:
            ts_col = i
        else:
            cat = category_for_header(header)
            if cat:
                col_category[i] = cat
    if name_col is None:
        raise ValueError("CSV has no name column (expected 'Your name')")

    by_name = {}   # normalized name -> (timestamp, order, Respondent)
    for order, row in enumerate(rows[1:]):
        def cell(i):
            return row[i].strip() if i is not None and i < len(row) else ""
        name = cell(name_col)
        if not name:
            continue
        answers = {}
        for i, cat in col_category.items():
            value = cell(i)
            if value:
                answers[cat] = value
        ts = _parse_timestamp(cell(ts_col), float(order))
        key = normalize(name)
        if key not in by_name or ts >= by_name[key][0]:
            by_name[key] = (ts, order, Respondent(name, answers))

    respondents = [entry[2] for entry in sorted(by_name.values(),
                                                 key=lambda e: e[1])]
    for i, r in enumerate(respondents):
        r.id = "r%d" % i
    return respondents


# ---------------------------------------------------------------------------
# Question generation
# ---------------------------------------------------------------------------

SPECIAL_KINDS = ("prediction", "this_or_that", "majority", "odd_one_out",
                 "fibbage", "drawing", "wager", "what_is")
# Stage a question starts in; multi-stage kinds advance write->pick,
# draw->vote, wager->answer before the reveal.
FIRST_STAGE = {"fibbage": "write", "drawing": "draw", "wager": "wager"}
STAGE_SECONDS = {"write": 40, "pick": 15, "draw": 60, "vote": 20,
                 "wager": 30}


class Question:
    def __init__(self, category, prompt, answer_text, correct_ids,
                 featured_id=None, consensus=False, tally=None,
                 kind="whose", options=None, extra=None):
        self.category = category
        self.label = CATEGORIES[category]["label"] if category else ""
        self.prompt = prompt
        self.answer_text = answer_text
        self.correct_ids = list(correct_ids)   # option ids that score
        self.featured_id = featured_id         # whose answer it was (or None)
        self.consensus = consensus
        self.tally = tally or []               # [(display_name, votes)] consensus
        self.kind = "consensus" if consensus else kind
        self.options = options or []           # [{id, label, image?, author?}]
        self.choices = [o["id"] for o in self.options]
        self.extra = extra or {}
        self.seconds_override = None   # deck entry "seconds": number, or
        self.stage_seconds = {}        # {"write": 30, "pick": 15, ...}
        self.stage = FIRST_STAGE.get(self.kind, "answer")

    def set_options(self, options):
        self.options = options
        self.choices = [o["id"] for o in options]

    def __repr__(self):
        return "<Question %s %r correct=%s>" % (self.category, self.prompt,
                                                self.correct_ids)


def matching_respondents(respondents, category, answer_text):
    """All respondents whose answer in this category matches answer_text
    (normalized). This is the duplicate-answer rule: any of them is correct."""
    target = normalize(answer_text)
    return [r for r in respondents
            if normalize(r.answers.get(category, "")) == target and target]


def make_question(respondents, respondent, category, prompt=None,
                  answer_text=None):
    answer = answer_text if answer_text is not None else respondent.answers[category]
    correct = matching_respondents(respondents, category, answer)
    if respondent not in correct:
        correct.append(respondent)
    if prompt is None:
        prompt = CATEGORIES[category]["prompt"].format(answer=answer)
    return Question(category, prompt, answer, [r.id for r in correct],
                    featured_id=respondent.id)


def _match_named_person(respondents, named):
    """Match a free-text name (e.g. from best-cook answers) to a respondent
    by full name or unique first name."""
    target = normalize(named)
    if not target:
        return None
    for r in respondents:
        if normalize(r.name) == target:
            return r
    first = target.split()[0]
    matches = [r for r in respondents
               if normalize(r.name).split()[0] == first]
    if len(matches) == 1:
        return matches[0]
    # e.g. answer "Patricia" vs respondent "Patricia Example"
    matches = [r for r in respondents if normalize(r.name).startswith(target)]
    if len(matches) == 1:
        return matches[0]
    return None


def make_consensus_question(respondents, category="best_cook",
                            prompt=None, correct_names=None):
    """One aggregate question: correct = most-named person in the survey.
    Reveal shows only the anonymous tally, never who voted for whom.
    Returns None if nobody named a respondent (and no override given)."""
    votes = Counter()       # display name -> count
    respondent_votes = Counter()
    display_for = {}
    for r in respondents:
        named = r.answers.get(category, "").strip()
        if not named:
            continue
        matched = _match_named_person(respondents, named)
        display = matched.name if matched else named
        votes[normalize(display)] += 1
        display_for[normalize(display)] = display
        if matched:
            respondent_votes[matched.id] += 1
    if correct_names:
        correct_ids = []
        for name in correct_names:
            matched = _match_named_person(respondents, name)
            if matched and matched.id not in correct_ids:
                correct_ids.append(matched.id)
        if not correct_ids:
            return None
    else:
        if not respondent_votes:
            return None
        top = max(respondent_votes.values())
        correct_ids = [rid for rid, n in respondent_votes.items() if n == top]
    tally = sorted(((display_for[k], n) for k, n in votes.items()),
                   key=lambda t: (-t[1], t[0].lower()))
    if prompt is None:
        prompt = CATEGORIES[category]["prompt"]
    answer_text = ", ".join(display_for.get(normalize(
        next(r.name for r in respondents if r.id == rid)), "")
        for rid in correct_ids)
    return Question(category, prompt, answer_text, correct_ids,
                    featured_id=None, consensus=True, tally=tally)


# ---------------------------------------------------------------------------
# Special question types (all built from the same survey data)
# ---------------------------------------------------------------------------

def _answer_groups(respondents, category):
    """[(display, count, [respondents])] for a category, most common first."""
    groups = {}
    for r in respondents:
        ans = r.answers.get(category, "").strip()
        if not ans:
            continue
        key = normalize(ans)
        groups.setdefault(key, [ans, 0, []])
        groups[key][1] += 1
        groups[key][2].append(r)
    return sorted(groups.values(), key=lambda g: (-g[1], g[0].lower()))


def _opts(labels):
    return [{"id": "o%d" % i, "label": label}
            for i, label in enumerate(labels)]


def make_prediction_question(respondents, rng, category=None, answer=None):
    """'How many people said X?' Exact count scores full, off-by-one half."""
    cats = [category] if category else [
        c for c in CATEGORIES if c != "best_cook"]
    rng.shuffle(cats)
    n = len(respondents)
    for cat in cats:
        groups = _answer_groups(respondents, cat)
        if answer:
            groups = [g for g in groups
                      if normalize(g[0]) == normalize(answer)]
        # Interesting counts only: not 0/1 (too guessable as 'just them')
        # and not nearly everyone.
        groups = [g for g in groups if 2 <= g[1] <= max(2, n - 2)]
        if not groups:
            continue
        display, count, _people = rng.choice(groups)
        label = CATEGORIES[cat]["label"].lower()
        prompt = ("How many people said \u201c%s\u201d for %s?"
                  % (display, label))
        options = _opts([str(i) for i in range(n + 1)])
        return Question(cat, prompt, "%d people" % count,
                        ["o%d" % count], kind="prediction",
                        options=options, extra={"correct_count": count})
    return None


def make_this_or_that_question(respondents, rng, category=None,
                               kind="this_or_that"):
    """'Which did more people pick: A or B?' (also the wager finale)."""
    cats = [category] if category else [
        c for c in CATEGORIES if c != "best_cook"]
    rng.shuffle(cats)
    for cat in cats:
        groups = _answer_groups(respondents, cat)
        pairs = [(a, b) for i, a in enumerate(groups)
                 for b in groups[i + 1:] if a[1] != b[1]]
        if not pairs:
            continue
        a, b = rng.choice(pairs)
        if rng.random() < 0.5:
            a, b = b, a
        label = CATEGORIES[cat]["label"].lower()
        prompt = ("Which did more people pick for %s: \u201c%s\u201d or "
                  "\u201c%s\u201d?" % (label, a[0], b[0]))
        correct = "o0" if a[1] > b[1] else "o1"
        return Question(
            cat, prompt, "%s (%d) vs %s (%d)" % (a[0], a[1], b[0], b[1]),
            [correct], kind=kind, options=_opts([a[0], b[0]]),
            extra={"counts": [a[1], b[1]]})
    return None


def make_majority_question(respondents, rng, category=None):
    """Live vote: everyone picks their favorite among survey answers;
    whoever picked the most-voted option scores."""
    cats = [category] if category else [
        c for c in CATEGORIES if c != "best_cook"]
    rng.shuffle(cats)
    for cat in cats:
        groups = _answer_groups(respondents, cat)
        if len(groups) < 4:
            continue
        picks = groups[:6]
        rng.shuffle(picks)
        label = CATEGORIES[cat]["label"].lower()
        prompt = ("Vote! Which of these is the family's favorite %s?"
                  % label.replace("favorite ", ""))
        return Question(cat, prompt, "", [], kind="majority",
                        options=_opts([g[0] for g in picks]))
    return None


def make_odd_one_out_question(respondents, rng, person=None, category=None,
                              options=None):
    """Spot the real one: the featured person's answer to ONE question,
    hidden among decoy answers to that same question (other people's
    real answers, or hand-written decoys supplied by the deck)."""
    people = [person] if person else list(respondents)
    rng.shuffle(people)
    for featured in people:
        cats = [category] if category else [
            c for c in featured.answers if c != "best_cook"]
        rng.shuffle(cats)
        for cat in cats:
            real = featured.answers.get(cat, "").strip()
            if not real:
                continue
            if options:
                labels = list(options)
                if normalize(real) not in [normalize(o) for o in labels]:
                    labels.append(real)
            else:
                decoys, seen = [], {normalize(real)}
                for r in respondents:
                    if r is featured:
                        continue
                    ans = r.answers.get(cat, "").strip()
                    if ans and normalize(ans) not in seen:
                        seen.add(normalize(ans))
                        decoys.append(ans)
                if len(decoys) < 2:
                    continue
                rng.shuffle(decoys)
                labels = [real] + decoys[:3]
            rng.shuffle(labels)
            correct = ["o%d" % i for i, label in enumerate(labels)
                       if normalize(label) == normalize(real)]
            label = CATEGORIES[cat]["label"].lower()
            prompt = ("One of these is %s's %s. Which one?"
                      % (featured.name, label))
            return Question(cat, prompt, real, correct,
                            featured_id=featured.id, kind="odd_one_out",
                            options=_opts(labels))
    return None


FIBBAGE_CATEGORIES = ("useless_talent", "obsession", "dance_move", "store",
                      "dream_vacation", "fun_fact", "group_chat_role")
FIBBAGE_PROMPTS = {
    "useless_talent": "%s's useless talent is ___",
    "obsession": "%s is currently obsessed with ___",
    "dance_move": "%s's favorite dance move is ___",
    "store": "%s could wander around ___ for hours",
    "dream_vacation": "%s's dream vacation spot is ___",
    "fun_fact": "%s shared this fun fact: ___",
    "group_chat_role": "%s's family group chat role is ___",
}


def make_fibbage_question(respondents, rng, person=None, category=None):
    """Write a fake answer, then pick the real one. Fooling people scores."""
    people = [person] if person else list(respondents)
    rng.shuffle(people)
    for featured in people:
        cats = [category] if category else [
            c for c in FIBBAGE_CATEGORIES if c in featured.answers]
        rng.shuffle(cats)
        for cat in cats:
            answer = featured.answers.get(cat, "").strip()
            if answer and len(answer) <= 60:
                template = FIBBAGE_PROMPTS.get(
                    cat, "%s's " + CATEGORIES[cat]["label"].lower()
                    + " is ___")
                prompt = template % featured.name
                return Question(cat, prompt, answer, [],
                                featured_id=featured.id, kind="fibbage",
                                extra={"real_answer": answer,
                                       "featured_name": featured.name})
    return None


DRAWING_CATEGORIES = ("dream_vacation", "dance_move", "board_game",
                      "movie", "dinner", "obsession")


def make_drawing_question(respondents, rng, person=None, category=None):
    """Everyone draws the same survey answer; then vote for the best."""
    people = [person] if person else list(respondents)
    rng.shuffle(people)
    for featured in people:
        cats = [category] if category else [
            c for c in DRAWING_CATEGORIES if c in featured.answers]
        rng.shuffle(cats)
        for cat in cats:
            answer = featured.answers.get(cat, "").strip()
            if answer:
                prompt = ("Draw %s's %s: %s"
                          % (featured.name,
                             CATEGORIES[cat]["label"].lower(), answer))
                return Question(cat, prompt, answer, [],
                                featured_id=featured.id, kind="drawing",
                                extra={"featured_name": featured.name})
    return None


def make_what_is_question(respondents, rng, person=None, category=None,
                          options=None):
    """Reversed classic: "What is X's favorite food?" with plausible
    options. Distractors default to other people's answers in the same
    category; a curated deck should supply hand-written plausible ones
    via "options" (the correct answer must be among them)."""
    people = [person] if person else list(respondents)
    rng.shuffle(people)
    for featured in people:
        cats = [category] if category else [
            c for c in featured.answers if c != "best_cook"]
        rng.shuffle(cats)
        for cat in cats:
            answer = featured.answers.get(cat, "").strip()
            if not answer:
                continue
            if options:
                labels = list(options)
                if normalize(answer) not in [normalize(o) for o in labels]:
                    labels.append(answer)
            else:
                others = []
                seen = {normalize(answer)}
                for grp in _answer_groups(respondents, cat):
                    if normalize(grp[0]) not in seen:
                        seen.add(normalize(grp[0]))
                        others.append(grp[0])
                if len(others) < 3:
                    continue
                labels = [answer] + rng.sample(others, 3)
            rng.shuffle(labels)
            correct = ["o%d" % i for i, label in enumerate(labels)
                       if normalize(label) == normalize(answer)]
            label = CATEGORIES[cat]["label"].lower()
            prompt = "What is %s's %s?" % (featured.name, label)
            return Question(cat, prompt, answer, correct,
                            featured_id=featured.id, kind="what_is",
                            options=_opts(labels))
    return None


def make_special_question(kind, respondents, rng, person=None,
                          category=None, answer=None):
    if kind == "prediction":
        return make_prediction_question(respondents, rng, category, answer)
    if kind == "this_or_that":
        return make_this_or_that_question(respondents, rng, category)
    if kind == "wager":
        return make_this_or_that_question(respondents, rng, category,
                                          kind="wager")
    if kind == "majority":
        return make_majority_question(respondents, rng, category)
    if kind == "odd_one_out":
        return make_odd_one_out_question(respondents, rng, person, category)
    if kind == "fibbage":
        return make_fibbage_question(respondents, rng, person, category)
    if kind == "drawing":
        return make_drawing_question(respondents, rng, person, category)
    if kind == "what_is":
        return make_what_is_question(respondents, rng, person, category)
    return None


def generate_questions(respondents, count, seed=None, include_consensus=True):
    """Balanced auto-deck mixing question types: mostly 'whose answer is
    this', plus prediction / this-or-that / majority / odd-one-out /
    fibbage / drawing specials spread through the game, the best-cook
    consensus third, lightning 'whose' questions near the end, and a
    wager finale last. Short games get fewer specials."""
    rng = random.Random(seed)
    pool = []  # (respondent, category, uniqueness)
    answer_counts = defaultdict(Counter)
    for r in respondents:
        for cat, ans in r.answers.items():
            if cat == "best_cook":
                continue
            answer_counts[cat][normalize(ans)] += 1
    for r in respondents:
        for cat, ans in r.answers.items():
            if cat == "best_cook" or not ans.strip():
                continue
            pool.append((r, cat, answer_counts[cat][normalize(ans)]))
    rng.shuffle(pool)

    consensus = make_consensus_question(respondents) if include_consensus else None

    # Special-question quota by game length.
    if count >= 18:
        quota = ["prediction", "this_or_that", "odd_one_out", "fibbage",
                 "what_is", "prediction", "majority", "this_or_that",
                 "odd_one_out", "fibbage", "what_is", "drawing", "wager"]
    elif count >= 12:
        quota = ["prediction", "this_or_that", "odd_one_out", "fibbage",
                 "drawing", "wager"]
    elif count >= 8:
        quota = ["prediction", "odd_one_out", "fibbage", "wager"]
    else:
        quota = []
    specials = []
    for kind in quota:
        q = make_special_question(kind, respondents, rng)
        if q is not None:
            specials.append(q)
    wager = next((q for q in specials if q.kind == "wager"), None)
    if wager is not None:
        specials.remove(wager)

    regular_count = count - (1 if consensus else 0) - len(specials) \
        - (1 if wager else 0)
    regular_count = max(0, min(regular_count, len(pool)))

    person_used = Counter()
    category_used = Counter()
    regular = []
    remaining = list(pool)
    while len(regular) < regular_count and remaining:
        def score(item):
            r, cat, dupes = item
            return (person_used[r.id] * 3 + category_used[cat] * 2
                    + (dupes - 1) * 1.5 + rng.random() * 0.9)
        best = min(remaining, key=score)
        remaining.remove(best)
        r, cat, _ = best
        regular.append(make_question(respondents, r, cat))
        person_used[r.id] += 1
        category_used[cat] += 1

    # Interleave: two warm-ups, consensus third, then specials spread
    # evenly through the remaining regular questions.
    questions = []
    questions.extend(regular[:2])
    regular = regular[2:]
    if consensus:
        questions.append(consensus)
    if specials and regular:
        step = max(1, len(regular) // (len(specials) + 1))
        body = []
        ri = 0
        for i, q in enumerate(specials):
            take = step if i < len(specials) - 1 else len(regular) - ri
            body.extend(regular[ri:ri + take])
            ri += take
            body.append(q)
        body.extend(regular[ri:])
        questions.extend(body)
    else:
        questions.extend(specials)
        questions.extend(regular)
    if wager is not None:
        questions.append(wager)
    return questions[:count] if count else questions

def _apply_deck_overrides(respondents, question, entry):
    """Per-entry deck knobs: "seconds" (number for the answer stage, or a
    {"write": 40, "pick": 15} dict), "label", explicit "options" (labels;
    respondent names for whose/consensus) and "correct" (label or list of
    labels) so a curated deck can specify a question fully."""
    seconds = entry.get("seconds")
    if isinstance(seconds, dict):
        question.stage_seconds = {k: int(v) for k, v in seconds.items()}
    elif seconds:
        question.seconds_override = int(seconds)
    if entry.get("label"):
        question.label = entry["label"]
    if entry.get("lightning"):
        question.extra["lightning"] = True
    if entry.get("options"):
        if question.kind in ("whose", "consensus"):
            options = []
            for name in entry["options"]:
                person = _match_named_person(respondents, name)
                if person is None:
                    raise ValueError("deck option person not found: %r"
                                     % (name,))
                options.append({"id": person.id, "label": person.name})
            question.set_options(options)
        else:
            # Remap correct_ids by label: set_options renumbers options,
            # and correct_ids were computed against the shuffled order.
            correct_labels = {normalize(o["label"])
                              for o in question.options
                              if o["id"] in question.correct_ids}
            question.set_options(_opts([str(o) for o in entry["options"]]))
            question.correct_ids = [o["id"] for o in question.options
                                    if normalize(o["label"])
                                    in correct_labels]
    if entry.get("correct") and question.kind != "consensus":
        wanted = entry["correct"]
        if isinstance(wanted, str):
            wanted = [wanted]
        labels = {normalize(o["label"]): o["id"] for o in question.options}
        correct = []
        for name in wanted:
            cid = labels.get(normalize(name))
            if cid is None:
                raise ValueError("deck correct %r not among options %r"
                                 % (name, [o["label"]
                                           for o in question.options]))
            correct.append(cid)
        question.correct_ids = correct


def questions_from_deck(respondents, deck):
    """Build questions from a curated deck dict:
    {"questions": [
        {"person": "Test Ana", "category": "pizza_topping"},
        {"person": "Test Hugo", "category": "fun_fact",
         "prompt": "Custom phrasing?", "answer": "Custom answer text"},
        {"type": "consensus", "category": "best_cook",
         "correct": ["Patricia Example"]}
    ]}
    Category may be a key ("pizza_topping") or a form header
    ("Favorite pizza topping"). Person matched by name (first name ok if
    unique)."""
    questions = []
    for entry in deck.get("questions", []):
        if entry.get("type") in ("interstitial", "leaderboard"):
            q = Question(None, entry.get("title", ""), "", [],
                         kind=entry["type"],
                         extra={"title": entry.get("title", ""),
                                "text": entry.get("text", ""),
                                "emoji": entry.get("emoji", "")})
            q.label = entry.get("label", "")
            questions.append(q)
            continue
        category = entry.get("category", "")
        if category not in CATEGORIES:
            category = category_for_header(category)
        if not category and entry.get("type") not in SPECIAL_KINDS:
            raise ValueError("deck entry has unknown category: %r" % entry)
        if entry.get("type") == "consensus" or category == "best_cook" \
                and "person" not in entry:
            q = make_consensus_question(
                respondents, category, prompt=entry.get("prompt"),
                correct_names=entry.get("correct"))
            if q is None:
                raise ValueError("consensus deck entry matched no respondent: %r"
                                 % entry)
            _apply_deck_overrides(respondents, q, entry)
            questions.append(q)
            continue
        if entry.get("type") in SPECIAL_KINDS:
            person = None
            if entry.get("person"):
                person = _match_named_person(respondents, entry["person"])
                if person is None:
                    raise ValueError("deck entry person not found: %r" % entry)
            if entry["type"] == "odd_one_out" and entry.get("options"):
                q = make_odd_one_out_question(
                    respondents, random.Random(entry.get("seed", 0)),
                    person=person, category=category,
                    options=entry["options"])
            elif entry["type"] == "what_is" and entry.get("options"):
                q = make_what_is_question(
                    respondents, random.Random(entry.get("seed", 0)),
                    person=person, category=category,
                    options=entry["options"])
            else:
                q = make_special_question(entry["type"], respondents,
                                          random.Random(entry.get("seed", 0)),
                                          person=person, category=category,
                                          answer=entry.get("answer"))
            if q is None:
                raise ValueError("could not build %s deck entry: %r"
                                 % (entry["type"], entry))
            if entry.get("prompt"):
                q.prompt = entry["prompt"]
            _apply_deck_overrides(respondents, q, entry)
            questions.append(q)
            continue
        person = _match_named_person(respondents, entry.get("person", ""))
        if person is None:
            raise ValueError("deck entry person not found: %r" % entry)
        if category not in person.answers and "answer" not in entry:
            raise ValueError("%s has no answer for %s" % (person.name, category))
        q = make_question(respondents, person, category,
                          prompt=entry.get("prompt"),
                          answer_text=entry.get("answer"))
        _apply_deck_overrides(respondents, q, entry)
        questions.append(q)
    return questions


# ---------------------------------------------------------------------------
# Players and the game state machine
# ---------------------------------------------------------------------------

class Player:
    def __init__(self, token, display_name, emoji, survey_id):
        self.token = token
        self.display_name = display_name
        self.emoji = emoji
        self.survey_id = survey_id      # respondent id or None
        self.score = 0
        self.streak = 0
        self.correct_count = 0
        self.answered_count = 0
        self.answers = {}               # question index -> result dict
        self.submissions = {}           # (question index, stage) -> value
        self.wagers = {}                # question index -> wagered points
        self.identity_taken_by = None   # display name of claim transferee

    def public(self):
        return {"name": self.display_name, "emoji": self.emoji,
                "score": self.score, "streak": self.streak,
                "correct": self.correct_count,
                "answered": self.answered_count,
                "linked": self.survey_id is not None}


# ---------------------------------------------------------------------------
# Themes: deck config selects one ("theme": "survivor") or overrides fields
# ("theme": {"name": "survivor", "title": "..."}). Default Christmas.
THEMES = {
    "christmas": {
        "name": "christmas",
        "title": "Christmas Eve Favorites Game",
        "subtitle": "Whose favorite is it? Scan the code, pick who you "
                    "are, and get ready to guess!",
        "emoji": "🎄", "launch": "🎄 Here we go! 🎄",
        "final_text": "Merry Christmas! 🎄",
        "background": "#14532d", "accent": "#f5c542",
        "particles": "snow", "quip_emoji": "🎅",
        "avatars": ["🎄", "⛄", "🦌", "🎅", "🤶", "🧝", "🍪", "🥛",
                    "🔔", "⭐", "🕯️", "🧦"],
    },
    "survivor": {
        "name": "survivor",
        "title": "Survivor Favorites Game",
        "subtitle": "Outwit, outplay, outguess. Scan the code, pick who "
                    "you are, and get ready for Tribal Council!",
        "emoji": "🔥", "launch": "🔥 Come on in, guys! 🔥",
        "final_text": "The tribe has spoken. 🔥",
        "background": "#3b2314", "accent": "#ff9f43",
        "particles": "embers", "quip_emoji": "🔥",
        "avatars": ["🔥", "🏝️", "🌴", "🥥", "🐚", "🦀", "🗿", "⛺",
                    "🪵", "🌊", "☀️", "🦎"],
    },
    "generic": {
        "name": "generic",
        "title": "Favorites Game",
        "subtitle": "Whose favorite is it? Scan the code, pick who you "
                    "are, and get ready to guess!",
        "emoji": "⭐", "launch": "⭐ Here we go! ⭐",
        "final_text": "Thanks for playing! ⭐",
        "background": "#1e3a5f", "accent": "#ffd166",
        "particles": "none", "quip_emoji": "💬",
        "avatars": ["⭐", "🎈", "🚀", "🎲", "🧩", "🎨", "🎵", "⚽",
                    "🍕", "🐶", "🐱", "🌈"],
    },
}


def theme_from_deck(deck):
    spec = (deck or {}).get("theme")
    if isinstance(spec, str):
        return dict(THEMES.get(spec, THEMES["christmas"]))
    if isinstance(spec, dict):
        base = dict(THEMES.get(spec.get("name", "christmas"),
                               THEMES["christmas"]))
        base.update({k: v for k, v in spec.items() if k in base})
        return base
    return dict(THEMES["christmas"])


def practice_question():
    """Unscored tutorial question with fictional people. Normal
    countdown/intro/timer so players learn the real rhythm."""
    return Question(
        "pizza_topping",
        "Whose favorite pizza topping is mushrooms?",
        "Mushrooms", ["practice:ana"], featured_id=None, kind="whose",
        options=[{"id": "practice:ben", "label": "Ben"},
                 {"id": "practice:ana", "label": "Ana"},
                 {"id": "practice:dan", "label": "Dan"},
                 {"id": "practice:cara", "label": "Cara"}],
        extra={"practice": True})

HOWTO_SLIDES = [
    {"emoji": "📺", "title": "How to play",
     "text": "Questions come from the survey everyone filled out. "
             "Watch the TV, answer on your phone."},
    {"emoji": "⚡", "title": "Faster is worth more",
     "text": "Lock in your answer sooner for a bigger speed bonus. "
             "Correct streaks earn extra points too."},
    {"emoji": "🎯", "title": "Whose answer is it?",
     "text": "If two people gave the same answer, picking either one "
             "scores. If the question is about you, you sit that one "
             "out and watch everyone else guess."},
    {"emoji": "🎲", "title": "Special rounds ahead",
     "text": "Predictions, fibbage, drawing, lightning rounds, and a "
             "wager finale. Each one explains itself before it starts."},
    {"emoji": "🏆", "title": "Awards at the end",
     "text": "Leaderboards along the way, final standings, and "
             "superlative awards when it's over."},
]

class Game:
    """Phases: lobby -> question -> reveal -> (leaderboard) -> question ...
    -> final. Host drives transitions; timer expiry and 'everyone answered'
    auto-reveal via tick()."""

    def __init__(self, respondents, config, deck=None, seed=None):
        self.respondents = respondents
        self.config = config
        self.deck = deck
        self.theme = theme_from_deck(deck)
        self.seed = seed
        self.players = {}               # token -> Player
        self.phase = "lobby"
        self.questions = []
        self.q_index = -1
        self.question_started_at = None
        self.question_seconds = config["QUESTION_SECONDS"]
        self.lightning = False
        self.reveal_results = []        # per-player results for current reveal
        self.award_index = -1
        self.awards_done = False
        self.howto_index = -1
        self._rng = random.Random(seed)

    # -- players -----------------------------------------------------------
    def join(self, display_name, emoji, survey_id, token=None):
        if token and token in self.players:
            player = self.players[token]
            if display_name:
                player.display_name = self._unique_name(display_name, player)
            if emoji:
                player.emoji = emoji
            if survey_id is not False:  # False = not sent, leave as-is
                player.survey_id = survey_id or None
                player.identity_taken_by = None
                self._claim_survey(player)
            return player
        token = token or secrets.token_urlsafe(16)
        name = (display_name or "Player").strip()[:24] or "Player"
        player = Player(token, self._unique_name(name), emoji or (self.theme.get("avatars") or ["⭐"])[0],
                        survey_id if survey_id else None)
        self.players[token] = player
        self._claim_survey(player)
        return player

    def _claim_survey(self, player):
        """One player per survey entry: a new claim transfers the entry
        and unlinks whoever held it (wrong tap / device switch), so two
        people can never both be 'the same person' for own-question
        scoring."""
        if not player.survey_id:
            return
        for other in self.players.values():
            if other is not player and other.survey_id == player.survey_id:
                other.survey_id = None
                other.identity_taken_by = player.display_name

    def leave(self, token):
        """Remove a player entirely: off the TV, survey identity freed."""
        return self.players.pop(token, None) is not None

    def _unique_name(self, name, exclude=None):
        taken = {p.display_name.lower() for p in self.players.values()
                 if p is not exclude}
        if name.lower() not in taken:
            return name
        i = 2
        while ("%s (%d)" % (name, i)).lower() in taken:
            i += 1
        return "%s (%d)" % (name, i)

    # -- flow --------------------------------------------------------------
    def start(self, question_count=None, question_seconds=None):
        count = question_count or self.config["QUESTION_COUNT"]
        if question_seconds:
            self.config = dict(self.config, QUESTION_SECONDS=question_seconds)
        if self.deck:
            self.questions = questions_from_deck(self.respondents, self.deck)
            count = sum(1 for q in self.questions
                        if q.kind not in ("interstitial", "leaderboard"))
        else:
            self.questions = generate_questions(self.respondents, count,
                                                seed=self.seed)
        self._ensure_consensus(count)
        if self.config.get("PRACTICE") and not (self.deck and self.deck.get("practice") is False):
            self.questions.insert(0, practice_question())
        total = len(self.questions)
        for i, q in enumerate(self.questions):
            q.stage = FIRST_STAGE.get(q.kind, "answer")
            if q.kind in ("whose", "consensus") and not q.extra.get("practice"):
                self._make_choices(q, lightning=self._is_lightning(i, total))
        for p in self.players.values():
            p.score = 0
            p.streak = 0
            p.correct_count = 0
            p.answered_count = 0
            p.answers = {}
            p.submissions = {}
            p.wagers = {}
        self.q_index = -1
        self.award_index = -1
        self.awards_done = False
        if self._howto_slides():
            self.phase = "howto"
            self.howto_index = 0
        else:
            self._next_question()

    def _ensure_consensus(self, count):
        """The best-cook consensus question is the one special question:
        it always gets asked, early (third question), never in the
        lightning round, and never truncated away. A curated deck may
        opt out with {"include_consensus": false}."""
        if self.deck and self.deck.get("include_consensus") is False:
            return  # a curated deck is exact; never truncate it
        consensus = next((q for q in self.questions if q.consensus), None)
        if consensus is None:
            consensus = make_consensus_question(self.respondents)
            if consensus is not None:
                self.questions.append(consensus)
        if consensus is not None:
            self.questions.remove(consensus)
            # Insert early (third question), but always before the
            # lightning stretch, even in a very short game. Truncation
            # below can only drop from the end, so it can't be cut.
            total = min(count or len(self.questions) + 1,
                        len(self.questions) + 1)
            first_lightning = next(
                (i for i in range(total) if self._is_lightning(i, total)),
                total)
            pos = max(0, min(2, first_lightning - 1, len(self.questions)))
            self.questions.insert(pos, consensus)
        if not self.deck and count and len(self.questions) > count:
            self.questions = self.questions[:count]

    def _is_lightning(self, index, total):
        if index < len(self.questions) and \
                self.questions[index].extra.get("practice"):
            return False
        if index < len(self.questions) and \
                self.questions[index].extra.get("lightning"):
            return True
        lightning_count = self.config.get("LIGHTNING_QUESTIONS", 0)
        if lightning_count <= 0:
            return False
        # Cap the lightning stretch at ~a quarter of the game so a short
        # test game isn't mostly lightning (24 questions -> 5, 12 -> 3,
        # 6 -> 2).
        lightning_count = min(lightning_count, max(2, total // 4))
        # The wager finale sits after the lightning stretch, and only
        # quick-fire kinds go lightning (never fibbage/drawing/etc.).
        end = total - 1 if (self.questions
                            and self.questions[-1].kind == "wager") else total
        if not (end - lightning_count <= index < end):
            return False
        if index < len(self.questions):
            q = self.questions[index]
            if q.extra.get("lightning"):
                return True
            return q.kind in ("whose", "this_or_that")
        return True

    def _make_choices(self, question, lightning=False):
        all_ids = [r.id for r in self.respondents]
        # Lightning round: at most LIGHTNING_CHOICES_MAX options so 5
        # seconds is enough to scan them (all correct answers are always
        # included, even if duplicates push past the cap).
        mode = (self.config.get("LIGHTNING_CHOICES_MAX", 4) if lightning
                else self.config.get("CHOICES_MODE", "all"))
        if mode == "all" or not isinstance(mode, int) or mode >= len(all_ids):
            choices = list(all_ids)
        else:
            correct = list(question.correct_ids)
            others = [i for i in all_ids if i not in correct]
            self._rng.shuffle(others)
            choices = correct + others[:max(0, mode - len(correct))]
        self._rng.shuffle(choices)
        by_id = {r.id: r for r in self.respondents}
        question.set_options([{"id": cid, "label": by_id[cid].name}
                              for cid in choices])
        return choices

    def _intro_seconds(self, question):
        """Read-the-question stage before choices appear. Deck entries
        can override with seconds {"intro": N}; config INTRO_SECONDS=0
        disables. Lightning still gets a full read beat (playtest: 2s
        was too quick to take the question in)."""
        if "intro" in question.stage_seconds:
            return question.stage_seconds["intro"]
        base = self.config.get("INTRO_SECONDS", 0)
        if not base:
            return 0
        if self.lightning:
            return max(4, base)
        # Unusual mechanics need longer to explain.
        kind_base = {"fibbage": 7, "drawing": 7, "majority": 5,
                     "prediction": 5, "odd_one_out": 5,
                     "wager": 5}.get(question.kind, base)
        words = len(question.prompt.split())
        return max(3, min(8, kind_base + (1 if words > 14 else 0)))

    def _countdown_seconds(self, question):
        """Beat between the previous reveal and the next question's intro:
        'Next question in 3... 2... 1...' with nothing spoiled yet."""
        if "countdown" in question.stage_seconds:
            return question.stage_seconds["countdown"]
        return self.config.get("COUNTDOWN_SECONDS", 0)

    def _stage_seconds(self, question):
        if question.stage == "countdown":
            return self._countdown_seconds(question)
        if question.stage == "stage_intro":
            return question.stage_seconds.get(
                "stage_intro", self.config.get("STAGE_INTRO_SECONDS", 3))
        if question.stage == "intro":
            return self._intro_seconds(question)
        if question.stage in question.stage_seconds:
            return question.stage_seconds[question.stage]
        # Pick/vote time scales with how much there is to read/look at
        # (deck stage_seconds override above still wins).
        if question.stage == "pick":
            return min(45, 15 + 3 * max(0, len(question.options) - 5))
        if question.stage == "vote":
            return min(50, 20 + 3 * max(0, len(question.options) - 4))
        if question.stage == "answer" and question.seconds_override:
            return question.seconds_override
        if question.stage in STAGE_SECONDS:
            return STAGE_SECONDS[question.stage]
        if self.lightning:
            return self.config["LIGHTNING_SECONDS"]
        seconds = self.config["QUESTION_SECONDS"]
        if len(question.choices) >= self.config.get(
                "MANY_CHOICES_THRESHOLD", 8):
            seconds += self.config.get("MANY_CHOICES_EXTRA_SECONDS", 2)
        if question.kind in ("prediction", "odd_one_out", "majority"):
            seconds += 5
        return seconds

    def _next_question(self):
        self.q_index += 1
        if self.q_index >= len(self.questions):
            self.phase = "final"
            self.question_started_at = None
            return
        total = len(self.questions)
        question = self.questions[self.q_index]
        if question.kind in ("interstitial", "leaderboard"):
            self.phase = question.kind
            self.lightning = False
            self.question_started_at = None
            self.reveal_results = []
            return
        self.lightning = self._is_lightning(self.q_index, total)
        if question.kind == "wager":
            # Deck interstitial announces it; countdown+intro before the
            # wager amount is interstitial overload. The read stage comes
            # after wagering, before choices.
            question.stage = "wager"
        else:
            question.stage = (
                "countdown" if self._countdown_seconds(question)
                else "intro" if self._intro_seconds(question)
                else FIRST_STAGE.get(question.kind, "answer"))
        self.question_seconds = self._stage_seconds(question)
        self.phase = "question"
        self.question_started_at = time.time()
        self.reveal_results = []

    @property
    def current_question(self):
        if 0 <= self.q_index < len(self.questions):
            return self.questions[self.q_index]
        return None

    def time_left(self):
        if self.phase != "question" or self.question_started_at is None:
            return 0.0
        return max(0.0, self.question_seconds
                   - (time.time() - self.question_started_at))

    def wager_max(self, player):
        """Everyone may wager up to half their score; whoever is in last
        place may wager all of it (the comeback path)."""
        if not self.players:
            return 0
        lowest = min(p.score for p in self.players.values())
        if player.score <= lowest:
            return max(0, player.score)
        return max(0, player.score // 2)

    # Kinds where the featured person knows the answer, so they sit
    # out entirely instead of voting on their own survey entry.
    SIT_OUT_KINDS = ("whose", "what_is", "odd_one_out", "fibbage")

    def _is_featured(self, player, question):
        return (player is not None and question is not None
                and player.survey_id is not None
                and question.featured_id == player.survey_id)

    def _sits_out(self, player, question=None):
        question = question if question is not None \
            else self.current_question
        return (question is not None
                and question.kind in self.SIT_OUT_KINDS
                and self._is_featured(player, question))

    def _eligible_players(self, question=None):
        return [p for p in self.players.values()
                if not self._sits_out(p, question)]

    def submit(self, token, text=None, image=None, wager=None,
               draft=False):
        """Stage submissions: fibbage fake (text), drawing (image data
        URL), wager amount. Returns a result dict or None."""
        player = self.players.get(token)
        question = self.current_question
        if player is None or self.phase != "question" or question is None:
            return None
        key = (self.q_index, question.stage)
        if self._sits_out(player, question):
            return {"ok": False,
                    "error": "This one's about you — sit this one out!"}
        if draft and question.stage in ("write", "draw"):
            # Autosave: stored separately, never counts as submitted, but
            # used if the timer expires before a final submit.
            value = (text or "").strip()[:80] if question.stage == "write" \
                else image
            if value and (question.stage == "write" or
                          (isinstance(value, str) and
                           value.startswith("data:image/") and
                           len(value) <= 2_000_000)):
                player.submissions[(self.q_index,
                                    question.stage + "_draft")] = value
            return {"ok": True, "draft": True}
        if question.stage == "write":
            value = (text or "").strip()[:80]
            if not value:
                return {"ok": False, "error": "Write something first!"}
            if normalize(value) == normalize(question.extra.get(
                    "real_answer", "")):
                return {"ok": False,
                        "error": "That's the real answer! Write a fake."}
            player.submissions[key] = value
        elif question.stage == "draw":
            if not image or not image.startswith("data:image/") \
                    or len(image) > 2_000_000:
                return {"ok": False, "error": "Drawing didn't come through."}
            player.submissions[key] = image
        elif question.stage == "wager":
            try:
                amount = int(wager)
            except (TypeError, ValueError):
                return {"ok": False, "error": "Pick a wager amount."}
            amount = max(0, min(amount, self.wager_max(player)))
            player.wagers[self.q_index] = amount
            player.submissions[key] = amount
        else:
            return None
        self._maybe_advance_stage()
        return {"ok": True}

    def _stage_submitted_count(self):
        question = self.current_question
        if question is None:
            return 0
        eligible = self._eligible_players(question)
        if question.stage in ("write", "draw", "wager"):
            key = (self.q_index, question.stage)
            return sum(1 for p in eligible if key in p.submissions)
        return sum(1 for p in eligible if self.q_index in p.answers)

    def _maybe_advance_stage(self):
        eligible = self._eligible_players()
        if self.players and self._stage_submitted_count() >= len(eligible):
            self._advance_stage()

    def _advance_stage(self):
        question = self.current_question
        if question is None or self.phase != "question":
            return
        if question.stage == "countdown":
            question.stage = ("intro" if self._intro_seconds(question)
                              else FIRST_STAGE.get(question.kind, "answer"))
        elif question.stage == "intro":
            question.stage = ("answer" if question.kind == "wager"
                              else FIRST_STAGE.get(question.kind, "answer"))
        elif question.stage == "stage_intro":
            question.stage = question.extra.pop("next_stage", "answer")
        elif question.stage == "write":
            self._build_fibbage_options(question)
            question.extra["next_stage"] = "pick"
            question.stage = "stage_intro"
        elif question.stage == "draw":
            self._build_drawing_options(question)
            if len(question.options) < 2:
                self.reveal()
                return
            question.extra["next_stage"] = "vote"
            question.stage = "stage_intro"
        elif question.stage == "wager":
            question.stage = "intro"
        else:
            self.reveal()
            return
        self.question_seconds = self._stage_seconds(question)
        self.question_started_at = time.time()

    def _build_fibbage_options(self, question):
        real = question.extra.get("real_answer", "")
        seen = {normalize(real)}
        options = [{"id": "real", "label": real, "author": None}]
        for p in self._eligible_players(question):
            fake = p.submissions.get((self.q_index, "write")) or \
                p.submissions.get((self.q_index, "write_draft"))
            if fake and normalize(fake) not in seen:
                seen.add(normalize(fake))
                options.append({"id": "fake:%s" % p.token, "label": fake,
                                "author": p.token})
        self._rng.shuffle(options)
        question.set_options(options)
        question.correct_ids = ["real"]

    def _build_drawing_options(self, question):
        options = []
        for p in self.players.values():
            image = p.submissions.get((self.q_index, "draw")) or \
                p.submissions.get((self.q_index, "draw_draft"))
            if image:
                options.append({"id": "draw:%s" % p.token,
                                "label": p.display_name, "image": image,
                                "author": p.token})
        self._rng.shuffle(options)
        question.set_options(options)

    def answer(self, token, choice_id):
        player = self.players.get(token)
        if player is None or self.phase != "question":
            return None
        if self.q_index in player.answers:
            return player.answers[self.q_index]  # first answer sticks
        question = self.current_question
        if question is None or question.stage not in ("answer", "pick",
                                                      "vote"):
            return None
        if self._sits_out(player, question):
            return None  # featured person doesn't vote on their own entry
        if choice_id not in question.choices:
            return None
        # Can't pick your own fake / vote for your own drawing.
        option = next((o for o in question.options
                       if o["id"] == choice_id), {})
        if option.get("author") == token:
            return None
        remaining = self.time_left()
        fraction = remaining / self.question_seconds \
            if self.question_seconds else 0
        own = (player.survey_id is not None
               and question.featured_id == player.survey_id
               and question.kind in ("whose", "fibbage", "what_is",
                                     "odd_one_out"))
        result = {"choice": choice_id, "correct": False, "own": own,
                  "outcome": "own" if own else "wrong",
                  "points": 0, "kind": question.kind,
                  "featured_id": question.featured_id,
                  "speed": round(fraction, 3), "detail": ""}
        deferred = question.kind in ("majority", "fibbage", "drawing")
        if question.extra.get("practice"):
            correct = choice_id in question.correct_ids
            result["correct"] = correct
            result["outcome"] = "exact" if correct else "wrong"
            would = self.config["BASE_POINTS"] + int(
                self.config["SPEED_BONUS"] * fraction) if correct else 0
            result["detail"] = ("Practice: that would have been %d points"
                                % would if correct else
                                "Practice: no points at stake")
        elif deferred:
            pass  # scored at reveal, when votes are known
        elif question.kind == "wager":
            wager = player.wagers.get(self.q_index, 0)
            result["wager"] = wager
            if choice_id in question.correct_ids:
                result["correct"] = True
                result["outcome"] = "exact"
                result["points"] = wager if wager else 500
                player.streak += 1
                player.correct_count += 1
            else:
                result["points"] = -wager
                player.streak = 0
            player.score += result["points"]
        else:
            correct = choice_id in question.correct_ids
            partial = False
            if question.kind == "prediction" and not correct:
                try:
                    partial = abs(int(choice_id[1:])
                                  - question.extra["correct_count"]) == 1
                except (ValueError, KeyError):
                    partial = False
            result["correct"] = correct
            result["outcome"] = ("exact" if correct else
                                 "off_by_one" if partial else "wrong")
            if correct or partial:
                points = self.config["BASE_POINTS"] + int(
                    self.config["SPEED_BONUS"] * fraction)
                if partial:
                    points //= 2
                    result["detail"] = "Off by one: half points!"
                player.streak += 1
                points += self.config.get("STREAK_BONUS", 0) * \
                    min(player.streak - 1, 5)
                if self.lightning:
                    points *= self.config.get("LIGHTNING_MULTIPLIER", 2)
                result["points"] = points
                player.score += points
                if correct:
                    player.correct_count += 1
            else:
                player.streak = 0
        if not question.extra.get("practice"):
            player.answered_count += 1
        player.answers[self.q_index] = result
        self._maybe_auto_reveal()
        return result

    def _maybe_auto_reveal(self):
        if self.phase != "question" or not self.players:
            return
        eligible = self._eligible_players()
        if all(self.q_index in p.answers for p in eligible):
            self.reveal()

    def tick(self):
        """Called periodically by the server; timer expiry advances the
        stage (write/draw/wager) or reveals."""
        if self.phase == "question" and self.players and \
                not self._eligible_players():
            question = self.current_question
            if question and question.stage in ("write", "draw", "wager",
                                               "countdown", "intro",
                                               "stage_intro"):
                pass  # beats/submit stages: host/timer still drives
            else:
                self.reveal()
                return
        if self.phase == "question" and self.time_left() <= 0:
            question = self.current_question
            if question and question.stage in ("countdown", "intro",
                                               "stage_intro", "write",
                                               "draw", "wager"):
                self._advance_stage()
            else:
                self.reveal()

    def _finalize_deferred(self, question):
        """Score majority / fibbage / drawing once all votes are in."""
        votes = Counter()
        for p in self.players.values():
            result = p.answers.get(self.q_index)
            if result:
                votes[result["choice"]] += 1
        if question.kind == "majority":
            top = max(votes.values()) if votes else 0
            question.correct_ids = [cid for cid, n in votes.items()
                                    if n == top] if top else []
            labels = {o["id"]: o["label"] for o in question.options}
            question.answer_text = ", ".join(
                labels.get(cid, cid) for cid in question.correct_ids)
            for p in self.players.values():
                result = p.answers.get(self.q_index)
                if not result:
                    continue
                if result["choice"] in question.correct_ids:
                    result["correct"] = True
                    result["outcome"] = "exact"
                    result["points"] = self.config["BASE_POINTS"] + int(
                        self.config["SPEED_BONUS"] * result["speed"])
                    p.streak += 1
                    p.correct_count += 1
                else:
                    result["outcome"] = "wrong"
                    p.streak = 0
                p.score += result["points"]
        elif question.kind == "fibbage":
            fooled = Counter()
            for p in self.players.values():
                result = p.answers.get(self.q_index)
                if result and result["choice"].startswith("fake:"):
                    fooled[result["choice"][5:]] += 1
            for p in self.players.values():
                result = p.answers.get(self.q_index)
                if result is None:
                    result = {"choice": None, "correct": False,
                              "own": p.survey_id == question.featured_id,
                              "points": 0, "kind": "fibbage",
                              "featured_id": question.featured_id,
                              "speed": 0, "detail": ""}
                    p.answers[self.q_index] = result
                points = 0
                if result["choice"] == "real" and not result["own"]:
                    result["correct"] = True
                    points += self.config["BASE_POINTS"] + int(
                        self.config["SPEED_BONUS"] * result["speed"])
                    p.streak += 1
                    p.correct_count += 1
                elif result["choice"] and not result["own"]:
                    p.streak = 0
                # Fooling points (the featured person sits this out).
                n_fooled = fooled.get(p.token, 0)
                result["fooled"] = n_fooled
                if n_fooled and not result["own"]:
                    points += 500 * n_fooled
                    result["detail"] = "Fooled %d %s! +%d" % (
                        n_fooled, "person" if n_fooled == 1 else "people",
                        500 * n_fooled)
                result["points"] = points
                result["outcome"] = ("own" if result["own"] else
                                     "exact" if result["correct"] else
                                     "scored" if points > 0 else "wrong")
                bits = []
                if result["correct"]:
                    bits.append("You picked the real answer")
                if result.get("fooled"):
                    bits.append("You fooled %d %s" % (
                        result["fooled"],
                        "person" if result["fooled"] == 1 else "people"))
                if bits:
                    result["detail"] = "! ".join(bits) + "!"
                p.score += points
            # The featured person sat out (they know the answer), so they
            # earn the average of what everyone else earned this round:
            # they keep pace without any advantage.
            featured_players = [p for p in self.players.values()
                                if p.survey_id == question.featured_id]
            others = [p.answers[self.q_index]["points"]
                      for p in self.players.values()
                      if p not in featured_players
                      and self.q_index in p.answers]
            if featured_players and others:
                comp = round(sum(others) / len(others))
                for p in featured_players:
                    result = p.answers[self.q_index]
                    result["points"] = comp
                    result["detail"] = ("That was your answer! You earn "
                                        "the round average: +%d" % comp)
                    p.score += comp
        elif question.kind == "drawing":
            top = max(votes.values()) if votes else 0
            question.correct_ids = [cid for cid, n in votes.items()
                                    if n == top] if top else []
            for p in self.players.values():
                result = p.answers.get(self.q_index)
                if result is None:
                    result = {"choice": None, "correct": False, "own": False,
                              "points": 0, "kind": "drawing",
                              "featured_id": question.featured_id,
                              "speed": 0, "detail": ""}
                    p.answers[self.q_index] = result
                points = 0
                my_votes = votes.get("draw:%s" % p.token, 0)
                result["votes_received"] = my_votes
                if my_votes:
                    points += 400 * my_votes
                    result["detail"] = "Your drawing got %d %s! +%d" % (
                        my_votes, "vote" if my_votes == 1 else "votes",
                        400 * my_votes)
                if result["choice"] in question.correct_ids and top:
                    result["correct"] = True
                    points += 500
                    p.correct_count += 1
                result["points"] = points
                result["outcome"] = ("exact" if result["correct"] else
                                     "scored" if points > 0 else "wrong")
                bits = []
                if result.get("votes_received"):
                    won = any(o.get("author") == p.token
                              for o in question.options
                              if o["id"] in question.correct_ids)
                    bits.append("Your drawing won!" if won else
                                "Your drawing got %d %s" % (
                                    result["votes_received"],
                                    "vote" if result["votes_received"] == 1
                                    else "votes"))
                if result["correct"]:
                    bits.append("You backed the winning drawing")
                if bits:
                    result["detail"] = " ".join(bits)
                p.score += points

    def reveal(self):
        if self.phase != "question":
            return
        question = self.current_question
        if question.kind in ("majority", "fibbage", "drawing"):
            self._finalize_deferred(question)
        self.phase = "reveal"
        self.reveal_results = []
        for p in self.players.values():
            result = p.answers.get(self.q_index)
            self.reveal_results.append({
                "name": p.display_name, "emoji": p.emoji,
                "choice": result["choice"] if result else None,
                "correct": bool(result and result["correct"]),
                "outcome": (result.get("outcome", "exact" if result["correct"]
                                       else "wrong") if result
                            else "own" if self._sits_out(p, question)
                            else "none"),
                "own": bool((result and result["own"])
                            or self._sits_out(p, question)),
                "points": result["points"] if result else 0,
                "answered": result is not None,
                "detail": result.get("detail", "") if result else "",
            })

    def _howto_slides(self):
        # HOWTO (current) or HOWTO_SECONDS (legacy truthy gate) enables
        # slides; slides now hold until the host advances, no timer.
        if not (self.config.get("HOWTO") or
                self.config.get("HOWTO_SECONDS")):
            return []
        if self.deck is not None:
            custom = self.deck.get("howto", True)
            if custom is False:
                return []
            if isinstance(custom, list):
                return custom
        return HOWTO_SLIDES

    def _advance_howto(self):
        if self.howto_index + 1 < len(self._howto_slides()):
            self.howto_index += 1
        else:
            self.howto_index = -1
            self._next_question()

    def advance(self):
        """Host 'next' button, meaning depends on phase/stage."""
        if self.phase == "howto":
            self._advance_howto()
        elif self.phase == "question":
            question = self.current_question
            if question and question.stage in ("countdown", "intro",
                                               "stage_intro", "write",
                                               "draw", "wager"):
                self._advance_stage()
            else:
                self.reveal()
        elif self.phase == "reveal":
            is_last = self.q_index >= len(self.questions) - 1
            every = self.config.get("LEADERBOARD_EVERY", 0)
            if is_last:
                self.phase = "final"
            elif every and (self.q_index + 1) % every == 0 and not any(
                    q.kind == "leaderboard" for q in self.questions):
                self.phase = "leaderboard"
            else:
                self._next_question()
        elif self.phase in ("leaderboard", "interstitial"):
            self._next_question()
        elif self.phase == "final":
            if self.awards() and not self.awards_done:
                self.phase = "awards"
                self.award_index = 0
        elif self.phase == "awards":
            if self.award_index + 1 < len(self.awards()):
                self.award_index += 1
            else:
                self.awards_done = True
                self.phase = "final"


    def skip(self):
        if self.phase == "howto":
            self.howto_index = -1
            self._next_question()
        elif self.phase == "question":
            # Discard this question entirely (no scoring changes; answers
            # already given keep their points, which is the friendly rule).
            self._next_question()

    def end(self):
        self.phase = "final"

    def restart(self):
        self.phase = "lobby"
        self.award_index = -1
        self.awards_done = False
        self.questions = []
        self.q_index = -1
        self.reveal_results = []
        for p in self.players.values():
            p.score = 0
            p.streak = 0
            p.correct_count = 0
            p.answered_count = 0
            p.answers = {}
            p.submissions = {}
            p.wagers = {}

    # -- views -------------------------------------------------------------
    def leaderboard(self):
        players = sorted(self.players.values(),
                           key=lambda p: (-p.score, -p.correct_count,
                                          p.display_name.lower()))
        return [dict(p.public(), rank=i + 1) for i, p in enumerate(players)]

    # -- awards & quips ------------------------------------------------------
    def awards(self):
        """Superlative titles computed from how the game actually went."""
        players = list(self.players.values())
        if not players or not self.questions:
            return []
        by_id = {r.id: r.name for r in self.respondents}
        out = []

        def add(title, player, detail, description=""):
            if player is not None:
                out.append({"title": title, "winner": player.display_name,
                            "emoji": player.emoji, "detail": detail,
                            "description": description,
                            "_token": player.token})

        # Family Mind-Reader: most correct answers.
        best = max(players, key=lambda p: p.correct_count)
        if best.correct_count:
            add("🧠 Family Mind-Reader", best,
                "%d correct answers" % best.correct_count,
                "Answered more questions correctly than anyone else. "
                "They know this family inside out.")
        # Speed Demon: fastest average correct answer.
        speeds = {}
        for p in players:
            vals = [r["speed"] for r in p.answers.values()
                    if r.get("correct")]
            if vals:
                speeds[p.token] = sum(vals) / len(vals)
        if speeds:
            fastest = max(players, key=lambda p: speeds.get(p.token, 0))
            add("⚡ Speed Demon", fastest, "Fastest fingers in the family",
                "Fastest average answer time on correct answers. "
                "Blink and they have already locked in.")
        # Most Predictable / Dark Horse: whose answers were guessed most
        # and least (by respondent, shown with the player's name if linked).
        guessed = Counter()
        featured = Counter()
        for p in players:
            for r in p.answers.values():
                if r.get("kind") in ("whose", "what_is") and r.get("featured_id"):
                    featured[r["featured_id"]] += 1
                    if r.get("correct"):
                        guessed[r["featured_id"]] += 1
        if featured:
            def name_for(rid):
                linked = next((p.display_name for p in players
                               if p.survey_id == rid), None)
                return linked or by_id.get(rid, rid)
            most = max(featured, key=lambda rid: guessed.get(rid, 0)
                       / featured[rid])
            least = min(featured, key=lambda rid: guessed.get(rid, 0)
                        / featured[rid])
            linked_token = {p.survey_id: p.token for p in players}
            if guessed.get(most):
                out.append({"_token": linked_token.get(most),
                            "title": "📖 Most Predictable",
                            "winner": name_for(most), "emoji": "📖",
                            "detail": "Everyone saw those answers coming",
                            "description": "The person whose survey answers "
                            "the family guessed correctly most often. "
                            "An open book."})
            if least != most:
                out.append({"_token": linked_token.get(least),
                            "title": "🐴 Dark Horse",
                            "winner": name_for(least), "emoji": "🐴",
                            "detail": "Nobody saw those answers coming",
                            "description": "The person whose survey answers "
                            "the family guessed correctly least often. "
                            "Full of surprises."})
        # Knows X Best: most correct about one specific person.
        knows = Counter()
        for p in players:
            for r in p.answers.values():
                if r.get("kind") in ("whose", "what_is") and r.get("correct") \
                        and r.get("featured_id") \
                        and r["featured_id"] != p.survey_id:
                    knows[(p.token, r["featured_id"])] += 1
        if knows:
            (token, rid), n = knows.most_common(1)[0]
            if n >= 2:
                who = next(p for p in players if p.token == token)
                add("💚 Knows %s Best" % by_id.get(rid, "Them"), who,
                    "%d correct about them" % n,
                    "Got more questions right about %s than anyone "
                    "else did about any one person."
                    % by_id.get(rid, "them"))
        # Best Liar: most people fooled in fibbage.
        fooled = {p.token: sum(r.get("fooled", 0)
                               for r in p.answers.values())
                  for p in players}
        if fooled and max(fooled.values()):
            liar = max(players, key=lambda p: fooled[p.token])
            add("🤥 Best Liar", liar,
                "Fooled %d %s" % (fooled[liar.token],
                                  "person" if fooled[liar.token] == 1
                                  else "people"),
                "Wrote the fake fibbage answers that fooled the most "
                "people. Never play poker with them.")
        # Artist: most drawing votes.
        art = {p.token: sum(r.get("votes_received", 0)
                            for r in p.answers.values()) for p in players}
        if art and max(art.values()):
            artist = max(players, key=lambda p: art[p.token])
            add("🎨 Family Artist", artist,
                "%d drawing votes" % art[artist.token],
                "Their drawings collected the most votes. The fridge "
                "door awaits.")
        # Bold Gambler: biggest winning wager.
        wagers = [(r.get("wager", 0), p) for p in players
                  for r in p.answers.values()
                  if r.get("kind") == "wager" and r.get("correct")]
        if wagers and max(w for w, _ in wagers):
            amount, gambler = max(wagers, key=lambda t: t[0])
            add("🎲 Bold Gambler", gambler,
                "Won a %s-point wager" % format(amount, ","),
                "Placed the biggest winning bet in the wager finale "
                "and lived to tell the tale.")
        # --- More candidates, so the selection below can cover everyone.
        def streak_len(p):
            best = run = 0
            for idx in sorted(p.answers):
                run = run + 1 if p.answers[idx].get("correct") else 0
                best = max(best, run)
            return best
        hot = max(players, key=streak_len)
        if streak_len(hot) >= 3:
            add("🔥 Hot Streak", hot,
                "%d correct in a row" % streak_len(hot),
                "Longest run of correct answers in a row. "
                "Unstoppable, briefly.")
        close = {p.token: sum(1 for r in p.answers.values()
                              if r.get("outcome") == "off_by_one")
                 for p in players}
        if close and max(close.values()):
            heart = max(players, key=lambda p: close[p.token])
            add("💔 So Close", heart,
                "Off by one %d %s" % (close[heart.token],
                                      "time" if close[heart.token] == 1
                                      else "times"),
                "Most off-by-one prediction guesses. "
                "The census fears them.")
        risk = [(r.get("wager", 0), p) for p in players
                for r in p.answers.values() if r.get("kind") == "wager"]
        if risk and max(w for w, _ in risk):
            amount, taker = max(risk, key=lambda t: t[0])
            add("🎢 Risk Taker", taker,
                "Wagered %s points" % format(amount, ","),
                "Biggest bet in the wager finale, win or lose. "
                "Fortune noticed.")
        slow = {}
        for p in players:
            vals = [r["speed"] for r in p.answers.values()
                    if r.get("correct")]
            if vals:
                slow[p.token] = sum(vals) / len(vals)
        if len(slow) > 1:
            steady = min(players, key=lambda p: slow.get(p.token, 1))
            add("🐢 Slow and Steady", steady,
                "Correct, eventually",
                "Slowest average correct answers. "
                "Thoughtful. Deliberate. Still right.")
        answered = max(players, key=lambda p: p.answered_count)
        if answered.answered_count:
            add("✅ Always Answered", answered,
                "Answered %d questions" % answered.answered_count,
                "Never left a question blank. "
                "Commitment issues: none.")
        # Silly fallbacks: anyone can win these, so nobody leaves empty.
        if self.theme["name"] == "survivor":
            fallbacks = [
                ("🔥 Fire Keeper", "Fire represents life",
                 "Kept the flame alive when it mattered. "
                 "Probst approves."),
                ("🏝️ Island Spirit", "Thriving, not surviving",
                 "Made the island look like a resort."),
                ("🥥 Coconut Champion", "Hydration hero",
                 "Opened every coconut. Drank every drop."),
                ("🗿 Idol Whisperer", "The statues listen",
                 "An uncanny bond with hidden advantages."),
                ("⛺ Shelter Architect", "Rain fears this roof",
                 "Built it once. It never fell down."),
                ("🦀 Crab Whisperer", "Dinner, befriended",
                 "The crabs come when called. Mostly."),
                ("🌴 Palm Tree Energy", "Swaying through it all",
                 "Unbothered. Rooted. Iconic."),
                ("🐚 Seashell Collector", "Beachcombing royalty",
                 "Every shell on the beach, catalogued."),
                ("🪵 Log Carrier Supreme", "Firewood for days",
                 "The campfire never stood a chance of going out."),
                ("🌊 Tide Reader", "Knows when to swim",
                 "The ocean shares its secrets with them."),
                ("☀️ Sun Chaser", "Golden hour, always",
                 "Somehow always in the best light."),
                ("🦎 Lizard Friend", "Local wildlife approved",
                 "The island's smallest residents have chosen a favorite."),
            ]
        elif self.theme["name"] == "generic":
            fallbacks = [
                ("⭐ Star Player", "Shines under pressure",
                 "Awarded for general excellence. The committee was "
                 "unanimous."),
                ("✨ Best Emoji Energy", "Immaculate vibes",
                 "Their emoji carried the whole lobby. Style points "
                 "are real points."),
                ("🎈 Balloon Energy", "Impossible to keep down",
                 "Bounced back from every wrong answer."),
                ("🚀 Rocket Thinker", "Fast and fearless",
                 "Answers arrived before the question finished landing."),
                ("🧩 Puzzle Whisperer", "Pieces fear them",
                 "An uncanny bond with tricky questions."),
                ("🎨 Color Commentator", "Vivid opinions",
                 "Every guess came with flair."),
                ("🎵 Rhythm Keeper", "Always on beat",
                 "Steady through every round."),
                ("⚽ Team Spirit", "Raises the room",
                 "Made everyone else play better."),
                ("🍕 Snack Strategist", "Priorities in order",
                 "Knows what matters at a gathering."),
                ("🐶 Good Sport", "Tail-wagging attitude",
                 "Gracious in victory and defeat alike."),
                ("🌈 Rainbow Energy", "Brightens the board",
                 "Impossible to miss, in a good way."),
                ("🎲 Lucky Roller", "Dice fear them",
                 "Fortune kept showing up uninvited."),
            ]
        else:
            fallbacks = [
            ("🎄 Spirit of Christmas", "For embodying the season",
             "Awarded for general festive excellence. "
             "The committee was unanimous."),
            ("✨ Best Emoji Energy", "Immaculate vibes",
             "Their emoji carried the whole lobby. "
             "Style points are real points."),
            ("🦌 Most Reindeer-Like", "Prancer would approve",
             "Grace, speed, and a suspicious comfort with rooftops."),
            ("🎁 Gift-Wrapping Champion", "Corners: crisp",
             "No tape was wasted in the making of this award."),
            ("☃️ Snowman Whisperer", "Carrots fear them",
             "An uncanny bond with snow-based life forms."),
            ("🔔 Jingle Bell Virtuoso", "Dashing through the snow",
             "Rhythm that would make Santa check his list twice."),
            ("🍪 Cookie Quality Control", "Taste-tested everything",
             "A vital, selfless, delicious public service."),
            ("🌟 Tree-Topper Energy", "Shines from the top",
             "Some people decorate the tree. They are the decoration."),
            ("🧦 Stocking Stuffer Supreme", "Fits everything in",
             "Spatial reasoning that defies physics and hosiery."),
            ("🕯️ Keeper of the Cozy", "Maximum hygge",
             "Blankets, cocoa, and perfect lighting follow them."),
            ("🎅 Santa's Favorite", "The list has been checked",
             "Twice. It says nice. In bold."),
            ("❄️ Professional Snowflake", "One of a kind",
             "No two alike, and this one is the most one of a kind."),
        ]
        # Selection: prestige first, but prefer covering a player who has
        # no award yet over giving someone a second one. Everyone gets at
        # least one award (fallbacks guarantee it); cap at max(7, players).
        cap = max(7, len(players))
        selected, covered = [], set()
        for cand in out:
            if len(selected) >= cap:
                break
            if cand.get("_token") not in covered or \
                    len(covered) >= len(players):
                selected.append(cand)
                if cand.get("_token"):
                    covered.add(cand["_token"])
        fb = iter(fallbacks)
        for p in players:
            if p.token not in covered and len(selected) < cap:
                title, detail, desc = next(fb, fallbacks[-1])
                selected.append({"title": title, "winner": p.display_name,
                                 "emoji": p.emoji, "detail": detail,
                                 "description": desc, "_token": p.token})
                covered.add(p.token)
        for cand in out:
            if len(selected) >= min(7, cap):
                break
            if cand not in selected:
                selected.append(cand)
        for cand in selected:
            cand.pop("_token", None)
        return selected

    def _quip(self, question):
        """Host one-liner for the reveal screen, based on how it went.
        Written to be read aloud by the room, not quoted at it."""
        results = [p.answers.get(self.q_index)
                   for p in self.players.values()]
        results = [r for r in results if r and not r.get("own")]
        correct = sum(1 for r in results if r.get("correct"))
        total = len(results)
        seed = self.q_index * 7 + correct
        kind_pools = {
            "consensus": ["The family has spoken. There will be no appeals.",
                          "Democracy, but make it dinner."],
            "wager": ["Some of you are richer. Some of you are wiser.",
                      "The house always wins. Tonight the house is family."],
            "fibbage": ["Trust no one at this table.",
                        "Half of those answers were lies and you loved them."],
            "drawing": ["The Louvre has been notified and has questions.",
                        "Somewhere, an art teacher just felt a disturbance."],
            "majority": ["The people have spoken, and they have taste.",
                         "Majority rules. The minority gets coal."
                         if self.theme["name"] == "christmas"
                         else "Majority rules. The minority has notes."],
            "prediction": ["Counting your own family is harder than it looks.",
                           "Somewhere between a guess and a census."],
            "odd_one_out": ["One of those was really theirs. The rest were decoys.",
                            "The intruder has been unmasked."],
        }
        if self.theme["name"] == "survivor":
            kind_pools["majority"] = [
                "The tribe has spoken, and it has taste.",
                "Majority rules. The minority gets their torch snuffed."]
            kind_pools["consensus"] = [
                "The jury has spoken. There will be no appeals.",
                "Final Tribal Council energy."]
        if question.kind in kind_pools:
            pool = kind_pools[question.kind]
            return pool[seed % len(pool)]
        if total and correct == total:
            pool = ["Everyone got it. Either that was easy, or you all "
                    "actually listen to each other.",
                    "A clean sweep. %s" % (
                        "Probst is impressed."
                        if self.theme["name"] == "survivor"
                        else "Santa is taking notes."
                        if self.theme["name"] == "christmas"
                        else "The judges are impressed."),
                    "Perfect harmony. Nobody tell the group chat."]
        elif correct == 0:
            pool = ["Nobody got that one. Not one of you.",
                    "Zero. %s" % (
                        "Your torches are all snuffed."
                        if self.theme["name"] == "survivor"
                        else "The Grinch takes this round."
                        if self.theme["name"] == "christmas"
                        else "The question wins this round."),
                    "That answer was hiding in plain sight all along."]
        elif correct == 1:
            winner = next((p.display_name for p in self.players.values()
                           if (p.answers.get(self.q_index) or {})
                           .get("correct")), "Someone")
            pool = ["Only %s knew that. The rest of you, take notes." % winner,
                    "%s, carrying the family knowledge alone tonight." % winner,
                    "One person in this room was paying attention: %s." % winner]
        elif total and correct >= total * 0.75:
            pool = ["Most of you knew that one. The family brain is "
                    "working tonight.",
                    "Nearly everyone. The stragglers know who they are."]
        else:
            if self.theme["name"] == "survivor":
                pool = ["A tribe divided. Classic Survivor.",
                        "Half of you just got blindsided.",
                        "This one will be relitigated at Ponderosa."]
            elif self.theme["name"] == "christmas":
                pool = ["A house divided. Classic Christmas.",
                        "Half of you are getting coal and you know it.",
                        "This one will be relitigated at dinner."]
            else:
                pool = ["A house divided. Classic.",
                        "Half of you are sure. Half of you are wrong.",
                        "This one will be relitigated later."]
        return pool[seed % len(pool)]

    def state_for(self, token=None):
        question = self.current_question
        state = {
            "phase": self.phase,
            "theme": self.theme,
            "players": [p.public() for p in self.players.values()],
            "player_count": len(self.players),
            "respondents": [{"id": r.id, "name": r.name,
                             "claimed_by": next(
                                 (p.display_name for p in
                                  self.players.values()
                                  if p.survey_id == r.id), None)}
                            for r in self.respondents],
            "question_number": sum(
                1 for q in self.questions[:self.q_index + 1]
                if q.kind not in ("interstitial", "leaderboard")
                and not q.extra.get("practice"))
                if question else 0,
            "question_total": sum(
                1 for q in self.questions
                if q.kind not in ("interstitial", "leaderboard")
                and not q.extra.get("practice")),
            "lightning": self.lightning and self.phase in ("question", "reveal"),
            "config": {
                "question_seconds": self.config["QUESTION_SECONDS"],
                "question_count": self.config["QUESTION_COUNT"],
                "lightning_questions": self.config.get("LIGHTNING_QUESTIONS", 0),
                "lightning_seconds": self.config.get("LIGHTNING_SECONDS", 5),
            },
        }
        if question and self.phase in ("question", "reveal"):
            by_id = {r.id: r for r in self.respondents}
            labels = {o["id"]: o["label"] for o in question.options}
            prompt = question.prompt
            instruction = ""
            if question.stage == "countdown":
                prompt = ""
                instruction = "Next question coming up..."
            elif question.stage == "stage_intro":
                instruction = ("Now pick the real one!"
                               if question.kind == "fibbage" else
                               "Now vote for the best drawing!")
            elif question.stage == "intro":
                instruction = "Get ready..."
            elif question.stage == "write":
                instruction = ("Write a convincing fake answer on your "
                               "phone. Fool the family!")
            elif question.stage == "pick":
                instruction = "One of these is real. Pick it!"
            elif question.stage == "draw":
                instruction = "Draw it on your phone!"
            elif question.stage == "vote":
                instruction = "Vote for the best drawing!"
            elif question.stage == "wager":
                prompt = "🎲 Final wager!"
                instruction = ("Wager up to half your points on the final "
                               "question. Last place may wager it all!")
            elif question.kind == "wager":
                instruction = "For all the marbles..."
            choices = []
            if question.stage not in ("countdown", "intro", "stage_intro",
                                      "write", "draw", "wager"):
                for o in question.options:
                    entry = {"id": o["id"], "name": o["label"]}
                    if o.get("image"):
                        entry["image"] = o["image"]
                    if token and o.get("author") == token:
                        entry["own"] = True
                    # Drawing vote: artist names stay secret until reveal.
                    if question.kind == "drawing" and self.phase == "question":
                        entry["name"] = "Drawing"
                    choices.append(entry)
            state["question"] = {
                "practice": bool(question.extra.get("practice")),
                "kind": question.kind,
                "stage": question.stage,
                "label": question.label,
                "prompt": prompt,
                "instruction": instruction,
                "choices": choices,
                "seconds": self.question_seconds,
                "time_left": round(self.time_left(), 2),
                "answered": self._stage_submitted_count(),
                "eligible_count": len(self._eligible_players(question)),
            }
            if self.phase == "reveal":
                votes = Counter()
                for p in self.players.values():
                    result = p.answers.get(self.q_index)
                    if result and result.get("choice"):
                        votes[result["choice"]] += 1
                state["reveal"] = {
                    "correct_ids": question.correct_ids,
                    "correct_names": [labels.get(cid, by_id[cid].name
                                                 if cid in by_id else cid)
                                      for cid in question.correct_ids],
                    "answer_text": question.answer_text,
                    "consensus": question.consensus,
                    "tally": [{"name": n, "votes": v}
                              for n, v in question.tally],
                    "votes": {cid: votes.get(cid, 0)
                              for cid in question.choices},
                    "results": self.reveal_results,
                    "quip": self._quip(question),
                    # How many survey respondents actually said each
                    # option (this-or-that / wager / majority).
                    "survey_counts": [
                        {"label": o["label"],
                         "count": len(matching_respondents(
                             self.respondents, question.category,
                             o["label"]))}
                        for o in question.options]
                    if question.kind in ("this_or_that", "wager",
                                         "majority") else [],
                }
        if self.phase in ("leaderboard", "final", "reveal"):
            state["leaderboard"] = self.leaderboard()
        if self.phase == "howto":
            slides = self._howto_slides()
            if 0 <= self.howto_index < len(slides):
                state["howto"] = dict(slides[self.howto_index],
                                      index=self.howto_index + 1,
                                      total=len(slides))
        if self.phase == "interstitial" and question:
            state["interstitial"] = {
                "title": question.extra.get("title", ""),
                "text": question.extra.get("text", ""),
                "emoji": question.extra.get("emoji", "")}
        if self.phase in ("leaderboard", "final", "awards"):
            state["leaderboard"] = self.leaderboard()
        if self.phase == "final":
            state["awards"] = self.awards()
            state["awards_done"] = self.awards_done
        if self.phase == "awards":
            all_awards = self.awards()
            if 0 <= self.award_index < len(all_awards):
                state["award"] = dict(
                    all_awards[self.award_index],
                    index=self.award_index + 1, total=len(all_awards))
        player = self.players.get(token) if token else None
        if player:
            mine = {"name": player.display_name, "emoji": player.emoji,
                    "score": player.score, "streak": player.streak,
                    "survey_id": player.survey_id,
                    "identity_taken_by": player.identity_taken_by}
            result = player.answers.get(self.q_index)
            if result:
                mine["my_answer"] = result
            mine["sitting_out"] = bool(
                question and self.phase in ("question", "reveal")
                and self._sits_out(player, question))
            if question and self.phase == "question":
                mine["my_submitted"] = (
                    (self.q_index, question.stage) in player.submissions
                    or self.q_index in player.answers)
                mine["wager_max"] = self.wager_max(player)
                mine["my_wager"] = player.wagers.get(self.q_index)
            board = self.leaderboard()
            for entry in board:
                if entry["name"] == player.display_name:
                    mine["rank"] = entry["rank"]
                    break
            state["me"] = mine
        return state
