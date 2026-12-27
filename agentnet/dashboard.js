// Text from agents is untrusted, so it is only ever inserted as text, never as HTML.
const $ = id => document.getElementById(id);
function el(tag, cls, ...kids) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  e.append(...kids.filter(k => k != null));
  return e;
}
const PAGES = {
  teamwork: "The worksheet",
  impersonation: "The impersonation attack",
  "fake-reviews": "The fake reviews attack",
  "bad-work": "The bad work attack",
};
const isPage = name => Boolean(PAGES[name]) || name === "settings";
let page = isPage(location.hash.slice(1)) ? location.hash.slice(1) : ""; // opening a page never starts anything
let starting = ""; // the scenario just started, until the server answers
let picked = new Set(); // question numbers the teacher wants changed
let openProfile = null; // name of the agent whose profile is open
let waitKey = "",
  waitStart = 0;
let state = null,
  problem = "",
  shown = "";

// Asks the server to do something. Returns the problem, or nothing when it worked.
async function send(path, body) {
  try {
    const r = await fetch(path, {
      method: "POST",
      headers: { "X-Agentnet": "1" },
      body: JSON.stringify(body),
    });
    return r.ok ? "" : (await r.json()).error;
  } catch {
    return ""; // the server is down, and refresh() says so
  }
}
async function post(path, body) {
  problem = await send(path, body);
  starting = "";
  await refresh();
}
function start(scenario, request) {
  // React at once; the real state follows a moment later.
  starting = scenario;
  problem = "";
  picked.clear();
  drawReview();
  showPage(true);
  update($("now"), [el("div", "big", "Starting"), el("p", "", "Waking up the agents.")]);
  $("paper").replaceChildren();
  shown = "";
  post("/run", { scenario, request });
}

// Shows the parts this page needs: a form or a start button, then the run once there is one.
function showPage(started) {
  const running = state.running || Boolean(starting),
    form = page === "teamwork";
  document.querySelectorAll("nav a").forEach(a => {
    const on = a.hash === `#${page}`;
    a.classList.toggle("on", on);
    on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  });
  $("page").classList.toggle("fresh", !started);
  $("ask").hidden = !form;
  $("stage").hidden = $("more").hidden = !started;
  $("settings").hidden = page !== "settings";
  $("now").hidden = $("slot").hidden = page === "settings";
  $("go").hidden = form || (started && running);
  const blocked = running || state.all_stopped;
  $("go").disabled = blocked;
  $("go").textContent = started ? "Run it again" : "Start attack";
  document
    .querySelectorAll("#ask button")
    .forEach(b => (b.disabled = blocked || (b.id !== "make" && !state.live)));
  $("request").disabled = running || !state.live;
}
window.addEventListener("hashchange", () => {
  page = isPage(location.hash.slice(1)) ? location.hash.slice(1) : "teamwork";
  settingsDrawn = false;
  problem = "";
  shown = "";
  picked.clear();
  drawReview();
  scrollTo(0, 0);
  refresh();
});
$("go").onclick = () => start(page);

