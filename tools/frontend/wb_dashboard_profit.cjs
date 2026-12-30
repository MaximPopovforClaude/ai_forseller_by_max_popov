// Actual rowfmt configuration and React cell with synthetic report data.
const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path");
const {document, TestNode} = require("./test_dom.cjs");
const frontend = path.resolve(__dirname, "../../web/frontend");
const dep = name => require(path.join(frontend, "node_modules", name));
const React = dep("react"), {flushSync} = dep("react-dom"), {createRoot} = dep("react-dom/client");
const ts = dep("typescript");
TestNode.prototype.showModal = function() { this.open = true; };
TestNode.prototype.close = function() { this.open = false; };
const source = name => fs.readFileSync(path.join(frontend, "src", name), "utf8");
const app = source("App.tsx");
const col = app.slice(app.indexOf("function colDef(")).split("\n}")[0] + "\n}";
const input = source("OrderProfit.tsx") + "\nconst isCopyCol=()=>false,nf=whole,nf2=percent; export " + col;
const {outputText} = ts.transpileModule(input, {compilerOptions: {
  jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020
}});
const mod = {};
new Function("require", "exports", outputText)(dep, mod);
const config = mod.colDef({field:"C",title:"День 14.12",type:"rowfmt"});
const target = document.body.appendChild(document.createElement("div"));
const root = createRoot(target);
const info = {known:5,total:8,value:-137,pct:-.2446,period:["2026-12-14","2026-12-14"],
  reasons:[{label:"себестоимость на дату заказа"}],
  examples:[{nm_id:302010,day:"2026-12-14",orders:3,missing:["себестоимость"]}]};
const props = el => el[Object.keys(el).find(k=>k.startsWith("__reactProps"))];
const render = (fmt, detail) => {
  const cell = {value:null,data:{fmt,order_profit_details:{C:detail}}};
  const choice = config.cellRendererSelector(cell);
  flushSync(()=>root.render(React.createElement(choice.component,choice.params)));
  assert.equal(target.textContent, config.valueFormatter(cell));
  return target.firstChild;
};
const button = render("money",info);
assert.equal(button.textContent,"-137*");
flushSync(()=>props(button).onClick({stopPropagation(){}}));
const dialog = document.body.childNodes[1];
assert.ok(dialog.open);
for (const part of ["День 14.12", "5 из 8", "себестоимость", "302010", "14.12.2026", "-24,46 %"]) {
  assert.ok(dialog.textContent.includes(part), part);
}
flushSync(()=>props(dialog).onCancel());
assert.equal(document.body.childNodes.length,1);
assert.equal(render("pct",info).textContent,"-24,46 %*");
assert.equal(render("money",{...info,value:0}).textContent,"0*");
assert.equal(render("money",{...info,value:null,known:0}).textContent,"—*");
assert.equal(config.cellRendererSelector({value:123,data:{fmt:"money"}}),undefined);
assert.equal(config.valueFormatter({value:123,data:{fmt:"money"}}),"123");
assert.equal(config.valueFormatter({value:null,data:{fmt:"pct"}}),"");
flushSync(()=>root.unmount());
console.log("WB dashboard amount, percentage, details, close, missing and full cells OK");
