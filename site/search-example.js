// Scores come from scripts/build_search_example.py. Keep ranking out of the view.
const selector = document.querySelector("#scenario");
const mode = document.querySelector("#mode");
const result = document.querySelector("#ranking");
const empty = document.querySelector("#empty-ranking");
const status = document.querySelector("#interpretation");

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function display(data) {
  const query = data.queries[selector.selectedIndex];
  const method = mode.querySelector(":checked").value;
  const hits = method === "hybrid"
    ? query.hybrid
    : query[method].map(id => ({ id, match: method }));
  const rows = hits.map(({ id, score, match }, index) => {
    const passage = data.passages[id - 1];
    const item = document.createElement("li");
    item.className = "passage";
    const signal = match === "both" ? "keyword + vector" : match;
    const weight = score === undefined ? "" : ` · RRF ${score.toFixed(6)}`;
    item.append(
      element("strong", `${index + 1}. ${passage.heading}`),
      element("p", passage.text),
      element("small", `Passage ${id} · ${signal}${weight}`),
    );
    return item;
  });
  result.replaceChildren(...rows);
  empty.hidden = rows.length !== 0;
  const position = hits.findIndex(hit => hit.id === query.evidence);
  let verdict = "No supporting passage in this policy";
  if (query.evidence !== null) {
    verdict = position < 0
      ? "The chosen method missed the evidence"
      : `Evidence at rank ${position + 1} · Passage ${query.evidence}`;
  }
  status.toggleAttribute("data-warning", position < 0);
  status.replaceChildren(element("strong", verdict), element("p", query.explanation));
}

async function load() {
  const response = await fetch("./search-example.json");
  if (!response.ok) throw new Error("Example data unavailable");
  const data = await response.json();
  document.querySelector("#document-title").textContent = data.document;
  selector.replaceChildren(...data.queries.map(query => element("option", query.question)));
  selector.selectedIndex = 0;
  display(data);
  selector.addEventListener("change", () => display(data));
  mode.addEventListener("change", () => display(data));
  selector.disabled = false;
  mode.disabled = false;
}

load().catch(() => {
  selector.replaceChildren(element("option", "Examples unavailable"));
  status.textContent = "Could not load the walkthrough. Reload or open the sample policy above.";
});
