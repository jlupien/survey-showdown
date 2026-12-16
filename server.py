#!/usr/bin/env python3
"""Survey Showdown server.

Run it:  python3 server.py        (or double-click start.command)
Then AirPlay this Mac to the TV, open the TV URL fullscreen, and let
everyone scan the QR code with their phones.

Python 3 standard library only. No installs, no internet needed; phones
just need to be on the same Wi-Fi network as this computer.
"""

import argparse
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import game as game_logic
import qr

# ===========================================================================
# CONFIG — the knobs. Edit these, restart the server, done.
# ===========================================================================
CONFIG = {
    "PORT": 8000,               # http://<this-mac>:8000/ is the TV screen
    "QUESTION_COUNT": 24,       # auto-generated fallback deck only; a
                                # curated deck defines its own length
    "QUESTION_SECONDS": 10,     # answer-stage seconds (after intro)
    "COUNTDOWN_SECONDS": 3,     # "next question in 3...2...1..." beat
                                # before the intro (0 = off)
    "PRACTICE": True,           # unscored practice question first
    "HOWTO_SECONDS": 4.5,       # per how-to-play slide after the lobby
    "STAGE_INTRO_SECONDS": 3,   # beat between write->pick / draw->vote
    "INTRO_SECONDS": 4,         # read-the-question stage before choices
                                # appear (0 = off; lightning gets 2);
                                # deck entries override per question
    "MANY_CHOICES_THRESHOLD": 8,   # at/above this many choices...
    "MANY_CHOICES_EXTRA_SECONDS": 2,  # ...add this many seconds (10->12)
    "LIGHTNING_QUESTIONS": 5,   # fallback deck lightning stretch size
    "LIGHTNING_SECONDS": 7,     # seconds per lightning question
    "LIGHTNING_MULTIPLIER": 2,  # points multiplier in the lightning round
    "LIGHTNING_CHOICES_MAX": 4,  # max options shown in lightning round
    "BASE_POINTS": 1000,        # points for a correct answer
    "SPEED_BONUS": 500,         # extra points scaled by time remaining
    "STREAK_BONUS": 50,         # extra per consecutive correct (caps at 5x)
    "CHOICES_MODE": 6,          # max respondent choices per question
                                # (correct answers always included);
                                # "all" = every survey respondent
    "LEADERBOARD_EVERY": 6,     # fallback when the deck has no
                                # leaderboard entries (0 = only at end)
}
# ===========================================================================

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(HERE, "static")
DEFAULT_DATA = os.path.join(HERE, "data", "sample_responses.csv")
DEFAULT_DECK = os.path.join(HERE, "data", "deck.json")
# With no curated deck yet, default to the curated 24-question test deck
# so plain `python3 server.py` plays the same path as game night.
TEST_DECK = os.path.join(HERE, "data", "test-decks", "deck-a-full-24.json")

GAME = None          # game_logic.Game, set in main()
LOCK = threading.Lock()
JOIN_URL = ""        # http://<lan-ip>:<port>/play, set in main()


