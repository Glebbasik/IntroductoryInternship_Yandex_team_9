"use strict";
const byId = id => document.getElementById(id);
const payload = byId("snapshot").textContent;
const {summary, evaluation, details} = JSON.parse(payload);
const decisions = summary.decisions_after_address_checks;
const count = value => value.toLocaleString("ru-RU");
const fraction = (a, b, digits = 1) => b
  ? (100 * a / b).toLocaleString("ru-RU", {maximumFractionDigits: digits}) + "%"
  : "—";
const answered = Object.values(decisions).reduce((sum, n) => sum + n, 0);
const total = summary.candidate_pairs;
const possible = summary.cards * (summary.cards - 1) / 2;
const labels = new Map(Object.entries({
  same_branch: "Один филиал", duplicate: "Дубль", different_branch: "Разные филиалы",
  different_company: "Разные компании", uncertain: "Неопределённо",
  classification: "Классификация", components: "Группировка", candidate_selection: "Отбор",
  ambiguous: "Спорный эталон", not_selected: "Вне отбора", not_classified: "Нет ответа",
  model_error: "Техническая ошибка", different_components: "Разные группы",
  same_component: "Одна группа", missing_card: "Нет карточки", missing_address: "Нет адреса",
  multiple_addresses: "Несколько адресов", address_conflict: "Конфликт адресов",
  forbidden_pair: "Запрет объединения", same_domain: "Общий домен",
  same_street_house: "Совпали улица и дом", similar_name_city: "Похожие названия в одном городе",
  "2gis": "2ГИС", yandex_maps: "Яндекс Карты", official_website: "Официальные сайты",
  unknown: "Источник не указан",
}));
const label = value => labels.get(value) || value || "—";
const palette = ["#6043ee", "#007e73", "#ee7450", "#a96fd4", "#b94468"];
const colors = new Map([
  ["uncertain", "#ee7450"], ["different_branch", "#6043ee"],
  ["different_company", "#8d82ae"], ["same_branch", "#007e73"],
]);

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text != null) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function action(text, handler, className = "bordered") {
  const button = node("button", text, className);
  button.addEventListener("click", handler);
  return button;
}

function switchButtons(id, callback) {
  const buttons = byId(id).querySelectorAll("button");
  for (const button of buttons) {
    button.addEventListener("click", () => {
      for (const item of buttons) item.setAttribute("aria-pressed", item === button);
      callback(button.dataset);
    });
  }
}

function duration(seconds) {
  if (seconds < 1) return count(Math.round(seconds * 1000)) + " мс";
  const rounded = Math.round(seconds);
  const hours = Math.floor(rounded / 3600);
  const mins = Math.floor(rounded % 3600 / 60);
  return [hours && hours + " ч", (hours || mins) && mins + " мин", rounded % 60 + " с"]
    .filter(Boolean).join(" ");
}

const complete = summary.status === "complete" && answered === total;
byId("status").textContent = complete ? "Прогон завершён" : "Неполный прогон";
byId("status").classList.toggle("partial", !complete);
const mode = summary.mode === "archive" ? "Исходный прогон Ollama" : summary.mode === "live" ? "Ollama" :
  summary.mode === "replay" ? "Повторный показ" : "Сводка прогона";
const seconds = summary.seconds_through_graph_this_run;
byId("meta").textContent = [
  summary.city, mode, summary.model,
  seconds != null && "Время с построением графа — " + duration(seconds)
].filter(Boolean).join("  ·  ");
byId("footer").textContent = details
  ? "Данные текущего прогона · Все ссылки на карточки открываются в новой вкладке"
  : "Источник данных — сводка прогона" + (evaluation ? " и отчёт анализатора" : "");
