const $ = (id) => document.getElementById(id);
const workerError = () => ({ok: false, status: 0, data: {detail:
  "Фон плагина не отвечает. Откройте chrome://extensions, перезагрузите это расширение и снова откройте его окно."}});
const send = (m) => new Promise(resolve => {
  let finished = false;
  const done = value => { if (!finished) { finished = true; clearTimeout(timer); resolve(value); } };
  const timer = setTimeout(() => done(workerError()), 25000);
  try {
    chrome.runtime.sendMessage(m, response => {
      const error = chrome.runtime.lastError;
      done(error || !response || typeof response !== "object" ? workerError() : response);
    });
  } catch { done(workerError()); }
});
let whoSequence = 0;
async function who() {
  const seq = ++whoSequence;
  const r = await send({type: "api", path: "/api/plugin/me"});
  if (seq !== whoSequence) return;
  const el = $("who");
  if (r.ok && r.data && Array.isArray(r.data.shops)) {
    el.className = "ok";
    el.textContent = `Подключено: ${r.data.name || "пользователь"}. Магазины: ${r.data.shops.map(s => s.title || "").join(", ") || "нет"}`;
  } else {
    el.className = "err";
    el.textContent = typeof r.data?.detail === "string" ? r.data.detail
      : "Ответ сайта не похож на данные платформы. Проверьте адрес, указанный ниже, и скачайте плагин со своего сайта.";
  }
}
async function recState() {
  const s = await send({type: "rec_state"});
  $("recst").textContent = s.on ? `Идёт запись: ${s.n} запросов, ${s.min} мин.` : "";
}
$("save").onclick = async () => {
  const t = $("tok").value.trim();
  if (!t) return;
  $("save").disabled = true;
  try {
    await chrome.storage.local.set({token: t, token_origin: $("platform-host").textContent.trim()});
    $("tok").value = "";
    await who();
  } catch {
    $("who").className = "err";$("who").textContent = "Не удалось сохранить код в Chrome. Перезагрузите расширение.";
  } finally { $("save").disabled = false; }
};
$("out").onclick = async () => {
  ++whoSequence;
  await chrome.storage.local.remove(["token", "token_origin"]);await who();
};
$("rec").onclick = async () => {
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  await send({type: "rec_start", page: tab?.url || ""});await recState();
};
$("stop").onclick = async () => {
  const r = await send({type: "rec_stop"});
  $("recst").className = r.ok ? "ok" : "err";
  $("recst").textContent = r.ok ? `Отправлено: ${r.data.n} запросов (запись №${r.data.id}). Спасибо!` : (r.data?.detail || "Запись не отправлена.");
};
let ranges = [];
function showRanges() {
  $("dateList").textContent = ranges.map(([a,b]) => a === b ? a : a + " — " + b).join(", ");
  $("clearDates").hidden = !ranges.length;
}
$("addDates").onclick = () => {
  const from = $("entryFrom").value, to = $("entryTo").value;
  if (!from || !to || from > to) {
    $("nowst").textContent = "Выберите первый и последний день периода.";
    return;
  }
  ranges.push([from, to]);
  $("entryFrom").value = $("entryTo").value = $("entryTo").min = "";
  $("nowst").textContent = "";
  showRanges();
};
$("clearDates").onclick = () => { ranges = []; showRanges(); };
$("entryFrom").onchange = () => {
  const end = $("entryTo"), start = $("entryFrom").value;
  end.min = start;
  if (!end.value || end.value < start) end.value = start;
};
$("now").onclick = () => runEntry(false);
$("reorder").onclick = () => runEntry(true);
async function runEntry(reorder) {
  const button = reorder ? $("reorder") : $("now"), status = $("nowst");
  const from = $("entryFrom").value, to = $("entryTo").value;
  const selected = from || to ? [...ranges, [from, to]] : ranges;
  if (reorder && (!selected.length || selected.some(([a,b]) => !a || !b || a > b))) {
    status.className = "err";
    status.textContent = "Выберите первый и последний день периода.";
    return;
  }
  if (button.disabled) return;
  $("now").disabled = $("reorder").disabled = true;
  status.className = "hint";
  status.textContent = "Связываюсь с вкладкой WB…";
  try {
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    if (!tab || !/^https:\/\/seller\.wildberries\.ru\//.test(tab.url || "")) {
      status.textContent = "Откройте вкладку с кабинетом продавца WB (seller.wildberries.ru) и нажмите ещё раз.";
      return;
    }
    let r = await chrome.tabs.sendMessage(tab.id, reorder ? {type: "entry_reorder", ranges: selected} : {type: "entry_now"}, {frameId: 0});
    while (r?.text) {
      status.textContent = r.text;
      status.className = r.bad ? "err" : "hint";
      if (!r.running) return;
      await new Promise(resolve => setTimeout(resolve, 1000));
      r = await chrome.tabs.sendMessage(tab.id, {type: "entry_status"}, {frameId: 0});
    }
    status.textContent = "Вкладка не вернула статус. Обновите страницу кабинета WB и повторите.";
  } catch {
    status.className = "err";
    status.textContent = "Нет связи с вкладкой WB. Обновите страницу кабинета и нажмите «Скачать сейчас» ещё раз.";
  } finally { $("now").disabled = $("reorder").disabled = false; }
}
chrome.storage.local.get("entry_auto").then(x => {$("auto").checked = x.entry_auto !== false;}).catch(() => {});
$("auto").onchange = () => chrome.storage.local.set({entry_auto: $("auto").checked});
who();recState();
