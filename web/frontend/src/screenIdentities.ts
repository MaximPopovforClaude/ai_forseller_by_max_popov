// Only display labels are indexed. Business objects, filters and request arguments keep their original values.
export type Kind = "article" | "name" | "category" | "product";
const fields: Record<string, Kind | undefined> = Object.fromEntries(Object.entries({
  article: "nm nmid nms nmids sku skus marketsku ozonsku fbo_sku fbs_sku productid productcode barcodes imtid offerid article vendorcode vc supplierarticle sellerarticle barcode",
  name: "supplier suppliername orgname legalentity shop shopname shoptitle companyname companytitle workspacename workspace org legalname organization sellername",
  category: "category categoryname categories subject subjects subjectname brand brands grp",
  product: "productname producttitle",
}).flatMap(([kind, keys]) => keys.split(" ").map(key => [key.replace(/_/g, ""), kind as Kind])));

export function fieldKind(field: string) {
  const key = field.toLowerCase().replace(/_/g, "");
  return Object.prototype.hasOwnProperty.call(fields, key) ? fields[key] : undefined;
}

export function alias(kind: Kind, value: string) {
  if (!value.trim()) return value;
  if (kind === "article") return "••••";
  if (kind === "product") return "Товар •••";
  const legal = kind === "name" ? /^(ИП|ООО|АО|ПАО)\s+[«"]?(.+)/iu.exec(value.trim()) : null;
  const chars = Array.from(legal ? legal[2] : value.trim());
  return (legal ? legal[1] + " " : "") + chars.slice(0, Math.max(0, Math.min(2, chars.length - 1))).join("") + "•••";
}

// Index by first token so matching a line does not scan the entire article directory.
const byToken = new Map<string, Map<string, string>>();
const tokenPattern = /[\p{L}\p{N}]+|[^\p{L}\p{N}\s]/gu;
const word = /[\p{L}\p{N}]/u;
const lower = (v: string) => v.toLowerCase().replace(/\u00a0|\u202f/g, " ");
let revision = 0;
let refreshQueued = false;
let onIdentityChange: (() => void) | undefined;
export function observeIdentityChanges(fn?: () => void) { onIdentityChange = fn; }
export function clearIdentities() { byToken.clear(); }

function add(raw: unknown, kind: Kind) {
  if (typeof raw !== "string" && typeof raw !== "number") return;
  if (kind !== "article" && typeof raw !== "string") return;
  const value = String(raw).trim();
  if (!value || value.length > 500) return;
  const norm = lower(value);
  const token = norm.match(/^[\p{L}\p{N}]+|^[^\p{L}\p{N}\s]/u)?.[0];
  if (!token) return;
  let bucket = byToken.get(token);
  if (!bucket) byToken.set(token, bucket = new Map());
  if (bucket.has(norm) && (kind !== "article" || bucket.get(norm) === "••••")) return;
  bucket.set(norm, alias(kind, value));
  revision++;
}

export function rememberScreenLabels(payload: unknown, path = "") {
  const before = revision;
  function visit(value: unknown, parent: string) {
    if (Array.isArray(value)) {
      const kind = fieldKind(parent);
      for (const item of value) {
        if (item && typeof item === "object") visit(item, parent);
        else if (kind) add(item, kind);
      }
      return;
    }
    if (!value || typeof value !== "object") return;
    const row = value as Record<string, unknown>;
    const company = /^(shops|workspaces|companies|company|workspace)$/.test(parent) || "marketplace" in row && "workspace_id" in row;
    const product = ["nm_id", "vendor_code", "offer_id", "sku", "market_sku", "nmId"].some(k => k in row) || ("image" in row && "proceeds" in row);
    const groupKind = fieldKind(parent);
    if (groupKind === "category") add(row.name, groupKind);
    if (company || product) {
      const kind = company ? "name" : "product";
      add(row.title, kind); add(row.name, kind);
      if (product && !company && "image" in row) add(row.id, "article");
    }
    for (const key in row) {
      if (key === "series" || key === "spark" || key === "ad_metrics" || key === "price_spp_days" || key === "price_before_spp_days") continue;
      const item = row[key];
      if (item && typeof item === "object") visit(item, key);
      else {
        const kind = fieldKind(key);
        if (kind) add(item, kind);
      }
    }
  }
  visit(payload, path.split("?")[0].split("/").pop() || "");
  if (before !== revision && onIdentityChange && !refreshQueued) {
    // Coalesce simultaneous responses; newly discovered labels apply before the next paint.
    refreshQueued = true;
    queueMicrotask(() => { refreshQueued = false; onIdentityChange?.(); });
  }
}

export function isKnownArticle(value: string) {
  const norm = lower(value.trim());
  const first = norm.match(/^[\p{L}\p{N}]+|^[^\p{L}\p{N}\s]/u)?.[0];
  return !!first && byToken.get(first)?.get(norm) === "••••";
}

export function maskScreenText(source: string) {
  const norm = lower(source);
  let end = 0, output = "";
  for (const match of norm.matchAll(tokenPattern)) {
    const pos = match.index!;
    if (pos < end) continue;
    const candidates = byToken.get(match[0]);
    if (!candidates) continue;
    let length = 0, replacement = "";
    for (const [key, masked] of candidates) {
      // A short numeric vendor code also occurs in dates, percentages and quantities.
      // Its actual field is always masked by the cell/label rules.
      if (/^\d{1,5}$/.test(key) || key.length === 1) continue;
      if (key.length > length && norm.startsWith(key, pos) && !word.test(norm[pos + key.length] || "")) {
        length = key.length; replacement = masked;
      } else if (masked === "Товар •••" && key.length > norm.length - pos) {
        const tail = norm.slice(pos).replace(/[.…]+$/, "");
        if (tail.length >= 6 && tail.length > length && key.startsWith(tail)) {
          length = tail.length; replacement = masked;
        }
      }
    }
    if (length) { output += source.slice(end, pos) + replacement; end = pos + length; }
  }
  return (output + source.slice(end))
    .replace(/[\w.+-]+@[\w.-]+\.[a-z]{2,}/gi, "•••@•••")
    .replace(/https?:\/\/[^\s<>]+/gi, "ссылка")
    .replace(/(^|[^\p{L}])((?:ИП|ООО|ПАО|АО)\s+[«"][^»"\n]+[»"])/gu, (_, lead: string, name: string) => lead + alias("name", name))
    .replace(/((?:артикул(?:а|ы)?|SKU|nm_id)\s*[:№#]\s*)[\w./-]+/giu, "$1••••")
    .replace(/(?<![\p{L}\d])\d{7,}(?![\p{L}\d]|\s*[₽%])/gu, "••••");
}
