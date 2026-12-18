'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const source=fs.readFileSync(__dirname+'/dist/app.js','utf8');

async function page(hash,status,readOnly=false){
  const nodes={},writes=[];
  const element=key=>nodes[key]??={
    classList:{toggle(){},add(){}}, insertAdjacentHTML(_,s){this.innerHTML+=s;},
    showModal(){this.open=true;},close(){this.open=false;},scrollIntoView(){}
  };
  const files={
    'project.json':{data:{name:'示例',current:{week:1,day:1},readOnly}},
    'current/week01.json':{data:{kind:'week',week:1,goals:[],days:[1,2].map(day=>({day,status:'已完成',summary:'',goals:[],reports:[]}))}},
    'current/week01-handoff.json':{data:{kind:'week-handoff',week:1,status}}
  };
  const data={schemaVersion:2,projects:[{id:'demo',name:'示例',files}]};
  const context=vm.createContext({
    document:{querySelector:element,addEventListener(){}}, window:{addEventListener(){}},location:{hash},
    setInterval(){},setTimeout(){},clearTimeout(){},structuredClone,crypto:require('node:crypto'),
    FormData:class { constructor(){return Object.entries({completed:'补记',summary:'摘要',status:'已完成'});} },
    async fetch(url,options){
      if(options.method==='PUT'){
        writes.push(JSON.parse(options.body));
        return {ok:false,json:async()=>({error:'周交接已定稿'})};
      }
      return {ok:true,json:async()=>data,headers:{get:()=>'"version"'}};
    }
  });
  vm.runInContext(source,context);
  await new Promise(setImmediate);
  const html=()=>element('#page-actions').innerHTML+element('#view').innerHTML;
  assert.doesNotMatch(html(),/无法读取本地资料/);
  return {element,html,writes,run:code=>vm.runInContext(code,context)};
}

test('final handoff disables all day editing paths but still allows reopening and archiving',async()=>{
  for(const hash of ['#overview','#week','#weeks']){
    const view=await page(hash,'已完成');
    assert.match(view.element('#notice').innerHTML,/编辑本周交接/);
    assert.doesNotMatch(view.html(),/记录今日交接|新增逻辑日|编辑计划与状态|设为当前日|新增阶段交接/);
    if(hash==='#weeks')assert.match(view.html(),/归档本周并开始下一周/);
    view.run("actions['edit-current-handoff']()");
    assert.match(view.element('#modal-title').textContent,/Week 01 · 编辑周交接/);
  }
  const readOnly=await page('#weeks','已完成',true);
  assert.doesNotMatch(readOnly.element('#notice').innerHTML+readOnly.html(),/编辑本周交接|编辑周交接|归档本周/);
  const draft=await page('#week','进行中');
  assert.match(draft.html(),/新增阶段交接/);
  assert.match(draft.html(),/设为当前日/);
});

test('a rejected save shows an inline message and retry does not append twice',async()=>{
  const view=await page('#overview','进行中');
  assert.match(view.html(),/记录今日交接/);
  view.run("actions['today-report']()");
  for(let i=0;i<2;i++)await view.element('#modal-form').onsubmit({preventDefault(){}});
  assert.equal(view.element('#modal').open,true);
  assert.equal(view.element('#save-error').hidden,false);
  assert.match(view.element('#save-error').textContent,/定稿/);
  assert.deepEqual(view.writes.map(w=>w.days[0].reports.length),[1,1]);
});
