const $ = (id) => document.getElementById(id);
const sample = JSON.parse($("sample").textContent);
const SEVERITY = { critical: "Критично", major: "Существенно", minor: "Незначительно" };
const PRESETS = [
  ["Точная", "Клиент задаёт месячный лимит сдачи от 500 до 30 000 ₸"],
  ["Другое число", "Клиент задаёт месячный лимит сдачи от 500 до 90 000 ₸"],
  ["Пропало «не»", "Отменённая оплата меняет накопленную сумму"],
  ["Опечатка", "Закрытие копилки доступно только после достиженя цели"],
  ["Выдумка", "Система шифрует данные алгоритмом AES-256"],
];
let text = sample.text, findings = [], worker, calls = new Map(), nextId = 1;

function ask(fn, ...args) {
  if (!worker) {
    worker = new Worker("worker.js", { type: "module" });
    worker.onmessage = ({ data }) => {
      if (data.stage) return void calls.forEach((c) => c.progress(data.stage));
      const call = calls.get(data.id);
      calls.delete(data.id);
      data.error ? call.reject(new Error(data.error)) : call.resolve(data.result);
    };
    worker.onerror = () => {
      calls.forEach((c) => c.reject(new Error("не удалось загрузить Python")));
      calls.clear();
      worker = undefined;
    };
  }
  return (progress) => new Promise((resolve, reject) => {
    calls.set(nextId, { resolve, reject, progress });
    worker.postMessage({ id: nextId++, fn, args });
  });
}

const el = (tag, content, cls) => Object.assign(document.createElement(tag), { textContent: content, className: cls || "" });

function count(n, one, few, many) {
  const a = n % 10, b = n % 100;
  return `${n} ${a === 1 && b !== 11 ? one : a > 1 && a < 5 && (b < 12 || b > 14) ? few : many}`;
}

function setStatus(message, isError = false) {
  $("status").textContent = message;
  $("status").classList.toggle("error", isError);
}

function select(index, scrollList = false) {
  const f = findings[index];
  for (const b of $("found").querySelectorAll("button")) b.setAttribute("aria-pressed", String(+b.dataset.i === index));
  for (const li of $("doc").children) li.classList.toggle("on", !!f && li.value === f.line);
  if (!f) return;
  const doc = $("doc"), li = doc.children[f.line - 1];
  if (li) doc.scrollTop = li.offsetTop - doc.offsetTop - doc.clientHeight / 3;
  if (scrollList) {
    const list = $("found"), item = list.children[index];
    list.scrollTop = item.offsetTop - list.offsetTop;
  }
}

function show(result) {
  findings = result.findings;
  const marked = new Set(findings.map((f) => f.line));
  $("doc").replaceChildren(...text.split(/\r\n|\r|\n/).map((line, i) => {
    const li = document.createElement("li");
    li.value = i + 1;
    li.append(el("span", line || " ", marked.has(i + 1) ? "has" : ""));
    if (/^#{1,6}\s/.test(line)) li.classList.add("h");
    return li;
  }));
  $("found").replaceChildren(...findings.map((f, i) => {
    const li = el("li", "", f.severity), b = document.createElement("button");
    b.type = "button";
    b.dataset.i = i;
    b.append(el("b", `${SEVERITY[f.severity]}: ${f.type}, строка ${f.line}`), el("span", `«${f.quote}»`), el("span", f.why));
    if (f.fix) b.append(el("span", "Что исправить: " + f.fix));
    li.append(b);
    return li;
  }));
  const critical = findings.filter((f) => f.severity === "critical").length;
  setStatus(findings.length
    ? `${count(findings.length, "находка", "находки", "находок")}, критичных: ${critical}. Нажмите на находку, чтобы увидеть строку.`
    : "Правила ничего не нашли. Смысловые противоречия ищет полная версия с LLM.");
  select(findings.length ? 0 : -1);
}

function editing(on) {
  $("doc").hidden = on;
  $("text").hidden = $("run").hidden = !on;
  $("edit").hidden = on;
  $("edit").textContent = "Изменить текст";
  $("reset").hidden = !on && text === sample.text;
  $("note").hidden = on || text !== sample.text;
}

$("edit").onclick = () => {
  $("text").value = text === sample.text ? "" : text;
  editing(true);
  $("text").focus();
};
$("reset").onclick = () => {
  text = sample.text;
  editing(false);
  $("edit").textContent = "Вставить своё ТЗ";
  show(sample);
};
$("run").onclick = async () => {
  const draft = $("text").value;
  $("run").disabled = $("reset").disabled = $("text").readOnly = true;
  setStatus("Проверяю…");
  try {
    const result = await ask("review", draft)((s) => setStatus(s));
    if (result.error) return setStatus(result.error, true);
    text = draft;
    editing(false);
    show(result);
  } catch (e) {
    setStatus(`Проверка не запустилась: ${e.message}. Проверьте подключение и попробуйте ещё раз.`, true);
  } finally {
    $("run").disabled = $("reset").disabled = $("text").readOnly = false;
  }
};
$("doc").onclick = ({ target }) => {
  const li = target.closest("li");
  const i = li ? findings.findIndex((f) => f.line === li.value) : -1;
  if (i >= 0) select(i, true);
};
$("found").onclick = ({ target }) => {
  const b = target.closest("button");
  if (b) select(+b.dataset.i);
};

let lastQuote = 0;
$("qform").onsubmit = async (e) => {
  e.preventDefault();
  const mine = ++lastQuote, out = $("verdict"), put = (...nodes) => mine === lastQuote && out.replaceChildren(...nodes);
  put(el("span", "Сверяю…"));
  try {
    const r = await ask("check_quote", text, $("quote").value)((s) => put(el("span", s)));
    if (r.status === "empty") return put(el("span", "Впишите цитату."));
    const where = `Строка ${r.line}: «${r.source}»`;
    if (r.status === "found") put(el("strong", "Принята: такой текст есть в документе", "yes"), el("span", where));
    else if (r.status === "misquote") put(el("strong", "Отброшена: в документе сказано другое", "no"), el("span", r.source ? where : "Эти слова есть в документе, но вне контекста они ничего не доказывают."));
    else put(el("strong", "Отброшена: такого текста нет в документе", "no"));
  } catch (err) {
    put(el("strong", "Проверка не запустилась", "no"), el("span", err.message));
  }
};
$("presets").replaceChildren(...PRESETS.map(([name, quote]) => {
  const b = el("button", name);
  b.type = "button";
  b.onclick = () => { $("quote").value = quote; $("qform").requestSubmit(); };
  return b;
}));

show(sample);
document.fonts.ready.then(() => { if (text === sample.text) select(0); }); // line heights change with the web font
