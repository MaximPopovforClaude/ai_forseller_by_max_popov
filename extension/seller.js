// Плагин seller-analytics в кабинете продавца WB: автоскачивание отчёта «Точки входа» по дням в seller-analytics .
// Те же запросы, что делает сам кабинет при «Скачать» (записаны 29.10): заказать отчёт → дождаться → взять ключ скачивания → скачать xlsx.
// Работает в сессии пользователя: пароли, cookie и ключи кабинета никуда не отправляются — в seller-analytics уходит только сам отчёт.
(() => {
  const BASE = "https://seller-content.wildberries.ru/ns/analytics-api/content-analytics/api/v1/file-manager";
  const TOKENS = "https://seller-content.wildberries.ru/ns/suppliers-auth-tokens/suppliers-portal-core/api/v1/tokensjrpc";
  const DL = "https://downloads-content-analytics.wildberries.ru/api/v1/file-manager/download/";
  const TYPE = "CUSTOMER_PROFILE_ENTRY_POINTS_REPORT_V2";
  const BACK_DAYS = 30, PER_RUN = 7, EVERY_MIN = 60;

  const send = (m) => new Promise((resolve, reject) => chrome.runtime.sendMessage(m, r => {
    if (chrome.runtime.lastError || !r) reject(new Error("Нет связи с плагином. Обновите вкладку кабинета после обновления расширения."));
    else resolve(r);
  }));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  // Only preflight reads have a local deadline. Never repeat a report request on timeout.
  async function preflight(message) {
    let timer;
    const deadline = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error("Плагин не ответил при проверке подключения. Перезагрузите расширение и обновите вкладку WB.")), 25000);
    });
    try { return await Promise.race([send(message), deadline]); }
    finally { clearTimeout(timer); }
  }
  const diag = [];
  const note = (step, x) => diag.push({ t: new Date().toISOString(), method: "DIAG", url: step, body: x });

  let notice = null, manualRequested = false;
  const checking = "Проверяю подключение плагина…";
  function toast(text, bad = false) {
    notice = {text, bad};
    if (!document.body) {
      const pending = notice;
      document.addEventListener("DOMContentLoaded", () => {
        if (notice === pending) toast(text, bad);
      }, {once: true});
      return;
    }
    let d = document.getElementById("mc100-toast");
    if (!d) {
      d = document.createElement("div");
      d.id = "mc100-toast";
      d.style.cssText = "position:fixed;left:16px;bottom:16px;z-index:2147483000;max-width:360px;padding:8px 12px;border-radius:10px;" +
        "font:13px/1.4 system-ui,sans-serif;box-shadow:0 6px 20px rgba(0,0,0,.18);cursor:pointer";
      d.onclick = () => d.remove();
      document.body.append(d);
    }
    d.style.background = bad ? "#fef2f2" : "#f5f3ff";
    d.style.color = bad ? "#991b1b" : "#4c1d95";
    d.textContent = "seller-analytics: " + text;
  }
  function supplierKey() {
    const m = document.cookie.match(/(?:^|;\s*)x-supplier-id-external=([^;]+)/);
    try { return m ? decodeURIComponent(m[1]) : "default"; } catch { return "default"; }
  }
  // поиск в ответе без знания точной схемы: объект с нашим id / первая строка под ключом *token*
  function findById(o, id) {
    if (!o || typeof o !== "object") return null;
    if (o.id === id) return o;
    for (const v of Object.values(o)) { const r = findById(v, id); if (r) return r; }
    return null;
  }
  function findToken(o) {
    if (!o || typeof o !== "object") return null;
    for (const [k, v] of Object.entries(o)) {
      if (/token/i.test(k) && typeof v === "string" && v.length > 10) return v;
      const r = findToken(v); if (r) return r;
    }
    return null;
  }
  const AUTH_HELP = "откройте «Аналитика» → «Портрет покупателя» → «Точки входа» в этом кабинете WB, дождитесь загрузки и нажмите «Скачать сейчас». Если WB просит войти, войдите заново";
  const failedDays = new Map();
  let defaultChecked = 0;
  let AUTH = {}, revision = "", supplier = "", running = false;
  function checkSupplier() {
    if (supplierKey() !== supplier) throw new Error("выбран другой кабинет WB. Дождитесь его загрузки и нажмите «Скачать сейчас» заново");
  }
  async function loadAuth() {
    checkSupplier();
    const a = await send({ type: "auth_headers", host: "seller-content.wildberries.ru", supplier });
    checkSupplier();
    AUTH = a.headers || {}; revision = a.revision || "";
    return !!revision && Object.keys(AUTH).length > 0;
  }
  async function j(stage, url, opt = {}) {
    for (let attempt = 0; attempt < 2; attempt++) {
      checkSupplier();
      if (!(await loadAuth())) throw new Error(`${stage}: нет действующей сессии WB — ${AUTH_HELP}`);
      const used = revision;
      let r;
      try { r = await fetch(url, { credentials: "include", redirect: "error", signal: AbortSignal.timeout(30000), ...opt, headers: { "Content-Type": "application/json", ...AUTH } }); }
      catch { throw new Error(`${stage}: нет связи с WB. Повторите скачивание позже`); }
      note(stage, {status: r.status, attempt});
      checkSupplier();
      if (r.status === 401) {
        await send({type: "auth_rejected", supplier, revision: used});
        AUTH = {}; revision = "";
        if (!attempt) {
          toast("WB отклонил сессию. Жду её обновления кабинетом…");
          let fresh = false;
          for (let i = 0; i < 20; i++) {
            await sleep(500);
            if (await loadAuth()) { fresh = true; break; }
          }
          if (fresh) continue; // exactly one retry, with the original report id/body
        }
        throw new Error(`${stage}: WB отклонил сессию (401) — ${AUTH_HELP}`);
      }
      if (r.status === 403) throw new Error(`${stage}: WB не разрешил доступ к отчёту (403). Проверьте права сотрудника на аналитику в кабинете WB`);
      if (!r.ok) throw new Error(`${stage}: WB вернул HTTP ${r.status}. Повторите позже`);
      try { return await r.json(); } catch { throw new Error(`${stage}: WB вернул ответ в неизвестном формате`); }
    }
  }

  class DayError extends Error {}
  // Only resume a WB job when the cabinet is identifiable. Keep the report ID, never session data.
  async function oneDay(day, reorder) {
    const key = supplier === "default" ? null : "entry_pending:" + supplier + ":" + day;
    const pending = key && (await chrome.storage.local.get(key))[key];
    const issuedDay = pending && new Date(pending.at + 3 * 3600000).toISOString().slice(0, 10);
    let id = !reorder && pending && issuedDay > day && Date.now() - pending.at < 86400000 && pending.id;
    if (!id) {
      id = crypto.randomUUID();
      const params = { nmsIDs: [], tagIds: [], endDate: day, orderBy: { mode: "desc", field: "addToCart" }, startDate: day,
                       brandNames: [], subjectIDs: [], vendorCodes: [] };
      await j("заказ отчёта", BASE + "/download", { method: "POST", body: JSON.stringify({ id, params, reportType: TYPE, userReportName: "seller-analytics " + day }) });
      if (key) await chrome.storage.local.set({[key]: {id, at: Date.now()}});
    }
    let complete = false;
    const deadline = Date.now() + 180000;
    for (let i = 0; i < 60 && Date.now() < deadline; i++) {
      await sleep(3000);
      if (Date.now() >= deadline) break;
      const l = await j("ожидание отчёта", BASE + "/downloads?report_types=" + TYPE);
      const it = findById(l, id);
      const st = it ? String(it.status || it.state || "") : "";
      if (/FAIL|ERR|CANCEL/i.test(st)) {
        if (key) await chrome.storage.local.remove(key);
        throw new DayError("WB не смог собрать дневной отчёт");
      }
      if (/^(SUCCESS(FUL(LY)?)?|SUCCEEDED|DONE|READY|COMPLETED?|FINISHED)$/i.test(st)) { complete = true; break; }
    }
    if (!complete) throw new DayError("WB не подготовил отчёт за отведённое время. Повторите скачивание позже");
    const t = await j("ключ скачивания", TOKENS, { method: "POST", body: JSON.stringify({ id: "json-rpc_" + Date.now(), method: "generateToken", params: { team: "content-analytics" }, jsonrpc: "2.0" }) });
    const tok = t && !t.error && findToken(t);
    if (!tok) throw new Error("WB не выдал ключ скачивания отчёта. Проверьте доступ к аналитике в кабинете WB");
    checkSupplier();
    // The recorded WB protocol uses x-download-token, not the seller session.
    // Background fetch avoids page CORS; destination and redirects are restricted there.
    const r = await send({type: "fetch_bin", url: DL + id, downloadToken: tok});
    note("скачивание", {status: r.status, ok: !!r.ok});
    if (r.ok) return {b64: r.b64, key};
    if (r.status === 404 || r.status === 410) {
      if (key) await chrome.storage.local.remove(key);
      throw new DayError("Срок хранения файла в WB истёк");
    }
    throw new Error(`скачивание файла: ${r.status ? "WB вернул HTTP " + r.status : "нет связи с WB"}. Повторите позже`);
  }

  async function collect(selected) {
    const k = supplier;
    const store = await chrome.storage.local.get(["token", "entry_auto", "entry_map", "entry_last"]);
    if (!store.token) {
      if (manualRequested) toast("Плагин не подключён. Введите код из seller-analytics в окне плагина и нажмите «Подключить».", true);
      return;
    }
    if (store.entry_auto === false && !manualRequested) return;
    const last = k === "default" ? defaultChecked : (store.entry_last || {})[k] || 0;
    if (!manualRequested && Date.now() - last < EVERY_MIN * 60000) return;
    checkSupplier();
    const context = await preflight({type: "seller_context", supplier});
    if (!context.ok) throw new Error("Не удалось подключиться к вкладке WB. Обновите страницу кабинета и повторите.");
    const map = store.entry_map || {};
    if (manualRequested) toast("Проверяю, за какие дни в seller-analytics уже есть отчёты…");
    const have = await preflight({ type: "api", path: "/api/plugin/entry_days" });
    checkSupplier();
    if (!have.ok) { toast((have.data && have.data.detail) || "нет связи с seller-analytics", true); return; }
    if (!have.data?.days || typeof have.data.days !== "object") throw new Error("seller-analytics не вернул список загруженных дней. Повторите позже.");
    let shop = k === "default" ? null : map[k];
    const expected = have.data.expected_days || Array.from({ length: BACK_DAYS }, (_, i) =>
      new Date(Date.now() + 3 * 3600000 - (i + 1) * 86400000).toISOString().slice(0, 10));
    const missing = id => expected.filter(day => !(have.data.days[id] || []).includes(day));
    const attemptTime = day => failedDays.get(k + ":" + day) || 0;
    const todo = selected ? [...selected] : missing(shop).sort((a, b) => attemptTime(a) - attemptTime(b));
    let confirmedShop = null;
    if (!todo.length) { await markLast(k); if (manualRequested) toast(`Все дневные отчёты за ${expected[expected.length - 1]} — ${expected[0]} загружены`); return; }
    if (!(await loadAuth())) { toast(AUTH_HELP, true); return; }

    let ok = 0, skipped = 0;
    const errors = [];
    const limit = selected ? todo.length : PER_RUN;
    for (let index = 0; index < todo.length && index < limit; index++) {
      const day = todo[index];
      try {
        toast(`Загружаю «Точки входа» за ${day} (${index + 1} из ${Math.min(todo.length, limit)})…`);
        const {b64, key} = await oneDay(day, !!selected);
        checkSupplier();
        const path = `/api/plugin/entry/0?name=entry_${day}.xlsx&expected_day=${day}&only_missing=${!selected}` +
          (confirmedShop ? `&expected_shop=${confirmedShop}` : "");
        const r = await send({type: "upload", path, b64});
        if (!r.ok) {
          const message = (r.data && r.data.detail) || `HTTP ${r.status}`;
          if (r.status !== 400) throw new Error(message);
          if (key) await chrome.storage.local.remove(key);
          throw new DayError(message);
        }
        if (key) await chrome.storage.local.remove(key);
        if (!selected && !shop) {
          const covered = new Set(have.data.days[r.data.shop_id] || []);
          todo.splice(index + 1, todo.length, ...todo.slice(index + 1).filter(d => !covered.has(d)));
        }
        confirmedShop = r.data.shop_id;
        failedDays.delete(k + ":" + day);
        shop = r.data.shop_id;
        if (k !== "default") {
          const current = (await chrome.storage.local.get("entry_map")).entry_map || {};
          await chrome.storage.local.set({ entry_map: {...current, [k]: shop} });
        }
        if (r.data.skipped) skipped++; else ok++;
        toast(`${day} · ${r.data.shop} · ${r.data.skipped ? "уже загружен" : r.data.rows + " строк"}`);
      } catch (e) {
        errors.push(`${day} — ${e.message}`);
        if (!(e instanceof DayError)) break;
        failedDays.set(k + ":" + day, Date.now());
      }
      if (index + 1 < Math.min(todo.length, limit)) await sleep(5000);
    }
    if (!selected && !errors.length && todo.length <= limit) await markLast(k);
    const summary = [`«Точки входа»: загружено дней — ${ok}`];
    if (skipped) summary.push(`уже были в магазине — ${skipped}`);
    if (errors.length) summary.push(errors.join(". "));
    const remaining = todo.length - ok - skipped - errors.length;
    if (remaining > 0) summary.push(`осталось дней — ${remaining}`);
    toast(summary.join(". "), !!errors.length);
  }

  async function markLast(k) {
    if (k === "default") { defaultChecked = Date.now(); return; }
    const current = (await chrome.storage.local.get("entry_last")).entry_last || {};
    await chrome.storage.local.set({entry_last: {...current, [k]: Date.now()}});
  }
  async function run(force, selected = null) {
    if (running) return;
    running = true; diag.length = 0;
    manualRequested = force; notice = null;
    supplier = supplierKey();
    try {
      if (force) toast(checking);
      if (typeof navigator !== "undefined" && navigator.locks?.request) {
        await navigator.locks.request("seller-analytics-entry-" + supplier, {ifAvailable:true}, async lock => {
          if (lock) await collect(selected);
          else if (force) toast("Этот кабинет уже загружает отчёты в другой вкладке. Повторите после завершения.", true);
        });
      } else {
        await collect(selected);
      }
    }
    catch (e) { toast(e.message || "Не удалось скачать отчёты. Повторите позже", true); }
    finally {
      try {
        if (diag.length) await send({type: "api", path: "/api/plugin/trace", method: "POST",
          body: {page: "diag:entry v0.2.13", items: diag.splice(0)}});
      } catch { /* diagnostics must not prevent the next manual attempt */ }
      running = false; AUTH = {}; revision = "";
    }
  }

  chrome.runtime.onMessage.addListener((m, _s, reply) => {
    if (m.type === "entry_auto_tick") {
      void run(false);
      reply({ok: true});
      return;
    }
    if (m.type === "entry_reorder") {
      if (running) { reply({bad: true, text: "В этом кабинете уже идёт загрузка. Дождитесь её завершения и нажмите перезаказ ещё раз."}); return; }
      const today = new Date(Date.now() + 3 * 3600000).toISOString().slice(0, 10);
      const valid = day => typeof day === "string" && /^\d{4}-\d{2}-\d{2}$/.test(day) &&
        Number.isFinite(Date.parse(day)) && new Date(day).toISOString().slice(0, 10) === day;
      if (!Array.isArray(m.ranges) || !m.ranges.length || m.ranges.some(range => !Array.isArray(range) ||
          range.length !== 2 || !range.every(valid) || range[0] > range[1] || range[1] > today)) {
        reply({bad: true, text: "Выберите даты от начала до конца периода, не позднее сегодняшнего дня по Москве."});
        return;
      }
      const unique = new Set();
      for (const [from, to] of m.ranges) {
        for (let time = Date.parse(from); time <= Date.parse(to); time += 86400000) {
          unique.add(new Date(time).toISOString().slice(0, 10));
        }
      }
      const days = [...unique].sort();
      void run(true, days);
      reply({ok: true, running, ...notice});
      return;
    }
    if (m.type !== "entry_now" && m.type !== "entry_status") return;
    const busy = running;
    if (busy && supplier !== supplierKey()) {
      reply({ok: false, running: false, bad: true, text: "Сменился кабинет WB. Обновите вкладку и повторите."});
      return;
    }
    if (m.type === "entry_now") {
      if (busy) {
        manualRequested = true;
        toast(notice?.text || checking, notice?.bad);
      } else {
        void run(true);
      }
    }
    reply({ok: true, busy, running, ...(supplier === supplierKey() ? notice : null)});
  });
  // Register the document before WB's first API request; no DOM work at document_start.
  void send({type: "seller_context", supplier: supplierKey()}).catch(() => {});
  setTimeout(() => run(false), 8000);                    // кабинет открыт — раз в час проверить, есть ли вчерашний день
  setInterval(() => run(false), 15 * 60000);
})();