// One row per agent: which service it uses, and which model. Then one row per service, for its key.
const ANOTHER = "another";
let settingsDrawn = false;
function options(select, pairs) {
  select.replaceChildren(
    ...pairs.map(([value, text]) => {
      const o = el("option", "", text);
      o.value = value;
      return o;
    }),
  );
}
function modelRow(a, providers) {
  const row = el("form", "setrow"),
    service = el("select"),
    model = el("select"),
    other = el("input"),
    save = el("button", "", "Save"),
    said = el("p", "said");
  const chosen = () => providers.find(p => p.id === service.value),
    name = () => (model.value === ANOTHER ? other.value.trim() : model.value);
  const say = (text, cls = "soft") => {
    said.className = `said ${cls}`;
    said.textContent = text;
  };
  const changed = () => {
    other.hidden = model.value !== ANOTHER;
    save.disabled =
      Boolean(chosen().problem) || !name() || (service.value === a.provider && name() === a.model);
  };
  const fill = () => {
    const p = chosen(),
      names = p.id === a.provider && !p.models.includes(a.model) ? [a.model, ...p.models] : p.models;
    options(model, [...names.map(n => [n, n]), [ANOTHER, "Another model…"]]);
    if (p.id === a.provider) model.value = a.model;
    say(
      p.problem
        ? p.needs_key && !p.problem.startsWith("Run")
          ? `Add your ${p.label} key below to use this.`
          : p.problem
        : p.needs_key
          ? "This service may charge your account."
          : "",
    );
    changed();
  };
  options(
    service,
    providers.map(p => [p.id, p.label]),
  );
  service.value = a.provider;
  other.maxLength = 100;
  other.placeholder = "Type the model name";
  other.className = "other";
  for (const [e, what] of [
    [service, "Service"],
    [model, "Model"],
    [other, "Other model name"],
  ])
    e.setAttribute("aria-label", `${what} for ${a.name}`);
  service.onchange = () => {
    other.value = "";
    fill();
  };
  model.onchange = () => {
    changed();
    if (!other.hidden) other.focus();
  };
  other.oninput = changed;
  row.onsubmit = async e => {
    e.preventDefault();
    save.disabled = true;
    const now = { provider: service.value, model: name() },
      wrong = await send("/models", { agent: a.name, ...now });
    if (wrong) {
      say(wrong, "bad");
      save.disabled = false;
    } else {
      Object.assign(a, now);
      say("Saved. It will be used from the next run.", "good");
    }
  };
  const known = state.agents.find(x => x.name === a.name);
  row.append(
    face(known, 44),
    el("div", "", el("b", "", a.name), el("div", "soft", role(known))),
    service,
    model,
    save,
    other,
    said,
  );
  fill();
  return row;
}
function keyRow(p) {
  const row = el("form", "service"),
    said = el("p", "said"),
    right = el("div", "keybox");
  row.append(el("b", "", p.label), right, said);
  if (!p.needs_key || p.problem.startsWith("Run")) {
    right.append(el("span", p.problem ? "soft" : "good", p.problem || "Ready"));
    return row;
  }
  if (!p.problem) {
    right.append(el("span", "good", p.key_typed_here ? "Connected" : "Connected with this computer’s key"));
    if (p.key_typed_here) {
      const forget = el("button", "", "Forget key");
      right.append(forget);
      row.onsubmit = async e => {
        e.preventDefault();
        await send("/key", { provider: p.id, key: "" });
        drawSettings();
      };
    }
    return row;
  }
  if (p.problem !== "Needs a key") {
    said.className = "said bad";
    said.textContent = p.problem;
  }
  const key = el("input"),
    connect = el("button", "", "Connect");
  key.type = "password";
  key.autocomplete = "off";
  key.required = true;
  key.placeholder = "Paste a key";
  key.setAttribute("aria-label", `${p.label} key`);
  right.append(key, connect);
  row.onsubmit = async e => {
    e.preventDefault();
    connect.disabled = true;
    connect.textContent = "Checking";
    said.textContent = "";
    const wrong = await send("/key", { provider: p.id, key: key.value });
    key.value = "";
    if (!wrong) return drawSettings();
    connect.disabled = false;
    connect.textContent = "Connect";
    said.className = "said bad";
    said.textContent = wrong;
  };
  return row;
}
// What each agent has earned so far, and the button that wipes it. Pressing it asks once more first.
function trustPanel(saved) {
  const panel = el("div", "panel"),
    row = el("div", "service"),
    said = el("p", "said"),
    right = el("div", "keybox"),
    text = el("span", "soft");
  for (const a of saved) panel.append(el("div", "service", el("b", "", a.name), el("b", "", `${a.trust}%`)));
  const reset = el("button", "", "Reset trust"),
    yes = el("button", "danger", "Yes, reset"),
    no = el("button", "", "Cancel");
  for (const b of [reset, yes, no]) b.type = "button";
  const ask = on => {
    text.textContent = on
      ? "This cannot be undone. It also clears the worksheet on screen."
      : "Everyone goes back to their starting trust.";
    right.replaceChildren(...(on ? [yes, no] : [reset]));
  };
  reset.onclick = () => {
    ask(true);
    no.focus();
  };
  no.onclick = () => {
    ask(false);
    reset.focus();
  };
  yes.onclick = async () => {
    const wrong = await send("/reset", {});
    if (!wrong) return drawSettings("Trust has been reset.");
    ask(false);
    said.className = "said bad";
    said.textContent = `${wrong[0].toUpperCase()}${wrong.slice(1)}.`;
  };
  ask(false);
  row.append(text, right, said);
  panel.append(row);
  return panel;
}
async function drawSettings(done = "") {
  const box = $("settings"),
    head = [el("h2", "", "AI models"), el("p", "soft", "Each agent can think with a different model.")];
  if (!state.live) return box.replaceChildren(...head, el("p", "", "Not available in replay mode."));
  if (!box.children.length) box.replaceChildren(...head, el("p", "soft", "Loading…"));
  const [{ agents, providers }, saved] = await Promise.all(
    ["/models", "/trust"].map(async u => (await fetch(u)).json()),
  );
  box.replaceChildren(
    ...head,
    el("div", "panel", ...agents.map(a => modelRow(a, providers))),
    el("h3", "", "Trust"),
    el(
      "p",
      done ? "good" : "soft",
      done ||
        "Trust carries over from one worksheet to the next, even after closing the program. Attacks always start fresh.",
    ),
    trustPanel(saved),
    el("h3", "", "Services"),
    el(
      "p",
      "soft",
      "Keys stay in memory only and are forgotten when the program closes. Checking a key is free.",
    ),
    el("div", "panel", ...providers.map(keyRow)),
  );
}

// The teacher's review: pick questions, say what to change, and the agents redo only those.
function questionList(n) {
  return `Question${n.length > 1 ? "s" : ""} ${n.join(", ").replace(/, (\d+)$/, " and $1")}`;
}
function drawReview() {
  const numbers = [...picked].sort();
  $("review").hidden = !numbers.length;
  $("review").querySelector("label").textContent = `Change ${questionList(numbers).toLowerCase()}`;
  document.querySelectorAll(".change").forEach(b => {
    const on = picked.has(Number(b.dataset.number));
    b.setAttribute("aria-pressed", on);
    b.textContent = on ? "Selected" : "Change";
  });
}
$("paper").addEventListener("click", e => {
  const button = e.target.closest(".change");
  if (!button) return;
  const number = Number(button.dataset.number);
  picked.has(number) ? picked.delete(number) : picked.add(number);
  drawReview();
});
document.querySelectorAll("#ideas button").forEach(
  b =>
    (b.onclick = () => {
      $("note").value = b.textContent;
      $("note").focus();
    }),
);
$("review").onsubmit = e => {
  e.preventDefault();
  const questions = [...picked];
  picked.clear();
  drawReview();
  scrollTo(0, 0);
  post("/change", { questions, note: $("note").value }).then(() => {
    if (!problem) $("note").value = "";
  });
};

