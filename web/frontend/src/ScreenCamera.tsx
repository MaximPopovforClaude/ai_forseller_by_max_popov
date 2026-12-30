import { useLayoutEffect, useState } from "react";
import { type Kind, alias, fieldKind, isKnownArticle, maskScreenText, observeIdentityChanges } from "./screenIdentities";

const attrs = ["title", "alt", "aria-label", "placeholder", "label"];
const groupSelector = "[data-screen-field], .ag-cell[col-id], .copy-cell, .side-ws, .rnp-vc, .ap-txt b, .ap-txt .hint, .ap-t, .cd-item b, .comp-art b";
const skip = "script, style, textarea, [contenteditable=true], [data-screen-camera]";

function tableField(element: Element): Kind | undefined {
  const cell = element.closest("td");
  if (!cell) return;
  const table = cell.closest("table");
  const heading = table?.tHead?.rows[0]?.cells[cell.cellIndex]?.textContent?.trim() || "";
  if (/^(артикул( продавца| WB| Ozon| МП)?|SKU( на Маркете)?)$/i.test(heading)) return "article";
  if (/^(предмет|категория)$/i.test(heading)) return "category";
  if (/^(юрлицо|компания|магазин)$/i.test(heading)) return "name";
}

function displayText(source: string, element: Element) {
  const field = element.closest(groupSelector);
  if (field && source.trim()) {
    const key = field.getAttribute("data-screen-field") || field.getAttribute("col-id") || "";
    if (key === "shop-picker") {
      const sep = source.indexOf(" · ");
      return sep < 0 ? alias("name", source) : source.slice(0, sep + 3) + alias("name", source.slice(sep + 3));
    }
    let kind = fieldKind(key);
    if (!kind && field.matches(".copy-cell, .rnp-vc, .ap-txt b, .ap-txt .hint, .cd-item b, .comp-art b")) kind = "article";
    if (field.matches(".side-ws")) kind = "name";
    if (field.matches(".ap-t")) kind = "product";
    if (kind) return alias(kind, source);
    // A numeric report cell cannot become a SKU just because its value matches an identifier.
    if (field.matches(".ag-cell") && /^[\s\d,.%₽−+–-]+$/.test(source)) return source;
  }
  if (element.tagName === "OPTION" && isKnownArticle(element.getAttribute("value") || "")) return "Товар •••";
  if (element.closest("b, h2, button, a, option, .hint") && isKnownArticle(source)) return "••••";
  const column = tableField(element);
  if (column && source.trim()) return alias(column, source);
  return maskScreenText(source);
}

type Saved = { original: string | null; shown: string | null };

