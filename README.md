# Survey Showdown

A Jackbox-style family trivia game built from a favorites survey. A
question goes up on the TV, everyone answers on their phone. Timer, speed
bonuses, special question types, a wager finale, superlative awards,
confetti. Christmas by default; the deck config can reskin it (Survivor,
generic) with no code change.

No installs, no accounts, no internet needed during the game. One Python 3
standard-library server on the MacBook; phones join over home Wi-Fi by
scanning a QR code.

## Get it and run it

```bash
cd ~/Code
git clone https://github.com/jlupien/survey-showdown.git
cd survey-showdown
```

Then either:

- **Double-click `start.command`** in Finder (opens a Terminal window
  showing the URLs; Ctrl+C there stops the game). If macOS says it can't
  be opened because it's not executable, run `chmod +x start.command`
  once in Terminal, or just use the next option:
- run `python3 server.py` in Terminal.

With no arguments, the server plays the curated 24-question test deck
(`data/test-decks/deck-a-full-24.json`) with its embedded fake
respondents. A specific game is one file:

```bash
python3 server.py --deck data/deck.json
```

Deck precedence: `--deck` if given, else `data/deck.json` (the real game,
when it exists), else the 24-question test deck. The startup banner prints
which deck loaded. For updates later: `git pull`, then start it again.

> First run: macOS may ask whether Python may accept incoming network
> connections. Click **Allow**, or phones won't be able to join. (If you
> clicked Deny once: System Settings → Network → Firewall → Options, allow
> Python, or just delete the entry and relaunch to get asked again.)

## Game night setup

1. Start the server (above). The Terminal prints the TV and phone URLs.
2. AirPlay the MacBook to the TV, open the **TV URL**
   (`http://<mac-ip>:8000/`, or `http://localhost:8000/` on the Mac itself)
   in a browser, and press **F** for fullscreen.
3. Everyone scans the **QR code** on the TV with their phone camera (same
   Wi-Fi network; the join URL is also printed under the QR code). They tap
   who they are from the survey list, or "I didn't fill out the form",
   then pick a display name (funny names welcome) and an emoji.
4. Host clicks **Start game** (or presses **Space**). The deck config
   controls question count, order, types, and per-question seconds; there
   is nothing to set in the lobby.

### Host controls (on the TV screen)

| Key / button | Action |
|---|---|
| **Space** / → / Enter | Start, advance stage, reveal, next, superlatives |
| **S** | Skip this question |
| **H** | Hide/show the host panel |
| **M** | Mute/unmute sound effects |
| **F** | Fullscreen |
| End game / Back to lobby | Buttons in the host panel |

The host joins on their own phone as a normal player. Questions
auto-reveal when the timer runs out or everyone has answered. One player
per survey entry: if someone claims an identity that's taken, the previous
holder is unlinked (points untouched) and can re-link from their phone.
Starting the game shows five how-to-play slides on the TV (each holds
until the host hits Space, S skips all): watch the TV and
answer on your phone, faster answers earn a bigger speed bonus,
duplicate answers all score, own-question rules, special rounds, and
awards at the end. Then one unscored practice question with fictional
people (Ana, Ben, Cara, Dan) at full countdown/intro/timer speed, so
the first real question is nobody's tutorial. A deck can opt out of
practice with `"practice": false`. A deck can opt out with `"howto": false` or
supply its own slide list.

Phones have a **Leave game** button in the lobby and at the end, which
removes the player from the TV and frees their survey identity.

## Rules, as implemented

- **Staged reveal:** a 3-second "next question in 3... 2... 1..." beat
  after each reveal (and from the lobby into question 1), then every
  question starts with a read stage (about 4
  seconds, at least 4 in lightning, longer for unusual mechanics like fibbage
  and drawing): the prompt and a one-line explanation of the
  question type are up, choices hidden, countdown running. Then choices
  appear and the answer timer starts fresh. The first question's read
  stage doubles as the game-start countdown. Host advance skips it.
- **Classic questions:** "Whose favorite pizza topping is pepperoni?"
  At most 6 respondents are choices (correct answers always included,
  the rest sampled), so 8-11 players don't mean scanning 11 buttons.
  Answer timer: 12 seconds (deck entries can override). No tick sounds
  while answering; countdown ticks only in the beats before choices.