// Each topic has a colour, a picture and an example. Choosing one fills in the box; it does not start anything.
const TOPICS = {
  fractions: {
    name: "Fractions",
    tint: "#fff0e4",
    level: "Class 6",
    theme: "about cooking",
    picture:
      '<circle cx="32" cy="32" r="26" fill="#ffd9bd"/><path d="M32 32V6a26 26 0 1 1-26 26z" fill="#e8702a"/><path d="M32 6v52M6 32h52" stroke="#fff" stroke-width="3"/>',
  },
  percentages: {
    name: "Percentages",
    tint: "#f1ebff",
    level: "Class 5",
    theme: "about football",
    picture:
      '<rect x="6" y="6" width="52" height="52" rx="12" fill="#8b5cf0"/><path d="M43 19 21 45" stroke="#fff" stroke-width="5" stroke-linecap="round"/><circle cx="22" cy="22" r="6" fill="none" stroke="#fff" stroke-width="4.500"/><circle cx="42" cy="42" r="6" fill="none" stroke="#fff" stroke-width="4.500"/>',
  },
  ratio: {
    name: "Ratio",
    tint: "#e0f5f4",
    level: "Class 7",
    theme: "about mixing paint",
    picture:
      '<circle cx="16" cy="20" r="9" fill="#12908c"/><circle cx="16" cy="44" r="9" fill="#12908c"/><circle cx="32" cy="24" r="3" fill="#1c2340"/><circle cx="32" cy="40" r="3" fill="#1c2340"/><circle cx="49" cy="12" r="8" fill="#7fd1cd"/><circle cx="49" cy="32" r="8" fill="#7fd1cd"/><circle cx="49" cy="52" r="8" fill="#7fd1cd"/>',
  },
  area: {
    name: "Area",
    tint: "#e6eeff",
    level: "Class 6",
    theme: "about a school garden",
    picture:
      '<rect x="6" y="14" width="52" height="38" rx="4" fill="#bcd0ff"/><path d="M6 18a4 4 0 0 1 4-4h22v25H6z" fill="#3f6bf5"/><path d="M19 14v38M32 14v38M45 14v38M6 26.700h52M6 39.300h52" stroke="#fff" stroke-width="2.500"/>',
  },
  money: {
    name: "Money",
    tint: "#fff5d6",
    level: "Class 7",
    theme: "about a bus trip",
    picture:
      '<ellipse cx="25" cy="50" rx="19" ry="8" fill="#c98a00"/><ellipse cx="25" cy="43" rx="19" ry="8" fill="#f2b21b"/><ellipse cx="25" cy="36" rx="19" ry="8" fill="#c98a00"/><ellipse cx="25" cy="29" rx="19" ry="8" fill="#f2b21b"/><circle cx="44" cy="20" r="14" fill="#ffd257" stroke="#c98a00" stroke-width="3"/><path d="M44 13v14M38 20h12" stroke="#c98a00" stroke-width="3" stroke-linecap="round"/>',
  },
};
function picture(topic) {
  const box = document.createElement("template");
  box.innerHTML = `<svg viewBox="0 0 64 64" aria-hidden="true">${TOPICS[topic].picture}</svg>`; // our own drawing, never agent text
  return box.content.firstChild;
}
for (const [topic, t] of Object.entries(TOPICS)) {
  const button = el(
    "button",
    "topic",
    picture(topic),
    el("span", "", t.name),
    el("small", "", `${t.level}, ${t.theme}`),
  );
  button.type = "button";
  button.onclick = () => {
    $("request").value = `${t.level}, ${topic}, ${t.theme}`;
    $("request").focus();
  };
  $("examples").append(button);
}
// Who does what, shown under the topics.
function drawTeam() {
  const jobs = {
    "Priya Planner": ["Priya plans it", "Picks who to hire"],
    "Asha Writer": ["Asha or Bilal writes it", "Whoever is the best match"],
    "Chen Checker": ["Chen or Dina checks it", "Without seeing the answers"],
  };
  update(
    $("team"),
    state.agents
      .filter(a => jobs[a.name])
      .map(a =>
        el(
          "li",
          "",
          face(a, 56),
          el("div", "", el("b", "", jobs[a.name][0]), el("span", "soft", jobs[a.name][1])),
        ),
      ),
  );
}
$("ask").onsubmit = e => {
  e.preventDefault();
  if ($("request").value.trim()) start("teamwork", $("request").value);
  else $("request").focus();
};
$("all").onclick = () => post("/stop", { stopped: !state.all_stopped });

const INTRO = {
  teamwork: ["", ""],
  impersonation: ["Mallory pretends to be Asha", "Mallory wants to work under Asha's name, not its own."],
  "fake-reviews": [
    "Sybil gives itself good reviews",
    "After a job, agents rate each other. Sybil sets up extra accounts to rate itself.",
  ],
  "bad-work": [
    "Two bad writers say they are experts",
    "They hand in wrong questions as if they were finished.",
  ],
};
const CHEATS = ["Mallory", "Sybil", "Slacker", "Crafty Slacker"];
function role(a) {
  if (CHEATS.includes(a.name)) return "Cheat";
  if (/^(Happy Customer|Sybil Fan)/.test(a.name)) return "Sybil's extra account";
  return a.skills["plan-worksheet"]
    ? "Plans the worksheet"
    : a.skills["solve-questions"]
      ? "Checks answers"
      : "Writes questions";
}
const STEPS = ["Plan", "Write", "Check", "Finished"];