/** Operates on visible labels only. Option.label preserves even an implicit option.value. */
export function enableScreenCamera(doc: Document) {
  const texts = new Map<Text, Saved>();
  const attributes = new Map<Element, Map<string, Saved>>();
  function paintAttribute(el: Element, key: string, transform: (value: string | null) => string | null) {
    const current = el.getAttribute(key);
    const saved = attributes.get(el)?.get(key);
    const original = saved && current === saved.shown ? saved.original : current;
    const shown = transform(original);
    if (shown === original) attributes.get(el)?.delete(key);
    else {
      if (!attributes.has(el)) attributes.set(el, new Map());
      attributes.get(el)!.set(key, { original, shown });
    }
    if (current !== shown) {
      if (shown === null) el.removeAttribute(key);
      else el.setAttribute(key, shown);
    }
  }

  function visit(node: Node) {
    if (node.nodeType === 3) {
      const text = node as Text, parent = text.parentElement;
      if (!parent || parent.closest(skip + ",option")) return;
      const saved = texts.get(text);
      const original = saved && saved.shown === text.data ? saved.original! : text.data;
      const shown = displayText(original, parent);
      if (shown === original) texts.delete(text);
      else texts.set(text, { original, shown });
      if (text.data !== shown) text.data = shown;
      return;
    }
    if (node.nodeType !== 1) return;
    const el = node as Element;
    if (el.matches(skip)) return;
    for (const key of attrs) {
      if (key === "label" && el.tagName === "OPTION") {
        paintAttribute(el, key, original => {
          const raw = original ?? el.textContent ?? "";
          const shown = displayText(raw, el);
          return raw === shown ? original : shown;
        });
      } else if (el.hasAttribute(key) || attributes.get(el)?.has(key)) {
        paintAttribute(el, key, value => {
          if (value === null) return null;
          if (key === "alt" && el.tagName === "IMG" && !el.matches(".logo")) return "";
          if (key === "title" && value === el.textContent) return displayText(value, el);
          return maskScreenText(value);
        });
      }
    }
    // The browser exposes link destinations in its own status bar on hover.
    if (el.tagName === "A") paintAttribute(el, "href", value =>
      value && (maskScreenText(value) !== value || /^(?:https?:|blob:|data:|\/api\/)/i.test(value)) ? null : value);
  }

  function walk(root: Node, fn: (node: Node) => void) {
    fn(root);
    const walker = doc.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode: n => n.nodeType === 1 && (n as Element).matches(skip) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT,
    });
    while (walker.nextNode()) fn(walker.currentNode);
  }
  function restore(node: Node) {
    if (node.nodeType === 3) {
      const text = node as Text, pair = texts.get(text);
      if (pair && text.data === pair.shown) text.data = pair.original!;
      texts.delete(text);
    } else if (node.nodeType === 1) {
      const el = node as Element;
      for (const [key, pair] of attributes.get(el) || []) {
        if (el.getAttribute(key) !== pair.shown) continue;
        if (pair.original === null) el.removeAttribute(key);
        else el.setAttribute(key, pair.original);
      }
      attributes.delete(el);
    }
  }

  const observer = new MutationObserver(records => {
    const roots = new Set<Node>();
    for (const record of records) {
      if (record.type === "childList") {
        record.removedNodes.forEach(n => { if (!doc.body.contains(n)) walk(n, restore); });
        record.addedNodes.forEach(n => roots.add(n));
      } else roots.add(record.target);
      const option = (record.target.nodeType === 1 ? record.target as Element : record.target.parentElement)?.closest("option");
      if (option) roots.add(option);
    }
    for (const node of roots) {
      if (!doc.body.contains(node) || node.parentElement?.closest(skip)) continue;
      walk(node, visit);
    }
  });
  const refresh = () => walk(doc.body, visit);
  doc.documentElement.setAttribute("data-screen-private", "");
  refresh();
  observer.observe(doc.body, { childList: true, characterData: true, subtree: true, attributes: true,
    attributeFilter: [...attrs, "href", "col-id", "data-screen-field"] });
  observeIdentityChanges(refresh);
  return () => {
    observer.disconnect();
    observeIdentityChanges();
    // A virtualized grid may have detached nodes since the observer's last delivery.
    for (const node of texts.keys()) restore(node);
    for (const el of attributes.keys()) restore(el);
    doc.documentElement.removeAttribute("data-screen-private");
  };
}

export function ScreenCamera() {
  const [active, setActive] = useState(() => {
    try { return sessionStorage.getItem("screen-camera") === "on"; } catch { return false; }
  });
  useLayoutEffect(() => active ? enableScreenCamera(document) : undefined, [active]);
  const label = active ? "Выключить режим демонстрации" : "Скрыть данные для демонстрации";
  return <button type="button" data-screen-camera="" className="screen-camera" aria-pressed={active}
    title={label} aria-label={label} onClick={() => {
      try { sessionStorage.setItem("screen-camera", active ? "off" : "on"); } catch { /* private browsing */ }
      setActive(!active);
    }}>
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinejoin="round" aria-hidden="true"><rect x="2.5" y="6" width="13" height="12" rx="2.5" />
      <path d="m15.5 10 6-3v10l-6-3z" /></svg>
  </button>;
}
