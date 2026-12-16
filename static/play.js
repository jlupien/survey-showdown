"use strict";
/* Phone screen: join (link to survey entry + display name + emoji),
   answer questions, see verdicts and score. Token in localStorage so a
   refresh/reconnect rejoins as the same player. */

const screen = document.getElementById("screen");
const EMOJIS = ["🎄", "⛄", "🦌", "🎅", "🤶", "🧝", "🍪", "🥛", "🔔", "⭐",
                "🕯️", "🎁", "❄️", "🦉", "🐧", "🍬", "🧦", "🛷"];
let token = localStorage.getItem("favorites-game-token") || null;
let state = null;
let joined = false;
let pickedSurveyId = undefined;   // undefined = not chosen yet, null = no form
let pickedEmoji = EMOJIS[Math.floor(Math.random() * EMOJIS.length)];
let displayName = "";
let relinking = false;
let drawColor = "#1d2b22";
let drawStrokes = 0;          /* strokes on current canvas (0 = blank) */
let drawFinalSubmitted = false;
let lastDraftSave = 0;
let finalDraftFor = null;
let drawPadQuestion = null;     /* question_number already final-draft-saved */
const renderKeys = {};   /* last-rendered keys, to avoid DOM churn */

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

/* Particles: one rAF loop; mode switches snow / embers / none when
   the theme arrives on the first poll. No duplicate loops. */
