#!/usr/bin/env python3
"""Integration smoke test: boots the real server on a test port and plays
a full game over HTTP with simulated phone players.

    python3 tools/simulate.py

Exits non-zero on any failed assertion. The server is shut down at the end.
"""

import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
PORT = 18765
BASE = "http://127.0.0.1:%d" % PORT


def http(method, path, body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as res:
        raw = res.read().decode("utf-8", "replace")
        return res.status, raw


def api(method, path, body=None):
    status, raw = http(method, path, body)
    assert status == 200, (method, path, status, raw[:200])
    return json.loads(raw)


def main():
    deck_path = sys.argv[1] if len(sys.argv) > 1 else None
    server_cmd = [sys.executable, os.path.join(ROOT, "server.py"),
                  "--port", str(PORT), "--seed", "42"]
    if deck_path:
        server_cmd += ["--deck", deck_path]
    proc = subprocess.Popen(
        server_cmd,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        # Wait for startup.
        for _ in range(50):
            try:
                state = api("GET", "/api/state")
                break
            except Exception:
                time.sleep(0.2)
        else:
            raise AssertionError("server did not start")
        assert state["phase"] == "lobby", state["phase"]
        respondents = state["respondents"]
        assert len(respondents) >= 2, respondents
        print("lobby ok, %d respondents, join_url=%s"
              % (len(respondents), state["join_url"]))

        # Pages serve and contain key elements.
        for path, needle in [("/", "host-controls"), ("/play", "play.js"),
                             ("/static/style.css", ".choice-card"),
                             ("/static/tv.js", "LIGHTNING"),
                             ("/static/play.js", "localStorage")]:
            status, raw = http("GET", path)
            assert status == 200 and needle in raw, (path, status)
        status, raw = http("GET", "/api/qr.svg")
        assert status == 200 and "<svg" in raw
        print("pages + QR svg ok")

        # Join 4 players: two linked to the first two survey respondents,
        # two unlinked (one duplicate display name).
        first, second = respondents[0], respondents[1]
        players = []
        for name, emoji, survey in [("Player One", "🎄", first["id"]),
                                    ("Player Two", "⛄", second["id"]),
                                    ("Guest", "🦌", None),
                                    ("Guest", "🎅", None)]:
            res = api("POST", "/api/join",
                      {"name": name, "emoji": emoji, "survey_id": survey})
            players.append(res)
        assert players[3]["name"] == "Guest (2)", players
        state = api("GET", "/api/state")
        assert state["player_count"] == 4
        print("join ok (duplicate name disambiguated)")

        # Reconnect with same token keeps identity.
        res = api("POST", "/api/join",
                  {"token": players[0]["token"], "name": "Player One",
                   "emoji": "🎄", "survey_id": first["id"]})
        assert res["token"] == players[0]["token"]
        assert api("GET", "/api/state")["player_count"] == 4
        print("reconnect ok")

        # Play a full 24-question game with every question type.
        api("POST", "/api/host", {"action": "start", "question_count": 24,
                                  "question_seconds": 30})
        phases_seen = []
        kinds_seen = set()
        own_seen = False
        img = "data:image/png;base64,iVBORw0KGgo="
        for _ in range(300):
            state = api("GET", "/api/state?token=" + players[0]["token"])
            phases_seen.append(state["phase"])
            if state["phase"] in ("interstitial", "leaderboard"):
                kinds_seen.add(state["phase"])
            if state["phase"] == "final":
                break
            if state["phase"] == "question" and \
                    state["question"]["stage"] in ("countdown", "intro",
                                               "stage_intro"):
                api("POST", "/api/host", {"action": "advance"})
                continue
            if state["phase"] == "question":
                q = state["question"]
                kinds_seen.add(q["kind"])
                assert q["time_left"] > 0
                if q["stage"] == "write":
                    for i, p in enumerate(players):
                        res = api("POST", "/api/submit",
                                  {"token": p["token"],
                                   "text": "totally fake %d" % i})
                        assert res["ok"], res
                elif q["stage"] == "draw":
                    for p in players:
                        res = api("POST", "/api/submit",
                                  {"token": p["token"], "image": img})
                        assert res["ok"], res
                elif q["stage"] == "wager":
                    for p in players:
                        st = api("GET", "/api/state?token=" + p["token"])
                        res = api("POST", "/api/submit",
                                  {"token": p["token"],
                                   "wager": st["me"]["wager_max"] // 2})
                        assert res["ok"], res
                else:
                    if state["lightning"]:
                        assert len(q["choices"]) <= 4
                    for i, p in enumerate(players):
                        st = api("GET", "/api/state?token=" + p["token"])
                        options = [c for c in st["question"]["choices"]
                                   if not c.get("own")]
                        choice = options[(i * 3) % len(options)]["id"]
                        api("POST", "/api/answer",
                            {"token": p["token"], "choice": choice})
                    state = api("GET",
                                "/api/state?token=" + players[0]["token"])
                    assert state["phase"] == "reveal", state["phase"]
                    assert state["reveal"]["quip"]
                    if state["me"].get("my_answer", {}).get("own"):
                        own_seen = True
            api("POST", "/api/host", {"action": "advance"})
        assert state["phase"] == "final", phases_seen
        expected = ("whose", "consensus", "prediction", "this_or_that",
                    "majority", "odd_one_out", "fibbage", "drawing",
                    "what_is", "wager")
        if deck_path:
            with open(deck_path, encoding="utf-8") as f:
                deck = json.load(f)
            expected = {e.get("type", "whose")
                        for e in deck.get("questions", [])}
        for kind in expected:
            assert kind in kinds_seen, (kind, kinds_seen)
        assert state.get("awards"), "superlative awards at final"
        board = state["leaderboard"]
        assert len(board) == 4 and board[0]["rank"] == 1
        scores = [b["score"] for b in board]
        assert scores == sorted(scores, reverse=True)
        print("full game ok: kinds=%s" % sorted(kinds_seen))
        print("final board:", [(b["name"], b["score"]) for b in board])
        print("awards:", [(a["title"], a["winner"])
                           for a in state["awards"]])
        print("own-question encountered during sim:", own_seen)

        # Restart returns to lobby with players kept.
        api("POST", "/api/host", {"action": "restart"})
        state = api("GET", "/api/state")
        assert state["phase"] == "lobby" and state["player_count"] == 4
        print("restart ok")
        print("\nALL SIMULATION CHECKS PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
