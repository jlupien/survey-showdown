"""Unit tests: python3 -m unittest discover -s tests -v"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import game as g
import qr

CONFIG = {
    "QUESTION_COUNT": 10, "QUESTION_SECONDS": 10,
    "LIGHTNING_QUESTIONS": 2, "LIGHTNING_SECONDS": 5,
    "LIGHTNING_MULTIPLIER": 2, "BASE_POINTS": 1000, "SPEED_BONUS": 500,
    "STREAK_BONUS": 50, "CHOICES_MODE": "all", "LEADERBOARD_EVERY": 3,
}

SAMPLE_CSV = """Timestamp,Your name,Favorite pizza topping,Best cook in the family,Favorite candy
12/15/2026 10:00:00,Patricia Example,Pepperoni,Patricia,York Peppermint Pattie
12/15/2026 10:01:00,Michael Example,Mushrooms,Patricia Example,Kit Kat
12/15/2026 10:02:00,Sam,Pepperoni,Grandma,York Peppermint Pattie
12/15/2026 10:03:00,Jo,,Patricia,Skittles
"""


def respondents(csv_text=SAMPLE_CSV):
    return g.load_respondents(csv_text)


class TestImport(unittest.TestCase):
    def test_header_mapping_and_blanks(self):
        people = respondents()
        self.assertEqual([p.name for p in people],
                         ["Patricia Example", "Michael Example", "Sam", "Jo"])
        self.assertNotIn("pizza_topping", people[3].answers)  # blank skipped
        self.assertEqual(people[0].answers["pizza_topping"], "Pepperoni")

    def test_column_order_tolerant(self):
        csv_text = ("Favorite candy,Your name,Timestamp\n"
                    "Twix,Sam,12/15/2026 10:00:00\n")
        people = respondents(csv_text)
        self.assertEqual(people[0].answers["candy"], "Twix")

    def test_duplicate_submission_latest_wins(self):
        csv_text = ("Timestamp,Your name,Favorite candy\n"
                    "12/15/2026 10:00:00,Sam,Twix\n"
                    "12/16/2026 10:00:00,sam,Kit Kat\n")
        people = respondents(csv_text)
        self.assertEqual(len(people), 1)
        self.assertEqual(people[0].answers["candy"], "Kit Kat")

    def test_missing_name_column_raises(self):
        with self.assertRaises(ValueError):
            respondents("Favorite candy\nTwix\n")


class TestDuplicatesAndConsensus(unittest.TestCase):
    def test_duplicate_answer_any_match_correct(self):
        people = respondents()
        q = g.make_question(people, people[0], "pizza_topping")
        names = {r.name for r in people if r.id in q.correct_ids}
        self.assertEqual(names, {"Patricia Example", "Sam"})
        self.assertIn("pepperoni", q.prompt.lower())

    def test_normalization_matches_variants(self):
        csv_text = ("Your name,Favorite candy\n"
                    "A,York Peppermint Pattie\n"
                    "B, york peppermint pattie. \n"
                    "C,Twix\n")
        people = respondents(csv_text)
        q = g.make_question(people, people[0], "candy")
        self.assertEqual(len(q.correct_ids), 2)

    def test_best_cook_consensus(self):
        people = respondents()
        q = g.make_consensus_question(people)
        self.assertIsNotNone(q)
        self.assertTrue(q.consensus)
        # Patricia named 3 times (incl. "Patricia Example"), Grandma once.
        self.assertEqual(q.correct_ids, [people[0].id])
        tally = dict(q.tally)
        self.assertEqual(tally["Patricia Example"], 3)
        self.assertEqual(tally["Grandma"], 1)

    def test_best_cook_tie_any_tied_correct(self):
        csv_text = ("Your name,Best cook in the family\n"
                    "Mom,Mom\nDad,Dad\nKid,Mom\nKid2,Dad\n")
        people = respondents(csv_text)
        q = g.make_consensus_question(people)
        self.assertEqual(set(q.correct_ids), {people[0].id, people[1].id})

    def test_consensus_none_when_no_respondent_named(self):
        csv_text = "Your name,Best cook in the family\nA,Grandma\nB,Grandpa\n"
        self.assertIsNone(g.make_consensus_question(respondents(csv_text)))


class TestGeneration(unittest.TestCase):
    def test_balanced_no_repeats(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "data",
                               "sample_responses.csv"), encoding="utf-8") as f:
            people = g.load_respondents(f.read())
        questions = g.generate_questions(people, 24, seed=42)
        self.assertEqual(len(questions), 24)
        seen = [(q.featured_id, q.category) for q in questions
                if q.kind == "whose"]
        self.assertEqual(len(seen), len(set(seen)), "person+category repeated")
        from collections import Counter
        per_person = Counter(fid for fid, _ in seen)
        # Balanced: nobody featured more than twice as often as anyone else.
        self.assertLessEqual(max(per_person.values()),
                             min(per_person.values()) + 2)

    def test_deterministic_seed(self):
        people = respondents()
        a = [q.prompt for q in g.generate_questions(people, 5, seed=7)]
        b = [q.prompt for q in g.generate_questions(people, 5, seed=7)]
        self.assertEqual(a, b)

    def test_deck_override(self):
        people = respondents()
        deck = {"questions": [
            {"person": "Sam", "category": "pizza_topping"},
            {"person": "Patricia Example", "category": "Favorite candy",
             "prompt": "Custom prompt?"},
            {"type": "consensus", "category": "best_cook",
             "correct": ["Patricia Example"]},
        ]}
        questions = g.questions_from_deck(people, deck)
        self.assertEqual(len(questions), 3)
        self.assertEqual(questions[1].prompt, "Custom prompt?")
        self.assertTrue(questions[2].consensus)
        with self.assertRaises(ValueError):
            g.questions_from_deck(people, {"questions": [
                {"person": "Nobody", "category": "candy"}]})


class TestScoringAndFlow(unittest.TestCase):
    def make_game(self):
        people = respondents()
        game = g.Game(people, dict(CONFIG), seed=1)
        return people, game

    def test_own_question_sits_out(self):
        people, game = self.make_game()
        deck = {"include_consensus": False, "questions": [{"person": "Sam", "category": "pizza_topping"},
                              {"person": "Sam", "category": "candy"}]}
        game.deck = deck
        sam = game.join("Sam", "🎄", people[2].id)
        other = game.join("Other", "⛄", None)
        sam.streak = 2
        game.start()
        sam.streak = 2  # start() resets; sit-out must not touch it
        # Sam is featured: answer rejected, state says sitting out,
        # denominator excludes Sam.
        self.assertIsNone(game.answer(sam.token, people[2].id))
        state = game.state_for(sam.token)
        self.assertTrue(state["me"]["sitting_out"])
        self.assertEqual(state["question"]["eligible_count"], 1)
        self.assertEqual(sam.score, 0)
        self.assertEqual(sam.streak, 2)
        self.assertEqual(sam.answered_count, 0)
        # Other picks Patricia (also pepperoni): correct via duplicate rule.
        result = game.answer(other.token, people[0].id)
        self.assertTrue(result["correct"])
        self.assertGreater(result["points"], 0)
        # Auto-reveal once every *eligible* player answered (Sam sat out).
        self.assertEqual(game.phase, "reveal")
        sam_chip = next(r for r in game.reveal_results
                        if r["name"] == "Sam")
        self.assertTrue(sam_chip["own"])  # TV hides featured chip

    def test_speed_bonus_bounds_and_wrong_answer(self):
        people, game = self.make_game()
        game.deck = {"include_consensus": False, "questions": [
            {"person": "Michael Example", "category": "pizza_topping"}]}
        game.config["LIGHTNING_QUESTIONS"] = 0
        fast = game.join("Fast", "🎄", None)
        wrong = game.join("Wrong", "⛄", None)
        game.start()
        result = game.answer(fast.token, people[1].id)
        self.assertGreaterEqual(result["points"], CONFIG["BASE_POINTS"])
        self.assertLessEqual(result["points"],
                             CONFIG["BASE_POINTS"] + CONFIG["SPEED_BONUS"])
        result = game.answer(wrong.token, people[3].id)  # Jo: no topping
        self.assertFalse(result["correct"])
        self.assertEqual(result["points"], 0)
        self.assertEqual(wrong.streak, 0)

    def test_first_answer_sticks_and_duplicate_names(self):
        people, game = self.make_game()
        a = game.join("Sam", "🎄", None)
        b = game.join("Sam", "⛄", None)
        self.assertEqual(a.display_name, "Sam")
        self.assertEqual(b.display_name, "Sam (2)")
        game.deck = {"include_consensus": False, "questions": [
            {"person": "Michael Example", "category": "pizza_topping"}]}
        game.start()
        first = game.answer(a.token, people[3].id)
        second = game.answer(a.token, people[1].id)
        self.assertEqual(first, second)
        self.assertFalse(second["correct"])

    def test_full_flow_to_final(self):
        people, game = self.make_game()
        game.join("A", "🎄", None)
        game.join("B", "⛄", None)
        game.start(question_count=7)
        self.assertEqual(len(game.questions), 7)
        guard = 0
        while game.phase != "final" and guard < 100:
            guard += 1
            if game.phase == "question":
                q = game.current_question
                for p in list(game.players.values()):
                    game.answer(p.token, q.correct_ids[0])
            else:
                game.advance()
        self.assertEqual(game.phase, "final")
        board = game.leaderboard()
        self.assertEqual(board[0]["rank"], 1)
        self.assertGreater(board[0]["score"], 0)

    def test_lightning_flag_and_double_points(self):
        people, game = self.make_game()
        player = game.join("A", "🎄", None)
        game.start(question_count=3)  # last 2 are lightning per CONFIG
        game.advance()               # reveal Q1 (no answer)
        game.advance()               # -> Q2 (lightning) or leaderboard
        while game.phase == "leaderboard":
            game.advance()
        self.assertTrue(game.lightning)
        self.assertEqual(game.question_seconds, CONFIG["LIGHTNING_SECONDS"])
        q = game.current_question
        result = game.answer(player.token, q.correct_ids[0])
        self.assertGreaterEqual(result["points"],
                                2 * CONFIG["BASE_POINTS"])


class TestQr(unittest.TestCase):
    def test_qr_svg_and_capacity(self):
        svg = qr.to_svg("http://192.168.1.42:8000/play")
        self.assertIn("<svg", svg)
        matrix = qr.encode("http://192.168.1.42:8000/play")
        self.assertEqual(matrix.size, matrix.version * 4 + 17)
        with self.assertRaises(ValueError):
            qr.encode("x" * 200)


class TestTimerAndLightningChoices(unittest.TestCase):
    def test_many_choices_get_extra_seconds(self):
        # respondents() has 4 people; pad to 10 for the >=8 rule.
        people = respondents()
        for i in range(6):
            extra = g.Respondent("Extra %d" % i,
                                 {"candy": "Candy %d" % i})
            extra.id = "x%d" % i
            people.append(extra)
        game = g.Game(people, dict(CONFIG), seed=1)
        game.join("A", "🎄", None)
        game.start(question_count=10)
        self.assertEqual(len(game.current_question.choices), 10)
        self.assertEqual(game.question_seconds,
                         CONFIG["QUESTION_SECONDS"] + 2)

    def test_few_choices_base_seconds_and_lightning_cap(self):
        people = respondents()
        for i in range(6):
            extra = g.Respondent("Extra %d" % i,
                                 {"candy": "Candy %d" % i})
            extra.id = "x%d" % i
            people.append(extra)
        game = g.Game(people, dict(CONFIG), seed=1)
        game.join("A", "🎄", None)
        game.start(question_count=10)
        lightning = [q for i, q in enumerate(game.questions)
                     if game._is_lightning(i, len(game.questions))]
        self.assertTrue(lightning)
        for q in lightning:
            self.assertLessEqual(len(q.choices), 4)
            for cid in q.correct_ids:
                self.assertIn(cid, q.choices)
        # With choices limited to 4, normal questions use base seconds.
        cfg = dict(CONFIG, CHOICES_MODE=4)
        game2 = g.Game(people, cfg, seed=1)
        game2.join("A", "🎄", None)
        game2.start(question_count=10)
        self.assertEqual(len(game2.current_question.choices), 4)
        self.assertEqual(game2.question_seconds, CONFIG["QUESTION_SECONDS"])


class TestConsensusGuaranteed(unittest.TestCase):
    def _game_with_cook_votes(self):
        people = respondents()
        for r in people:
            r.answers["best_cook"] = people[0].name
        game = g.Game(people, dict(CONFIG), seed=1)
        game.join("A", "🎄", None)
        return people, game

    def test_consensus_early_and_never_lightning(self):
        for count in (4, 6, 24):
            people, game = self._game_with_cook_votes()
            game.start(question_count=count)
            idx = [i for i, q in enumerate(game.questions) if q.consensus]
            self.assertEqual(len(idx), 1, count)
            self.assertLessEqual(idx[0], 2, count)
            self.assertFalse(game._is_lightning(idx[0], len(game.questions)))

    def test_best_cook_picking_self_scores_points(self):
        # Unlike own-answer questions, the consensus winner doesn't know
        # the family picked them, so picking themselves scores normally.
        people, game = self._game_with_cook_votes()
        winner = game.join("Winner", "👩‍🍳", people[0].id)
        game.deck = {"questions": [
            {"type": "consensus", "category": "best_cook"}]}
        game.start(question_count=1)
        self.assertTrue(game.current_question.consensus)
        result = game.answer(winner.token, people[0].id)
        self.assertTrue(result["correct"])
        self.assertFalse(result["own"])
        self.assertGreater(result["points"], 0)

    def test_deck_without_consensus_gets_one_inserted(self):
        people, game = self._game_with_cook_votes()
        game.deck = {"questions": [
            {"person": people[1].name, "category": "candy"},
            {"person": people[2].name, "category": "candy"},
            {"person": people[3].name, "category": "candy"},
            {"person": people[1].name, "category": "candy"}]}
        game.start(question_count=4)
        # Curated deck is exact, plus the guaranteed consensus insertion.
        self.assertEqual(len(game.questions), 5)
        self.assertTrue(any(q.consensus for q in game.questions))

    def test_deck_consensus_at_end_moved_early_not_truncated(self):
        people, game = self._game_with_cook_votes()
        game.deck = {"questions": [
            {"person": people[1].name, "category": "candy"},
            {"person": people[2].name, "category": "candy"},
            {"person": people[3].name, "category": "candy"},
            {"person": people[1].name, "category": "candy"},
            {"type": "consensus", "category": "best_cook"}]}
        game.start(question_count=4)
        idx = [i for i, q in enumerate(game.questions) if q.consensus]
        self.assertEqual(len(idx), 1)
        self.assertLessEqual(idx[0], 2)


class TestSpecials(unittest.TestCase):
    def _sample_game(self, deck):
        with open(os.path.join(os.path.dirname(__file__), "..", "data",
                               "sample_responses.csv"), encoding="utf-8") as f:
            people = g.load_respondents(f.read())
        game = g.Game(people, dict(CONFIG), deck=deck, seed=3)
        players = [game.join("P%d" % i, "🎄", None) for i in range(4)]
        return people, game, players

    def test_mix_in_24(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "data",
                               "sample_responses.csv"), encoding="utf-8") as f:
            people = g.load_respondents(f.read())
        kinds = [q.kind for q in g.generate_questions(people, 24, seed=42)]
        for kind in ("prediction", "this_or_that", "majority",
                     "odd_one_out", "fibbage", "drawing", "wager",
                     "consensus"):
            self.assertIn(kind, kinds)
        self.assertEqual(kinds[-1], "wager")
        self.assertEqual(kinds[2], "consensus")

    def test_prediction_exact_and_off_by_one(self):
        deck = {"include_consensus": False,
                "questions": [{"type": "prediction", "category": "candy",
                               "answer": "Kit Kat"}]}
        people, game, players = self._sample_game(deck)
        game.start(question_count=1)
        q = game.current_question
        count = q.extra["correct_count"]
        r = game.answer(players[0].token, "o%d" % count)
        self.assertTrue(r["correct"])
        self.assertGreaterEqual(r["points"], 1000)
        r = game.answer(players[1].token, "o%d" % (count + 1))
        self.assertFalse(r["correct"])
        self.assertGreater(r["points"], 0)  # half points

    def test_majority_vote_scores_at_reveal(self):
        deck = {"include_consensus": False,
                "questions": [{"type": "majority", "category": "candy"}]}
        people, game, players = self._sample_game(deck)
        game.start(question_count=1)
        choices = game.current_question.choices
        for p in players[:3]:
            game.answer(p.token, choices[0])
        game.answer(players[3].token, choices[1])  # auto-reveals
        self.assertEqual(game.phase, "reveal")
        self.assertGreater(players[0].score, 0)
        self.assertEqual(players[3].score, 0)

    def test_fibbage_write_pick_fool(self):
        deck = {"include_consensus": False,
                "questions": [{"type": "fibbage",
                               "person": "Test Cara",
                               "category": "useless_talent"}]}
        people, game, players = self._sample_game(deck)
        game.start(question_count=1)
        self.assertEqual(game.current_question.stage, "write")
        real = game.current_question.extra["real_answer"]
        bad = game.submit(players[0].token, text=real)
        self.assertFalse(bad["ok"])  # can't submit the real answer
        for i, p in enumerate(players):
            self.assertTrue(game.submit(p.token, text="fake %d" % i)["ok"])
        self.assertEqual(game.current_question.stage, "stage_intro")
        game.advance()
        self.assertEqual(game.current_question.stage, "pick")
        # P1 and P2 fall for P0's fake; P3 picks the real one.
        game.answer(players[0].token, "real")
        game.answer(players[1].token, "fake:%s" % players[0].token)
        game.answer(players[2].token, "fake:%s" % players[0].token)
        game.answer(players[3].token, "real")
        self.assertEqual(game.phase, "reveal")
        self.assertGreaterEqual(players[0].score, 1000 + 1000)  # real+fooled
        self.assertEqual(players[1].score, 0)
        self.assertGreater(players[3].score, 0)

    def test_drawing_vote(self):
        deck = {"include_consensus": False,
                "questions": [{"type": "drawing", "person": "Test Ben",
                               "category": "dream_vacation"}]}
        people, game, players = self._sample_game(deck)
        game.start(question_count=1)
        img = "data:image/png;base64,iVBORw0KGgo="
        for p in players:
            self.assertTrue(game.submit(p.token, image=img)["ok"])
        self.assertEqual(game.current_question.stage, "stage_intro")
        game.advance()
        self.assertEqual(game.current_question.stage, "vote")
        # Own drawing can't be voted for.
        self.assertIsNone(game.answer(players[0].token,
                                      "draw:%s" % players[0].token))
        for p in players[1:]:
            game.answer(p.token, "draw:%s" % players[0].token)
        game.answer(players[0].token, "draw:%s" % players[1].token)
        self.assertEqual(game.phase, "reveal")
        self.assertGreaterEqual(players[0].score, 1200)  # 3 votes x 400

    def test_wager_last_place_can_bet_it_all(self):
        deck = {"include_consensus": False,
                "questions": [{"type": "wager", "category": "candy"}]}
        people, game, players = self._sample_game(deck)
        players[0].score = 4000
        players[1].score = 1000  # last place (others 0? set all)
        players[2].score = 2000
        players[3].score = 3000
        game.start(question_count=1)
        # start() resets scores; set again for the wager math.
        players[0].score, players[1].score = 4000, 1000
        players[2].score, players[3].score = 2000, 3000
        self.assertEqual(game.wager_max(players[1]), 1000)
        self.assertEqual(game.wager_max(players[0]), 2000)
        self.assertEqual(game.current_question.stage, "wager")
        game.submit(players[1].token, wager=1000)
        for p in (players[0], players[2], players[3]):
            game.submit(p.token, wager=0)
        self.assertEqual(game.current_question.stage, "intro")
        game.advance()
        self.assertEqual(game.current_question.stage, "answer")
        correct = game.current_question.correct_ids[0]
        wrong = [c for c in game.current_question.choices
                 if c != correct][0]
        game.answer(players[1].token, correct)
        self.assertEqual(players[1].score, 2000)  # doubled
        game.answer(players[0].token, wrong)
        self.assertEqual(players[0].score, 4000)  # wagered 0, no loss

    def test_awards_and_quip(self):
        deck = {"include_consensus": False,
                "questions": [{"person": "Test Cara",
                               "category": "pizza_topping"}]}
        people, game, players = self._sample_game(deck)
        game.start(question_count=1)
        sam = next(r for r in people if r.name == "Test Cara")
        for p in players:
            game.answer(p.token, sam.id)
        state = game.state_for(players[0].token)
        self.assertTrue(state["reveal"]["quip"])
        game.advance()
        self.assertEqual(game.phase, "final")
        titles = [a["title"] for a in game.awards()]
        self.assertTrue(any("Mind-Reader" in t for t in titles))


class TestDeckConfig(unittest.TestCase):
    def test_seconds_options_correct_overrides(self):
        people = respondents()
        deck = {"questions": [
            {"type": "this_or_that", "category": "candy", "seconds": 20,
             "options": ["Kit Kat", "Skittles"], "correct": "Kit Kat"},
            {"type": "fibbage", "person": "Sam",
             "category": "pizza_topping",
             "seconds": {"write": 25, "pick": 10}}]}
        questions = g.questions_from_deck(people, deck)
        self.assertEqual(questions[0].seconds_override, 20)
        self.assertEqual([o["label"] for o in questions[0].options],
                         ["Kit Kat", "Skittles"])
        self.assertEqual(questions[0].correct_ids, ["o0"])
        self.assertEqual(questions[1].stage_seconds,
                         {"write": 25, "pick": 10})

    def test_fibbage_featured_gets_round_average(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "data",
                               "sample_responses.csv"), encoding="utf-8") as f:
            people = g.load_respondents(f.read())
        sam = next(r for r in people if r.name == "Test Cara")
        deck = {"include_consensus": False,
                "questions": [{"type": "fibbage", "person": "Test Cara",
                               "category": "useless_talent"}]}
        game = g.Game(people, dict(CONFIG), deck=deck, seed=3)
        featured = game.join("Sam", "🎄", sam.id)
        others = [game.join("P%d" % i, "⛄", None) for i in range(3)]
        game.start(question_count=1)
        for i, p in enumerate([featured] + others):
            game.submit(p.token, text="fake %d" % i)
        game.advance()  # stage_intro -> pick
        game.answer(featured.token, "real")       # sits out
        game.answer(others[0].token, "real")      # correct ~1000+
        game.answer(others[1].token,
                    "fake:%s" % others[0].token)  # fooled, 0
        game.answer(others[2].token,
                    "fake:%s" % others[0].token)  # fooled, 0
        # others earned ~1500, 0, 0 (+1000 fooling to others[0]... wait
        # others[0] also fooled two people: +1000). Featured = average.
        expected = round(sum(p.score for p in others) / 3)
        self.assertEqual(featured.score, expected)
        self.assertGreater(featured.score, 0)


class TestInterstitialsLeaveAwards(unittest.TestCase):
    def test_interstitial_and_leaderboard_entries(self):
        people = respondents()
        deck = {"include_consensus": False, "questions": [
            {"person": "Sam", "category": "pizza_topping"},
            {"type": "interstitial", "emoji": "⚡", "title": "Speed Round!",
             "text": "7 seconds, double points."},
            {"person": "Jo", "category": "candy", "seconds": 7,
             "lightning": True},
            {"type": "leaderboard"},
            {"person": "Sam", "category": "candy"}]}
        game = g.Game(people, dict(CONFIG), deck=deck, seed=1)
        p = game.join("P", "🎄", None)
        game.start(question_count=10)
        self.assertEqual(game.phase, "question")
        game.answer(p.token, game.current_question.choices[0])
        game.advance()  # reveal -> interstitial
        self.assertEqual(game.phase, "interstitial")
        state = game.state_for(p.token)
        self.assertEqual(state["interstitial"]["title"], "Speed Round!")
        self.assertEqual(state["question_total"], 3)
        game.advance()  # -> lightning question
        self.assertEqual(game.phase, "question")
        self.assertTrue(game.lightning)
        self.assertEqual(game.question_seconds, 7)
        game.answer(p.token, game.current_question.choices[0])
        game.advance()  # -> leaderboard entry (no auto leaderboard)
        self.assertEqual(game.phase, "leaderboard")
        game.advance()
        self.assertEqual(game.phase, "question")

    def test_leave_frees_identity(self):
        people = respondents()
        game = g.Game(people, dict(CONFIG), seed=1)
        p = game.join("Sam", "🎄", people[2].id)
        self.assertTrue(game.leave(p.token))
        self.assertEqual(len(game.players), 0)
        state = game.state_for()
        claimed = [r["claimed_by"] for r in state["respondents"]]
        self.assertTrue(all(c is None for c in claimed))

    def test_awards_one_at_a_time(self):
        people = respondents()
        deck = {"include_consensus": False, "questions": [
            {"person": "Sam", "category": "pizza_topping"}]}
        game = g.Game(people, dict(CONFIG), deck=deck, seed=1)
        p = game.join("P", "🎄", None)
        game.start(question_count=1)
        game.answer(p.token, people[2].id)
        game.advance()
        self.assertEqual(game.phase, "final")
        game.advance()
        self.assertEqual(game.phase, "awards")
        award = game.state_for(p.token)["award"]
        self.assertEqual(award["index"], 1)
        self.assertTrue(award["description"])
        for _ in range(10):
            if game.phase == "final":
                break
            game.advance()
        self.assertEqual(game.phase, "final")
        self.assertTrue(game.awards_done)


class TestPlaytestFixes(unittest.TestCase):
    def test_what_is_deck_options_correct_mapping(self):
        # Regression: deck "options" override renumbered options and
        # correct_ids pointed at a distractor (family playtest Q2/Q17).
        people = respondents()
        deck = {"include_consensus": False, "questions": [
            {"type": "what_is", "person": "Jo", "category": "dessert",
             "options": ["Key lime pie", "Lemon bars", "Cheesecake"]}]}
        # Use test respondents: the fixture dessert may differ; find
        # a person/category and build options around their real answer.
        person = people[0]
        cat = next(iter(person.answers))
        real = person.answers[cat]
        deck["questions"] = [
            {"type": "what_is", "person": person.name, "category": cat,
             "options": [real, "Distractor A", "Distractor B"]}]
        game = g.Game(people, dict(CONFIG), deck=deck, seed=3)
        game.join("P", "🎄", None)
        game.start()
        q = game.current_question
        correct_labels = [o["label"] for o in q.options
                          if o["id"] in q.correct_ids]
        self.assertEqual(correct_labels, [real])

    def test_quip_all_correct_including_featured(self):
        people = respondents()
        deck = {"include_consensus": False, "questions": [
            {"person": people[0].name,
             "category": next(iter(people[0].answers))}]}
        game = g.Game(people, dict(CONFIG), deck=deck, seed=1)
        featured = game.join("Featured", "🎄", people[0].id)
        other = game.join("Other", "⛄", None)
        game.start()
        game.answer(featured.token, people[0].id)
        game.answer(other.token, people[0].id)
        self.assertEqual(game.phase, "reveal")
        quip = game._quip(game.current_question)
        self.assertTrue(any(x in quip for x in
                            ("Everyone got it", "clean sweep",
                             "Perfect harmony")), quip)

    def test_drawing_draft_used_on_timer_expiry(self):
        people = respondents()
        deck = {"include_consensus": False, "questions": [
            {"type": "drawing", "person": people[0].name,
             "category": next(iter(people[0].answers)),
             "seconds": {"draw": 60, "vote": 20}}]}
        game = g.Game(people, dict(CONFIG), deck=deck, seed=1)
        p1 = game.join("One", "🎄", None)
        p2 = game.join("Two", "⛄", None)
        game.start()
        img = "data:image/png;base64,iVBORw0KGgo="
        game.submit(p1.token, image=img, draft=True)
        game.submit(p2.token, image=img, draft=True)
        # Drafts don't advance the stage early.
        self.assertEqual(game.current_question.stage, "draw")
        game.question_started_at -= 1000
        game.tick()
        self.assertEqual(game.current_question.stage, "stage_intro")
        game.advance()
        self.assertEqual(game.current_question.stage, "vote")
        self.assertEqual(len(game.current_question.options), 2)

    def test_awards_cover_every_player(self):
        people = respondents()
        deck = {"include_consensus": False, "questions": [
            {"person": people[0].name,
             "category": next(iter(people[0].answers))}]}
        game = g.Game(people, dict(CONFIG), deck=deck, seed=1)
        names = []
        for i in range(6):
            p = game.join("Player%d" % i, "🎄", None)
            names.append(p.display_name)
        game.start()
        for p in list(game.players.values()):
            game.answer(p.token, people[0].id)
        awards = game.awards()
        winners = {a["winner"] for a in awards}
        for name in names:
            self.assertIn(name, winners)


class TestIntroAndOddOneOut(unittest.TestCase):
    def test_intro_stage_reads_then_answers(self):
        people = respondents()
        config = dict(CONFIG, INTRO_SECONDS=4)
        deck = {"include_consensus": False, "questions": [
            {"person": people[0].name,
             "category": next(iter(people[0].answers))}]}
        game = g.Game(people, config, deck=deck, seed=1)
        p = game.join("P", "🎄", None)
        game.start()
        self.assertEqual(game.current_question.stage, "intro")
        state = game.state_for(p.token)
        self.assertEqual(state["question"]["choices"], [])
        self.assertTrue(state["question"]["prompt"])
        game.question_started_at -= 100
        game.tick()
        self.assertEqual(game.current_question.stage, "answer")
        self.assertTrue(game.state_for(p.token)["question"]["choices"])

    def test_countdown_before_intro_spoils_nothing(self):
        people = respondents()
        config = dict(CONFIG, INTRO_SECONDS=4, COUNTDOWN_SECONDS=3)
        deck = {"include_consensus": False, "questions": [
            {"person": people[0].name,
             "category": next(iter(people[0].answers))}]}
        game = g.Game(people, config, deck=deck, seed=1)
        p = game.join("P", "🎄", None)
        game.start()
        self.assertEqual(game.current_question.stage, "countdown")
        state = game.state_for(p.token)
        self.assertEqual(state["question"]["prompt"], "")
        self.assertEqual(state["question"]["choices"], [])
        game.question_started_at -= 100
        game.tick()
        self.assertEqual(game.current_question.stage, "intro")

    def test_choices_capped_at_six_including_correct(self):
        csv_text = "Timestamp,Your name,Favorite candy\n" + "".join(
            "12/15/2026 10:0%d:00,Person%d,Candy%d\n" % (i, i, i)
            for i in range(10))
        people = respondents(csv_text)
        config = dict(CONFIG, CHOICES_MODE=6, LIGHTNING_QUESTIONS=0)
        deck = {"include_consensus": False, "questions": [
            {"person": "Person3", "category": "candy"}]}
        game = g.Game(people, config, deck=deck, seed=1)
        game.join("P", "🎄", None)
        game.start()
        q = game.current_question
        self.assertEqual(len(q.options), 6)
        self.assertIn(people[3].id, [o["id"] for o in q.options])

    def test_theme_from_deck(self):
        self.assertEqual(g.theme_from_deck(None)["name"], "christmas")
        self.assertEqual(g.theme_from_deck({"theme": "survivor"})["title"],
                         "Survivor Favorites Game")
        custom = g.theme_from_deck(
            {"theme": {"name": "survivor", "title": "Finale Night"}})
        self.assertEqual(custom["title"], "Finale Night")
        self.assertEqual(custom["particles"], "embers")
        people = respondents()
        game = g.Game(people, dict(CONFIG),
                      deck={"theme": "survivor", "questions": []})
        self.assertEqual(game.state_for()["theme"]["name"], "survivor")

    def test_odd_one_out_same_category_spot_real(self):
        people = respondents()
        deck = {"include_consensus": False, "questions": [
            {"type": "odd_one_out", "person": "Michael Example",
             "category": "candy", "seed": 2}]}
        game = g.Game(people, dict(CONFIG), deck=deck, seed=1)
        game.join("P", "🎄", None)
        game.start()
        q = game.current_question
        self.assertIn("One of these is Michael Example's", q.prompt)
        correct = [o["label"] for o in q.options if o["id"] in q.correct_ids]
        self.assertEqual(correct, ["Kit Kat"])
        labels = [o["label"] for o in q.options]
        self.assertTrue(all(":" not in label for label in labels))


class TestSurveyClaim(unittest.TestCase):
    def test_second_claim_transfers_identity(self):
        people = respondents()
        game = g.Game(people, dict(CONFIG), seed=1)
        sid = people[0].id
        a = game.join("A", "🎄", sid)
        b = game.join("B", "⭐", sid)
        self.assertIsNone(a.survey_id)
        self.assertEqual(b.survey_id, sid)
        state = game.state_for(None)
        claimed = [r for r in state["respondents"] if r["claimed_by"]]
        self.assertEqual([(r["id"], r["claimed_by"]) for r in claimed],
                         [(sid, "B")])
        # Previous holder is told, keeps playing, and can re-link.
        self.assertEqual(a.identity_taken_by, "B")
        game.join("A", "🎄", people[1].id, token=a.token)
        self.assertEqual(a.survey_id, people[1].id)
        self.assertIsNone(a.identity_taken_by)
        # Dismissing (explicit None) also clears the notice.
        game.join("C", "🦌", people[1].id)
        self.assertEqual(a.identity_taken_by, "C")
        game.join("A", "🎄", None, token=a.token)
        self.assertIsNone(a.survey_id)
        self.assertIsNone(a.identity_taken_by)


class TestHowto(unittest.TestCase):
    def test_slides_then_first_question_and_skip(self):
        people = respondents()
        cfg = dict(CONFIG, HOWTO=True)
        game = g.Game(people, cfg, seed=1)
        game.join("A", "🎄", None)
        game.start(question_count=3)
        self.assertEqual(game.phase, "howto")
        self.assertEqual(game.state_for()["howto"]["index"], 1)
        game.tick()  # no auto-advance: slides hold for host Space
        self.assertEqual(game.phase, "howto")
        self.assertEqual(game.state_for()["howto"]["index"], 1)
        for _ in range(len(g.HOWTO_SLIDES)):
            game.advance()
        self.assertEqual(game.phase, "question")
        game2 = g.Game(people, cfg, seed=1)
        game2.join("A", "🎄", None)
        game2.start(question_count=3)
        game2.skip()
        self.assertEqual(game2.phase, "question")


class TestPractice(unittest.TestCase):
    def test_practice_unscored_and_unnumbered(self):
        cfg = dict(CONFIG, PRACTICE=True)
        game = g.Game(respondents(), cfg, seed=1)
        p = game.join("A", "🎄", None)
        game.start(question_count=3)
        q = game.current_question
        self.assertTrue(q.extra.get("practice"))
        self.assertEqual([o["label"] for o in q.options],
                         ["Ben", "Ana", "Dan", "Cara"])
        state = game.state_for(p.token)
        self.assertEqual(state["question_number"], 0)
        self.assertEqual(state["question_total"], 3)
        q.stage = "answer"
        result = game.answer(p.token, "practice:ana")
        self.assertTrue(result["correct"])
        self.assertEqual(result["points"], 0)
        self.assertEqual(p.score, 0)
        self.assertEqual(p.streak, 0)
        self.assertEqual(p.answered_count, 0)


class TestSurvivorPlaytestFixes(unittest.TestCase):
    def _sample(self, deck):
        with open(os.path.join(os.path.dirname(__file__), "..", "data",
                               "sample_responses.csv"),
                  encoding="utf-8") as f:
            people = g.load_respondents(f.read())
        game = g.Game(people, dict(CONFIG), deck=deck, seed=3)
        return people, game

    def test_fibbage_featured_sits_out_write_and_pick(self):
        deck = {"include_consensus": False,
                "questions": [{"type": "fibbage", "person": "Test Cara",
                               "category": "useless_talent"}]}
        people, game = self._sample(deck)
        featured_id = next(r.id for r in people if r.name == "Test Cara")
        featured = game.join("Featured", "🔥", featured_id)
        others = [game.join("P%d" % i, "⛄", None) for i in range(3)]
        game.start(question_count=1)
        self.assertFalse(game.submit(featured.token, text="fake")["ok"])
        for i, p in enumerate(others):
            self.assertTrue(game.submit(p.token,
                                        text="fake %d" % i)["ok"])
        # Stage advances without waiting on featured.
        self.assertEqual(game.current_question.stage, "stage_intro")
        game.advance()
        self.assertEqual(game.current_question.stage, "pick")
        self.assertIsNone(game.answer(featured.token, "real"))
        game.answer(others[0].token, "real")
        game.answer(others[1].token, "fake:%s" % others[0].token)
        game.answer(others[2].token, "fake:%s" % others[0].token)
        self.assertEqual(game.phase, "reveal")
        expected = round(sum(p.score for p in others) / 3)
        self.assertEqual(featured.score, expected)  # round average
        self.assertGreater(featured.score, 0)
        self.assertEqual(featured.answered_count, 0)

    def test_pick_and_vote_time_scale_with_options(self):
        deck = {"include_consensus": False,
                "questions": [{"type": "fibbage", "person": "Test Cara",
                               "category": "useless_talent"}]}
        people, game = self._sample(deck)
        players = [game.join("P%d" % i, "🎄", None) for i in range(10)]
        game.start(question_count=1)
        for i, p in enumerate(players):
            game.submit(p.token, text="fake %d" % i)
        game.advance()  # stage_intro -> pick, 11 options
        self.assertEqual(len(game.current_question.options), 11)
        self.assertEqual(game.question_seconds, 15 + 3 * 6)
        # Drawing vote scaling + cap.
        q = g.Question("candy", "Draw", "x", [], kind="drawing",
                       options=[{"id": "d%d" % i, "label": "x"}
                                for i in range(10)])
        q.stage = "vote"
        self.assertEqual(game._stage_seconds(q), 20 + 3 * 6)
        q.options = [{"id": "d%d" % i, "label": "x"} for i in range(30)]
        self.assertEqual(game._stage_seconds(q), 50)
        q.stage = "pick"
        self.assertEqual(game._stage_seconds(q), 45)
        # Deck override still wins.
        q.stage_seconds = {"pick": 9}
        self.assertEqual(game._stage_seconds(q), 9)

    def test_lightning_intro_at_least_four_seconds(self):
        people = respondents()
        cfg = dict(CONFIG, INTRO_SECONDS=4)
        deck = {"include_consensus": False, "questions": [
            {"person": "Sam", "category": "candy", "lightning": True}]}
        game = g.Game(people, cfg, deck=deck, seed=1)
        game.join("P", "🎄", None)
        game.start()
        self.assertTrue(game.lightning)
        self.assertEqual(game.current_question.stage, "intro")
        self.assertGreaterEqual(game.question_seconds, 4)

    def test_theme_quip_emoji_and_generic_no_christmas(self):
        self.assertEqual(g.theme_from_deck({"theme": "survivor"})
                         ["quip_emoji"], "🔥")
        self.assertEqual(g.theme_from_deck({"theme": "generic"})
                         ["quip_emoji"], "💬")
        self.assertEqual(g.theme_from_deck(None)["quip_emoji"], "🎅")
        deck = {"theme": "survivor", "include_consensus": False,
                "questions": [{"person": "Sam", "category": "candy"}]}
        game = g.Game(respondents(), dict(CONFIG), deck=deck, seed=1)
        p = game.join("NoEmoji", None, None)
        self.assertEqual(p.emoji, "🔥")  # theme avatar, not 🎄


class TestStaticAssets(unittest.TestCase):
    def test_play_js_has_no_undefined_render(self):
        # Regression: play.js used render._key with no render() defined
        # (copied from tv.js), so poll() threw and phones sat on a blank
        # snowy screen. Caught in phone testing.
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "..", "static", "play.js")) as f:
            js = f.read()
        self.assertNotIn("render._", js)
        self.assertIn("renderKeys", js)


if __name__ == "__main__":
    unittest.main()
