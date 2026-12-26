"use strict";

// A candidate group contains every card reachable through compared pairs.
// The branch partition in details.components uses only accepted matches.
function candidateGroups(pairs) {
  const adjacent = new Map([...cards.keys()].map(id => [id, []]));
  for (const pair of pairs) {
    adjacent.get(pair.left_id).push(pair);
    adjacent.get(pair.right_id).push(pair);
  }
  const seen = new Set();
  const groups = [];
  for (const start of adjacent.keys()) {
    if (seen.has(start)) continue;
    const ids = [start];
    const edges = new Set();
    seen.add(start);
    for (const id of ids) {
      for (const pair of adjacent.get(id)) {
        edges.add(pair);
        const other = pair.left_id === id ? pair.right_id : pair.left_id;
        if (!seen.has(other)) {
          ids.push(other);
          seen.add(other);
        }
      }
    }
    const names = new Map();
    for (const id of ids) {
      const name = shortName(id).split(/[,|]/)[0].trim();
      const key = name.toLowerCase();
      const current = names.get(key) || {name, count: 0};
      current.count++;
      names.set(key, current);
    }
    const common = [...names.values()].sort((a,b) => b.count - a.count)[0].name;
    const title = ids.length > 60 ? "Группа кандидатов" : common;
    groups.push({ids, edges: [...edges], title});
  }
  return groups.sort((a,b) => b.ids.length - a.ids.length || a.title.localeCompare(b.title, "ru"));
}

const relationLabels = {
  same_branch: "Одна точка", different_branch: "Одна сеть", uncertain: "Неясно",
  different_company: "Разные компании", conflict: "Конфликт",
  model_error: "Ошибка модели", not_classified: "Без ответа"
};
const graphSources = {
  "2gis": ["2ГИС", "#3e60e6"], official_website: ["Сайт", "#08aa90"],
  yandex_maps: ["Яндекс Карты", "#ed8b32"], unknown: ["Другой источник", "#8d82ae"]
};

function graphSource(id) {
  return graphSources[cards.get(id).source] || graphSources.unknown;
}

function relationLegend(pairs) {
  const legend = node("div", null, "relation-legend");
  for (const [key, [name, color]] of Object.entries(graphSources)) {
    if (!details.cards.some(card => (card.source || "unknown") === key)) continue;
    const item = node("span", name, "source-dot");
    item.style.setProperty("--dot", color);
    legend.append(item);
  }
  const kinds = new Set(pairs.map(pair => pair.relation));
  for (const [kind, title] of Object.entries(relationLabels)) {
    if (kinds.has(kind)) legend.append(node("span", title, "relation-key " + kind));
  }
  return legend;
}

// The overview uses the seven examples from the demonstration, when present.
// A site identifies a starting card, never a claim that all candidates are one company.
function overviewExamples(groups) {
  const examples = [
    ["afitness.ru", "A-Fitness"], ["sever-crossbox.ru", "Север"],
    ["ddxfitness.ru", "DDX Fitness"], ["parusclub.ru", "Парус"],
    ["starfitclub.ru", "Star-Fitness"], ["worldclass.ru", "World Class"],
    ["gwfitness.ru", "GW Fitness"]
  ];
  const result = [];
  const used = new Set();
  for (const [domain, name] of examples) {
    const site = details.cards.find(card => card.source === "official_website" &&
      card.url?.split("/")[2]?.replace(/^www\./, "") === domain);
    if (!site) continue;
    const group = groups.find(item => item.ids.includes(site.id));
    if (!group || !group.edges.length) continue;
    used.add(group);
    let {ids, edges} = group;
    let title = name;
    if (ids.length > 40) {
      const key = name.toLowerCase();
      ids = ids.filter(id => id === site.id || shortName(id).toLowerCase().includes(key));
      const visible = new Set(ids);
      edges = edges.filter(pair => visible.has(pair.left_id) && visible.has(pair.right_id));
      if (!edges.length) continue;
    }
    if (name === "DDX Fitness" && ids.some(id => shortName(id).includes("Фитнес Плаза"))) {
      title += " / Фитнес Плаза";
    }
    result.push({title, ids, edges, group, query: ids.length < group.ids.length ? name : ""});
  }
  for (const group of groups) {
    if (result.length >= 7) break;
    if (used.has(group) || !group.edges.length || group.ids.length > 40) continue;
    result.push({...group, group});
  }
  return result;
}