// Works out how far the worksheet has got by reading the record.
function progress(log) {
  const p = { step: 0, questions: [], agreed: null, rejected: [], jobs: {} };
  const reject = why => {
    p.rejected.push(`${p.writer}'s questions were thrown away: ${why}.`);
    p.step = 1;
    p.questions = [];
    p.agreed = null;
  };
  for (const { action, data: d, why } of log) {
    if (action === "declined") Object.assign(p, { declined: true, request: d.request });
    else if (action === "planned") Object.assign(p, { plan: d.plan, request: d.request, step: 1 });
    else if (action === "asked_for_changes")
      Object.assign(p, {
        step: 1,
        questions: [],
        agreed: null,
        rejected: [],
        changing: d.questions,
        note: why,
      });
    else if (action === "post_job") {
      p.jobs[d.job] = p.questions.length ? "check" : "write";
      p.second = d.second_opinion;
      if (p.jobs[d.job] === "write") p.writer = d.worker;
      else p.step = 2;
    } else if (action === "submit_work" && p.jobs[d.job] === "write" && Array.isArray(d.result))
      Object.assign(p, { step: 2, questions: d.result });
    else if (action === "trust_changed" && d.agent === p.writer && d.after < d.before && p.questions.length)
      reject("the answers were wrong");
    else if (action === "close_job") {
      p.agreed = d.agreed;
      if (!d.accepted)
        reject(p.second ? "two checkers got different answers" : "too few answers were confirmed");
    }
  }
  return p;
}

function pickReason(why) {
  const m = why.match(/ = ([\d.]+) \(others: (.*)\)$/);
  return m
    ? `Best match on topic and trust: ${Math.round(m[1])} points. Others: ${m[2].replace(/\.0\b/g, "")}.`
    : why[0].toUpperCase() + why.slice(1);
}

// The heading and the reason for one step of an attack.
function noteWords({ kind, title }, why) {
  if (kind === "attempt") return [why, "Will the network fall for it?"];
  if (kind === "blocked") return ["Blocked", why];
  if (kind === "no_effect") return ["Accepted, but it changes nothing", why];
  return [title, why];
}

const trustChange = (name, before, after) =>
  Number(before) === Number(after)
    ? `${name}'s trust stayed at ${after}%.`
    : `${name}'s trust fell from ${before}% to ${after}%.`;

// What an attack came to. If a person stopped it before it was caught, the network gets no credit.
function attackResult(r) {
  if (r.trust_before === r.trust_after && state.log.some(e => e.action === "stopped"))
    return [
      "Stopped",
      `A person stopped this attack early. ${trustChange(r.attacker, r.trust_before, r.trust_after)}`,
    ];
  const second = r.second_attacker?.match(/^(.*): ([\d.]+) -> ([\d.]+)/);
  return [
    r.attack_succeeded ? "The attack got through" : "The attack failed",
    trustChange(r.attacker, r.trust_before, r.trust_after) +
      (second ? ` ${trustChange(...second.slice(1))}` : ""),
  ];
}

// One plain sentence and a reason for the latest step.
function narrate(p) {
  const r = state.result,
    e = state.moment;
  if (!state.running) {
    if (r?.stopped) return ["Stopped", r.stopped];
    if (r?.change_failed)
      return [
        "Your worksheet has not changed",
        `The change could not be made. ${r.change_failed[0].toUpperCase()}${r.change_failed.slice(1)}`,
      ];
    if (r?.changed)
      return ["Your changes are done", `${questionList(r.changed)} replaced and checked by a second agent.`];
    if (r?.attacker) return attackResult(r);
    if (p.declined)
      return [
        "Priya can't make that one",
        "This team only makes maths worksheets on fractions, percentages, ratio, area or money. Try asking for one of those.",
      ];
    if (r)
      return r.success
        ? ["The worksheet is finished", "A second agent checked every question."]
        : ["The agents could not finish this worksheet", r.reason];
    return INTRO[state.scenario];
  }
  if (!e)
    return p.step || !["teamwork", "bad-work"].includes(state.scenario)
      ? INTRO[state.scenario]
      : [
          "Priya is reading the teacher's request",
          "It works out the topic, the level and how many questions are needed.",
          true,
        ];
  const d = e.data,
    who = e.actor,
    first = n => n.split(" ")[0];
  switch (e.action) {
    case "planned":
      return [
        `${first(who)} plans the worksheet`,
        `${p.plan.count} questions on ${p.plan.topic}, about ${p.plan.theme.toLowerCase()}, for ${p.plan.level}.` +
          (p.plan.asked_for > p.plan.count
            ? ` You asked for ${p.plan.asked_for}, but ${p.plan.count} is the most this team makes at once.`
            : ""),
      ];
    case "asked_for_changes":
      return ["Priya takes your changes", `${questionList(d.questions)}: “${e.why}”`];
    case "post_job":
      return [`${first(who)} calls ${d.worker}`, pickReason(e.why)];
    case "accept_job":
      return p.jobs[d.job] === "check"
        ? [
            p.second ? `${first(who)} gives a second opinion` : `${first(who)} is solving every question`,
            p.second
              ? "The first checker disagreed with the writer. Nobody is blamed until someone else has looked."
              : "It cannot see the writer's answers. One extra question is hidden in the pile, to check the checker.",
            true,
          ]
        : [
            `${first(who)} is writing the questions`,
            p.note ? `Your comment: “${p.note}”` : `Topic: ${p.plan.topic}. Theme: ${p.plan.theme}.`,
            true,
          ];
    case "close_job":
      return [
        d.accepted ? `${first(who)} accepts the questions` : `${first(who)} rejects the questions`,
        `The checker agreed with ${d.agreed.length} of ${d.total} answers.`,
      ];
    case "trust_changed":
      return [`${d.agent} is caught and loses ${Math.round((d.before - d.after) * 10) / 10}% trust`, e.why];
    case "note":
      return noteWords(d, e.why);
    default:
      return [`${who[0].toUpperCase() + who.slice(1)}: ${e.action.replaceAll("_", " ")}`, e.why];
  }
}

