"use strict";
/* TV / host screen. Polls /api/state, renders each phase, host controls
   live here (trackpad clicks + keyboard). Sound via WebAudio, no files. */

const screen = document.getElementById("screen");
let state = null;
let lastPhase = null;
let lastQuestion = -1;
let muted = false;
let audioCtx = null;
let tickedFor = null;

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}


/* ---------------- theme ----------------
   state.theme comes from the deck config; fall back to Christmas when
   absent (older server). Applied on every poll, cheap when unchanged. */
const DEFAULT_THEME = {
  name: "christmas", title: "Christmas Eve Favorites Game",
  subtitle: "Whose favorite is it? Scan the code, pick who you are, " +
            "and get ready to guess!",
  emoji: "🎄", launch: "🎄 Here we go! 🎄",
  final_text: "Merry Christmas! 🎄",
  background: "#14532d", accent: "#f5c542", particles: "snow",
  avatars: ["🎄", "⛄", "🦌", "🎅", "🤶", "🧝", "🍪", "🥛", "🔔", "⭐",
            "🕯️", "🎁", "❄️", "🦉", "🐧", "🍬", "🧦", "🛷"],
};
let theme = Object.assign({}, DEFAULT_THEME);
let themeKey = "";
function applyTheme(raw) {
  const t = Object.assign({}, DEFAULT_THEME,
                          raw && typeof raw === "object" ? raw : {});
  if (!/^#[0-9a-fA-F]{3,8}$/.test(t.background || ""))
    t.background = DEFAULT_THEME.background;
  if (!/^#[0-9a-fA-F]{3,8}$/.test(t.accent || ""))
    t.accent = DEFAULT_THEME.accent;
  if (!["snow", "embers", "none"].includes(t.particles))
    t.particles = DEFAULT_THEME.particles;
  if (!Array.isArray(t.avatars) || !t.avatars.length)
    t.avatars = DEFAULT_THEME.avatars;
  const key = JSON.stringify(t);
  if (key === themeKey) return false;
  themeKey = key;
  theme = t;
  const root = document.documentElement.style;
  root.setProperty("--theme-background", t.background);
  root.setProperty("--theme-accent", t.accent);
  root.setProperty("--gold", t.accent);
  root.setProperty("--gold-light", t.accent);
  document.title = "" + t.title;
  setParticles(t.particles);
  return true;
}

/* ---------------- sound ---------------- */
function beep(freq, dur, type, gain, when) {
  if (muted) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const t = audioCtx.currentTime + (when || 0);
    const osc = audioCtx.createOscillator();
    const g = audioCtx.createGain();
    osc.type = type || "sine";
    osc.frequency.value = freq;
    g.gain.setValueAtTime(gain || 0.12, t);
    g.gain.exponentialRampToValueAtTime(0.001, t + dur);
    osc.connect(g).connect(audioCtx.destination);
    osc.start(t); osc.stop(t + dur);
  } catch (e) { /* sound is optional */ }
}
const sfx = {
  tick: () => beep(880, 0.09, "square", 0.05),
  reveal: () => { beep(659, 0.25, "sine", 0.14); beep(988, 0.4, "sine", 0.14, 0.12); },
  start: () => { [523, 659, 784].forEach((f, i) => beep(f, 0.3, "triangle", 0.14, i * 0.13)); },
  fanfare: () => { [523, 659, 784, 1047, 784, 1047].forEach((f, i) =>
                     beep(f, 0.45, "triangle", 0.16, i * 0.17)); },
};


/* Lobby music: an original tribal-drum loop synthesized live (no audio
   files, nothing sampled or copied). Survivor theme only, lobby only.
   Browsers block audio before a user gesture, so it starts on the
   host's first click or keypress on the TV screen. */
let lobbyMusicTimer = null;
function drumHit(freq, when, gain) {
  if (muted) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const t = audioCtx.currentTime + when;
    const osc = audioCtx.createOscillator();
    const g = audioCtx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(freq, t);
    osc.frequency.exponentialRampToValueAtTime(freq * 0.55, t + 0.22);
    g.gain.setValueAtTime(gain, t);
    g.gain.exponentialRampToValueAtTime(0.001, t + 0.28);
    osc.connect(g).connect(audioCtx.destination);
    osc.start(t); osc.stop(t + 0.3);
  } catch (e) { /* sound is optional */ }
}
function shaker(when) {
  if (muted) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const t = audioCtx.currentTime + when;
    const len = Math.floor(audioCtx.sampleRate * 0.06);
    const buf = audioCtx.createBuffer(1, len, audioCtx.sampleRate);
    const data = buf.getChannelData(0);
    for (let i = 0; i < len; i++) data[i] = (Math.random() * 2 - 1) * (1 - i / len);
    const src = audioCtx.createBufferSource(); src.buffer = buf;
    const filter = audioCtx.createBiquadFilter();
    filter.type = "highpass"; filter.frequency.value = 6000;
    const g = audioCtx.createGain(); g.gain.value = 0.05;
    src.connect(filter).connect(g).connect(audioCtx.destination);
    src.start(t);
  } catch (e) { /* sound is optional */ }
}
function playLobbyBar() {
  /* One 2-second bar: deep drum pattern, shaker eighths, low chant pad. */
  drumHit(82, 0, 0.5); drumHit(82, 0.5, 0.32); drumHit(98, 0.75, 0.36);
  drumHit(82, 1.0, 0.5); drumHit(73, 1.5, 0.4); drumHit(110, 1.75, 0.3);
  for (let i = 0; i < 8; i++) shaker(i * 0.25);
  beep(164.8, 1.9, "triangle", 0.045, 0);      /* E3 chant pad */
  beep(246.9, 1.9, "triangle", 0.03, 0);       /* B3 fifth */
  beep(329.6, 0.9, "sine", 0.035, 1.0);        /* E4 answer */
}
function updateLobbyMusic() {
  const want = !muted && state && state.phase === "lobby" &&
               theme && theme.name === "survivor" && audioUnlocked;
  if (want && lobbyMusicTimer === null) {
    playLobbyBar();
    lobbyMusicTimer = setInterval(playLobbyBar, 2000);
  } else if (!want && lobbyMusicTimer !== null) {
    clearInterval(lobbyMusicTimer);
    lobbyMusicTimer = null;
  }
}
let audioUnlocked = false;
document.addEventListener("pointerdown", () => {
  audioUnlocked = true; updateLobbyMusic();
});
document.addEventListener("keydown", () => {
  audioUnlocked = true; updateLobbyMusic();
});