function cardCount(n) {
  const form = new Intl.PluralRules("ru").select(n);
  return count(n) + " " + ({one: "карточка", few: "карточки", many: "карточек"})[form];
}

function keyRelations(edges) {
  return edges.filter(pair => pair.relation === "same_branch" || pair.relation === "conflict");
}

function networkRelations(edges) {
  return edges.filter(pair => ["same_branch", "different_branch", "conflict"].includes(pair.relation));
}

function graphLayout(ids, preview) {
  const size = ids.length;
  const wide = preview && size <= 60 ? 260 : Math.max(620, Math.ceil(size / 18) * 64);
  const tall = preview && size <= 60 ? 156 : wide * 0.78;
  const sites = ids.filter(id => cards.get(id).source === "official_website");
  const ordered = [...ids].sort((a,b) => {
    // Keep cards of the same physical location side by side in dense graphs.
    if (size > 12) return groupFor.get(a).localeCompare(groupFor.get(b));
    const source = String(cards.get(a).source).localeCompare(String(cards.get(b).source));
    return source || shortName(a).localeCompare(shortName(b), "ru");
  });
  const points = new Map();
  const center = size >= 12 && size <= 60 && sites.length === 1 ? sites[0] : null;
  if (center) points.set(center, [wide / 2, tall / 2]);
  const ring = ordered.filter(id => id !== center);
  const gap = preview ? 21 : 35;
  const columns = Math.ceil(Math.sqrt(size * wide / tall));
  ring.forEach((id, i) => {
    if (size > 60) {
      const x = (i % columns + 0.5) * wide / columns;
      const y = (Math.floor(i / columns) + 0.5) * tall / Math.ceil(size / columns);
      points.set(id, [x, y]);
      return;
    }
    const angle = 2 * Math.PI * i / ring.length - (size === 2 ? 0 : Math.PI / 2);
    const distance = size === 1 ? 0 : (size === 2 ? 0.58 : 1);
    const spread = preview && size <= 6 ? 0.82 : 1;
    const x = wide / 2 + distance * spread * (wide / 2 - gap) * Math.cos(angle);
    const y = tall / 2 + distance * (tall / 2 - gap) * Math.sin(angle);
    points.set(id, [x, y]);
  });
  return {points, wide, tall};
}

function relationSvg(group, preview, show) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const {points, wide, tall} = graphLayout(group.ids, preview);
  svg.setAttribute("viewBox", "0 0 " + wide + " " + tall);
  svg.setAttribute("class", group.edges.length > 60 ? "relations-svg dense" : "relations-svg");
  svg.setAttribute("aria-label", group.title);
  function element(tag, attrs) {
    const part = document.createElementNS(ns, tag);
    for (const [key, val] of Object.entries(attrs)) part.setAttribute(key, val);
    return part;
  }
  function interactive(part, title, item) {
    const tooltip = element("title", {});
    tooltip.textContent = title;
    part.append(tooltip);
    part.setAttribute("aria-label", title);
    part.setAttribute("role", "button");
    part.setAttribute("tabindex", "0");
    const choose = () => show(item, part);
    part.addEventListener("click", choose);
    part.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        choose();
      }
    });
    svg.append(part);
  }

  const rank = ["not_classified", "model_error", "uncertain", "different_company",
    "different_branch", "same_branch", "conflict"];
  const ordered = [...group.edges].sort((a,b) => rank.indexOf(a.relation) - rank.indexOf(b.relation));
  const incident = new Map(group.ids.map(id => [id, []]));
  for (const pair of ordered) {
    const [x1,y1] = points.get(pair.left_id);
    const [x2,y2] = points.get(pair.right_id);
    const line = element("line", {x1, y1, x2, y2, class: "relation-line " + pair.relation});
    incident.get(pair.left_id).push(line);
    incident.get(pair.right_id).push(line);
    interactive(line, pairTitle(pair) + " · " + relationLabels[pair.relation], pair);
  }
  const radius = group.ids.length > 60 ? 10 : preview ? (group.ids.length > 14 ? 6 : 11) : 15;
  for (const [id, [cx,cy]] of points) {
    const card = cards.get(id);
    const [source, fill] = graphSource(id);
    const r = card.source === "official_website" ? radius * 1.36 : radius;
    const circle = element("circle", {cx, cy, r, fill, class: "relation-node"});
    const highlight = enabled => {
      svg.classList.toggle("highlighting", enabled);
      for (const line of incident.get(id)) line.classList.toggle("incident", enabled);
    };
    circle.addEventListener("pointerenter", () => highlight(true));
    circle.addEventListener("pointerleave", () => highlight(false));
    interactive(circle, shortName(id) + " · " + (card.address || "Без адреса") + " · " + source, id);
  }
  return svg;
}