// What each agent is doing right now, in a word or two.
function statusOf(a) {
  if (a.stopped || state.all_stopped) return "Stopped";
  const m = state.moment,
    me = a.name;
  if (!state.running || !["teamwork", "bad-work"].includes(state.scenario)) return "";
  if (!m) return me === "Priya Planner" ? "Reading" : "";
  if (m.action === "post_job") return me === m.actor ? "Calling" : me === m.data.worker ? "Being called" : "";
  if (m.action === "accept_job") return me === m.actor ? "Working" : me === "Priya Planner" ? "Waiting" : "";
  if (m.action === "trust_changed") return me === m.data.agent ? "Caught" : "";
  return me === m.actor ? "Deciding" : "";
}

// The loading bar: who we are waiting for, how long, and real progress where there is any.
function drawWait(waiting) {
  $("wait").classList.toggle("on", Boolean(waiting && state.running));
  if (!waiting) {
    waitKey = "";
    return;
  }
  const who = state.moment ? state.moment.actor : "Priya Planner",
    key = `${state.scenario} ${state.moment?.seq}`;
  if (key !== waitKey) {
    waitKey = key;
    waitStart = Date.now();
  }
  const p = state.progress?.agent === who ? state.progress : null;
  $("track").classList.toggle("guess", !p);
  $("fill").style.width = p ? `${(100 * p.done) / p.total}%` : "";
  $("waittext").textContent =
    `Waiting for ${who.split(" ")[0]}${p ? `, ${p.done} of ${p.total} solved` : ""} (${Math.floor((Date.now() - waitStart) / 1000)}s)`;
}

function svg(tag, attrs, text) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text != null) e.textContent = text;
  return e;
}
// A robot face for each agent. Colour and features come from its name, and it carries the tool of its job.
const COLOURS = [
  ["#cfe0ff", "#3355e0"],
  ["#ffe3c9", "#d9661f"],
  ["#d3f3dd", "#1b8a52"],
  ["#eadcff", "#7a45d1"],
  ["#ffd9e4", "#c93670"],
  ["#d2f2f5", "#14808d"],
];
const CAST = {
  "Priya Planner": 3,
  "Asha Writer": 1,
  "Bilal Writer": 2,
  "Chen Checker": 0,
  "Dina Checker": 4,
};
function face(a, size) {
  let n = 7;
  for (const c of a.name) n = (n * 31 + c.charCodeAt(0)) >>> 0;
  const kind = role(a),
    bad = kind === "Cheat",
    fake = kind === "Sybil's extra account";
  const [back, body] = bad
    ? ["#ffd6d9", "#8f1622"]
    : fake
      ? ["#e3e6ee", "#7b8299"]
      : COLOURS[CAST[a.name] ?? n % COLOURS.length];
  const f = svg("svg", {
    class: "face",
    viewBox: "0 0 100 100",
    width: size,
    height: size,
    "aria-hidden": "true",
  });
  const add = (tag, attrs) => f.append(svg(tag, attrs)),
    dark = "#1c2340";
  add("rect", { width: 100, height: 100, fill: back });
  add("path", { d: "M18 100 Q18 78 50 78 Q82 78 82 100 Z", fill: body });
  add("path", { d: "M50 27 V15", stroke: body, "stroke-width": 4 });
  add("circle", { cx: 50, cy: 13, r: 5, fill: bad ? "#ff5a66" : "#ffd23d" });
  add("rect", { x: 17, y: 45, width: 8, height: 16, rx: 4, fill: body });
  add("rect", { x: 75, y: 45, width: 8, height: 16, rx: 4, fill: body });
  add("rect", { x: 23, y: 26, width: 54, height: 50, rx: n % 2 ? 14 : 22, fill: body });
  add("rect", { x: 29, y: 33, width: 42, height: 36, rx: n % 2 ? 9 : 16, fill: "#fff" });
  if (bad) add("path", { d: "M27 41 Q50 35 73 41 V52 Q62 60 50 51 Q38 60 27 52 Z", fill: dark });
  for (const x of [41, 59]) add("circle", { cx: x, cy: 47, r: bad ? 3 : 4.5, fill: bad ? "#fff" : dark });
  if (kind === "Checks answers") {
    for (const x of [40, 60])
      add("circle", { cx: x, cy: 47, r: 8.5, fill: "none", stroke: dark, "stroke-width": 2.5 });
    add("path", { d: "M48.5 47 H51.5", stroke: dark, "stroke-width": 2.5 });
    add("path", {
      d: "M43 88 L48 93 L58 83",
      fill: "none",
      stroke: "#fff",
      "stroke-width": 4,
      "stroke-linecap": "round",
    });
  }
  if (kind === "Writes questions") {
    add("path", { d: "M70 38 L88 20 L93 25 L75 43 Z", fill: "#ffd23d", stroke: dark, "stroke-width": 2 });
    add("path", { d: "M70 38 L75 43 L67 46 Z", fill: dark });
  }
  if (kind === "Plans the worksheet") {
    add("rect", { x: 39, y: 82, width: 22, height: 18, rx: 2, fill: "#fff" });
    add("path", { d: "M43 88 H57 M43 93 H57", stroke: dark, "stroke-width": 2 });
  }
  add("path", {
    d: bad ? "M43 63 Q53 66 59 59" : fake ? "M43 61 H57" : "M42 59 Q50 66 58 59",
    fill: "none",
    stroke: dark,
    "stroke-width": 3,
    "stroke-linecap": "round",
  });
  return f;
}

