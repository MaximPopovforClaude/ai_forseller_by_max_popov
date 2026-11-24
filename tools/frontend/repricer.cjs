// Browser component scenario on a synthetic SKU. Price uploads are counted.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {document} = require('./test_dom.cjs');
const frontend = path.resolve(__dirname, '../../web/frontend');
const dep = name => require(path.join(frontend, 'node_modules', name));
const React = dep('react');
const {createRoot} = dep('react-dom/client');
const {flushSync} = dep('react-dom');
const ts = dep('typescript');
const campaign={start:'2026-11-01',end:'2026-12-01',target:10,margin:18,floor_pct:15,over_days:120,loco_share:2,loco_margin:8,drr_max:5,curve_min:100,season:[],bands:[],follow:false,keep_promo:true};
const settings={strategy:'growth',enabled:true,control:false,anchor:900,min_price:null,per_day:1,stock_day:null,ff:null,inbound:null};
const details={base:1000,discount:10,seller:900,new_base:1020,new_seller:918,gaps:[],action:'Повысить',reason:'Заказы стабильны',orders:[10,9],prices:[900,900]};
const board={campaign:{settings:campaign},defaults:campaign,can_edit:true,why_not:null,uploads:[],products:[{nm_id:101,title:'Карточка',vendor_code:'SKU'}],rows:[{id:83,nm_id:101,current:true,settings,details}]};
const calls=[];
const http={get:async u=>u.endsWith('/history')?{quotes:[],marks:[],visibility:[],heat:[]}:board,post:async(u,p)=>{
  calls.push([u,p]); if(u.endsWith('/preview'))return {...details,nonce:'one-time',quote:83,nm:101,ack:false,type_price:false};
  return {status:'sent'};}};
const code=ts.transpileModule(fs.readFileSync(path.join(frontend,'src/Repricer.tsx'),'utf8'),
  {compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2020}});
const mod={exports:{}};
new Function('require','module','exports',code.outputText)(n=>n==='./api'?{http}:n.endsWith('.css')?{}:dep(n),mod,mod.exports);
const box=document.body.appendChild(document.createElement('div')),root=createRoot(box);
const nodes=n=>n.childNodes.flatMap(ch=>[ch,...nodes(ch)]);
const props=n=>n[Object.keys(n).find(k=>k.startsWith('__reactProps'))]||{};
const btn=t=>nodes(box).find(n=>n.tagName==='BUTTON'&&n.textContent.includes(t));
const settle=()=>new Promise(resolve=>setTimeout(resolve,55));
async function click(t){const b=btn(t);assert.ok(b,t);flushSync(()=>props(b).onClick());await settle();}
(async()=>{
  flushSync(()=>root.render(React.createElement(mod.exports.Repricer,{shop:77,onSettings(){},onTab(){}}))); await settle();
  assert.equal(calls.length,0);
  assert.ok(!btn('Подтвердить и отправить'));
  await click('Проверить цену перед отправкой');
  assert.ok(box.textContent.includes('918'));assert.equal(calls.length,1);
  await click('Отмена');assert.ok(!btn('Подтвердить и отправить'));
  await click('Проверить цену перед отправкой');await click('Подтвердить и отправить');
  const sends=calls.filter(c=>c[0].endsWith('/submit'));assert.equal(sends.length,1);
  assert.deepEqual(sends[0][1],{quote:83,nonce:'one-time',nm:101,base:1000,new_base:1020,discount:10,confirmed:true,ack:false,typed_price:null});
  board.why_not='Только предлагать';await click('Пересчитать предложения');assert.ok(!btn('Проверить цену перед отправкой'));
  flushSync(()=>root.unmount());console.log('Repricer: preview, cancel, explicit price, recommendation-only mode');
})().catch(e=>{console.error(e);process.exitCode=1});
