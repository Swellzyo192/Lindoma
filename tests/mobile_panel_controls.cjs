// Test the shipped panel's own listeners. No npm dependencies, network, or audio.
// The DOM and API are deliberately simulated; this is not a browser-layout test.
'use strict';
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const html = fs.readFileSync(require('node:path').join(__dirname, '../src/lindoma/ui/static/mobile-panel.html'), 'utf8');
const ids = {}, tabs = [], pages = [], actions = [], calls = [];
class Element {
  constructor() {
    this.dataset = {}; this.attrs = {}; this.children = []; this.events = {};
    this.className = ''; this.disabled = false; this.value = ''; this.textContent = '';
    this.classList = {
      add: x => {this.className = [...new Set([...this.className.split(/\s+/).filter(Boolean), x])].join(' ')},
      remove: x => {this.className = this.className.split(/\s+/).filter(c => c !== x).join(' ')},
      toggle: (x, on) => this.classList[on ? 'add' : 'remove'](x)
    };
  }
  setAttribute(k,v) {this.attrs[k] = v}
  append(...nodes) {this.children.push(...nodes)}
  replaceChildren(...nodes) {this.children = nodes}
  addEventListener(type, cb) {(this.events[type] ??= []).push(cb)}
  async fire(type='click') {assert(this.events[type]?.length, type); for(const cb of this.events[type]) await cb()}
}
for (const [,id] of html.matchAll(/\bid="([^"]+)"/g)) ids[id] = new Element();
for (const [,tab] of html.matchAll(/data-tab="([^"]+)"/g)) {
  const b = new Element(); b.dataset.tab = tab; tabs.push(b); pages.push(ids['tab-'+tab]);
}
for (const [,action] of html.matchAll(/<button[^>]+data-queue-action="([^"]+)"/g)) {
  const b = new Element(); b.dataset.queueAction = action; actions.push(b);
}
const document = {
  getElementById: k => ids[k], createElement: () => new Element(),
  createDocumentFragment: () => new Element(), createTextNode: x=>String(x),
  querySelectorAll: sel => ({'.tab-btn':tabs,'.tab-content':pages,'.lang-tab':ids.langTabs.children,'[data-queue-action]':actions})[sel]
};
let queue = [], fail = false, restrictHealth = false;
const fetch = async (path,options) => {
 calls.push({path,options});
 assert.equal(options.mode,'same-origin'); assert.equal(options.redirect,'error');
 assert(path.startsWith('/api/')); let body;
 if (path.startsWith('/api/voices')) body = [{id:'silero_ru_aidar',name:'Айдар',source:'silero',language:'ru'}, {id:'en-US-AvaMultilingualNeural',source:'edge',language:'en'}, {id:'en-US-Test',source:'edge',language:'en'}, {id:'de-DE-Test',source:'edge',language:'de'}];
 else if (path === '/api/queue/current') body = null;
 else if (path === '/api/queue') body = queue;
 else if (path === '/api/speak') {const data = JSON.parse(options.body); if(!fail) queue.push({voice:data.voice,text_length:data.text.length}); body={message:'queued'};}
 else if (path === '/api/health') body = {status:'ok',version:'0.5.0',queue_size:queue.length};
 else if (actions.some(a=>path === '/api/queue/'+a.dataset.queueAction)) {if(path.endsWith('/clear') || path.endsWith('/skip')) queue=[];body={message:path};}
 else throw Error(path);
 return {ok:!fail && !(restrictHealth && path === '/api/health'),status:fail?503:restrictHealth?403:200,json:async()=>body};
};
vm.runInNewContext(html.match(/<script>([\s\S]*?)<\/script>/)[1],{document,fetch,AbortSignal,
 setInterval:()=>1,setTimeout:()=>1,clearTimeout(){}});
const flush = () => new Promise(resolve=>setImmediate(resolve));
(async()=>{
 await flush();
 assert.equal(tabs.length,3); assert.equal(actions.length,4); assert.equal(ids.langTabs.children.length,5);
 for(const b of tabs) {await b.fire();assert(pages.find(x=>x===ids['tab-'+b.dataset.tab]).className.includes('active'));
 assert.equal(tabs.filter(n=>n.attrs['aria-pressed']==='true').length,1);}
 const [all,ru,en,both,de]=ids.langTabs.children;
 const shown=()=>ids.voiceSelect.children.flatMap(group=>group.children.map(option=>option.value));
 const pressed=()=>ids.langTabs.children.filter(b=>b.attrs['aria-pressed']==='true').map(b=>b.textContent);
 assert.deepEqual(ids.langTabs.children.map(b=>b.textContent),['ALL','RU','EN','RU+EN','DE']);
 assert.deepEqual(pressed(),['ALL']);assert.equal(shown().length,4);
 await ru.fire();await de.fire();
 assert.deepEqual(pressed(),['RU','DE']);assert.deepEqual(shown(),['silero_ru_aidar','de-DE-Test']);
 await de.fire();await both.fire();
 assert.deepEqual(shown(),['silero_ru_aidar','en-US-AvaMultilingualNeural']);
 ids.voiceSelect.value='en-US-Test';await en.fire();
 assert.deepEqual(ids.voiceSelect.children.flatMap(g=>g.children).filter(o=>o.selected).map(o=>o.value),['en-US-Test']);
 ids.voiceSelect.value='';await all.fire();
 assert.deepEqual(pressed(),['ALL']);assert.equal(shown().length,4);
 await ids.speakBtn.fire(); assert.match(ids.toast.textContent,/select a voice/i);
 ids.voiceSelect.value='silero_ru_aidar'; await ids.speakBtn.fire(); assert.match(ids.toast.textContent,/enter some text/i);
 ids.volumeSlider.value='0'; await ids.volumeSlider.fire('input'); assert.equal(ids.volDisplay.textContent,'0%');
 ids.speakText.value='тест'; await ids.speakBtn.fire();await flush();
 const req = calls.find(r=>r.path==='/api/speak');assert.equal(req.options.method,'POST');
 assert.equal(req.options.headers['Content-Type'],'application/json');assert.equal(JSON.parse(req.options.body).volume,0);
 assert.equal(ids.speakText.value,'');assert.equal(ids.queueCount.textContent,'1');
 for(const b of actions) {await b.fire(); await flush(); assert(calls.some(r=>r.path==='/api/queue/'+b.dataset.queueAction && r.options.method==='POST'));assert.equal(b.disabled,false);}
 await ids.healthCheck.fire();assert.match(ids.serverInfo.children[0].textContent,/ok/);
 restrictHealth=true;await ids.healthCheck.fire();assert.match(ids.serverInfo.children[0].textContent,/Access denied/);
 fail=true;ids.speakText.value='повтор';await ids.speakBtn.fire();assert.match(ids.toast.textContent,/503/);
 assert.equal(ids.speakText.value,'повтор');assert.equal(ids.speakBtn.disabled,false);
 console.log('PASS: 3 sections, several languages at once, voice/text/volume, queue input validation, 5 POST controls, health and recoverable errors (mock DOM/API).');
})().catch(err=>{console.error(err);process.exitCode=1;});