let particleMode = "snow";
let particleRaf = null;
const particleCv = document.getElementById("snow");
const particleCtx = particleCv.getContext("2d");
let particles = [];
function seedParticles() {
  particleCv.width = innerWidth; particleCv.height = innerHeight;
  particles = Array.from({length: 70}, () => ({
    x: Math.random() * particleCv.width,
    y: Math.random() * particleCv.height,
    r: 1 + Math.random() * 2.2, s: 0.3 + Math.random() * 0.8,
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
    f.drift += 0.01; f.x += Math.sin(f.drift) * 0.3;
    if (particleMode === "embers") {
      f.y -= f.s * 1.4;
      if (f.y < -4) { f.y = cv.height + 4; f.x = Math.random() * cv.width; }
      const flicker = 0.55 + 0.45 * Math.sin(f.drift * 6);
      ctx.fillStyle = `rgba(255,${140 + Math.floor(60 * flicker)},40,${
        (0.35 + 0.5 * flicker).toFixed(2)})`;
    } else {
      f.y += f.s;
      if (f.y > cv.height + 4) { f.y = -4; f.x = Math.random() * cv.width; }
      ctx.fillStyle = "rgba(255,255,255,0.8)";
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
  quip_emoji: "🎅",
  avatars: EMOJIS,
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
  root.setProperty("--quip-emoji",
                   JSON.stringify(t.quip_emoji || "💬"));
  document.title = "Join the " + t.title;
  if (!joined && !t.avatars.includes(pickedEmoji))
    pickedEmoji = t.avatars[Math.floor(Math.random() * t.avatars.length)];
  setParticles(t.particles);
  return true;
}

async function post(path, body) {
  const res = await fetch(path, {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  });
  return res.json();
}

function renderJoin() {
  const respondents = state ? state.respondents : [];
  screen.innerHTML = `
    <h1>${esc(theme.emoji)} ${esc(theme.title)}</h1>
    <p class="step-label">1. Who are you? (tap your name from the survey)</p>
    <div class="name-list">
      ${respondents.map(r =>
        `<button class="name-btn ${pickedSurveyId === r.id ? "selected" : ""}"
                 data-survey="${r.id}" data-name="${esc(r.name)}"
                 data-claimed="${esc(r.claimed_by || "")}">${esc(r.name)}${
                   r.claimed_by ? `<span class="claimed">✓ ${esc(r.claimed_by)} joined</span>` : ""}</button>`
      ).join("")}
      <button class="name-btn wide ${pickedSurveyId === null ? "selected" : ""}"
              data-survey="">I didn't fill out the form</button>
    </div>
    <p class="step-label">2. Your game name (funny names welcome)</p>
    <input type="text" id="display-name" maxlength="24" placeholder="Your name"
           value="${esc(displayName)}" autocomplete="off">
    <p class="step-label">3. Pick your emoji</p>
    <div class="emoji-grid">
      ${theme.avatars.map(e =>
        `<button class="emoji-btn ${pickedEmoji === e ? "selected" : ""}"
                 data-emoji="${esc(e)}">${esc(e)}</button>`).join("")}
    </div>
    <button class="btn-primary big-btn" id="join-btn">Join the game ${esc(theme.emoji)}</button>`;

  screen.querySelectorAll("[data-survey]").forEach(btn => {
    btn.onclick = () => {
      if (btn.dataset.claimed && pickedSurveyId !== btn.dataset.survey &&
          !confirm(btn.dataset.claimed + " already joined as " +
                   btn.dataset.name + ". Take over this identity? " +
                   "(They'll become unlinked.)"))
        return;
      pickedSurveyId = btn.dataset.survey || null;
      if (btn.dataset.name && !displayName) displayName = btn.dataset.name;
      if (btn.dataset.name && document.getElementById("display-name").value === "")
        displayName = btn.dataset.name;
      renderJoin();
    };
  });
  screen.querySelectorAll("[data-emoji]").forEach(btn => {
    btn.onclick = () => { pickedEmoji = btn.dataset.emoji; renderJoin(); };
  });
  const input = document.getElementById("display-name");
  input.oninput = () => { displayName = input.value; };
  document.getElementById("join-btn").onclick = async () => {
    if (pickedSurveyId === undefined) {
      alert("Tap who you are first (or “I didn't fill out the form”).");
      return;
    }
    const name = (input.value || displayName || "Player").trim() || "Player";
    const res = await post("/api/join", {
      token, survey_id: pickedSurveyId, name, emoji: pickedEmoji
    });
    token = res.token;
    localStorage.setItem("favorites-game-token", token);
    joined = true;
    renderKeys.key = null;
    poll();
  };
}

function scoreStrip() {
  if (!state.me) return "";
  return `<div class="score-strip">
    <span>${esc(state.me.emoji)} ${esc(state.me.name)}</span>
    <span>${state.me.score.toLocaleString()} pts${state.me.rank ? " · #" + state.me.rank : ""}${state.me.streak >= 3 ? ` · 🔥 ${state.me.streak} streak` : ""}</span>
  </div>`;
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
/* Preserve in-progress text / drawing / wager across a DOM rebuild
   (e.g. identity banner appearing mid-stage). */
function stashInteractive() {
  const stash = {};
  const text = document.getElementById("submit-text");
  if (text) stash.text = text.value;
  const cv = document.getElementById("draw-pad");
  if (cv) { try { stash.drawing = cv.toDataURL("image/png"); } catch (e) {} }
  const wager = document.getElementById("wager-range");
  if (wager) stash.wager = wager.value;
  return stash;
}
function restoreInteractive(stash) {
  if (!stash) return;
  const text = document.getElementById("submit-text");
  if (text && stash.text) text.value = stash.text;
  const wager = document.getElementById("wager-range");
  if (wager && stash.wager !== undefined) {
    wager.value = stash.wager;
    wager.dispatchEvent(new Event("input"));
  }
  const cv = document.getElementById("draw-pad");
  if (cv && stash.drawing) {
    if (drawStrokes === 0) drawStrokes = 1;
    const img = new Image();
    img.onload = () => cv.getContext("2d").drawImage(img, 0, 0);
    img.src = stash.drawing;
  }
}
function initDrawPad() {
  const cv = document.getElementById("draw-pad");
  if (!cv) return;
  if (state && drawPadQuestion !== state.question_number) {
    drawPadQuestion = state.question_number;
    drawStrokes = 0;
    drawFinalSubmitted = false;
    lastDraftSave = 0;
  }
  const ctx = cv.getContext("2d");
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, cv.width, cv.height);
  ctx.lineCap = ctx.lineJoin = "round";
  let drawing = false, last = null;
  const pos = e => {
    const r = cv.getBoundingClientRect();
    return {x: (e.clientX - r.left) * cv.width / r.width,
            y: (e.clientY - r.top) * cv.height / r.height};
  };
  cv.addEventListener("pointerdown", e => {
    e.preventDefault();
    drawStrokes++;
    cv.setPointerCapture(e.pointerId);
    drawing = true; last = pos(e);
    ctx.strokeStyle = drawColor;
    ctx.lineWidth = drawColor === "#ffffff" ? 26 : 7;
    ctx.beginPath(); ctx.moveTo(last.x, last.y);
    ctx.lineTo(last.x + 0.1, last.y + 0.1); ctx.stroke();
  });
  cv.addEventListener("pointermove", e => {
    if (!drawing) return;
    e.preventDefault();
    const p = pos(e);
    ctx.beginPath(); ctx.moveTo(last.x, last.y); ctx.lineTo(p.x, p.y);
    ctx.stroke(); last = p;
  });
  const stop = () => { drawing = false; };
  cv.addEventListener("pointerup", stop);
  cv.addEventListener("pointercancel", stop);
  screen.querySelectorAll("[data-color]").forEach(btn => {
    btn.onclick = () => {
      drawColor = btn.dataset.color;
      screen.querySelectorAll("[data-color]").forEach(b =>
        b.classList.toggle("selected", b === btn));
    };
  });
  const clear = document.getElementById("draw-clear");
  if (clear) clear.onclick = () => {
    drawStrokes = 0;
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, cv.width, cv.height);
  };
  const submit = document.getElementById("draw-submit");
  if (submit) submit.onclick = async () => {
    drawFinalSubmitted = true;
    submit.disabled = true;
    submit.textContent = "Sending…";
    await post("/api/submit", {token, image: cv.toDataURL("image/png")});
    poll();
  };
}

/* Draft autosave: if draw time expires before Submit is tapped, the
   backend falls back to the latest draft, so work in progress is never
   lost. Drafts don't mark the player submitted in the UI. */
function maybeAutosaveDrawing(timeLeft) {
  if (drawFinalSubmitted || drawStrokes === 0) return;
  const cv = document.getElementById("draw-pad");
  if (!cv || !token) return;
  const now = Date.now();
  const urgent = timeLeft <= 3 &&
    finalDraftFor !== state.question_number;
  if (!urgent && now - lastDraftSave < 5000) return;
  lastDraftSave = now;
  if (urgent) finalDraftFor = state.question_number;
  try {
    post("/api/submit", {token, image: cv.toDataURL("image/png"),
                         draft: true}).catch(() => {});
  } catch (e) { /* draft is best-effort */ }
}

function renderGame() {
  const phase = state.phase;
  let html = `<h1>${esc(theme.emoji)} ${esc(theme.title)}</h1>` + scoreStrip();
  if (state.me.identity_taken_by && !relinking) {
    html += `<div class="status-card">
        <div class="big-text">⚠️ Identity taken over</div>
        <p>${esc(state.me.identity_taken_by)} joined as your survey
        entry, so you're currently unlinked. Your points and place in
        the game are untouched.</p>
        <button class="btn-primary big-btn" id="relink-btn">
          Re-link who I am</button>
        <button class="btn-ghost big-btn" id="dismiss-btn">
          Keep playing unlinked</button>
      </div>`;
  }
  if (relinking) {
    html += `<p class="step-label">Who are you, really?</p>
      <div class="name-list">
        ${(state.respondents || []).map(r =>
          `<button class="name-btn" data-relink="${r.id}"
                   data-name="${esc(r.name)}"
                   data-claimed="${esc(r.claimed_by || "")}">${esc(r.name)}${
                     r.claimed_by ? `<span class="claimed">✓ ${esc(r.claimed_by)} joined</span>` : ""}</button>`
        ).join("")}
        <button class="name-btn wide" data-relink="">
          I didn't fill out the form</button>
      </div>
      <button class="btn-ghost big-btn" id="relink-cancel">Cancel</button>`;
  }

  if (phase === "lobby") {
    html += `<div class="status-card">
        <div class="big-emoji">${esc(state.me.emoji)}</div>
        <div class="big-text">You're in, ${esc(state.me.name)}!</div>
        <p>${state.player_count} player${state.player_count === 1 ? "" : "s"} in the lobby.<br>
        Watch the TV — the host will start the game.</p>
      </div>
      <button class="btn-ghost big-btn leave-btn" id="leave-btn">Leave game</button>`;
  } else if (phase === "question" || phase === "reveal") {
    const q = state.question;
    const kind = q.kind || "whose";
    const stage = q.stage || "answer";
    const mine = state.me.my_answer;
    const submitted = !!(state.me.my_submitted || mine);
    if (phase === "question" && stage === "countdown") {
      /* Breather before the intro: no prompt/label/type yet. */
      html += `<p class="step-label">${q.practice ? "🎓 Practice question · no points" : `Question ${state.question_number} of ${state.question_total}`}</p>`;
    } else {
      html += `<p class="step-label">${q.practice ? "🎓 Practice question · no points" : `Question ${state.question_number} of ${state.question_total}`}
             ${state.lightning ? "· ⚡ LIGHTNING · double points" : ""}</p>
             <div class="q-label">${esc(q.label || "")}</div>
             <div class="q-prompt${stage === "intro" || stage === "stage_intro" ? " intro-prompt" : ""}">${esc(q.prompt)}</div>`;
    }
    if (phase === "question" && q.instruction && stage !== "intro" &&
        stage !== "stage_intro" && stage !== "countdown")
      html += `<p class="instruction">${esc(q.instruction)}</p>`;
    if (phase === "question") {
      html += `<div class="timer-wrap" style="width:100%">
          <div class="timer-bar-bg"><div id="timer-bar"></div></div>
          <div class="timer-row"><span id="answered-count"></span>
          <span id="timer-num"></span></div></div>`;
    }
    if (phase === "question" && stage === "countdown") {
      html += `<div class="status-card intro-card countdown-card">
          <div class="countdown-title phone-countdown-title">${q.practice
            ? "🎓 Practice round in…"
            : state.question_number === 1
            ? esc(theme.emoji) + " Game starting in… " + esc(theme.emoji)
            : "Next question in…"}</div>
          <div class="intro-count phone-intro-count" id="intro-count"></div>
          <div class="intro-get-ready">Get ready…</div>
        </div>`;
    }
    if (phase === "question" && stage === "intro") {
      /* Read-it-first intro: type + how-to + countdown, no inputs yet. */
      const [typeTitle, howTo] = introInfo(kind);
      html += `<div class="status-card intro-card">
          ${q.practice
            ? `<div class="intro-launch phone-launch">🎓 Practice · no points</div>`
            : state.question_number === 1
            ? `<div class="intro-launch phone-launch">${esc(theme.launch)}</div>` : ""}
          <div class="intro-type phone-intro-type">${esc(q.practice ? "Practice question" : typeTitle)}</div>
          <p class="intro-howto phone-intro-howto">${esc(howTo)}</p>
          <div class="intro-count phone-intro-count" id="intro-count"></div>
          <div class="intro-get-ready">Get ready…</div>
        </div>`;
    }
    if (phase === "question" && stage === "stage_intro") {
      /* Between stages: explain what's next, count down, no inputs. */
      const stageTitle = kind === "fibbage" ? "Now pick the real one" :
                         kind === "drawing" ? "Now vote for the best drawing" :
                         "Next stage";
      const stageHow = q.instruction ||
        (kind === "fibbage" ? "One of these answers is real. The rest are fakes!" :
         kind === "drawing" ? "Everyone's drawings are in. Pick your favorite!" : "");
      html += `<div class="status-card intro-card">
          <div class="intro-type phone-intro-type">${esc(stageTitle)}</div>
          ${stageHow ? `<p class="intro-howto phone-intro-howto">${esc(stageHow)}</p>` : ""}
          <div class="intro-count phone-intro-count" id="intro-count"></div>
          <div class="intro-get-ready">Get ready…</div>
        </div>`;
    }
    if (phase === "reveal" && state.reveal) {
      const r = state.reveal;
      const pts = mine ? (Number(mine.points) || 0) : 0;
      if (mine && mine.detail &&
          (kind === "drawing" || kind === "fibbage")) {
        const icon = kind === "drawing" ? "🎨 " : "🤥 ";
        html += `<div class="verdict ${pts > 0 ? "right" : "close"}">${icon}${esc(mine.detail)}${pts ? " " + fmtPoints(pts) + " pts" : ""}</div>`;
      } else if (state.me.sitting_out)
        html += `<div class="verdict own">⭐ That was you!</div>
                 <p style="text-align:center">${kind === "fibbage"
                   ? "You sat this one out and earned the round average."
                   : "You sat this one out — no points, streak untouched."}</p>`;
      else if (mine && mine.own)
        html += `<div class="verdict own">⭐ That was you!</div>
                 <p style="text-align:center">No points for your own answer — nice try though.</p>`;
      else if (mine && (mine.outcome === "off_by_one" ||
               (!mine.correct && pts > 0 &&
                /off by one/i.test(mine.detail || ""))))
        html += `<div class="verdict close">😮 Close! Half points ${fmtPoints(pts)} pts</div>`;
      else if (mine && (mine.correct || mine.outcome === "exact"))
        html += `<div class="verdict right">🎉 Correct! ${fmtPoints(pts)} pts</div>`;
      else if (mine)
        html += `<div class="verdict wrong">😬 Not quite!${pts ? " " + fmtPoints(pts) + " pts" : ""}</div>`;
      else
        html += `<div class="verdict wrong">⏰ No answer!</div>`;
      if (mine && mine.detail && kind !== "drawing" && kind !== "fibbage")
        html += `<p class="detail-note">${esc(mine.detail)}</p>`;
      const names = (r.correct_names || []).filter(Boolean);
      if (names.length) {
        const lead = kind === "consensus" ? "The family has spoken:" :
                     kind === "drawing" ? "🏆 Winning drawing by" :
                     (kind === "whose" || kind === "odd_one_out" ||
                      kind === "fibbage") ? "It was" : "Answer:";
        html += `<p style="text-align:center;font-size:1.2rem">${lead}
                 <b>${esc(names.join(" & "))}</b></p>`;
      }
      if ((r.survey_counts || []).length) {
        html += `<p class="survey-counts phone-survey-counts">` +
          r.survey_counts.map((c, i) => {
            const n = Number(c.count) || 0;
            return i === 0
              ? `${n} ${n === 1 ? "person" : "people"} said <b>${esc(c.label)}</b>`
              : `${n} said <b>${esc(c.label)}</b>`;
          }).join(" · ") + `</p>`;
      }
      if (r.quip) html += `<p class="quip">${esc(r.quip)}</p>`;
    }
    if (phase === "question" && state.me.sitting_out) {
      html += `<div class="status-card"><div class="big-emoji">⭐</div>
        <div class="big-text">This one's about you — sit this one out</div>
        <p>${kind === "fibbage"
          ? "Everyone else is writing fakes for your answer. You'll earn the round average."
          : "Watch everyone else guess. Your streak is safe."}</p></div>`;
    } else if (phase === "question" && submitted &&
        ["write", "draw", "wager"].includes(stage)) {
      html += `<div class="status-card"><div class="big-text">Locked in! 🔒</div>
        <p>${stage === "wager" && state.me.my_wager !== undefined &&
             state.me.my_wager !== null
            ? "You wagered " + Number(state.me.my_wager).toLocaleString() + " points. "
            : ""}Waiting for everyone else…</p></div>`;
    } else if (phase === "question" && stage === "write") {
      html += `<input type="text" id="submit-text" maxlength="80"
                 placeholder="Type your answer…" autocomplete="off">
               <button class="btn-primary big-btn" id="submit-btn">Submit</button>`;
    } else if (phase === "question" && stage === "draw") {
      const colors = ["#1d2b22", "#c0392b", "#17573a", "#2456a6",
                      "#e8b84b", "#ffffff"];
      html += `<canvas id="draw-pad" width="600" height="450"></canvas>
        <div class="draw-tools">
          ${colors.map(c => `<button class="color-btn ${c === drawColor ? "selected" : ""}"
              data-color="${c}" style="background:${c}"
              aria-label="${c === "#ffffff" ? "Eraser" : "Pen color"}">${c === "#ffffff" ? "🧽" : ""}</button>`).join("")}
          <button class="btn-ghost" id="draw-clear">Clear</button>
        </div>
        <button class="btn-primary big-btn" id="draw-submit">Submit drawing 🎨</button>`;
    } else if (phase === "question" && stage === "wager") {
      const score = Number(state.me.score) || 0;
      const max = Math.max(0, Math.floor(
        state.me.wager_max !== undefined && state.me.wager_max !== null
          ? state.me.wager_max : score / 2));
      const quick = [["No wager", 0], ["25%", Math.floor(score * 0.25)],
                     ["50%", Math.floor(score * 0.5)], ["Max", max]]
        .map(([label, v]) => [label, Math.min(v, max)]);
      html += `<div class="status-card wager-card">
          <div class="big-text">Your score: ${score.toLocaleString()} pts</div>
          <p>You can wager up to <b>${max.toLocaleString()}</b> points.</p>
          <div class="wager-quick">
            ${quick.map(([label, v]) =>
              `<button class="btn-ghost" data-wager="${v}">${label}<span>${v.toLocaleString()}</span></button>`).join("")}
          </div>
          <input type="range" id="wager-range" min="0" max="${max}" step="1" value="0">
          <div class="wager-amount">Wager: <b id="wager-display">0</b> pts</div>
          <button class="btn-primary big-btn" id="wager-submit">Lock in wager 🎲</button>
        </div>`;
    }
    /* Choice buttons: answer/pick/vote stages, and the reveal recap.
       Hidden during write/draw/wager so nothing spoils or distracts. */
    const showChoices = phase === "reveal" ||
      (["answer", "pick", "vote"].includes(stage) &&
       !state.me.sitting_out);
    if (showChoices && (q.choices || []).length) {
      const gallery = q.choices.some(c => c.image);
      html += `<div class="choices-grid${gallery ? " gallery-grid" : ""}${
        kind === "odd_one_out" ? " odd-one-out-grid" : ""}">` +
        q.choices.map(c => {
        let cls = "choice-card";
        if (c.image) cls += " image-choice";
        if (mine && String(mine.choice) === String(c.id)) cls += " picked";
        if (phase === "reveal" && state.reveal &&
            (state.reveal.correct_ids || []).map(String).includes(String(c.id)))
          cls += " correct";
        const disabled = phase !== "question" || mine || c.own ? "disabled" : "";
        const votes = phase === "reveal" && state.reveal && state.reveal.votes
          ? `<span class="votes">${state.reveal.votes[c.id] || 0} vote${(state.reveal.votes[c.id] || 0) === 1 ? "" : "s"}</span>` : "";
        return `<button class="${cls}" data-choice="${esc(c.id)}" ${disabled}>
          ${c.image ? `<img src="${c.image}" alt="Drawing">` : ""}
          <span>${esc(c.name || "")}${c.own ? " (yours)" : ""}</span>${votes}</button>`;
      }).join("") + `</div>`;
    }
    if (phase === "question" && submitted && showChoices)
      html += `<p class="step-label">Locked in! Waiting for everyone else…</p>`;
  } else if (phase === "howto") {
    const h = state.howto || {};
    html += `<div class="status-card interstitial-card">
      <div class="interstitial-emoji">${esc(h.emoji || "📺")}</div>
      <h2>${esc(h.title || "How to play")}</h2>
      <p>${esc(h.text || "")}</p>
    </div>`;
  } else if (phase === "interstitial") {
    const it = state.interstitial || {};
    html += `<div class="status-card interstitial-card">
        ${it.emoji ? `<div class="big-emoji">${esc(it.emoji)}</div>` : ""}
        <div class="big-text">${esc(it.title || "")}</div>
        ${it.text ? `<p>${esc(it.text)}</p>` : ""}
        <p>Watch the TV!</p>
      </div>`;
  } else if (phase === "awards") {
    const a = state.award || {};
    html += `<div class="status-card award-phone-card">
        <p class="award-progress">🏅 Award ${a.index || "?"} of ${a.total || "?"}</p>
        <div class="award-title">${esc(a.title || "")}</div>
        <div class="big-text">${esc(a.emoji || "")} ${esc(a.winner || "")}</div>
        ${a.detail ? `<p><b>${esc(a.detail)}</b></p>` : ""}
        ${a.description ? `<p class="award-description">${esc(a.description)}</p>` : ""}
      </div>`;
  } else if (phase === "leaderboard") {
    const board = state.leaderboard || [];
    html += `<h2 class="awards-title">🏆 Leaderboard</h2>
      <div class="phone-board">` + board.map(p => `
        <div class="board-row phone-board-row ${p.name === state.me.name ? "me" : ""} ${p.rank === 1 ? "first" : ""}">
          <span class="rank">${p.rank}</span>
          <span class="who">${esc(p.emoji)} ${esc(p.name)}${p.streak >= 3 ? ` <span class="streak-label">🔥 ${p.streak} streak</span>` : ""}</span>
          <span class="pts">${p.score.toLocaleString()}</span>
        </div>`).join("") + `</div>
      <p class="step-label">Next question coming up on the TV…</p>`;
  } else if (phase === "final") {
    const board = state.leaderboard || [];
    const winner = board[0];
    html += `<div class="status-card">
        <div class="big-emoji">${state.me.rank === 1 ? "🏆" : esc(state.me.emoji)}</div>
        <div class="big-text">${state.me.rank === 1 ? "You won!" :
          "You finished #" + (state.me.rank || "—")}</div>
        <p>${state.me.score.toLocaleString()} points
        ${winner && state.me.rank !== 1 ? `· ${esc(winner.emoji)} ${esc(winner.name)} wins with ${winner.score.toLocaleString()}` : ""}
        </p><p>${esc(theme.final_text)}</p>
      </div>`;
    const awards = state.awards || [];
    if (awards.length && !state.awards_done)
      html += `<p class="step-label">🏅 Superlatives coming up on the TV…</p>`;
    if (awards.length && state.awards_done) {
      html += `<h2 class="awards-title">🏅 Superlatives</h2>
        <div class="awards-list">` + awards.map(a => `
          <div class="award-card">
            <div class="award-title">${esc(a.title)}</div>
            <div class="award-winner">${esc(a.emoji || "")} ${esc(a.winner)}</div>
            ${a.detail ? `<div class="award-detail">${esc(a.detail)}</div>` : ""}
          </div>`).join("") + `</div>`;
    }
    html += `<button class="btn-ghost big-btn leave-btn" id="leave-btn">Leave game</button>`;
  }

  const q0 = state.question || {};
  const interactive = phase === "question" &&
    ["write", "draw", "wager"].includes(q0.stage) &&
    !state.me.my_submitted && !state.me.my_answer;
  /* During write/draw/wager the key must NOT change on ordinary polls
     (answered count, score strip, joins) or the in-progress text /
     drawing / slider would be wiped. Identity/relink changes still
     rebuild, but stashInteractive() carries the work across. */
  const key = interactive
    ? ["interactive", themeKey, state.question_number, q0.kind, q0.stage,
       state.me.identity_taken_by || "", relinking].join(":")
    : phase + ":" + themeKey + ":" + state.question_number + ":" +
      (q0.kind || "") + ":" +
      (q0.stage || "") + ":" +
      (state.me.my_answer ? state.me.my_answer.choice : "") + ":" +
      (state.me.my_submitted ? "sub" : "") + ":" +
      (state.me.sitting_out ? "sitout" : "") + ":" +
      state.player_count + ":" + state.me.score + ":" +
      (state.me.identity_taken_by || "") + ":" + relinking + ":" +
      (state.respondents || []).map(r => r.claimed_by || "").join(",") +
      ":" + (state.awards || []).length +
      ":" + (state.awards_done ? "done" : "") +
      ":" + ((state.interstitial || {}).title || "") +
      ":" + ((state.award || {}).index ?? "") +
      ":" + (state.leaderboard || []).map(p => p.name + "=" + p.score).join("|");
  if (renderKeys.key !== key) {
    const stash = stashInteractive();
    screen.innerHTML = html;
    renderKeys.key = key;
    initDrawPad();
    restoreInteractive(stash);
    screen.querySelectorAll("[data-choice]").forEach(btn => {
      btn.onclick = async () => {
        btn.disabled = true;
        await post("/api/answer", {token, choice: btn.dataset.choice});
        poll();
      };
    });
    const submitBtn = document.getElementById("submit-btn");
    const submitText = document.getElementById("submit-text");
    if (submitBtn && submitText) {
      const send = async () => {
        const text = submitText.value.trim();
        if (!text) { submitText.focus(); return; }
        submitBtn.disabled = true;
        await post("/api/submit", {token, text});
        poll();
      };
      submitBtn.onclick = send;
      submitText.onkeydown = e => { if (e.key === "Enter") send(); };
    }
    const wagerRange = document.getElementById("wager-range");
    if (wagerRange) {
      const display = document.getElementById("wager-display");
      const sync = () => {
        if (display) display.textContent =
          Number(wagerRange.value).toLocaleString();
      };
      wagerRange.oninput = sync; sync();
      screen.querySelectorAll("[data-wager]").forEach(btn => {
        btn.onclick = () => { wagerRange.value = btn.dataset.wager; sync(); };
      });
      const wagerSubmit = document.getElementById("wager-submit");
      if (wagerSubmit) wagerSubmit.onclick = async () => {
        wagerSubmit.disabled = true;
        await post("/api/submit",
                   {token, wager: Number(wagerRange.value) || 0});
        poll();
      };
    }
    const leaveBtn = document.getElementById("leave-btn");
    if (leaveBtn) leaveBtn.onclick = async () => {
      if (!confirm("Leave the game? You'll give up your spot and your " +
                   "survey identity, but you can join again."))
        return;
      leaveBtn.disabled = true;
      try { await post("/api/leave", {token}); } catch (e) { /* leave anyway */ }
      token = null;
      localStorage.removeItem("favorites-game-token");
      joined = false;
      pickedSurveyId = undefined;
      relinking = false;
      renderKeys.key = null;
      renderKeys.joinKey = null;
      renderJoin();
      poll();
    };
    const relinkBtn = document.getElementById("relink-btn");
    if (relinkBtn) relinkBtn.onclick = () => { relinking = true; renderKeys.key = null; renderGame(); };
    const dismissBtn = document.getElementById("dismiss-btn");
    if (dismissBtn) dismissBtn.onclick = async () => {
      await post("/api/join", {token, survey_id: null,
                               name: state.me.name, emoji: state.me.emoji});
      poll();
    };
    const cancelBtn = document.getElementById("relink-cancel");
    if (cancelBtn) cancelBtn.onclick = () => { relinking = false; renderKeys.key = null; renderGame(); };
    screen.querySelectorAll("[data-relink]").forEach(btn => {
      btn.onclick = async () => {
        if (btn.dataset.claimed &&
            !confirm(btn.dataset.claimed + " already joined as " +
                     btn.dataset.name + ". Take over this identity? " +
                     "(They'll be notified and can re-link.)"))
          return;
        await post("/api/join", {token,
                                 survey_id: btn.dataset.relink || null,
                                 name: state.me.name, emoji: state.me.emoji});
        relinking = false;
        renderKeys.key = null;
        poll();
      };
    });
  }
  if (phase === "question") {
    const q = state.question;
    const bar = document.getElementById("timer-bar");
    if (bar) {
      bar.style.width = Math.max(0, q.time_left / q.seconds * 100) + "%";
      bar.classList.toggle("urgent", q.time_left <= 3.05);
    }
    const num = document.getElementById("timer-num");
    if (num) num.textContent = Math.ceil(q.time_left) + "s";
    const answered = document.getElementById("answered-count");
    if (answered) answered.textContent = q.stage === "countdown"
      ? "Get ready…"
      : q.stage === "intro" || q.stage === "stage_intro"
      ? "Answers coming up…"
      : `${q.answered}/${q.eligible_count ?? state.player_count} ${stageVerb(q.stage)}`;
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
    if (q.stage === "draw" && !state.me.my_submitted && !state.me.my_answer)
      maybeAutosaveDrawing(q.time_left);
  }
}

async function poll() {
  try {
    const res = await fetch("/api/state" + (token ? "?token=" + token : ""));
    state = await res.json();
    applyTheme(state.theme);
    if (token && state.me) joined = true;
    if (!joined) {
      const joinKey = themeKey + "|" + (state.respondents || [])
        .map(r => r.id + ":" + (r.claimed_by || "")).join("|");
      if (renderKeys.joinKey !== joinKey) {
        renderKeys.joinKey = joinKey;
        renderJoin();
      }
    } else {
      renderGame();
    }
  } catch (e) {
    /* Keep polling, but never sit on a blank screen: say what's wrong. */
    const note = document.getElementById("loading-note");
    if (note) note.textContent =
      "Can't reach the game server. Check you're on the home Wi-Fi, " +
      "then wait a few seconds…";
  }
}
if (!token) renderJoin();  /* join form immediately; names fill in on poll */
poll();
setInterval(poll, 700);