- **Scoring:** 1000 points for correct, plus up to 500 speed bonus scaled
  by time remaining, plus a small streak bonus.
- **Duplicate answers:** if several people gave the same answer (four
  pepperoni fans), picking *any* of them scores full points. The reveal
  shows everyone who matched.
- **Your own question:** if the featured answer is yours, you sit that
  one out: no voting on your own survey entry (classic, reversed, and
  odd-one-out questions), no points, streak untouched, and you don't
  count toward the answered total. Your phone says "This one's about
  you — sit this one out." Consensus, prediction, this-or-that,
  majority, wager, and drawing rounds include everyone as usual.
- **Best cook (consensus):** "Who is the best cook in the family?"
  Correct = whoever was named most in the survey; the reveal shows only
  the anonymous tally, never who voted for whom. Always asked early
  (third question), never in the lightning round, even with a curated
  deck (opt out with `"include_consensus": false`). Picking yourself
  scores normally here, since you don't know the family picked you.
- **Reversed questions** (`what_is`): "What is Grandpa's favorite dinner?
  Meatloaf / Roast chicken / Pot roast / Grilled salmon", with
  hand-written plausible distractors. These avoid process-of-elimination
  late in the game.
- **Prediction:** "How many people said Kit Kat?" Exact count full
  points, off by one half points.
- **This-or-that:** "Which did more people pick?" from survey counts.
- **Majority rules:** live vote for the family's favorite among survey
  answers; backing the most-voted option scores.