/* ---------------- particles + confetti ----------------
   One rAF loop; mode switches snow / embers / none when the theme
   arrives on the first poll. No duplicate loops. */
let particleMode = "snow";
let particleRaf = null;
const particleCv = document.getElementById("snow");
const particleCtx = particleCv.getContext("2d");
let particles = [];
function seedParticles() {
  particleCv.width = innerWidth; particleCv.height = innerHeight;
  particles = Array.from(
    {length: Math.min(160, innerWidth / 9)}, () => ({
      x: Math.random() * particleCv.width,
      y: Math.random() * particleCv.height,
      r: 1 + Math.random() * 2.6, s: 0.35 + Math.random() * 0.9,
      drift: Math.random() * Math.PI * 2
    }));
}
function drawParticles() {
  particleRaf = null;
  if (particleMode === "none") {
    particleCtx.clearRect(0, 0, particleCv.width, particleCv.height);
    return;
  }
  const ctx = particleCtx, cv = particleCv;
  ctx.clearRect(0, 0, cv.width, cv.height);
  for (const f of particles) {
    f.drift += 0.008; f.x += Math.sin(f.drift) * 0.4;
    if (particleMode === "embers") {
      f.y -= f.s * 1.4;
      if (f.y < -4) { f.y = cv.height + 4; f.x = Math.random() * cv.width; }
      const flicker = 0.55 + 0.45 * Math.sin(f.drift * 6);
      ctx.fillStyle = `rgba(255,${140 + Math.floor(60 * flicker)},40,${
        (0.35 + 0.5 * flicker).toFixed(2)})`;
    } else {
      f.y += f.s;
      if (f.y > cv.height + 4) { f.y = -4; f.x = Math.random() * cv.width; }
      ctx.fillStyle = "rgba(255,255,255,0.85)";
    }
    ctx.beginPath(); ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2); ctx.fill();
  }
  particleRaf = requestAnimationFrame(drawParticles);
}
function setParticles(mode) {
  if (mode === particleMode && particleRaf !== null) return;
  particleMode = mode;
  seedParticles();
  if (mode === "none") {
    if (particleRaf !== null) cancelAnimationFrame(particleRaf);
    particleRaf = null;
    particleCtx.clearRect(0, 0, particleCv.width, particleCv.height);
  } else if (particleRaf === null) {
    particleRaf = requestAnimationFrame(drawParticles);
  }
}
seedParticles();
addEventListener("resize", seedParticles);
particleRaf = requestAnimationFrame(drawParticles);