function downloadSnapshot() {
  const url = URL.createObjectURL(new Blob([payload], {type: "application/json"}));
  const anchor = node("a");
  anchor.download = "dashboard_data.json";
  anchor.href = url;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
byId("download").addEventListener("click", downloadSnapshot);
byId("download-end").addEventListener("click", downloadSnapshot);

function kpi(title, value, caption, path) {
  const box = node("div", null, "kpi");
  const heading = node("div", title, "kpi-label");
  const icon = node("span", null, "icon");
  // Only fixed path constants from this file are used as icons.
  icon.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
  heading.append(icon);
  box.append(heading, node("strong", count(value)), node("small", caption));
  byId("kpis").append(box);
}

kpi("Карточки", summary.cards, "Источников · " + Object.keys(summary.sources).length,
    "M3 6h18v14H3z M6 3h12 M7 10h10 M7 15h5");
kpi("Пары-кандидаты", total, possible ? fraction(total, possible, 2) + " от всех пар" : "Нет возможных пар",
    "M9 15l6-6 M10 6l2-2a5 5 0 0 1 7 7l-3 3 M14 18l-2 2a5 5 0 0 1-7-7l3-3");
kpi("Группы филиалов", summary.components, "Одиночных · " + count(summary.singletons),
    "M9 3h6v5H9z M3 16h6v5H3z M15 16h6v5h-6z M12 8v4 M6 16v-4h12v4");
kpi("На проверку", summary.graph_review_pairs, "Пары, отмеченные графом",
    "M8 4H5v17h14V4h-3 M9 2h6v5H9z M12 10v4 M12 17v.1");

function drawBars(showShare) {
  const caption = answered === total ? "После проверки адресов" : "Только полученные ответы";
  byId("decision-caption").textContent = caption + " · " + count(answered) + " из " + count(total);
  const bars = byId("bars");
  bars.replaceChildren();
  const keys = [...colors.keys()].sort((a,b) => (decisions[b] || 0) - (decisions[a] || 0));
  for (const key of keys) {
    const value = decisions[key] || 0;
    const bar = details && value ? action("", () => openPairs(key), "bar") : node("div", null, "bar");
    const track = node("div", null, "track");
    const fill = node("div", null, "fill");
    fill.style.width = (answered ? value * 100 / answered : 0) + "%";
    fill.style.background = colors.get(key);
    track.append(fill);
    bar.title = `${key} · ${count(value)} из ${count(answered)} (${fraction(value, answered)})`;
    bar.append(node("span", label(key)), track, node("b", showShare ? fraction(value, answered) : count(value)));
    bars.append(bar);
  }
}
switchButtons("unit", data => drawBars(data.unit === "share"));
drawBars(false);

const sources = Object.entries(summary.sources).sort((a,b) => b[1] - a[1]);
const sourceColors = new Map(sources.map(([key], i) => [key, palette[i % palette.length]]));
function drawSources() {
  const stops = [];
  let position = 0;
  function focusSource(key) {
    const value = key ? summary.sources[key] : summary.cards;
    byId("ring-value").textContent = count(value);
    byId("ring-caption").textContent = key ? label(key) : "Всего карточек";
    for (const button of byId("legend").children) {
      button.setAttribute("aria-pressed", button.dataset.key === key);
    }
  }
  sources.forEach(([key, value]) => {
    const color = sourceColors.get(key);
    const end = position + (summary.cards ? 100 * value / summary.cards : 0);
    stops.push(`${color} ${position}% ${end}%`);
    position = end;
    const row = action("", () => focusSource(row.getAttribute("aria-pressed") === "true" ? null : key), "legend-row");
    row.dataset.key = key;
    const marker = node("i");
    marker.style.background = color;
    row.append(marker, node("span", label(key)), node("b", count(value)), node("small", fraction(value, summary.cards)));
    byId("legend").append(row);
  });
  byId("ring").style.background = summary.cards ? `conic-gradient(${stops.join(",")})` : "#e8edf5";
  focusSource(null);
}
drawSources();

const metricTitles = {
  duplicate_candidate_recall: "Полнота отбора дублей",
  classification_accuracy: "Точность классификации",
  uncertain_answers: "Неопределённые ответы",
  false_merges: "Ложные объединения",
  missed_duplicates: "Пропущенные дубли",
};
function drawMetrics(clean) {
  const report = clean ? evaluation.without_prompt_controls : evaluation;
  const pairs = report.counts.gold_pairs;
  const caption = ["Пар в оценке · " + count(pairs)];
  if (clean) caption.push("Исключено пар настройки · " + report.excluded_gold_pairs);
  else if (summary.gold_total != null) caption.push("Всего размечено · " + count(summary.gold_total));
  if (evaluation.annotation_note) caption.push(evaluation.annotation_note);
  byId("metric-caption").textContent = caption.join("    /    ");
  const root = byId("metrics");
  root.replaceChildren();
  for (const [key, title] of Object.entries(metricTitles)) {
    const item = report.metrics[key];
    if (!item) continue;
    const box = node("div", null, "metric");
    const n = item.numerator;
    const d = item.denominator;
    box.append(node("span", title), node("b", fraction(n,d)),
      node("small", d ? `${count(n)} из ${count(d)}` : "Нет данных"));
    root.append(box);
  }
  const note = byId("metric-note");
  note.textContent = "Точность рассчитана по однозначно размеченным парам с ответом. " +
    "Для ложных объединений и пропущенных дублей проверяются итоговые группы.";
  if (!clean && summary.gold_by_label) {
    const coverage = Object.entries(summary.gold_by_label)
      .map(([key, number]) => label(key) + " · " + count(number));
    note.append(node("p", "Состав эталона — " + coverage.join("    /    ")));
  }
}
if (evaluation) {
  if (evaluation.annotation_note) {
    byId("scope").querySelector('[data-scope="all"]').textContent = "Все пары";
  }
  byId("scope").hidden = !evaluation.without_prompt_controls?.excluded_gold_pairs;
  switchButtons("scope", data => drawMetrics(data.scope === "clean"));
  drawMetrics(false);
} else {
  byId("scope").hidden = true;
  byId("metric-caption").textContent = "Для этого запуска нет оценки по ручной разметке.";
  byId("metrics").hidden = true;
}

for (const [name, value] of [
  ["Группы из нескольких карточек", summary.components - summary.singletons],
  ["Все возможные пары", possible], ["Без успешного ответа", total - answered],
  ["Технические ошибки", summary.model_errors]
]) {
  const card = node("div");
  card.append(node("small", name), node("b", count(value)));
  byId("graph-stats").append(card);
}

const cards = new Map((details?.cards || []).map(card => [card.id, card]));
const groupFor = new Map();
for (const group of details?.components || []) {
  for (const id of group.card_ids) groupFor.set(id, group.component_id);
}
function shortName(id) {
  if (cards.get(id)?.name) return cards.get(id).name;
  try {
    const url = new URL(id);
    return url.hostname.replace(/^www\./, "") + url.pathname.replace(/\/$/, "");
  } catch {
    return String(id);
  }
}

function cardBox(id, index) {
  const card = cards.get(id);
  const box = node("div", null, "card");
  box.append(node("strong", (index != null ? index + ". " : "") + shortName(id)));
  if (card) {
    box.append(node("p", card.address || "Адрес не указан"));
    if (card.source) box.append(node("small", label(card.source)), node("br"));
  }
  const url = card?.url || String(id);
  if (/^https?:\/\//i.test(url)) {
    const link = node("a", "Открыть карточку");
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.href = url;
    box.append(link);
  }
  return box;
}

function annotate(root, name, value) {
  if (!value) return;
  const line = node("p");
  line.append(node("strong", name + " · "), document.createTextNode(value));
  root.append(line);
}

function pairBoxes(left, right) {
  const boxes = node("div", null, "split");
  boxes.append(cardBox(left), cardBox(right));
  return boxes;
}

function expandable(title, subtitle, badge, fill, warning = false) {
  const entry = node("details");
  const head = node("summary");
  const text = node("div", null, "row-title");
  text.append(node("b", title), node("small", subtitle));
  head.append(text, node("span", badge, warning ? "tag warn" : "tag"));
  const content = node("div", null, "detail");
  entry.append(head, content);
  entry.addEventListener("toggle", () => {
    if (entry.open && !content.hasChildNodes()) fill(content);
  });
  return entry;
}

// Filter the whole dataset, then create DOM nodes only for the visible page.
function explorer(id, intro, rows, filters, render, placeholder) {
  const section = byId(id);
  const toolbar = node("div", null, "toolbar");
  const search = node("input");
  search.type = "search";
  search.placeholder = placeholder;
  search.setAttribute("aria-label", placeholder);
  const select = node("select");
  select.setAttribute("aria-label", "Фильтр записей");
  for (const [key, title] of filters) select.append(new Option(title, key));
  toolbar.append(search, select);
  const list = node("div", null, "list");
  const pagination = node("div", null, "page");
  const info = node("small");
  info.setAttribute("aria-live", "polite");
  const prev = action("← Назад", () => show(offset - limit));
  const next = action("Далее →", () => show(offset + limit));
  pagination.append(info, prev, next);
  section.append(node("p", intro), toolbar, list, pagination);
  const limit = 20;
  let offset = 0;
  let filtered = [];
  function show(start) {
    offset = start;
    const visible = filtered.slice(start, start + limit);
    list.replaceChildren(...visible.map(render));
    if (!visible.length) list.append(node("div", "По этому запросу записей нет", "empty"));
    info.textContent = visible.length
      ? `${start + 1}–${start + visible.length} из ${count(filtered.length)}` : "0 записей";
    prev.disabled = start === 0;
    next.disabled = start + limit >= filtered.length;
  }
  function filter() {
    const query = search.value.trim().toLowerCase();
    filtered = rows.filter(row => (!select.value || row.tags.includes(select.value)) &&
      (!query || row.search.includes(query)));
    show(0);
  }
  search.addEventListener("input", filter);
  select.addEventListener("change", filter);
  filter();
  return key => {
    search.value = "";
    select.value = key;
    filter();
  };
}

function pairTitle(row) {
  return shortName(row.left_id) + " ↔ " + shortName(row.right_id);
}

function pairSearch(row) {
  return [row.left_id, row.right_id, pairTitle(row), cards.get(row.left_id)?.address,
    cards.get(row.right_id)?.address, row.reason, row.model_reason].join(" ").toLowerCase();
}

const pages = new Map([["overview", ["Обзор", "Сопоставление филиалов"]]]);
if (evaluation) {
  pages.set("diagnostics", ["Диагностика", "Проверка по эталону"]);
  const issues = [];
  const choices = [["", "Все категории"]];
  for (const [key, name] of [
    ["errors", "Ошибки"], ["ambiguous", "Спорная разметка"],
    ["unanswered", "Без ответа"], ["uncheckable_components", "Группа неизвестна"]
  ]) {
    const values = evaluation[key] || [];
    if (values.length) choices.push([key, name + " · " + values.length]);
    for (const row of values) issues.push({...row, tags: [key], search: pairSearch(row)});
  }
  explorer("diagnostics",
    "Все записи оценки по исходному эталону. Одна пара может встретиться на нескольких этапах.",
    issues, choices, row => expandable(pairTitle(row),
      label(row.expected) + " → " + label(row.actual), label(row.stage), content => {
        content.append(pairBoxes(row.left_id, row.right_id));
        annotate(content, "Эталон", label(row.expected));
        annotate(content, "Обоснование разметки", row.reason);
        annotate(content, "Исходный ответ модели", row.model_label && label(row.model_label));
        annotate(content, "Объяснение модели", row.model_reason);
        annotate(content, "Результат этапа", label(row.actual));
        annotate(content, "Ошибка", row.model_error);
      }, row.tags.includes("errors")), "Поиск по ссылке или объяснению");
}

function pairKey(row) {
  return JSON.stringify([row.left_id, row.right_id].sort());
}

let setPairFilter;
const linksByGroup = new Map();
if (details) {
  pages.set("pairs", ["Пары", "Пары-кандидаты"]);
  pages.set("groups", ["Группы", "Группы филиалов"]);
  const answers = new Map(details.decisions.map(row => [pairKey(row), row]));
  // Старые снимки содержат только решения и итоговые группы.
  const duplicates = details.graph_links && new Set(details.graph_links.same_branch.map(pairKey));
  const network = details.graph_links && new Set(details.graph_links.different_branch.map(pairKey));
  const reviews = new Map();
  for (const review of details.review) {
    const key = pairKey(review);
    if (!reviews.has(key)) reviews.set(key, []);
    reviews.get(key).push(review);
  }
  const pairRows = details.pairs.map(pair => {
    const key = pairKey(pair);
    const answer = answers.get(key);
    const result = answer?.error ? "model_error" : answer?.label || "not_classified";
    const flags = reviews.get(key) || [];
    const tags = [result];
    if (flags.length) tags.push("review");
    if (flags.some(row => row.origin === "graph")) tags.push("graph");
    const group = groupFor.get(pair.left_id);
    const together = group === groupFor.get(pair.right_id);
    if (network ? network.has(key) : result === "different_branch") tags.push("network");
    if (duplicates ? duplicates.has(key) : together && result === "same_branch") {
      tags.push("duplicate_edge");
      if (!linksByGroup.has(group)) linksByGroup.set(group, []);
      linksByGroup.get(group).push(pair);
    }
    return {...pair, answer, flags, result, tags, together,
      search: pairSearch({...pair, reason: answer?.reason})};
  });
  const filters = [["", "Все кандидаты"], ["duplicate_edge", "Принятые связи дублей"],
    ["network", "Связи одной сети"], ["graph", "На проверку графом"],
    ["review", "Все причины проверки"], ...[...colors.keys(), "model_error", "not_classified"]
      .map(key => [key, label(key)])];
  setPairFilter = explorer("pairs", "Раскройте пару, чтобы сопоставить адреса, решение и итоговую группу.",
    pairRows, filters, row => expandable(pairTitle(row),
      row.together ? "Одна группа" : "Разные группы", label(row.result), content => {
        content.append(pairBoxes(row.left_id, row.right_id));
        annotate(content, "Отбор", row.reasons.map(label).join(", "));
        annotate(content, "Ответ до проверки", row.answer?.model_answer?.label);
        annotate(content, "Решение", label(row.result));
        if (row.tags.includes("network")) {
          annotate(content, "Связь сети", "Разные филиалы одной сети. Объединение запрещено.");
        }
        annotate(content, "Объяснение", row.answer?.error || row.answer?.reason);
        for (const flag of row.flags) {
          const source = {graph: "Граф", matcher_review: "Проверка пары", gold_uncertain: "Эталон"};
          annotate(content, source[flag.origin], flag.reason.split(" | ").map(label).join(", "));
          if (flag.blocked_by) {
            annotate(content, "Запрет", pairTitle(flag.blocked_by) + " · " + label(flag.blocked_by.label));
          }
        }
      }, ["uncertain", "model_error", "not_classified"].includes(row.result)),
    "Поиск по названию, адресу, ссылке или объяснению");

  const groups = details.components.map(group => ({
    ...group, tags: [group.card_ids.length > 1 ? "multi" : "solo"],
    search: group.card_ids.map(id => [shortName(id), id, cards.get(id).address,
      label(cards.get(id).source)].join(" ")).join(" ").toLowerCase()
  })).sort((a,b) => b.card_ids.length - a.card_ids.length);
  const graph = buildOverviewGraph(groups);
  byId("kpis").after(graph);
  const showGraph = action("Общий граф", () => {
    navigate("overview");
    graph.scrollIntoView({block: "start"});
  });
  byId("groups").append(showGraph);
  explorer("groups", "В каждой группе собраны карточки одного предполагаемого филиала.",
    groups, [["", "Все группы"], ["multi", "Несколько карточек"], ["solo", "Одиночные"]],
    group => expandable(shortName(group.card_ids[0]),
      cards.get(group.card_ids[0]).address || "Адрес не указан",
      "Карточек · " + group.card_ids.length, content => fillGroup(content, group)), "Поиск по названию, адресу, ссылке или источнику");
}

function fillGroup(content, group) {
  const ids = group.card_ids;
  const links = linksByGroup.get(group.component_id) || [];
  if (links.length && ids.length <= 24) content.append(drawNetwork(ids, links));
  const grid = node("div", null, "split");
  ids.forEach((id, i) => grid.append(cardBox(id, i + 1)));
  content.append(grid);
  if (links.length) {
    const indices = new Map(ids.map((id,i) => [id, i + 1]));
    annotate(content, "Связи внутри группы",
      links.map(link => indices.get(link.left_id) + " ↔ " + indices.get(link.right_id)).join(", "));
  }
}

function drawNetwork(ids, links, compact = false) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const size = ids.length;
  const height = size <= 2 ? 85 : 330;
  const viewBox = size === 1 ? "10 6 44 32" : "0 0 64 44";
  svg.setAttribute("viewBox", compact ? viewBox : "0 0 440 " + height);
  svg.setAttribute("class", "network");
  svg.setAttribute("aria-hidden", "true");
  function shape(name, attributes) {
    const element = document.createElementNS(svg.namespaceURI, name);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    svg.append(element);
    return element;
  }
  const cx = compact ? 32 : 220;
  const cy = compact ? 22 : height / 2;
  const radius = compact ? 16 : 130;
  const points = new Map(ids.map((id,i) => {
    const theta = i * 2 * Math.PI / size - (size === 2 ? 0 : Math.PI / 2);
    const distance = size === 1 ? 0 : radius;
    return [id, [cx + distance * Math.cos(theta), cy + distance * Math.sin(theta)]];
  }));
  for (const link of links) {
    const [x1,y1] = points.get(link.left_id);
    const [x2,y2] = points.get(link.right_id);
    shape("line", {x1, y1, x2, y2, stroke: "currentColor", "stroke-width": compact ? 2.2 : 3});
  }
  ids.forEach((id,i) => {
    const [x,y] = points.get(id);
    const fill = sourceColors.get(cards.get(id).source || "unknown");
    const r = compact ? Math.min(5.5, 40 / size) : 16;
    shape("circle", {cx: x, cy: y, r, fill});
    if (!compact) {
      shape("text", {x, y: y + 5, fill: "white", "text-anchor": "middle"}).textContent = i + 1;
    }
  });
  return svg;
}

