'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const source=fs.readFileSync(__dirname+'/dist/app.js','utf8');

async function page(hash,status,readOnly=false,issues=[]){
  const nodes={},writes=[],reads=[];
  const element=key=>nodes[key]??={
    classList:{toggle(){},add(){}}, insertAdjacentHTML(_,s){this.innerHTML+=s;},
    showModal(){this.open=true;},close(){this.open=false;},scrollIntoView(){}
  };
  const files={
    'project.json':{data:{name:'示例',current:{week:1,day:1},readOnly}},
    'current/week01.json':{data:{kind:'week',week:1,goals:[],days:[1,2].map(day=>({day,status:'已完成',summary:'',goals:[],reports:[]}))}},
    'current/week01-handoff.json':{data:{kind:'week-handoff',week:1,status}}
  };
  const data={schemaVersion:2,projectPackageMaxBytes:100_000_000,projects:[{id:'demo',name:'示例',files,historyIssues:issues}]};
  const context=vm.createContext({
    document:{querySelector:element,addEventListener(){}}, window:{addEventListener(){}},location:{hash},
    setInterval(){},setTimeout(){},clearTimeout(){},structuredClone,crypto:require('node:crypto'),
    FormData:class { constructor(){return Object.entries({completed:'补记',summary:'摘要',status:'已完成'});} },
    async fetch(url,options={}){
      if(options.method==='PUT'){
        writes.push(JSON.parse(options.body));
        return {ok:false,json:async()=>({error:'周交接已定稿'})};
      }
      reads.push(url);
      if(url==='/api/integrity')return {ok:true,json:async()=>({projectCount:1,ok:!issues.length,issues}),headers:{get:()=>null}};
      if(url.endsWith('/export'))return {ok:false,json:async()=>({error:'历史文件不完整'})};
      return {ok:true,json:async()=>data,headers:{get:()=>'"version"'}};
    }
  });
  vm.runInContext(source,context);
  await new Promise(setImmediate);
  const html=()=>element('#page-actions').innerHTML+element('#view').innerHTML;
  assert.doesNotMatch(html(),/无法读取本地资料/);
  return {element,html,writes,reads,data,context,run:code=>vm.runInContext(code,context)};
}

test('an unavailable project never redirects the current editor to another project',async()=>{
  const view=await page('#overview','进行中');
  const original=view.data.projects[0];
  view.data.projects=[{...original,id:'other',name:'可用项目'}];
  view.data.projectIssues=[{projectId:'demo',path:'project.json',message:'缺少文件 <example>'}];
  await view.run('load(true)');
  assert.match(view.element('#project-notice').innerHTML,/demo.*project.json.*&lt;example&gt;/);
  assert.match(view.element('#project-select').innerHTML,/可用项目/);
  assert.doesNotMatch(view.html(),/记录今日交接/);
  assert.match(view.html(),/切换到可用项目/);
  view.element('#project-select').onchange({target:{value:'other'}});
  assert.match(view.html(),/记录今日交接/);
  view.data.projects=[];
  view.data.projectIssues.push({projectId:'other',path:'current/week01.json',message:'编码错误'});
  await view.run('load()');
  assert.match(view.html(),/没有可打开的项目/);
  assert.match(view.element('#project-notice').innerHTML,/检查资料完整性/);
  view.data.projects=[original];
  view.data.projectIssues=[];
  await view.run('load()');
  assert.equal(view.element('#project-notice').hidden,true);
  assert.match(view.html(),/记录今日交接/);
});

test('an invalid final handoff offers reopening instead of archiving',async()=>{
  const view=await page('#weeks','已完成');
  view.data.projects[0].handoffIssues=[{message:'仍有未完成的逻辑日'}];
  await view.run('load()');
  assert.match(view.element('#notice').innerHTML,/未完成的逻辑日.*编辑本周交接/);
  assert.doesNotMatch(view.html(),/归档本周并开始下一周|新增阶段交接/);
});

test('project import uses the advertised package limit and sends original bytes',async()=>{
  const view=await page('#overview','进行中');
  const input=view.element('#import-file');
  const file={size:5_250_000,text:async()=>JSON.stringify({schemaVersion:2,files:{'project.json':{name:'示例'}}})};
  await input.onchange({target:{files:[{...file,size:100_000_001}]}});
  assert.match(view.element('#toast').textContent,/100 MB/);
  await input.onchange({target:{files:[file]}});
  assert.match(view.element('#modal-title').textContent,/导入本地项目/);
  const fetch=view.context.fetch;
  let received;
  view.context.fetch=async(url,options)=>{
    if(url!=='/api/import')return fetch(url,options);
    received=options.body;
    return {ok:true,json:async()=>({id:'demo'}),headers:{get:()=>null}};
  };
  await view.element('#modal-form').onsubmit({preventDefault(){}});
  assert.equal(received,file);
});

test('desktop requests a strict export by project ID without passing displayed files',async()=>{
  const view=await page('#overview','进行中');
  const calls=[];
  view.context.window.pywebview={api:{export_project:async(...args)=>{calls.push(args);return {saved:true};}}};
  await view.run('exportProject()');
  assert.deepEqual(calls,[['demo']]);
  assert.match(view.element('#toast').textContent,/已导出/);
});

test('daily pages skip history and integrity results escape filenames and explain incomplete exports',async()=>{
  for(const hash of ['#overview','#week']){
    const daily=await page(hash,'进行中');
    assert.deepEqual(daily.reads,['/api/workspace?history=skip']);
    daily.run("actions['data-tools']()");
    assert.match(daily.element('#modal-body').innerHTML,/检查资料完整性/);
    await daily.run("actions['check-integrity']()");
    assert.match(daily.element('#modal-body').innerHTML,/未发现/);
  }
  const issue={projectId:'demo',path:'history/week<bad>.json',message:'文件有误'};
  const view=await page('#weeks','进行中',false,[issue]);
  assert.deepEqual(view.reads,['/api/workspace']);
  assert.match(view.html(),/新增阶段交接/);
  assert.match(view.element('#history-notice').innerHTML,/week&lt;bad&gt;/);
  await view.run("actions['check-integrity']()");
  assert.match(view.element('#modal-body').innerHTML,/demo\/正在使用文件\/history\/week&lt;bad&gt;.json/);
  assert.match(view.element('#modal-body').innerHTML,/文件有误/);
  await view.run("actions['export-project']()");
  assert.equal(view.reads.at(-1),'/api/projects/demo/export');
  assert.match(view.element('#save-error').textContent,/未导出项目/);
  assert.deepEqual(view.writes,[]);
});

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
