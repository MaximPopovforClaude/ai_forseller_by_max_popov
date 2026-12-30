// Scenario-only controls. Any change to actual shop settings is an error.
const assert=require("node:assert/strict"), fs=require("node:fs"), path=require("node:path");
const {document}=require("./test_dom.cjs"), base=path.resolve(process.argv[2]||"."), deps=path.join(base,"web/frontend/node_modules");
const React=require(path.join(deps,"react")), {createRoot}=require(path.join(deps,"react-dom/client"));
const {flushSync}=require(path.join(deps,"react-dom")), ts=require(path.join(deps,"typescript"));
const code=ts.transpileModule(fs.readFileSync(path.join(base,"web/frontend/src/TaxForm.tsx"),"utf8"),{
 compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2020}}).outputText;
const trendCode=ts.transpileModule(fs.readFileSync(path.join(base,"web/frontend/src/trend.ts"),"utf8"),{
 compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2020}}).outputText;
const trends={};
new Function("exports",trendCode)(trends);
const columns=names=>names.map(field=>({field,type:"rowfmt",title:field}));
assert.deepEqual(trends.trendPairs(columns(["total","alt_total","2026-12","alt_2026-12","2026-11","alt_2026-11"])),
 {alt_total:"total","alt_2026-12":"2026-12","alt_2026-11":"2026-11"});
assert.deepEqual(trends.trendPairs(columns(["total","2026-12","2026-11"])),{"2026-12":"2026-11"});
const mod={exports:{}}, writes=[];
new Function("require","module","exports",code)(n=>n==="./api"?{api:{setTax:async(shop,settings)=>writes.push({shop,settings})}}:require(path.join(deps,n)),mod,mod.exports);
const box=document.body.appendChild(document.createElement("main")),root=createRoot(box),results=[];
const walk=n=>[n,...n.childNodes.flatMap(walk)], props=n=>n[Object.keys(n).find(k=>k.startsWith("__reactProps$"))]||{};
const find=tag=>walk(box).filter(n=>n.tagName===tag).map(props);
const change=(tag,i,value)=>flushSync(()=>find(tag)[i].onChange({target:{value}}));
const click=()=>flushSync(()=>find("BUTTON")[0].onClick());
function Screen(){
 const [value,setValue]=React.useState({months:12});
 return React.createElement(mod.exports.TaxComparison,{value,regimes:["УСН доход","УСН доходы-расходы","ОСНО","ОСНО ИП (НДФЛ)"],
 onApply:v=>{results.push(v);setValue(v)}});
}
flushSync(()=>root.render(React.createElement(Screen)));
assert.equal(find("BUTTON")[0].disabled,true);
change("SELECT",0,"1");
assert.deepEqual(results[0],{months:1});
change("SELECT",1,"УСН доход");click();
assert.equal(results.length,1);assert.ok(box.textContent.includes("введите ставки"));
change("INPUT",0,"6,5");change("INPUT",1,"5");click();
assert.deepEqual(results.at(-1),{months:1,scenario:{regime:"УСН доход",rate:.065,vat_rate:.05,cost_vat:false,vat_deduct_wb:0,vat_mode:"sale"}});
assert.ok(box.textContent.includes("остаётся в стоимости"));
assert.equal(find("INPUT")[2].disabled,true);
const check=(i,checked)=>flushSync(()=>find("INPUT")[i].onChange({target:{checked}}));
check(3,true);click();assert.equal(results.at(-1).scenario.cost_vat,true);
assert.equal(results.at(-1).scenario.vat_deduct_wb,0);
change("SELECT",0,"12");assert.equal(results.at(-1).scenario.rate,.065);
for(const regime of ["УСН доход","УСН доходы-расходы","ОСНО"]){
  change("SELECT",1,regime);change("INPUT",0,"6");change("INPUT",1,"22");
  change("SELECT",2,"both");assert.equal(find("INPUT")[2].disabled,false);
  change("INPUT",2,"22");click();assert.ok(box.textContent.includes("Проверьте НДС"));
  change("INPUT",4,"10");click();
  assert.deepEqual(results.at(-1).scenario,{regime,rate:.06,vat_mode:"both",vat_rate:.22,vat_deduct_wb:.22,cost_vat:true,purchase_vat_rate:.1});
  change("SELECT",2,"purchase");change("SELECT",3,"amount");
  change("INPUT",4,"330");change("INPUT",5,"30");click();
  assert.equal(results.at(-1).scenario.vat_mode,"purchase");
  assert.equal(results.at(-1).scenario.purchase_vat_rate,.1);
  change("INPUT",1,"7");click();
  assert.equal(results.at(-1).scenario.vat_mode,"sale");
  assert.equal(results.at(-1).scenario.vat_deduct_wb,0);
  assert.equal(results.at(-1).scenario.purchase_vat_rate,undefined);
}
change("SELECT",1,"ОСНО ИП (НДФЛ)");
assert.ok(box.textContent.includes("с начала года"));
change("INPUT",0,"10");change("SELECT",2,"both");change("INPUT",1,"20");change("INPUT",3,"22");click();
assert.deepEqual(results.at(-1),{months:12,scenario:{regime:"ОСНО ИП (НДФЛ)",rate:0,vat_rate:.1,cost_vat:true,vat_deduct_wb:.2,vat_mode:"both",purchase_vat_rate:.22}});
flushSync(()=>find("BUTTON")[1].onClick());
assert.deepEqual(results.at(-1),{months:12});
assert.equal(writes.length,0);
const data={current:{regime:"УСН доход",rate:.06,vat_rate:.05,vat_deduct_wb:0,cost_vat:true},
            regimes:["УСН доход","УСН доходы-расходы"],shop:{marketplace:"wb"}};
flushSync(()=>root.render(React.createElement(mod.exports.TaxForm,{shop:999,data,onSaved:()=>{}})));
assert.equal(find("INPUT")[2].disabled,true);
change("SELECT",0,"УСН доходы-расходы");change("INPUT",0,"15");change("INPUT",1,"22");
change("SELECT",1,"both");change("INPUT",2,"22");change("INPUT",4,"10");change("INPUT",5,"2026-03-01");click();
assert.deepEqual(writes,[{shop:999,settings:{regime:"УСН доходы-расходы",rate:.15,vat_mode:"both",vat_rate:.22,vat_deduct_wb:.22,cost_vat:true,purchase_vat_rate:.1,valid_from:"2026-03-01"}}]);
root.unmount();
console.log("Tax comparison and shop settings OK",process.env.NODE_ENV);
