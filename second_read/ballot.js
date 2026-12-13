"use strict";

const el = id => document.getElementById(id);
const {role, round, cards} = JSON.parse(el("assignment").textContent);
const options = Array.from(el("scores").querySelectorAll("button"));
const ids = new Set(cards.map(card => card.id));
let votes = {};
let index = 0;
let dirty = false;

function render(message = "") {
  const card = cards[index];
  const marked = Object.keys(votes).length;
  const done = marked === cards.length;
  el("position").textContent = `Case ${index + 1} of ${cards.length}`;
  el("request").textContent = card.request;
  el("response").textContent = card.response;
  el("progress").textContent = `${marked} of ${cards.length} marked`;
  el("track").max = cards.length;
  el("track").value = marked;
  for (const option of options) {
    option.setAttribute("aria-pressed", votes[card.id] === JSON.parse(option.dataset.score));
  }
  el("back").disabled = index === 0;
  el("next").disabled = index === cards.length - 1;
  el("jump").disabled = done;
  el("download").disabled = !done;
  el("draft").disabled = !marked;
  el("message").textContent = message || (done ? "Ready. Download your votes below." : "");
}

function move(to) {
  if (to < 0 || to >= cards.length) return;
  index = to;
  render();
  el("position").focus({preventScroll: true});
  window.scrollTo(0, 0);
}

function mark(score) {
  votes[cards[index].id] = score;
  dirty = true;
  render();
}

function nextOpen() {
  for (let step = 1; step <= cards.length; step++) {
    const i = (index + step) % cards.length;
    if (!Object.hasOwn(votes, cards[i].id)) return move(i);
  }
}

function download(draft) {
  const data = draft ? {round, draft: votes} : {round, votes};
  const file = new Blob([JSON.stringify(data, null, 2)], {type: "application/json"});
  const link = document.createElement("a");
  link.href = URL.createObjectURL(file);
  link.download = `${role}${draft ? "-draft" : ""}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  dirty = false;
  render(`Check your downloads for ${link.download}.`);
}

el("file").onchange = async event => {
  const file = event.target.files[0];
  if (!file) return;
  event.target.value = "";
  try {
    const data = JSON.parse(await file.text());
    if (data.round !== round || !data.draft || Array.isArray(data.draft) ||
        typeof data.draft !== "object" || !Object.keys(data.draft).length ||
        Object.entries(data.draft).some(([id, score]) =>
          !ids.has(id) || ![null, 0, 1, 2, 3].includes(score))) {
      throw new Error();
    }
    if (dirty && !confirm("Replace unsaved decisions with this draft?")) return;
    votes = data.draft;
    dirty = false;
    move(Math.max(0, cards.findIndex(card => !Object.hasOwn(votes, card.id))));
    render("Draft loaded.");
  } catch {
    render("Choose a draft saved from this exact ballot. No votes changed.");
    el("message").scrollIntoView({block: "nearest"});
  }
};

for (const option of options) option.onclick = () => mark(JSON.parse(option.dataset.score));
el("back").onclick = () => move(index - 1);
el("next").onclick = () => move(index + 1);
el("jump").onclick = nextOpen;
el("draft").onclick = () => download(true);
el("resume").onclick = () => el("file").click();
el("download").onclick = () => download(false);
document.addEventListener("keydown", event => {
  if (event.ctrlKey || event.altKey || event.metaKey || event.repeat) return;
  if (/^[0-3]$/.test(event.key)) mark(Number(event.key));
  if (event.key === "?") mark(null);
  if (event.key === "ArrowRight") move(index + 1);
  if (event.key === "ArrowLeft") move(index - 1);
});
window.addEventListener("beforeunload", event => {
  if (dirty) {
    event.preventDefault();
    event.returnValue = true;
  }
});
render();