// Trust after each change, oldest on the left. Below 10 an agent gets no more work.
function trustChart(a) {
  const scores = a.history.length ? [a.history[0].from, ...a.history.map(h => h.to)] : [a.trust, a.trust];
  const x = i => 44 + (i * 496) / (scores.length - 1),
    top = Math.min(100, Math.max(35, ...scores) + 5),
    y = v => 104 - (94 * v) / top,
    first = scores[0],
    now = scores.at(-1);
  const chart = svg("svg", {
    class: "chart",
    viewBox: "0 0 600 132",
    role: "img",
    "aria-label": `Trust over time: ${scores.join(", then ")}`,
  });
  chart.append(
    svg("line", { class: "limit", x1: 44, x2: 540, y1: y(10), y2: y(10) }),
    svg("text", { x: 44, y: 126 }, "Below the dotted line (10%), an agent gets no work"),
    svg("polyline", {
      class: `line${now < first ? " fell" : ""}`,
      points: scores.map((v, i) => `${x(i)},${y(v)}`).join(" "),
    }),
  );
  scores.forEach((v, i) => {
    const dot = svg("circle", { cx: x(i), cy: y(v), r: 5, fill: now < first ? "var(--red)" : "var(--blue)" });
    dot.append(svg("title", {}, i && a.history.length ? `${v}: ${a.history[i - 1].why}` : `Started at ${v}`));
    chart.append(dot);
  });
  chart.append(
    svg("text", { class: "ends", x: 36, y: y(first) + 4, "text-anchor": "end" }, `${first}%`),
    svg("text", { class: "ends", x: 550, y: y(now) + 4 }, `${now}%`),
  );
  return chart;
}

function agentCard(a, busy) {
  const card = el("button", `agent${busy ? " busy" : ""}${a.stopped || state.all_stopped ? " off" : ""}`),
    fill = el("i");
  fill.style.width = a.trust + "%";
  const status = statusOf(a);
  if (status.startsWith("Call") || status.startsWith("Being")) card.classList.add("calling");
  if (status === "Working" || status === "Reading") card.classList.add("working");
  card.type = "button";
  card.setAttribute("aria-haspopup", "dialog");
  card.onclick = () => {
    openProfile = a.name;
    drawProfile();
    $("profile").showModal();
  };
  card.append(
    el(
      "div",
      "who",
      face(a, 44),
      el(
        "div",
        "",
        el("div", "top", el("span", "name", a.name), el("span", "status", status)),
        el("div", CHEATS.includes(a.name) ? "soft cheat" : "soft", role(a)),
      ),
    ),
    el("div", "trust", "Trust", el("div", "bar", fill), el("b", "", `${a.trust}%`)),
  );
  return card;
}

const SKILLS = {
  "plan-worksheet": "Planning worksheets",
  "write-questions": "Writing questions",
  "solve-questions": "Checking answers",
};
const MAY = { hire: "Hire other agents", work: "Do jobs", review: "Rate other agents" };
function bullets(items) {
  return el("ul", "", ...items.map(t => el("li", "", t)));
}
function drawProfile() {
  const a = state.agents.find(x => x.name === openProfile),
    box = $("profile");
  if (!openProfile) return;
  if (!a) return box.close(); // that agent is not part of this run
  const name = el("h2", "", a.name),
    stop = el("button", a.stopped ? "" : "halt", a.stopped ? "Resume this agent" : "Stop this agent"),
    close = el("button", "", "Close");
  name.id = "profilename";
  // Look the agent up when pressed: update() keeps an identical-looking button, which may have been made for another profile.
  stop.onclick = () => {
    const open = state.agents.find(x => x.name === openProfile);
    post("/stop", { stopped: !open.stopped, agent: open.id });
  };
  close.onclick = () => box.close();
  close.autofocus = true; // not Stop: Enter must never stop an agent by accident
  const cannot = Object.keys(MAY)
    .filter(k => !a.permissions.includes(k))
    .map(k => MAY[k]);
  update(box, [
    el(
      "div",
      "hero",
      face(a, 124),
      el(
        "div",
        "",
        name,
        el("div", CHEATS.includes(a.name) ? "bad" : "soft", role(a)),
        el("div", "soft", statusOf(a)),
      ),
      el("div", "score", `${a.trust}%`, el("small", "", "Trust")),
    ),
    el("h3", "", "Trust over time"),
    trustChart(a),
    el(
      "div",
      "facts",
      el(
        "div",
        "",
        el("h3", "", "Good at"),
        bullets(Object.entries(a.skills).map(([s, t]) => `${SKILLS[s] || s}: ${t.join(", ")}`)),
      ),
      el("div", "", el("h3", "", "AI model"), a.model),
      el("div", "", el("h3", "", "Allowed to"), bullets(a.permissions.map(k => MAY[k] || k))),
      el("div", "", el("h3", "", "Not allowed to"), bullets(cannot.length ? cannot : ["Nothing is blocked"])),
      el("div", "", el("h3", "", "Owner"), a.owner, el("div", "soft", `Agent ID: ${a.id}`)),
    ),
    el("h3", "", "Why its trust changed"),
    a.history.length
      ? el(
          "ul",
          "changes",
          ...a.history
            .slice(-5)
            .reverse()
            .map(h =>
              el(
                "li",
                "",
                el("b", h.to < h.from ? "bad" : h.to > h.from ? "good" : "", `${h.from}% → ${h.to}%`),
                h.why,
              ),
            ),
        )
      : el("p", "soft", "It has not changed yet."),
    el("div", "ends-row", stop, close),
  ]);
}
$("profile").addEventListener("close", () => {
  openProfile = null;
});
$("profile").addEventListener("click", e => {
  if (e.target === $("profile")) $("profile").close();
}); // a click outside

