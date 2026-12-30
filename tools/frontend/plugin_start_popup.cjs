// Click the shipped popup with a deferred tab reply and a sleeping service worker.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {read, flush} = require('./plugin_regression.cjs');

async function test() {
  const nodes = new Map(), timers = new Map(), requests = [];
  let timerId = 0, connected = false, replyToStatus;
  function element(id) {
    if (!nodes.has(id)) nodes.set(id, {textContent: '', disabled: false});
    return nodes.get(id);
  }
  const chrome = {
    runtime: {sendMessage(m, callback) {
      if (m.type === 'rec_state') callback({on: false});
      // The worker never replies to /me.
    }},
    storage: {local: {get: async () => ({})}},
    tabs: {
      query: async () => [{id: 7, url: 'https://seller.wildberries.ru/'}],
      async sendMessage(id, message, target) {
        assert.equal(id, 7); assert.equal(target.frameId, 0);
        requests.push(message.type);
        if (message.type === 'entry_reorder') {
          assert.deepEqual(JSON.parse(JSON.stringify(message.ranges)), [['2026-12-02','2026-12-02'],['2026-12-08','2026-12-09']]);
          return {running:false, text:'Отчёты загружены'};
        }
        if (!connected) throw Error('fixture tab without content script');
        if (message.type === 'entry_now') return {running: true, text: 'Проверяю подключение…'};
        return new Promise(resolve => {replyToStatus = resolve;});
      }
    }
  };
  function fire(delay) {
    const entry = [...timers].find(([, value]) => value.delay === delay);
    assert.ok(entry); timers.delete(entry[0]); entry[1].fn();
  }
  vm.runInNewContext(read('popup.js'), {
    document: {getElementById: element}, chrome,
    setTimeout(fn, delay) {timers.set(++timerId, {fn, delay}); return timerId;},
    clearTimeout(id) {timers.delete(id);}
  });
  fire(25000); await flush();
  assert.match(element('who').textContent, /не отвечает/);
  await element('now').onclick();
  assert.match(element('nowst').textContent, /Обновите страницу/);
  connected = true;
  const click = element('now').onclick();
  await flush();
  assert.match(element('nowst').textContent, /Проверяю/);
  await element('now').onclick();
  fire(1000); await flush();
  replyToStatus({running: false, bad: true, text: 'Плагин не подключён. Введите код.'});
  await click;
  assert.match(element('nowst').textContent, /Введите код/);
  assert.equal(element('nowst').className, 'err');
  assert.equal(element('now').disabled, false);
  assert.deepEqual(requests, ['entry_now', 'entry_now', 'entry_status']);
  element('entryFrom').value='2026-12-02'; element('entryFrom').onchange();
  element('addDates').onclick();
  element('entryFrom').value='2026-12-08'; element('entryFrom').onchange();
  element('entryTo').value='2026-12-09';
  await element('reorder').onclick();
  assert.equal(element('nowst').textContent,'Отчёты загружены');
}
test().then(() => console.log('Manual popup startup scenarios PASS')).catch(e => {console.error(e); process.exitCode = 1;});
