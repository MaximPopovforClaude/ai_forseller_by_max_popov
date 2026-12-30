// Real React UI on a local DOM, with a synthetic project and provider quote.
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
const calls = [];
const state = {revision:0, state:'idle', models:{kling3_0:'Kling 3.0',kling2_6:'Kling 2.6'}, clips:[], final:false, connected:true};
let reads=0;
let poll;
window.setInterval=fn=>{poll=fn;return 1;};
let quoteReply=async()=>({credits:17.5});
const http = {
  get: async () => {reads++;return {...state};},
  post: async (url, body) => {
    calls.push([url, body]);
    if (url.endsWith('/brief_document')) return {text:'Документ с заданием'};
    if (url.endsWith('/estimate')) return quoteReply();
    if (url.endsWith('/prepare')) {
      Object.assign(state,{state:'preparing',stage:'Анализ обложки и ТЗ',target:body.target,revision:state.revision+1});
      return {ok:true};
    }
    state.brief='Черновик обложки'; state.revision++; state.state='done'; state.stage='Готово'; return {ok:true};
  },
  put: async (url, body) => { calls.push([url, body]); state.brief=body.brief??body.text; if(body.kind==="full") state.script_notes=body.text; state.revision++; }
};
function load(file) {
  const compiled=ts.transpileModule(fs.readFileSync(path.join(frontend,'src',file+'.tsx'),'utf8'),
    {compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2020}});
  const mod={exports:{}};
  new Function('require','module','exports',compiled.outputText)(name=>name==='./api'?{http}:
    name==='./BriefImport'?load('BriefImport'):dep(name),mod,mod.exports);
  return mod.exports;
}
const mod={exports:load('ProductVideo')};
const box=document.body.appendChild(document.createElement('div')), root=createRoot(box);
const nodes = n => n.childNodes.flatMap(child=>[child,...nodes(child)]);
const props = n => n[Object.keys(n).find(key=>key.startsWith('__reactProps'))] || {};
const selectMode = () => nodes(box).find(n=>n.tagName==='SELECT' && n.options.some(o=>o.textContent==='Создать видео целиком'));
const btn = label => nodes(box).find(n=>n.tagName==='BUTTON' && n.textContent.includes(label));
const settle = () => new Promise(resolve=>setTimeout(resolve,45));
async function act(fn) { flushSync(fn); await settle(); }
async function click(label) { const n=btn(label); assert.ok(n,label); await act(()=>props(n).onClick()); }
(async()=>{
  await act(()=>root.render(React.createElement(mod.exports.ProductVideo,{url:'/video',shop:1,canEdit:true,ai:true,nm:22,sources:[]})));
  assert.equal(selectMode().options.length,4);
  await click('Подготовить ТЗ');
  assert.deepEqual(calls.map(([url,b])=>[url,b.target,b.credit_limit]),[['/video/run',1,0]]);
  const field=nodes(box).find(n=>n.tagName==='TEXTAREA');
  await act(()=>props(field).onChange({target:{value:'Исправленная обложка'}}));
  await click('Сохранить изменения ТЗ');
  assert.equal(calls.at(-1)[1].brief,'Исправленная обложка');
  await act(()=>props(selectMode()).onChange({target:{value:'4'}}));
  await click('Рассчитать стоимость');
  assert.equal(calls.at(-1)[0],'/video/estimate');
  await act(()=>props(selectMode()).onChange({target:{value:'2'}}));
  assert.ok(!btn('Подтвердить запуск'),'a quote for the full video cannot authorize another result');
  await act(()=>props(nodes(box).find(n=>n.tagName==='SELECT' && n.options.some(o=>o.textContent==='4 с'))).onChange({target:{value:'4'}}));
  quoteReply=async()=>{throw Error('Higgsfield не ответил вовремя');};
  const initialReads=reads;
  const initialRuns=calls.filter(([url])=>url.endsWith('/run')).length;
  await click('Рассчитать стоимость');assert.ok(box.textContent.includes('не ответил вовремя'));
  assert.ok(box.textContent.includes('Готово ТЗ обложки'));
  const failedOptions=calls.at(-1)[1], beforeRetry=calls.length;
  assert.equal(failedOptions.cover_seconds,4);
  let finishQuote;
  quoteReply=()=>new Promise(resolve=>{finishQuote=resolve;});
  const retry=props(btn('Повторить расчёт')).onClick;
  await act(()=>{retry();retry();});
  assert.equal(calls.length,beforeRetry+1);assert.deepEqual(calls.at(-1),['/video/estimate',failedOptions]);
  assert.ok(box.textContent.includes('Запрашиваю стоимость'));
  assert.ok(!box.textContent.includes('не ответил вовремя'));assert.ok(!btn('Подтвердить запуск'));
  finishQuote({credits:6.25});await settle();
  assert.ok(btn('Подтвердить запуск · до 6,25'));assert.equal(reads,initialReads);
  assert.equal(calls.filter(([url])=>url.endsWith('/run')).length,initialRuns);
  // A changed revision must refresh project state and then request a new quote.
  await act(()=>props(selectMode()).onChange({target:{value:'3'}}));
  quoteReply=async()=>{throw Object.assign(Error('Проект изменился'),{status:409});};
  await click('Рассчитать стоимость');assert.ok(!btn('Повторить расчёт'));
  await click('Обновить проект');assert.ok(!box.textContent.includes('Проект изменился'));
  await act(()=>props(selectMode()).onChange({target:{value:'2'}}));
  quoteReply=async()=>({credits:null});
  await click('Рассчитать стоимость');assert.ok(!btn('Подтвердить запуск'));
  quoteReply=async()=>({credits:17.5});
  await click('Повторить расчёт'); await click('Подтвердить запуск');
  assert.equal(calls.at(-1)[1].credit_limit,17.5);
  assert.equal(calls.at(-1)[1].target,2);
  Object.assign(state,{state:'idle',brief:null,stage:null,revision:0,source_file:null,model:'kling3_0',cover_seconds:5});
  const fresh = key=>root.render(React.createElement(mod.exports.ProductVideo,{key,url:'/fresh',shop:1,canEdit:true,ai:true,nm:22,sources:[]}));
  await act(()=>fresh('new'));
  await act(()=>props(selectMode()).onChange({target:{value:'2'}}));
  const after=calls.length;
  await click('Подготовить обложку и рассчитать стоимость');
  assert.deepEqual(calls.slice(after),[['/fresh/prepare',{revision:0,model:'kling3_0',cover_seconds:5,target:2,source:null}]]);
  assert.ok(box.textContent.includes('Анализ обложки и ТЗ'));
  assert.ok(!btn('Подтвердить запуск'));
  Object.assign(state,{state:'quoted',stage:'ТЗ готово. Стоимость рассчитана',source_file:1,brief:'Готовый сценарий',quoted_credits:6.25});
  await act(()=>poll());
  assert.ok(btn('Подтвердить запуск · до 6,25'));
  await act(()=>fresh('reopened'));
  assert.ok(btn('Подтвердить запуск · до 6,25'));
  assert.equal(calls.length,after+1);
  await click('Подтвердить запуск');
  assert.deepEqual(calls.at(-1),['/fresh/run',{revision:1,model:'kling3_0',cover_seconds:5,target:2,credit_limit:6.25,source:null}]);
  Object.assign(state,{state:'done',stage:'Готово',revision:5,clips:[0],scenes:[],connected:false});
  await act(()=>fresh('saved-cover'));
  const fromCover=calls.length;
  await click('Подготовить только ТЗ полного видео');
  assert.deepEqual(calls.slice(fromCover),[['/fresh/script',{revision:5}]]);
  await click('Сохранить в базу видео');
  assert.deepEqual(calls.at(-1),['/fresh/library/cover',{revision:6}]);
  assert.ok(box.textContent.includes('Сохранено в базе видео'));
  assert.deepEqual(nodes(box).filter(n=>n.tagName==='LI').slice(0,6).map(n=>n.textContent.split(' ').slice(0,-1).join(' ').trim()),
    ['ТЗ на обложку','Видеообложка','Цели и воронка','ТЗ по сценам','Основное видео','Итоговый ролик']);
  Object.assign(state,{state:'idle',stage:null,revision:9,connected:true,source_file:null,brief:null,clips:[],scenes:[]});
  await act(()=>fresh('direct-full'));
  await act(()=>props(selectMode()).onChange({target:{value:'4'}}));
  const duration=nodes(box).find(n=>n.tagName==='SELECT' && n.options.some(o=>o.textContent==='27 с'));
  assert.ok(duration);
  await act(()=>props(duration).onChange({target:{value:'27'}}));
  const beforeDirect=calls.length;
  await click('Создать без согласования цены');
  assert.deepEqual(calls.slice(beforeDirect),[['/fresh/direct',{revision:9,model:'kling3_0',cover_seconds:5,target:4,total_seconds:27,source:null}]]);
  for (const kind of ["cover","full"]) for (const method of ["file","link"]) {
    Object.assign(state,{revision:0,state:"idle",target:1,connected:true,source_file:null,brief:null,script_notes:null,clips:[],scenes:[]});
    const start=calls.length;
    await act(()=>fresh(kind+method));
    const picker=nodes(box).find(n=>props(n)["aria-label"]==="Файл ТЗ "+(kind==="cover"?"Видеообложка":"Полное видео"));
    assert.ok(picker);
    if(method==="file"){
      await act(()=>props(picker).onChange({target:{files:[{size:10,text:async()=>"Задание из файла"}]}}));
    }else{
      const group=picker.parentNode.parentNode;
      const input=nodes(group).find(n=>props(n).type==="url");
      await act(()=>props(input).onChange({target:{value:"https://docs.google.com/document/d/example123/edit"}}));
      const fetchButton=nodes(group).find(n=>n.tagName==="BUTTON");
      await act(()=>props(fetchButton).onClick());
    }
    const imported=calls.slice(start).find(([url])=>url.endsWith("/brief_file"));
    assert.equal(imported[1].kind,kind);
    assert.equal(imported[1].text,method==="file"?"Задание из файла":"Документ с заданием");
    await click("Создать без согласования цены");
    assert.equal(calls.at(-1)[0],"/fresh/direct");
    assert.equal(calls.at(-1)[1].target,kind==="cover"?2:4);
    assert.ok(!calls.slice(start).some(([url])=>url.endsWith("/prepare")));
  }
  flushSync(()=>root.unmount());
  console.log('Product video: four targets, editing, quote and limit, saved cover to script and library');
})().catch(e=>{console.error(e);process.exitCode=1});