function buildOverviewGraph(groups) {
  const panel = node("article", null, "overview-graph");
  panel.id = "branch-graph";
  const head = node("div", null, "panel-head");
  const title = node("h2", "Общий граф филиалов");
  const tools = node("div", null, "graph-tools");
  const search = node("input");
  search.type = "search";
  search.placeholder = "Название, адрес или ссылка";
  search.setAttribute("aria-label", "Поиск по графу");
  const select = node("select");
  select.setAttribute("aria-label", "Группы на графе");
  select.append(new Option("Все группы", ""), new Option("Со связями", "multi"),
    new Option("Одиночные", "solo"));
  const legend = node("div", null, "graph-legend");
  for (const [key, color] of sourceColors) {
    const item = node("span", label(key));
    item.style.setProperty("--source", color);
    legend.append(item);
  }
  const stats = node("small");
  stats.setAttribute("aria-live", "polite");
  const field = node("div", null, "graph-field");
  const connected = node("div", null, "graph-connected");
  const singles = node("div", null, "graph-singletons");
  const linkedTitle = node("small", null, "graph-caption");
  const soloTitle = node("small", null, "graph-caption");
  const empty = node("div", "Группы не найдены", "empty");
  field.append(linkedTitle, connected, soloTitle, singles, empty);
  const info = node("div", null, "graph-info");
  const detail = node("div", null, "graph-detail");
  detail.hidden = true;
  let selected;
  function closeGroup() {
    if (selected) selected.setAttribute("aria-expanded", "false");
    selected = null;
    detail.hidden = true;
    detail.replaceChildren();
  }
  const cells = groups.map(group => {
    const ids = group.card_ids;
    const links = linksByGroup.get(group.component_id) || [];
    const description = shortName(ids[0]) + " · " + (cards.get(ids[0]).address || "Адрес не указан");
    const button = action("", () => {
      if (selected === button) {
        closeGroup();
        return;
      }
      closeGroup();
      selected = button;
      button.setAttribute("aria-expanded", "true");
      const header = node("div", null, "panel-head");
      const close = action("Закрыть", () => {
        closeGroup();
        button.focus();
      });
      header.append(node("h2", description), close);
      detail.append(header);
      fillGroup(detail, group);
      detail.hidden = false;
      close.focus({preventScroll: true});
      detail.scrollIntoView({block: "nearest"});
    }, "graph-cell");
    button.title = description;
    button.setAttribute("aria-label", description + " · Карточек " + ids.length);
    button.setAttribute("aria-expanded", "false");
    button.append(drawNetwork(ids, links, true));
    (ids.length > 1 ? connected : singles).append(button);
    return {group, button, links};
  });

  function filter() {
    closeGroup();
    const query = search.value.trim().toLowerCase();
    let nodes = 0, edges = 0, visible = 0, singletons = 0;
    for (const {group, button, links} of cells) {
      button.hidden = (select.value && !group.tags.includes(select.value)) || !group.search.includes(query);
      if (button.hidden) continue;
      nodes += group.card_ids.length;
      edges += links.length;
      visible++;
      if (group.card_ids.length === 1) singletons++;
    }
    stats.textContent = "Карточек " + count(nodes) + " · Связей " + count(edges) + " · Групп " + count(visible);
    linkedTitle.textContent = "Группы со связями · " + count(visible - singletons);
    soloTitle.textContent = "Одиночные карточки · " + count(singletons);
    linkedTitle.hidden = visible === singletons;
    soloTitle.hidden = singletons === 0;
    empty.hidden = visible > 0;
    field.scrollTop = 0;
  }
  search.addEventListener("input", filter);
  select.addEventListener("change", filter);
  filter();

  let scale = 1;
  const zoom = node("div", null, "graph-zoom");
  const minus = action("−", () => resize(scale - 0.5));
  const plus = action("+", () => resize(scale + 0.5));
  const reset = action("100%", () => resize(1));
  minus.setAttribute("aria-label", "Уменьшить граф");
  plus.setAttribute("aria-label", "Увеличить граф");
  reset.setAttribute("aria-label", "Исходный масштаб");
  function resize(value) {
    scale = value;
    field.style.setProperty("--scale", scale);
    reset.textContent = scale * 100 + "%";
    minus.disabled = scale === 1;
    plus.disabled = scale === 2.5;
    if (selected) selected.scrollIntoView({block: "nearest"});
  }
  resize(1);
  zoom.append(minus, reset, plus);
  tools.append(search, select, zoom);
  head.append(title, stats);
  info.append(legend, node("small", "Точка — карточка, линия — подтверждённая связь. Нажмите на группу, чтобы увидеть адреса и ссылки."));
  panel.append(head, tools, field, info, detail);
  return panel;
}

function navigate(id) {
  if (!pages.has(id)) id = "overview";
  byId("title").textContent = pages.get(id)[1];
  byId("report-heading").classList.toggle("compact", id !== "overview");
  byId("jump").hidden = id !== "overview";
  for (const key of pages.keys()) byId(key).hidden = key !== id;
  for (const button of byId("nav").children) {
    if (button.dataset.page === id) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  window.scrollTo({top: 0, behavior: "instant"});
}
function openPairs(key) {
  setPairFilter(key);
  navigate("pairs");
}
for (const [id, [title]] of pages) {
  const button = action(title, () => navigate(id), "");
  button.dataset.page = id;
  byId("nav").append(button);
}
navigate("overview");

// Start the chart animation when it becomes visible. The content is readable
// throughout, including in browsers without IntersectionObserver.
if ("IntersectionObserver" in window) {
  const observer = new IntersectionObserver(entries => {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.classList.add("in-view");
      observer.unobserve(entry.target);
    }
  }, {threshold: 0.12});
  for (const panel of document.querySelectorAll("#overview article, .report-end")) {
    observer.observe(panel);
  }
}