let confettiUntil = 0;
function launchConfetti() {
  const cv = document.getElementById("confetti"), ctx = cv.getContext("2d");
  cv.width = innerWidth; cv.height = innerHeight;
  const colors = [theme.accent, "#e74c3c", "#fdf6e3", "#2ecc71", "#f7d98a"];
  const pieces = Array.from({length: 220}, () => ({
    x: Math.random() * cv.width, y: -20 - Math.random() * cv.height * 0.5,
    w: 6 + Math.random() * 8, h: 8 + Math.random() * 10,
    vy: 2 + Math.random() * 3.5, vx: -1.5 + Math.random() * 3,
    rot: Math.random() * Math.PI, vr: -0.12 + Math.random() * 0.24,
    color: colors[Math.floor(Math.random() * colors.length)]
  }));
  confettiUntil = Date.now() + 6000;
  (function draw() {
    ctx.clearRect(0, 0, cv.width, cv.height);
    for (const p of pieces) {
      p.x += p.vx; p.y += p.vy; p.rot += p.vr;
      if (p.y > cv.height + 20) { p.y = -20; p.x = Math.random() * cv.width; }
      ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.rot);
      ctx.fillStyle = p.color; ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
      ctx.restore();
    }
    if (Date.now() < confettiUntil) requestAnimationFrame(draw);
    else ctx.clearRect(0, 0, cv.width, cv.height);
  })();
}

/* ---------------- host actions ---------------- */
async function host(action, extra) {
  await fetch("/api/host", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(Object.assign({action}, extra || {}))
  });
  poll();
}
const advanceBtn = document.getElementById("advance-btn");
advanceBtn.onclick = () => {
  if (!state) return;
  if (state.phase === "lobby") {
    sfx.start();
    host("start");
  } else if (state.phase === "final" && state.awards_done) {
    host("restart");
  } else {
    host("advance");
  }
};
document.getElementById("skip-btn").onclick = () => host("skip");
document.getElementById("end-btn").onclick = () => host("end");
document.getElementById("restart-btn").onclick = () => host("restart");
const controls = document.getElementById("host-controls");
document.getElementById("hide-btn").onclick = () => controls.classList.add("hidden");
document.getElementById("fullscreen-btn").onclick = toggleFullscreen;
function toggleFullscreen() {
  if (document.fullscreenElement) document.exitFullscreen();
  else document.documentElement.requestFullscreen().catch(() => {});
}
const muteBtn = document.getElementById("mute-btn");
function toggleMute() {
  muted = !muted;
  muteBtn.textContent = muted ? "🔇 Sound off" : "🔊 Sound on";
  updateLobbyMusic();
}
muteBtn.onclick = toggleMute;
document.addEventListener("keydown", e => {
  if (e.target.tagName === "INPUT") return;
  const k = e.key.toLowerCase();
  if (k === " " || k === "arrowright" || k === "enter") { e.preventDefault(); advanceBtn.click(); }
  else if (k === "s") host("skip");
  else if (k === "h") controls.classList.toggle("hidden");
  else if (k === "m") toggleMute();
  else if (k === "f") toggleFullscreen();
});

