// Read only an explicit product-wide participation status on a visible WB table.
// A campaign status, the disappearance of a row and a storefront badge are not inputs.
(() => {
  const statuses = new Map([["включены","on"],["выключены","off"],["приостановлены","paused"],
    ["активны","on"],["не активны","off"],["неактивны","off"]]);
  const norm = node => (node?.textContent || "").trim().toLowerCase().replace(/\s+/g, " ");
  let previous = "", pending = false;
  async function observe() {
    if (document.hidden || pending) return;
    const states = {};
    for (const table of document.querySelectorAll("table,[role=table],[role=grid]")) {
      if (!table.getClientRects().length) continue;
      const header = [...table.querySelectorAll("tr,[role=row]")].find(row =>
        row.querySelector("th,[role=columnheader]"));
      if (!header) continue;
      const labels = [...header.querySelectorAll("th,[role=columnheader]")].map(norm);
      const sku = labels.findIndex(x => x === "артикул wb" || x === "артикул wildberries");
      const points = labels.indexOf("баллы за отзывы");
      if (sku < 0 || points < 0 || labels.some(x => /кампани|акци/.test(x))) continue;
      for (const row of table.querySelectorAll("tr,[role=row]")) {
        const cells = row.querySelectorAll("td,[role=cell],[role=gridcell]");
        const id = norm(cells[sku]), status = statuses.get(norm(cells[points]));
        if (!/^\d{1,15}$/.test(id) || !status) continue;
        if (states[id] && states[id] !== status) return;
        states[id] = status;
      }
    }
    const count = Object.keys(states).length;
    const signature = JSON.stringify(states);
    if (!count) { previous = ""; return; }
    if (count > 500 || signature === previous) return;
    pending = true;
    try {
      const r = await chrome.runtime.sendMessage({type:"review_points", states, observed_at:new Date().toISOString()});
      if (r?.ok) previous = signature;
    } finally { pending = false; }
  }
  setInterval(() => observe().catch(() => {}),15000);
})();