function relationDetails(focusCard) {
  const detail = node("div", null, "relation-detail");
  detail.hidden = true;
  let active;
  function close() {
    active?.classList.remove("selected");
    active = null;
    detail.hidden = true;
    detail.replaceChildren();
  }
  function show(item, part) {
    close();
    active = part;
    active.classList.add("selected");
    const head = node("div", null, "panel-head");
    const title = typeof item === "string" ? graphSource(item)[0] : relationLabels[item.relation];
    const dismiss = action("Закрыть", () => {
      close();
      part.focus();
    });
    head.append(node("h2", title), dismiss);
    detail.append(head);
    if (typeof item === "string") {
      detail.append(cardBox(item));
      detail.append(action("Все связи карточки ↗", () => focusCard(item)));
    } else {
      fillPair(detail, item);
    }
    detail.hidden = false;
    detail.scrollIntoView({block: "nearest"});
  }
  return {detail, show, close};
}

function compactNetwork(group) {
  const selected = keyRelations(group.edges);
  const owners = new Map(group.ids.map(id => [id, new Set([id])]));
  function join(edge) {
    const left = owners.get(edge.left_id);
    const right = owners.get(edge.right_id);
    if (left === right) return false;
    for (const id of right) {
      left.add(id);
      owners.set(id, left);
    }
    return true;
  }
  for (const edge of selected) join(edge);
  const candidates = group.edges.filter(edge => edge.relation === "different_branch");
  const indices = new Map(group.ids.map((id,i) => [id,i]));
  const distance = edge => Math.abs(indices.get(edge.left_id) - indices.get(edge.right_id));
  candidates.sort((a,b) => Math.abs(distance(a) - 5) - Math.abs(distance(b) - 5));
  for (const edge of candidates) if (join(edge)) selected.push(edge);
  return selected;
}

function candidateNames(group) {
  const names = new Map();
  for (const id of group.ids) {
    const card = cards.get(id);
    const name = shortName(id).split(/[,|]/)[0].trim()
      .replace(/\.\s*ru$/i, "").replace(/\s+(?:на|в)\s+.+$/i, "");
    const key = name.toLowerCase();
    if (!names.has(key)) names.set(key, {name, ids: []});
    names.get(key).ids.push(id);
  }
  return [...names.values()].sort((a,b) => b.ids.length - a.ids.length || a.name.localeCompare(b.name,"ru"));
}

function candidateDirectory(group, open, compact) {
  const container = node("div", null, compact ? "candidate-directory compact-directory" : "candidate-directory");
  const names = candidateNames(group);
  const heading = node("h2", "Группа кандидатов");
  const stats = node("small", cardCount(group.ids.length) + " · " + count(group.edges.length) + " пар");
  const note = node("p", "В одну группу попали разные компании через цепочки сравнений по названию или адресу.");
  const list = node("div", null, "candidate-names");
  for (const entry of compact ? names.slice(0, 4) : names) {
    const button = action("", () => open(entry), "candidate-name");
    button.append(node("span", entry.name), node("b", count(entry.ids.length)));
    list.append(button);
  }
  container.append(heading, stats);
  if (!compact) container.append(note);
  container.append(list);
  if (compact) container.append(action("Все названия ↗", () => open(), "graph-link"));
  return container;
}

function graphExample(example, show, open) {
  const figure = node("div", null, "relation-example");
  const link = action(example.title, open, "graph-name");
  let edges = example.edges;
  if (edges.length > 150) edges = compactNetwork(example);
  else if (edges.length > 60) edges = networkRelations(edges);
  const countLabel = node("small", cardCount(example.ids.length));
  if (edges.length !== example.edges.length) {
    countLabel.textContent += " · " + count(edges.length) + " из " + count(example.edges.length) + " связей";
  }
  figure.append(relationSvg({...example, edges}, true, show), link, countLabel);
  return figure;
}