/* ---------------- rendering ---------------- */
function header() {
  return `<h1 class="title">${esc(theme.emoji)} ${esc(theme.title)} ${esc(theme.emoji)}</h1>`;
}
function fmtPoints(n) {
  n = Number(n) || 0;
  return (n > 0 ? "+" : n < 0 ? "−" : "") + Math.abs(n).toLocaleString();
}

/* Question intro ("read it first") copy, by kind. */
const INTRO_INFO = {
  whose: ["Whose answer is it?", "Tap who you think said it"],
  what_is: ["What did they pick?", "Pick their real answer"],
  consensus: ["Family consensus", "Pick who the family named most"],
  prediction: ["How many?", "Guess how many people said it. Off by one still scores half"],
  this_or_that: ["This or that", "Pick which one more people chose"],
  majority: ["Majority rules", "Vote for the family's favorite; backing the winner scores"],
  odd_one_out: ["Spot the real one", "One of these is really theirs. Pick it"],
  fibbage: ["Fibbage", "Write a fake answer that could fool everyone"],
  drawing: ["Drawing round", "Draw it on your phone, then vote for the best"],
  wager: ["Wager finale", "Bet points, then answer. Last place can bet it all"],
};
function introInfo(kind) {
  return INTRO_INFO[kind] || ["Get ready", "Read the question, answers coming up"];
}

function stageVerb(stage) {
  return {write: "submitted", draw: "submitted", vote: "voted",
          wager: "wagered"}[stage] || "answered";
}
function choicesGrid(q, reveal) {
  const choices = q.choices || [];
  const gallery = choices.some(c => c.image);
  return `<div class="choices-grid${gallery ? " gallery-grid" : ""}${
    q.kind === "odd_one_out" ? " odd-one-out-grid" : ""}">` +
    choices.map((c, i) => {
    let cls = "choice-card", votes = "";
    if (c.image) cls += " image-choice";
    if (reveal) {
      const correct = (reveal.correct_ids || []).map(String)
        .includes(String(c.id));
      cls += correct ? " correct" : " dim";
      const n = (reveal.votes || {})[c.id] || 0;
      votes = `<span class="votes">${n} vote${n === 1 ? "" : "s"}</span>`;
    }
    return `<div class="${cls}" style="animation-delay:${i * 45}ms">
      ${c.image ? `<img src="${c.image}" alt="Drawing">` : ""}
      ${c.name ? `<span class="choice-name">${esc(c.name)}</span>` : ""}${votes}</div>`;
  }).join("") + `</div>`;
}
function boardHtml(board) {
  return `<div class="board">` + board.map(p =>
    `<div class="board-row ${p.rank === 1 ? "first" : ""}">
       <span class="rank">${p.rank}</span>
       <span class="who">${esc(p.emoji)} ${esc(p.name)}${p.streak >= 3 ? ` <span class="streak-label">🔥 ${p.streak} streak</span>` : ""}</span>
       <span class="pts">${p.score.toLocaleString()}</span>
     </div>`).join("") + `</div>`;
}

