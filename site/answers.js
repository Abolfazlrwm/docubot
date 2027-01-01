// Shows the replies recorded in evaluation/v2. The Pages workflow copies those files here.
const filters = document.querySelector("#answer-filters");
const picker = filters.querySelector("select");
const position = filters.querySelector("output");
const score = filters.querySelector(".note");
const view = document.querySelector("#answer");
const splits = {};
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

async function load(split) {
  const [corpus, report] = await Promise.all([read(split), read(`${split}-answers`)]);
  const replies = new Map(report.answers.map(reply => [reply.id, reply]));
  const rows = corpus.questions.map(question => ({ ...question, ...replies.get(question.id) }));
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

function display() {
  const row = shown[picker.selectedIndex];
  position.textContent = `${picker.selectedIndex + 1} of ${shown.length}`;
  if (!row) {
    view.replaceChildren(element("p", "No reply matches these filters."));
    return;
  }
  picker.dir = written(row).dir;
  const reply = element("p", "", { ...written(row), className: "reply" });
  reply.append(...formatted(row));
  const note = element("div", "", { className: "note" });
  note.toggleAttribute("data-warning", !row.correct);
  note.append(element("strong", verdict(row)), row.unanswerable_reason ?? "");
  const evidence = Object.entries(row.evidence).map(([label, text]) => {
    const quote = element("blockquote", "", written(pages[label]));
    const { name, source } = pages[label];
    quote.append(element("p", text), element("a", name, { href: source, dir: "ltr" }));
    return quote;
  });
  view.replaceChildren(element("h3", row.query, written(row)), reply, note, ...evidence);
}

async function filter() {
  const split = new FormData(filters).get("split");
  splits[split] ??= load(split);
  const data = await splits[split];
  const chosen = Object.fromEntries(new FormData(filters));
  if (chosen.split !== split) return;

  pages = data.pages;
  shown = data.rows.filter(row =>
    (chosen.language === "all" || row.lang === chosen.language)
    && (chosen.result === "all" || row.correct === (chosen.result === "correct")));
  picker.replaceChildren(...shown.map(row => element("option", row.query, written(row))));
  const { answerable, unanswerable } = data.summary[chosen.language];
  score.replaceChildren(
    element("strong", `${answerable.correct} of ${answerable.questions} answers are correct`),
    `${unanswerable.questions} more questions have no answer in these articles, `
      + `and ${unanswerable.declined} replies say so.`,
  );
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