- **Odd one out (spot the real one):** one person's answer to a single
  question, hidden among decoy answers to that same question (other
  people's real answers, or hand-written decoys in the deck config).
  Pick the one that's really theirs.
- **Fibbage:** write a convincing fake answer to someone's survey prompt
  (40s), then pick the real one (15s, +3s per option over 5, up to 45s,
  so big groups get time to read every fib). +500 per person you fool.
  The featured person sits out writing and picking but earns the average
  of what everyone else earned that round, so being featured is never a
  penalty.
- **Drawing round:** everyone draws the same survey answer on their phone
  (60s), then anonymous gallery vote (20s, +3s per drawing over 4, up
  to 50s; the TV gallery shrinks tiles to fit about ten drawings). +400 per vote your drawing
  gets, +500 for backing the winner. No voting for your own. A short
  interstitial separates drawing from voting (same between fibbage
  writing and picking), and phone verdicts say what the points were for
  ("Your drawing won!", "You fooled 2 people"). Phones
  autosave a draft of the canvas every few seconds, so if time expires
  before you hit Submit, whatever you've drawn still enters the gallery.
- **Lightning round:** quick-fire questions marked `"lightning": true` in
  the deck: 7 seconds, double points, max 4 choices, announced by an
  interstitial screen.
- **Wager finale:** the last question is a this-or-that you bet on before
  seeing it. Wager up to half your points; whoever is in last place may
  wager all of it, so a comeback is always possible. Right = win your
  wager, wrong = lose it.
- **Interstitials and leaderboards** are deck entries, not hardcoded:
  `{"type": "interstitial", "emoji": "⚡", "title": "Speed Round!",
  "text": "..."}` announces what's coming, and `{"type": "leaderboard"}`
  places a leaderboard screen exactly where the deck wants it. Decks
  without leaderboard entries fall back to every 6 questions.
- **Superlative awards** after the final standings, one per screen as the
  host advances (Family Mind-Reader, Speed Demon, Most Predictable, Dark
  Horse, Knows X Best, Best Liar, Family Artist, Bold Gambler, Hot Streak,
  So Close, Risk Taker, and sillier fallbacks), each with a plain-English
  description. Selection prefers covering a player with no award yet over
  a second award for someone, and the fallback pool guarantees everyone
  gets at least one. Host quips on every reveal.
- Late joins and phone reconnects (refresh, Wi-Fi blip) just work; your
  score is kept. Duplicate display names get a "(2)" suffix.

## The deck: one self-contained game file

A game is a single JSON config. It embeds the respondents and just the
answers the game needs, plus categories and every question in order with
its type and parameters. The server needs nothing else.

```json
{
  "theme": "christmas",
  "categories": {
    "superpower": {"label": "Superpower",
                   "headers": ["What superpower would you pick?"],
                   "prompt": "Who wants the superpower of {answer}?"}
  },
  "respondents": [
    {"name": "Test Ana", "answers": {"pizza_topping": "Mushrooms"}}
  ],
  "questions": [
    {"person": "Test Ana", "category": "pizza_topping"},
    {"type": "consensus", "category": "best_cook"},
    {"type": "prediction", "category": "candy", "answer": "Kit Kat"},
    {"type": "interstitial", "emoji": "⚡", "title": "Speed Round!",
     "text": "Fewer options, 7 seconds, double points."},
    {"person": "Test Dan", "category": "board_game", "seconds": 7,
     "lightning": true},
    {"type": "leaderboard"},
    {"type": "wager", "category": "candy"}
  ]
}
```

Top-level fields:

- `theme` (optional): `"christmas"` (default), `"survivor"`, or
  `"generic"`, or an object overriding fields of a preset, e.g.
  `{"name": "survivor", "title": "Finale Night"}`. Theme controls title,
  subtitle, launch/final text, background and accent colors, particles
  (snow, embers, or none), avatar emoji set, host quips, and fallback
  superlative awards. A Survivor game is a normal deck with
  `"theme": "survivor"`.
- `categories` (optional): deck-defined question categories.
- `respondents`: embedded survey answers the game needs.
- `questions`: every question in order.

Entry fields:

- `type`: omit for classic "whose answer is this", or `what_is`,
  `consensus`, `prediction`, `this_or_that`, `majority`, `odd_one_out`,
  `fibbage`, `drawing`, `wager`, `interstitial`, `leaderboard`. Any order
  works; put `wager` last.
- `person`: survey name (unique first name is fine).
- `category`: a built-in key (`board_game`, `best_cook`,
  `group_chat_role`, `breakfast`, `dinner`, `drink`, `holiday`, `movie`,
  `show`, `book`, `store`, `obsession`, `candy`, `dance_move`,
  `ice_cream`, `dream_vacation`, `smell`, `emoji`, `pizza_topping`,
  `useless_talent`, `fun_fact`), the form header text, or a category the
  deck itself defines. Specials auto-pick a category when omitted.
- `prompt` / `label` (optional): custom question phrasing / heading.
- `answer` (optional): override the answer text shown/matched (for
  prediction, picks which answer to count).
- `options` + `correct` (optional): specify choices and the correct
  label(s) explicitly instead of deriving them from the data. For
  `what_is`, supply plausible hand-written distractors.
- `seconds` (optional): time for the answer stage, or per-stage
  `{"write": 40, "pick": 15}` for fibbage, `{"draw": 60, "vote": 20}` for
  drawing, `{"wager": 30}` plus answer seconds for the wager.
- `lightning` (optional): double points, max 4 choices.
- Consensus entries: `correct` (optional) overrides the survey-tally
  winner.
- A different form entirely (different questions/people, e.g. Christmas
  Day) needs no code change: the deck defines its categories, embeds its
  respondents, and that's the whole game.
  `python3 server.py --deck data/deck-christmas-day.json`

Because the deck contains answers, the real one stays local and
gitignored (`data/deck.json`); never commit it.

### How the real deck gets made

CSVs are intermediate artifacts of the curation pipeline, not server
inputs: form export (raw CSV) → normalized CSV (canonical names and
answers; Grandma/Grammy/Gran become one person, spelling variants
merged) → designed deck with the relevant subset embedded. You (or an AI assistant) design
the deck from the responses, choosing question types to fit the data
(unique answers for classic "whose", shared answers for prediction, close
counts for this-or-that and the wager, funny long-tail answers for
odd-one-out/fibbage/drawing), the host vets it if not playing, and players who
must not see answers never do. The normalization step gets an audit list
(raw value → normalized value) for the host to eyeball, since that's where
the judgment calls live.

Before game night, verify the deck:

```bash
python3 tools/validate_deck.py data/responses.csv data/deck.json
# or, internal consistency only:
python3 tools/validate_deck.py data/deck.json
```

It checks the deck builds and every claimed answer is correct compared to
the normalized responses (attribution, prediction/this-or-that counts,
consensus tally, fibbage/drawing real answers, odd-one-out intruder,
majority options, and that each built question's correct option actually
is the real answer), and warns about repeats, ordering, lopsided wager
questions, and estimated runtime. Its report prints answers, so don't run
it where players can see it. On top of the validator, an independent
verification pass cross-checks the deck against the raw source responses
(not the normalized data) before game night, including normalization
judgment calls like who "Mom" refers to.

### Test decks

`data/test-decks/` holds three curated decks (24/16/12 questions) with
embedded fake respondents, built the same way the real deck will be, so
testing exercises the real path:

```bash
python3 server.py                                  # deck A (24) by default
python3 server.py --deck data/test-decks/deck-b-16.json
python3 tools/validate_deck.py data/test-decks/deck-a-full-24.json
python3 tools/simulate.py data/test-decks/deck-a-full-24.json
```

`data/sample_responses.csv` (10 fake people) and `data/deck.example.json`
remain as format references. If no deck exists at all, the server falls
back to auto-generating a mixed deck from a responses CSV
(`--data data/responses.csv`); that path is a fallback, not how the real
game is built.

## Tuning knobs

Defaults live in one `CONFIG` block at the top of `server.py`. The deck
overrides question count, order, and per-question seconds; CONFIG covers
scoring and fallback behavior:

```python
CONFIG = {
    "PORT": 8000,
    "QUESTION_COUNT": 24,       # auto-generated fallback deck only
    "QUESTION_SECONDS": 12,     # answer-stage seconds; deck overrides
    "COUNTDOWN_SECONDS": 3,     # beat before each intro (0 = off)
    "INTRO_SECONDS": 4,         # read stage before choices (0 = off)
    "MANY_CHOICES_THRESHOLD": 8,
    "MANY_CHOICES_EXTRA_SECONDS": 2,  # 8+ choices -> 14 seconds
    "LIGHTNING_QUESTIONS": 5,   # fallback deck lightning stretch size
    "LIGHTNING_SECONDS": 7,
    "LIGHTNING_MULTIPLIER": 2,
    "LIGHTNING_CHOICES_MAX": 4,
    "BASE_POINTS": 1000,
    "SPEED_BONUS": 500,
    "STREAK_BONUS": 50,
    "CHOICES_MODE": 6,          # max respondent choices; "all" for all
    "LEADERBOARD_EVERY": 6,     # fallback when deck has no leaderboard
                                # entries; 0 = only at the end
}
```

## Testing

```bash
python3 -m unittest discover -s tests -v   # unit tests
python3 tools/simulate.py                  # boots the server, plays the
                                           # default deck over HTTP with
                                           # simulated phones, shuts down
python3 tools/simulate.py data/test-decks/deck-b-16.json
```

## How it works

- `server.py` — stdlib HTTP server + CONFIG. Serves `/` (TV/host),
  `/play` (phones), `/api/state`, `/api/join`, `/api/leave`,
  `/api/answer`, `/api/submit` (fibbage text, drawings, wagers),
  `/api/host`, `/api/qr.svg`. Phones and TV poll state ~every 0.6s, which
  is plenty snappy on a LAN and survives reconnects gracefully.
- `game.py` — pure game logic: deck/CSV import, question generation,
  scoring, awards, state machine. No HTTP, fully unit-tested.
- `tools/validate_deck.py` — deck verification against the data.
- `tools/simulate.py` — full-game HTTP simulation.
- `qr.py` — a small self-contained QR encoder (byte mode, ECC M) so the
  join QR code works offline with zero dependencies.
- `static/` — TV and phone screens, theme applied from deck config
  (Christmas snow, Survivor embers, or none), hand-rolled confetti,
  WebAudio sound effects (no audio files, no CDN).

Security note: there's no password — anyone on your Wi-Fi could join or
press host buttons. That's the right tradeoff for a family game on a home
network; don't port-forward it to the internet.

Have fun. May the best guesser win. 🏆