function render() {
  if (!state) return;
  const phase = state.phase;
  advanceBtn.textContent =
    phase === "lobby" ? "▶ Start game" :
    phase === "question"
      ? ((state.question || {}).stage === "countdown" ? "Skip countdown ▶" :
         (state.question || {}).stage === "intro" ? "Start question ▶" :
         (state.question || {}).stage === "stage_intro" ? "Let's go ▶" :
         ["write", "draw", "wager"].includes((state.question || {}).stage)
         ? "Next stage ▶" : "Reveal answer") :
    phase === "reveal" ? "Next ▶" :
    phase === "howto" ? "Next ▶" :
    phase === "interstitial" ? "Let's go ▶" :
    phase === "awards" ? "Next award ▶" :
    phase === "final" && !state.awards_done &&
      (state.awards || []).length ? "Superlatives 🏅" :
    phase === "leaderboard" ? "Next question ▶" : "Back to lobby";

  if (phase !== lastPhase) {
    if (phase === "reveal") sfx.reveal();
    if (phase === "final" && !state.awards_done) {
      sfx.fanfare(); launchConfetti();
    }
    lastPhase = phase;
  }

  if (phase === "lobby") {
    const chips = state.players.map(p =>
      `<span class="chip">${esc(p.emoji)} ${esc(p.name)}</span>`).join("");
    const lobbyKey = "lobby:" + themeKey + ":" +
      state.players.map(p => p.name).join("|");
    if (render._key === lobbyKey) return;
    render._key = lobbyKey;
    screen.innerHTML = header() +
      `<p class="subtitle">${esc(theme.subtitle)}</p>
       <div class="gold-rule"></div>
       <div class="lobby-grid">
         <div class="qr-card">
           <img src="/api/qr.svg" alt="QR code to join">
           <div class="scan-me">Scan with your phone camera</div>
           <div class="join-url">${esc(state.join_url || "")}</div>
         </div>
         <div class="players-panel">
           <h2>Players (${state.player_count})</h2>
           <div class="player-chips">${chips ||
             '<span class="waiting-note">Waiting for players to join…</span>'}</div>
         </div>
       </div>`;
    return;
  }

  if (phase === "question" || phase === "reveal") {
    const q = state.question;
    const kind = q.kind || "whose";
    const stage = q.stage || "answer";
    const reveal = phase === "reveal" ? state.reveal : null;
    let html = `<div class="q-meta">
        <span class="q-count">${q.practice ? "🎓 Practice question · no points" : `Question ${state.question_number} of ${state.question_total}`}</span>
        ${state.lightning ? '<span class="lightning-badge">⚡ LIGHTNING ROUND · double points ⚡</span>' : ""}
      </div>
      <div class="q-label${phase === "reveal" ? " reveal-label" : ""}">${esc(q.label || "")}</div>
      <div class="q-prompt${phase === "reveal" ? " reveal-prompt" : ""}">${esc(q.prompt)}</div>`;
    if (phase === "question" && stage === "countdown") {
      /* Breather between results and the next question: countdown only.
         No prompt, no type title, no choices, not even the lightning
         badge (that would spoil what's coming). */
      html = `<div class="q-meta">
          <span class="q-count">${q.practice ? "🎓 Practice question · no points" : `Question ${state.question_number} of ${state.question_total}`}</span>
        </div>
        <div class="countdown-wrap">
          <div class="countdown-title">${q.practice
            ? "🎓 Practice round in…"
            : state.question_number === 1
            ? esc(theme.emoji) + " Game starting in… " + esc(theme.emoji)
            : "Next question in…"}</div>
          <div class="intro-count countdown-count" id="intro-count"></div>
          <div class="timer-wrap">
            <div class="timer-bar-bg"><div id="timer-bar"></div></div>
            <div class="timer-row"><span id="answered-count"></span>
            <span id="timer-num"></span></div>
          </div>
        </div>`;
    } else if (phase === "question" && stage === "intro") {
      /* Read-it-first intro: prompt + how-to + countdown, no choices. */
      const [typeTitle, howTo] = introInfo(kind);
      html = `<div class="q-meta">
          <span class="q-count">${q.practice ? "🎓 Practice question · no points" : `Question ${state.question_number} of ${state.question_total}`}</span>
          ${state.lightning ? '<span class="lightning-badge">⚡ LIGHTNING ROUND · double points ⚡</span>' : ""}
        </div>
        <div class="intro-wrap">
          ${q.practice
            ? `<div class="intro-launch">🎓 Practice · no points</div>`
            : state.question_number === 1
            ? `<div class="intro-launch">${esc(theme.launch)}</div>` : ""}
          <div class="intro-type">${esc(q.practice ? "Practice question" : typeTitle)}</div>
          <div class="q-label">${esc(q.label || "")}</div>
          <div class="q-prompt intro-prompt">${esc(q.prompt)}</div>
          <p class="intro-howto">${esc(howTo)}</p>
          <div class="intro-count" id="intro-count"></div>
          <div class="intro-get-ready">Get ready…</div>
          <div class="timer-wrap">
            <div class="timer-bar-bg"><div id="timer-bar"></div></div>
            <div class="timer-row"><span id="answered-count"></span>
            <span id="timer-num"></span></div>
          </div>
        </div>`;
    } else if (phase === "question" && stage === "stage_intro") {
      /* Between stages (fibbage write->pick, drawing draw->vote):
         explain what's next and count down, no choices yet. */
      const stageTitle = kind === "fibbage" ? "Now pick the real one" :
                         kind === "drawing" ? "Now vote for the best drawing" :
                         "Next stage";
      const stageHow = q.instruction ||
        (kind === "fibbage" ? "One of these answers is real. The rest are fakes!" :
         kind === "drawing" ? "Everyone's drawings are in. Pick your favorite!" : "");
      html = `<div class="q-meta">
          <span class="q-count">${q.practice ? "🎓 Practice question · no points" : `Question ${state.question_number} of ${state.question_total}`}</span>
          ${state.lightning ? '<span class="lightning-badge">⚡ LIGHTNING ROUND · double points ⚡</span>' : ""}
        </div>
        <div class="intro-wrap">
          <div class="intro-type">${esc(stageTitle)}</div>
          <div class="q-label">${esc(q.label || "")}</div>
          <div class="q-prompt intro-prompt">${esc(q.prompt)}</div>
          ${stageHow ? `<p class="intro-howto">${esc(stageHow)}</p>` : ""}
          <div class="intro-count" id="intro-count"></div>
          <div class="intro-get-ready">Get ready…</div>
          <div class="timer-wrap">
            <div class="timer-bar-bg"><div id="timer-bar"></div></div>
            <div class="timer-row"><span id="answered-count"></span>
            <span id="timer-num"></span></div>
          </div>
        </div>`;
    } else if (phase === "question") {
      if (q.instruction)
        html += `<p class="instruction tv-instruction">${esc(q.instruction)}</p>`;
      html += `<div class="timer-wrap">
          <div class="timer-bar-bg"><div id="timer-bar"></div></div>
          <div class="timer-row"><span id="answered-count"></span>
          <span id="timer-num"></span></div>
        </div>`;
      /* write/draw/wager: no choices on TV (nothing to spoil; wager
         amounts stay secret). answer/pick/vote show the options,
         vote shows the drawing gallery. */
      if (["answer", "pick", "vote"].includes(stage))
        html += choicesGrid(q, null);
      else if (stage === "draw")
        html += `<div class="stage-emoji">🎨✏️</div>`;
      else if (stage === "write")
        html += `<div class="stage-emoji">✍️🤔</div>`;
      else if (stage === "wager")
        html += `<div class="stage-emoji">🎲💰</div>`;
    } else {
      const names = (reveal.correct_names || []).filter(Boolean);
      const lead = kind === "consensus" || reveal.consensus
                     ? "The family has spoken" :
                   kind === "drawing" ? "🏆 Winning drawing by" :
                   (kind === "whose" || kind === "odd_one_out" ||
                    kind === "fibbage") ? "It was" : "Answer";
      html += `<div class="reveal-banner">
          <div class="it-was">${lead}</div>
          ${names.length ? `<div class="who">${esc(names.join(" & "))}</div>` : ""}
          ${reveal.answer_text &&
            !names.join(" & ").includes(reveal.answer_text)
            ? `<div class="answer">“${esc(reveal.answer_text)}”</div>` : ""}
        </div>`;
      if ((reveal.survey_counts || []).length) {
        html += `<div class="survey-counts">` +
          reveal.survey_counts.map((c, i) => {
            const n = Number(c.count) || 0;
            return i === 0
              ? `${n} ${n === 1 ? "person" : "people"} said <b>${esc(c.label)}</b>`
              : `${n} said <b>${esc(c.label)}</b>`;
          }).join(" · ") + `</div>`;
      }
      if (reveal.quip)
        html += `<p class="quip tv-quip">${esc(reveal.quip)}</p>`;
      if ((reveal.tally || []).length) {
        html += `<div class="tally">` + reveal.tally.map(t =>
          `<b>${esc(t.name)}</b>: ${t.votes} vote${t.votes === 1 ? "" : "s"}`).join(" · ") +
          `</div>`;
      }
      html += choicesGrid(q, reveal);
      /* Featured/own player gets no chip at all; everyone else is
         unmistakable: green ✓ exact, amber ½ off by one, red ✗ wrong. */
      html += `<div class="result-chips">` + (reveal.results || [])
        .filter(r => !r.own && r.outcome !== "own")
        .map(r => {
        const pts = Number(r.points) || 0;
        const outcome = r.outcome ||
          (!r.answered ? "none" : r.correct ? "exact" :
           pts > 0 ? "scored" : "wrong");
        if (outcome === "none" || !r.answered)
          return `<span class="result-chip none">${esc(r.emoji)} ${esc(r.name)} · no answer</span>`;
        const face = {
          exact: ["exact", "✓"],
          off_by_one: ["off-by-one", "½ off by one"],
          scored: ["scored", ""],
          wrong: ["wrong", "✗"],
        }[outcome] || ["wrong", "✗"];
        const extra = outcome === "scored" && r.detail
          ? " · " + esc(r.detail) : "";
        return `<span class="result-chip ${face[0]}"${
          r.detail ? ` title="${esc(r.detail)}"` : ""}>${esc(r.emoji)} ${esc(r.name)}${face[1] ? " " + face[1] : ""}${pts ? " " + fmtPoints(pts) : ""}${extra}</span>`;
      }).join("") + `</div>`;
    }
    // Only rebuild the DOM when the question/stage/phase changes, so
    // animations don't restart on every poll; timer updates in place.
    const key = phase + ":" + state.question_number + ":" + kind + ":" +
      stage + ":" + themeKey;
    if (render._key !== key) { screen.innerHTML = html; render._key = key; }
    if (phase === "question") {
      const frac = Math.max(0, q.time_left / q.seconds);
      const bar = document.getElementById("timer-bar");
      if (bar) {
        bar.style.width = (frac * 100) + "%";
        bar.classList.toggle("urgent", q.time_left <= 3.05);
      }
      const num = document.getElementById("timer-num");
      if (num) num.textContent = Math.ceil(q.time_left) + "s";
      const answered = document.getElementById("answered-count");
      if (answered) answered.textContent = stage === "countdown"
        ? "Get ready…"
        : stage === "intro" || stage === "stage_intro"
        ? "Answers coming up…"
        : `${q.answered} of ${state.player_count} ${stageVerb(stage)}`;
      const introCount = document.getElementById("intro-count");
      if (introCount) {
        const wholeLeft = Math.max(0, Math.ceil(q.time_left));
        if (introCount.textContent !== String(wholeLeft)) {
          introCount.textContent = wholeLeft;
          introCount.classList.remove("pop");
          void introCount.offsetWidth; /* restart the pop animation */
          introCount.classList.add("pop");
        }
      }
      const whole = Math.ceil(q.time_left);
      const tickKey = state.question_number + ":" + stage + ":" + whole;
      if (whole <= 3 && whole >= 1 && tickedFor !== tickKey) {
        tickedFor = tickKey;
        sfx.tick();
      }
    }
    return;
  }

  if (phase === "howto") {
    const h = state.howto || {};
    const key = "howto:" + themeKey + ":" + (h.index || 0);
    if (render._key === key) return;
    render._key = key;
    screen.innerHTML = header() +
      `<div class="interstitial">
         ${h.emoji ? `<div class="interstitial-emoji">${esc(h.emoji)}</div>` : ""}
         <h1 class="title interstitial-title">${esc(h.title || "")}</h1>
         <div class="gold-rule"></div>
         ${h.text ? `<p class="interstitial-text">${esc(h.text)}</p>` : ""}
         <p class="howto-progress">${h.index || "?"} of ${h.total || "?"} · host: Space for next, S to skip</p>
       </div>`;
    return;
  }

  if (phase === "interstitial") {
    const it = state.interstitial || {};
    const key = "interstitial:" + themeKey + ":" + (it.title || "") +
      ":" + (it.text || "");
    if (render._key === key) return;
    render._key = key;
    screen.innerHTML = header() +
      `<div class="interstitial">
         ${it.emoji ? `<div class="interstitial-emoji">${esc(it.emoji)}</div>` : ""}
         <h1 class="title interstitial-title">${esc(it.title || "")}</h1>
         <div class="gold-rule"></div>
         ${it.text ? `<p class="interstitial-text">${esc(it.text)}</p>` : ""}
       </div>`;
    return;
  }

  if (phase === "awards") {
    const a = state.award || {};
    const key = "award:" + themeKey + ":" + (a.index || 0) + ":" +
                (a.title || "") +
                ":" + (a.winner || "");
    if (render._key === key) return;
    render._key = key;
    screen.innerHTML = header() +
      `<p class="subtitle">🏅 Superlatives 🏅</p>
       <div class="award-stage">
         <div class="award-progress">Award ${a.index || "?"} of ${a.total || "?"}</div>
         <div class="award-big-card">
           <div class="award-big-title">${esc(a.title || "")}</div>
           <div class="award-big-winner">${esc(a.emoji || "")} ${esc(a.winner || "")}</div>
           ${a.detail ? `<div class="award-big-detail">${esc(a.detail)}</div>` : ""}
           ${a.description ? `<p class="award-description">${esc(a.description)}</p>` : ""}
         </div>
       </div>`;
    return;
  }

  // Leaderboard/final: rebuild only when the board actually changes,
  // otherwise the row entrance animation restarts on every poll and
  // the standings flash.
  const boardKey = phase + ":" + themeKey + ":" + (state.leaderboard || [])
    .map(p => p.name + "=" + p.score).join("|") + ":" +
    (state.awards || []).map(a => a.title + "=" + a.winner).join("|") +
    ":" + (state.awards_done ? "done" : "");
  if (render._key === boardKey) return;
  render._key = boardKey;
  if (phase === "leaderboard") {
    screen.innerHTML = header() +
      `<div class="gold-rule"></div><h1 class="title" style="font-size:2.6rem">Leaderboard</h1>` +
      boardHtml(state.leaderboard || []);
    return;
  }
  if (phase === "final") {
    const board = state.leaderboard || [];
    const [first, second, third] = board;
    const step = (p, cls, medal) => p ? `
      <div class="podium-step ${cls}">
        <div class="face">${esc(p.emoji)}</div>
        <div class="pname">${medal} ${esc(p.name)}</div>
        <div class="ppts">${p.score.toLocaleString()} pts</div>
        <div class="block">${p.rank}</div>
      </div>` : "";
    const awards = state.awards || [];
    const hint = awards.length && !state.awards_done
      ? `<p class="final-hint">Press SPACE for superlatives 🏅</p>`
      : `<p class="final-hint">${esc(theme.final_text)} Host: SPACE returns to the lobby.</p>`;
    screen.innerHTML = header() +
      `<p class="subtitle">🏆 Final results 🏆</p>
       <div class="podium">${step(second, "p2", "🥈")}${step(first, "p1", "🥇")}${step(third, "p3", "🥉")}</div>` +
      boardHtml(board) + hint;
    return;
  }
}

async function poll() {
  try {
    const res = await fetch("/api/state");
    state = await res.json();
    updateLobbyMusic();
    applyTheme(state.theme);
    render();
  } catch (e) { /* server restarting; keep polling */ }
}
poll();
setInterval(poll, 600);