function buildOverviewGraph(pairs) {
  const groups = candidateGroups(pairs);
  const examples = overviewExamples(groups);
  const panel = node("article", null, "overview-graph");
  panel.id = "branch-graph";
  const head = node("div", null, "panel-head");
  const full = buildFullGraph(groups, pairs);
  head.append(node("h2", "Граф связей"),
    action("Открыть весь граф ↗", () => full(), "graph-link"));
  const caption = node("p", "Группы кандидатов. Нажмите на узел или связь. Для плотных групп откройте название и выберите «Все связи».");
  const preview = node("div", null, "relation-preview graph-paper");
  const inspector = relationDetails(id => full(null, id));
  for (const example of examples) {
    preview.append(graphExample(example, inspector.show, () => full(example.group, null, example.query)));
  }
  if (!examples.length) preview.append(node("div", "Нет пар-кандидатов", "empty"));
  panel.append(head, caption, preview, relationLegend(pairs), inspector.detail);
  return panel;
}

function buildFullGraph(groups, pairs) {
  pages.set("relations", ["Граф", "Граф связей"]);
  const panel = node("article", null, "full-graph");
  const connected = groups.filter(group => group.edges.length).length;
  const title = node("h2", cardCount(cards.size) + " · " + count(pairs.length) + " пар");
  const head = node("div", null, "panel-head");
  head.append(title, action("К обзору", () => {
    navigate("overview");
    byId("branch-graph").scrollIntoView({block: "start"});
  }, "graph-link"));
  const caption = node("p", count(connected) + " групп кандидатов · " +
    count(groups.length - connected) + " карточек без пар. Выберите группу или найдите карточку.");
  const toolbar = node("div", null, "toolbar relation-tools");
  const query = node("input");
  query.type = "search";
  query.placeholder = "Название, адрес или ссылка";
  query.setAttribute("aria-label", "Поиск по графу");
  const select = node("select");
  select.setAttribute("aria-label", "Группа кандидатов");
  const kinds = node("select");
  kinds.setAttribute("aria-label", "Тип связи");
  const field = node("div", null, "relation-field graph-paper");
  const info = node("small", null, "relation-counts");
  info.setAttribute("aria-live", "polite");
  const inspector = relationDetails(id => openGraph(null, id));
  const zoom = node("div", null, "graph-zoom");
  const minus = action("−", () => resize(scale - 0.5));
  const plus = action("+", () => resize(scale + 0.5));
  const reset = action("100%", () => resize(1));
  minus.setAttribute("aria-label", "Уменьшить граф");
  plus.setAttribute("aria-label", "Увеличить граф");
  reset.setAttribute("aria-label", "Исходный масштаб");
  let scale = 1;
  function resize(value) {
    scale = value;
    field.style.setProperty("--scale", value);
    reset.textContent = value * 100 + "%";
    minus.disabled = value === 1;
    plus.disabled = value === 3;
  }
  zoom.append(minus, reset, plus);
  toolbar.append(query, select, kinds, zoom);
  panel.append(head, caption, toolbar, info, field, relationLegend(pairs), inspector.detail);
  byId("relations").append(panel);

  const search = new Map(details.cards.map(card => [card.id,
    [shortName(card.id), card.address, card.url, label(card.source)].join(" ").toLowerCase()]));
  let matches = new Set();
  let gallery;
  function showAll() {
    if (!gallery) {
      gallery = node("div", null, "relation-preview graph-gallery");
      for (const group of groups.filter(item => item.edges.length)) {
        if (group.ids.length > 60) {
          gallery.append(candidateDirectory(group, entry => openGraph(group, null, entry?.name), true));
        } else {
          gallery.append(graphExample(group, inspector.show, () => openGraph(group)));
        }
      }
      const isolated = groups.filter(group => !group.edges.length);
      if (isolated.length) {
        const list = node("div", null, "isolated-cards");
        for (const group of isolated) {
          const id = group.ids[0];
          const button = action("", () => inspector.show(id, button), "isolated-card");
          button.style.setProperty("--dot", graphSource(id)[1]);
          button.title = shortName(id) + " · " + (cards.get(id).address || "Без адреса");
          button.setAttribute("aria-label", button.title);
          list.append(button);
        }
        gallery.append(node("h2", "Карточки без пар · " + count(isolated.length)), list);
      }
    }
    info.textContent = "Выберите название клуба или группы, чтобы рассмотреть связи.";
    field.replaceChildren(gallery);
  }
  function render() {
    inspector.close();
    resize(1);
    field.scrollTop = 0;
    field.scrollLeft = 0;
    if (select.value === "all") {
      showAll();
      return;
    }
    const group = groups[select.value];
    if (!group) {
      field.replaceChildren(node("div", "Карточки не найдены", "empty"));
      info.textContent = "";
      return;
    }
    if (group.ids.length > 60 && !query.value.trim() && kinds.value === "directory") {
      info.textContent = "Выберите название, чтобы открыть фрагмент графа.";
      field.replaceChildren(candidateDirectory(group, entry => openGraph(group, null, entry.name), false));
      return;
    }
    let ids = group.ids;
    let edges = group.edges;
    if (query.value.trim()) {
      const found = ids.filter(id => matches.has(id));
      if (found.length === 1) {
        edges = edges.filter(edge => edge.left_id === found[0] || edge.right_id === found[0]);
        const neighbors = new Set([found[0], ...edges.flatMap(edge => [edge.left_id, edge.right_id])]);
        ids = ids.filter(id => neighbors.has(id));
      } else {
        ids = found;
        edges = edges.filter(edge => matches.has(edge.left_id) && matches.has(edge.right_id));
      }
    }
    const totalEdges = edges.length;
    if (kinds.value === "compact") edges = compactNetwork({...group, ids, edges});
    else if (kinds.value === "network") edges = networkRelations(edges);
    else if (kinds.value === "key") edges = keyRelations(edges);
    else if (kinds.value) edges = edges.filter(edge => edge.relation === kinds.value);
    info.textContent = "На схеме · " + cardCount(ids.length) + " · связей " + count(edges.length) +
      (totalEdges !== edges.length ? " из " + count(totalEdges) : "");
    field.replaceChildren(relationSvg({...group, ids, edges}, false, inspector.show));
  }
  function choose() {
    const group = groups[select.value];
    kinds.replaceChildren(new Option("Все связи", ""));
    if (group) {
      const types = new Set(group.edges.map(pair => pair.relation));
      for (const [key, title] of Object.entries(relationLabels)) {
        if (types.has(key)) kinds.append(new Option(title, key));
      }
      if (group.edges.length > 60 && types.has("different_branch")) {
        kinds.append(new Option("Сеть и конфликты", "network"));
      }
      if (group.edges.length > 60 && types.has("same_branch")) {
        kinds.append(new Option("Совпадения и конфликты", "key"));
        if (!query.value.trim() || group.ids.filter(id => matches.has(id)).length > 1) {
          kinds.value = group.ids.length <= 60 && types.has("different_branch") ? "network" : "key";
          if (group.ids.length <= 60 && group.edges.length > 150 && types.has("different_branch")) {
            kinds.append(new Option("Краткая схема", "compact"));
            kinds.value = "compact";
          }
        }
      }
    }
    if (group?.ids.length > 60 && !query.value.trim()) {
      kinds.prepend(new Option("По названиям", "directory"));
      kinds.value = "directory";
    }
    kinds.disabled = kinds.options.length === 1;
    render();
  }
  function filter(target) {
    const text = query.value.trim().toLowerCase();
    matches = new Set([...search].filter(([,value]) => value.includes(text)).map(([id]) => id));
    select.replaceChildren();
    if (!text) select.append(new Option("Все группы", "all"));
    groups.forEach((group, index) => {
      if (group.ids.some(id => matches.has(id))) {
        select.append(new Option(group.title + " · " + count(group.ids.length), index));
      }
    });
    if (target) {
      select.value = groups.indexOf(target);
      const exact = text && candidateNames(target).find(entry => entry.name.toLowerCase() === text);
      if (exact) matches = new Set(exact.ids);
    }
    select.disabled = !select.options.length;
    choose();
  }
  query.addEventListener("input", () => filter());
  select.addEventListener("change", choose);
  kinds.addEventListener("change", render);
  filter();
  function openGraph(group, id, text) {
    query.value = id || text || "";
    filter(id ? groups.find(item => item.ids.includes(id)) : group);
    navigate("relations");
    panel.scrollIntoView({block: "start"});
  }
  return openGraph;
}
