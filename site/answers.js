// Shows the replies recorded in evaluation/v2. The Pages workflow copies those files here.
const filters = document.querySelector("#answer-filters");
const picker = filters.querySelector("select");
const position = filters.querySelector("output");
const score = filters.querySelector(".note");
const view = document.querySelector("#answer");
const reports = {};
let pages = {};
let shown = [];

function element(tag, text, attributes = {}) {
  const node = Object.assign(document.createElement(tag), attributes);
  node.textContent = text;
  return node;
}

function written({ lang }) {
  return { lang, dir: lang === "fa" ? "rtl" : "ltr" };
}

async function read(name) {
  const response = await fetch(`./evaluation/${name}.json`);
  if (!response.ok) throw new Error(`${name}.json is missing`);
  return response.json();
}

// A follow-up names the labelled question that it asks in fewer words, and the turns before it.
async function load(split, kind) {
  const names = new Set([split, `${split}-answers`, `${split}-${kind}`]);
  const [corpus, answers, report = answers] = await Promise.all([...names].map(read));
  const questions = new Map(corpus.questions.map(question => [question.id, question]));
  const replies = new Map(answers.answers.map(reply => [reply.id, reply]));
  const rows = report.answers.map(({ asks, after = [], ...row }) => ({
    ...questions.get(asks ?? row.id),
    ...row,
    earlier: after.map(turn => {
      const { asks: id, query } = turn.asks ? turn : { asks: turn };
      return { ...questions.get(id), ...replies.get(id), ...(query && { query }) };
    }),
  }));
  const sources = {};
  for (const [title, { lang, pages: texts }] of Object.entries(corpus.documents)) {
    texts.forEach(({ source }, index) => {
      sources[`${title}:${index + 1}`] = { name: `${title}, p. ${index + 1}`, source, lang };
    });
  }
  return { rows, pages: sources, summary: report.summary };
}

function verdict({ evidence, correct, facts_retrieved: found }) {
  if (!Object.keys(evidence).length) {
    return correct
      ? "Correct: these articles have no answer, and the reply says so"
      : "Wrong: these articles have no answer, and the reply does not say so";
  }
  if (correct) return "Correct: it has every key fact";
  return found
    ? "Wrong, although the model had the passage"
    : "Wrong: the passages from search do not have the answer";
}

// The model writes a little Markdown. Everything else stays plain text.
function formatted({ answer, sources }) {
  const parts = answer.replace(/^\* +/gm, "• ")
    .split(/(`[^`]+`|\*\*[^*]+\*\*|\[\d{1,3}(?:\s*[,،;]\s*\d{1,3})*\])/);
  return parts.flatMap((part, index) => {
    if (index % 2 === 0) return part;
    if (part.startsWith("`")) return element("code", part.slice(1, -1));
    if (part.startsWith("**")) return element("strong", part.slice(2, -2));
    return part.match(/\d+/g).map(number => {
      const page = pages[sources[number - 1]];
      return page
        ? element("a", `[${number}]`, { href: page.source, title: page.name })
        : `[${number}]`;
    });
  });
}

// A reply is not always in the language of its question.
function reply(row) {
  const lang = /^[\u0600-\u06ff]/.test(row.answer) ? "fa" : row.lang;
  const text = element("p", "", { ...written({ lang }), className: "reply" });
  text.append(...formatted(row));
  return text;
}

function turn(row) {
  const item = element("details", "", { ...written(row), className: "turn" });
  item.append(element("summary", row.query), reply(row));
  return item;
}

function searched({ query, rewritten, lang }) {
  if (!rewritten || rewritten === query) return [];
  const line = element("p", "Also searched for: ", { className: "search" });
  line.append(element("bdi", rewritten, { lang }));
  return [line];
}

function display() {
  const row = shown[picker.selectedIndex];
  position.textContent = `${picker.selectedIndex + 1} of ${shown.length}`;
  if (!row) {
    view.replaceChildren(element("p", "No reply matches these filters."));
    return;
  }
  picker.dir = written(row).dir;
  const note = element("div", "", { className: "note" });
  note.toggleAttribute("data-warning", !row.correct);
  note.append(element("strong", verdict(row)), row.unanswerable_reason ?? "");
  const evidence = Object.entries(row.evidence).map(([label, text]) => {
    const quote = element("blockquote", "", written(pages[label]));
    const { name, source } = pages[label];
    quote.append(element("p", text), element("a", name, { href: source, dir: "ltr" }));
    return quote;
  });
  view.replaceChildren(
    ...row.earlier.map(turn),
    element("h3", row.query, written(row)),
    reply(row),
    ...searched(row),
    note,
    ...evidence,
  );
}

function totals({ follow_ups: followUps, new_subjects: newSubjects, ...summary }, language) {
  const { answerable, unanswerable } = (followUps ?? summary)[language];
  const silent = `${unanswerable.questions} more have no answer in these articles, `
    + `and ${unanswerable.declined} replies say so.`;
  if (!followUps) return [`${answerable.correct} of ${answerable.questions} answers are correct`, silent];
  const fresh = newSubjects[language].answerable;
  return [
    `${answerable.correct} of ${answerable.questions} follow-ups are correct`,
    `${silent} ${fresh.questions} start a new subject, and ${fresh.correct} of those are correct.`,
  ];
}

async function filter() {
  const wanted = new FormData(filters);
  const [split, kind] = [wanted.get("split"), wanted.get("kind")];
  const data = await (reports[`${split}-${kind}`] ??= load(split, kind));
  const chosen = Object.fromEntries(new FormData(filters));
  if (chosen.split !== split || chosen.kind !== kind) return;

  pages = data.pages;
  shown = data.rows.filter(row =>
    (chosen.language === "all" || row.lang === chosen.language)
    && (chosen.result === "all" || row.correct === (chosen.result === "correct")));
  picker.replaceChildren(...shown.map(row => element("option", row.query, written(row))));
  const [result, rest] = totals(data.summary, chosen.language);
  score.replaceChildren(element("strong", result), rest);
  display();
}

function step(distance) {
  picker.selectedIndex = (picker.selectedIndex + distance + shown.length) % shown.length;
  display();
}

function update(event) {
  if (event?.target === picker) return display();
  return filter().catch(() => {
    view.replaceChildren(element("p", "Could not load the replies. Reload to try again."));
  });
}

filters.addEventListener("change", update);
filters.querySelector("[value=previous]").addEventListener("click", () => step(-1));
filters.querySelector("[value=next]").addEventListener("click", () => step(1));
update();