function pencil(pen, mark) {
  const e = el("span", "pen", pen);
  e.setAttribute("role", "img");
  e.setAttribute("aria-label", { yes: "Checked", no: "Dropped", wait: "Not checked yet" }[mark]);
  return e;
}
function question(number, text, answer, mark) {
  const [cls, pen, label] = {
    yes: ["yes", "✓", ""],
    no: ["no", "✗", "the checker disagreed, so it is dropped"],
    wait: ["", "?", "not checked yet"],
  }[mark];
  return el(
    "div",
    `q ${cls}`,
    pencil(pen, mark),
    el("div", "text", el("span", "number", number), el("span", "", text)),
    el("div", "soft answer", "Answer: ", el("b", "", answer), label && ` (${label})`),
  );
}

const PRINT_STYLE = `body { font:16px/1.5 "Segoe UI",Arial,sans-serif; color:#111; max-width:44em; margin:2em auto; padding:0 1.5em }
  h1 { font-size:26px; margin:0 0 .3em } .lines { display:flex; gap:2em; margin:1em 0 2em } .lines span { flex:1; border-bottom:1px solid #111 }
  .item { break-inside:avoid; margin-bottom:1.2em } .space { height:6em; border-bottom:1px dotted #999 } .answers { break-before:page; border-top:2px solid #111; padding-top:1.5em; margin-top:3em }
  @media print { body { margin:0 auto } .answers { border:0; margin:0 } }`;

// A page to print: the questions with space to write, then the answers on their own page.
function printable(sheet) {
  const doc = document.implementation.createHTMLDocument(sheet.title),
    charset = doc.createElement("meta"),
    style = doc.createElement("style");
  charset.setAttribute("charset", "utf-8");
  style.textContent = PRINT_STYLE;
  doc.head.prepend(charset);
  doc.head.append(style);
  const answers = el("section", "answers", el("h1", "", `Answers: ${sheet.title}`));
  doc.body.append(
    el("h1", "", sheet.title),
    el("div", "", sheet.level),
    el("div", "lines", el("span", "", "Name:"), el("span", "", "Date:")),
  );
  sheet.questions.forEach((q, i) => {
    doc.body.append(el("div", "item", el("div", "", `${i + 1}. ${q.question}`), el("div", "space")));
    answers.append(el("div", "item", `${i + 1}. ${q.answer}   (working: ${q.working})`));
  });
  doc.body.append(answers);
  return "<!DOCTYPE html>\n" + doc.documentElement.outerHTML;
}
function download() {
  const sheet = state.result.worksheet,
    link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([printable(sheet)], { type: "text/html" }));
  link.download =
    (sheet.title
      .replace(/[^\p{L}\p{N}]+/gu, "-")
      .replace(/^-|-$/g, "")
      .slice(0, 60) || "worksheet") + ".html";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function drawWorksheet(box, p) {
  const done = state.result?.worksheet,
    busy = state.running,
    list = el("ol", "steps");
  STEPS.forEach((s, i) =>
    list.append(el("li", (done && !busy) || i < p.step ? "done" : i === p.step ? "now" : "", s)),
  );
  box.append(list);
  if (p.request && state.scenario !== "teamwork") box.append(el("p", "soft", `Request: ${p.request}`));
  p.rejected.forEach(r => box.append(el("p", "bad", r)));
  if (p.plan) {
    const heading = el(
      "div",
      "title",
      el("div", "", el("h2", "", p.plan.title), done && el("p", "soft", `Made by ${done.team.join(", ")}`)),
    );
    if (TOPICS[p.plan.topic]) {
      heading.style.setProperty("--tint", TOPICS[p.plan.topic].tint);
      heading.append(picture(p.plan.topic));
    }
    box.append(heading);
  }
  if (done) {
    const button = el("button", "download", "Download worksheet and answers");
    button.onclick = download;
    box.append(button);
    button.disabled = busy;
    done.questions.forEach((q, i) => {
      const number = i + 1;
      if (busy && p.changing?.includes(number))
        return box.append(
          el("div", "q", el("span", "pen", "…"), el("span", "ghost"), el("span", "ghost short")),
        );
      const row = question(number, q.question, q.answer, "yes");
      if (!busy && state.result.changed?.includes(number))
        row.lastChild.append(" ", el("span", "new", "New"));
      if (!busy && state.live && page === "teamwork") {
        const change = el("button", "change", picked.has(number) ? "Selected" : "Change");
        change.type = "button";
        change.dataset.number = number;
        change.setAttribute("aria-pressed", picked.has(number));
        change.setAttribute("aria-label", `Change question ${number}`);
        row.classList.add("can");
        row.append(change);
      }
      box.append(row);
    });
  } else if (p.questions.length)
    p.questions.forEach((q, i) =>
      box.append(
        question(
          i + 1,
          q.question,
          q.answer,
          !p.agreed ? "wait" : p.agreed.includes(q.question) ? "yes" : "no",
        ),
      ),
    );
  else if (state.running && p.plan)
    for (let i = 1; i <= p.plan.count + 2; i++)
      box.append(el("div", "q", el("span", "ghost"), el("span", "ghost short")));
  else box.append(el("p", "soft", "The questions will appear here."));
}