def lan_ips():
    """Best-effort list of this machine's LAN IPv4 addresses."""
    ips = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))  # no traffic sent; picks the route
        ips.append(sock.getsockname()[0])
        sock.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None,
                                       socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except OSError:
        pass
    return ips or ["127.0.0.1"]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep the terminal readable
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    # -- helpers -----------------------------------------------------------
    def send_bytes(self, body, content_type, status=200):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, status=200):
        self.send_bytes(json.dumps(obj), "application/json", status)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def serve_static(self, name):
        path = os.path.normpath(os.path.join(STATIC_DIR, name))
        if not path.startswith(STATIC_DIR) or not os.path.isfile(path):
            self.send_bytes("not found", "text/plain", 404)
            return
        types = {".html": "text/html; charset=utf-8",
                 ".css": "text/css; charset=utf-8",
                 ".js": "text/javascript; charset=utf-8",
                 ".svg": "image/svg+xml"}
        ext = os.path.splitext(path)[1]
        with open(path, "rb") as f:
            self.send_bytes(f.read(), types.get(ext, "application/octet-stream"))

    # -- routes ------------------------------------------------------------
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path in ("/", "/tv"):
            self.serve_static("tv.html")
        elif path in ("/play", "/join"):
            self.serve_static("play.html")
        elif path.startswith("/static/"):
            self.serve_static(path[len("/static/"):])
        elif path == "/api/state":
            token = (query.get("token") or [None])[0]
            with LOCK:
                GAME.tick()
                state = GAME.state_for(token)
            state["join_url"] = JOIN_URL
            self.send_json(state)
        elif path == "/api/qr.svg":
            text = (query.get("text") or [JOIN_URL])[0]
            try:
                self.send_bytes(qr.to_svg(text), "image/svg+xml")
            except ValueError as exc:
                self.send_bytes(str(exc), "text/plain", 400)
        else:
            self.send_bytes("not found", "text/plain", 404)

    def do_POST(self):
        path = urlparse(self.path).path
        body = self.read_json()
        with LOCK:
            GAME.tick()
            if path == "/api/join":
                # False = field absent (reconnect, leave identity alone);
                # None = explicitly unlinked / dismissing a takeover.
                survey_id = body["survey_id"] if "survey_id" in body else False
                if survey_id and survey_id not in {r.id for r in
                                                   GAME.respondents}:
                    survey_id = None
                player = GAME.join(body.get("name", ""), body.get("emoji", ""),
                                   survey_id, token=body.get("token"))
                self.send_json({"token": player.token,
                                "name": player.display_name})
            elif path == "/api/answer":
                result = GAME.answer(body.get("token", ""),
                                     body.get("choice", ""))
                self.send_json({"ok": result is not None, "result": result})
            elif path == "/api/submit":
                result = GAME.submit(body.get("token", ""),
                                     text=body.get("text"),
                                     image=body.get("image"),
                                     wager=body.get("wager"),
                                      draft=bool(body.get("draft")))
                self.send_json(result or {"ok": False,
                                          "error": "not accepting submissions"})
            elif path == "/api/leave":
                left = GAME.leave(body.get("token", ""))
                self.send_json({"ok": left})
            elif path == "/api/host":
                action = body.get("action")
                if action == "start":
                    GAME.start(question_count=body.get("question_count"),
                               question_seconds=body.get("question_seconds"))
                elif action == "advance":
                    GAME.advance()
                elif action == "skip":
                    GAME.skip()
                elif action == "end":
                    GAME.end()
                elif action == "restart":
                    GAME.restart()
                else:
                    self.send_json({"ok": False, "error": "unknown action"},
                                   400)
                    return
                self.send_json({"ok": True, "phase": GAME.phase})
            else:
                self.send_bytes("not found", "text/plain", 404)


def ticker():
    while True:
        time.sleep(0.25)
        with LOCK:
            GAME.tick()


def main(argv=None):
    global GAME, JOIN_URL
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default=None,
                        help="normalized responses CSV (default: respondents "
                             "embedded in the deck, else "
                             "data/sample_responses.csv)")
    parser.add_argument("--deck", default=None,
                        help="curated deck JSON (default: data/deck.json "
                             "if it exists)")
    parser.add_argument("--port", type=int, default=CONFIG["PORT"])
    parser.add_argument("--seed", type=int, default=None,
                        help="deterministic question order (for testing)")
    args = parser.parse_args(argv)

    deck = None
    deck_path = args.deck or (DEFAULT_DECK if os.path.exists(DEFAULT_DECK)
                              else TEST_DECK if os.path.exists(TEST_DECK)
                              else None)
    if deck_path:
        with open(deck_path, encoding="utf-8") as f:
            deck = json.load(f)
        # A deck may define categories for a different form; register
        # them before reading the CSV so its headers map.
        game_logic.register_categories(deck)

    # The deck is the single game file: respondents embedded in it win.
    # The CSV is only a fallback / curation-pipeline artifact.
    respondents = game_logic.respondents_from_deck(deck) if deck else []
    data_source = "embedded in deck"
    if args.data or not respondents:
        data_path = args.data or DEFAULT_DATA
        with open(data_path, encoding="utf-8-sig") as f:
            respondents = game_logic.load_respondents(f.read())
        data_source = os.path.relpath(data_path, HERE)
    if len(respondents) < 2:
        print("Need at least 2 survey respondents")
        return 1
    if deck:
        # Validate now so a typo fails at startup, not mid-game.
        game_logic.questions_from_deck(respondents, deck)

    GAME = game_logic.Game(respondents, CONFIG, deck=deck, seed=args.seed)

    ips = lan_ips()
    JOIN_URL = "http://%s:%d/play" % (ips[0], args.port)

    server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    threading.Thread(target=ticker, daemon=True).start()

    print()
    print("  %s %s" % (GAME.theme["emoji"], GAME.theme["title"]))
    print("  %d survey respondents loaded (%s)"
          % (len(respondents), data_source))
    if deck:
        print("  Curated deck loaded from %s (%d questions)"
              % (os.path.relpath(deck_path, HERE), len(deck.get("questions", []))))
    print()
    print("  TV / host screen (AirPlay this, fullscreen):")
    for ip in ips:
        print("      http://%s:%d/" % (ip, args.port))
    print("      http://localhost:%d/   (on this computer)" % args.port)
    print()
    print("  Phones join at (also the QR code on the TV):")
    print("      %s" % JOIN_URL)
    print()
    print("  Host keys on the TV screen: SPACE advance, S skip, "
          "H hide controls, M mute, F fullscreen")
    print("  Press Ctrl+C to stop.")
    print()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Game over. %s" % GAME.theme["final_text"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