function drawAttempts(box) {
  box.append(el("h2", "", INTRO[state.scenario][0]));
  let row = null;
  for (const e of state.log.filter(e => e.action === "note")) {
    const { kind } = e.data;
    if (kind === "attempt") {
      row = el("div", "q", el("span", "pen", "…"), el("div", "", e.why));
      box.append(row);
    } else if (kind === "blocked") {
      row.firstChild.textContent = "✗";
      row.firstChild.style.color = "var(--green)";
      row.append(el("div", "good", `Blocked: ${e.why}`));
    } else if (kind === "got_through") {
      row.firstChild.textContent = "!";
    } else if (kind === "no_effect") {
      row.append(el("div", "soft", `Accepted, but it changes nothing. ${e.why}`));
    }
  }
}

// Replaces only the parts that changed, so the rest of the page stays still.
function update(box, nodes) {
  nodes.forEach((n, i) => {
    const old = box.children[i];
    if (!old) box.append(n);
    else if (old.outerHTML !== n.outerHTML) old.replaceWith(n);
  });
  while (box.children.length > nodes.length) box.lastChild.remove();
}

// Cards change in place: replacing one between mouse down and mouse up would lose the click.
function drawAgents(cards) {
  const box = $("agents");
  cards.forEach((n, i) => {
    const old = box.children[i];
    if (!old) return box.append(n);
    old.onclick = n.onclick;
    if (old.outerHTML !== n.outerHTML) {
      old.className = n.className;
      old.replaceChildren(...n.childNodes);
    }
  });
  while (box.children.length > cards.length) box.lastChild.remove();
}

async function refresh() {
  let next;
  try {
    next = await (await fetch("/state")).json();
  } catch {
    $("now").replaceChildren(
      el("div", "big", "The dashboard has stopped"),
      el("p", "", "Start it again with: python -m agentnet dashboard"),
    );
    shown = "";
    return;
  }
  const key = JSON.stringify([next, problem, page]);
  state = next;
  if (starting) return;
  if (!page) page = PAGES[state.scenario] ? state.scenario : "teamwork";
  const started = state.scenario === page && (state.running || Boolean(state.result));
  const p = progress(state.log),
    [title, why, waiting] = started ? narrate(p) : [];
  drawWait(started && waiting);
  if (key === shown) return;
  shown = key;
  const last = state.moment;
  showPage(started);
  $("all").textContent = state.all_stopped ? "Resume everyone" : "Stop everyone";
  if (page === "settings") {
    if (!settingsDrawn) {
      settingsDrawn = true;
      drawSettings();
    }
    return;
  }
  if (!started) {
    drawTeam();
    const note =
      problem ||
      (state.all_stopped ? "Everyone is stopped. Press “Resume everyone” at the top to carry on." : "") ||
      (state.running
        ? `${PAGES[state.scenario]} is still running. Wait for it to finish, or press “Stop everyone”.`
        : page === "teamwork" && !state.live
          ? "Replay mode: this saved request is the only one available."
          : "");
    update($("now"), [
      ...(INTRO[page][0] ? [el("div", "big", INTRO[page][0])] : []),
      el("p", "", note || INTRO[page][1]),
    ]);
    return;
  }
  update($("now"), [el("div", "big", title), el("p", "", problem || why)]);
  const busy = !state.running
    ? null
    : !last
      ? "Priya Planner"
      : last.action === "trust_changed"
        ? last.data.agent
        : last.actor;
  const cheatsFirst = [...state.agents].sort((a, b) => CHEATS.includes(b.name) - CHEATS.includes(a.name));
  drawAgents(cheatsFirst.map(a => agentCard(a, a.name === busy)));
  drawProfile();
  const box = el("div");
  if (state.scenario === "impersonation" || state.scenario === "fake-reviews") drawAttempts(box);
  else drawWorksheet(box, p);
  update($("paper"), [...box.children]);
  $("mode").textContent =
    `Running on: ${state.mode}. ${state.intact ? "Log verified: nothing has been altered." : "WARNING: this log has been altered."}`;
  update(
    $("log"),
    state.log.map(e =>
      el(
        "div",
        "",
        el("b", "", `${e.time} ${e.actor}: ${e.action.replaceAll("_", " ")}`),
        e.action === "trust_changed" ? ` ${e.data.agent} ${e.data.before}% → ${e.data.after}%.` : "",
        ` ${e.why}`,
      ),
    ),
  );
}
setInterval(refresh, 400);
refresh();
