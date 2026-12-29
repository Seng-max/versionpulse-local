'use strict';
const $=id=>document.getElementById(id);
const token=location.hash.slice(1)||sessionStorage.getItem('pulse');
if(token) sessionStorage.setItem('pulse',token);
history.replaceState(null,'',location.pathname);
let rows=[], groups=[], demo=false, current=[], report='', target=null, running=false, closed=false, serial=0;
const metrics={cpu_pct:['CPU 平均占用','%','个百分点'],rss_mib:['内存工作集',' MiB','MiB'],task_ms:['任务耗时 · 手填',' ms','ms']};
const fmt=v=>Number(v.toFixed(3)).toLocaleString('zh-CN',{maximumFractionDigits:3});
const key=r=>JSON.stringify([r.device,r.app,r.task,r.mode,r.power,r.seconds]);
const el=(tag,text,cls='')=>{
 const n=document.createElement(tag); n.className=cls; n.textContent=text;return n;
};
function notice(s=''){
 $('error').hidden=!s;$('error').textContent=s;
}
function failed(e){
 if($('capture').open)$('capture-error').textContent=e.message;
 else if($('timing').open)$('timing-error').textContent=e.message;
 else notice(e.message);
}
window.addEventListener('unhandledrejection',e=>failed(e.reason));
async function api(action,fields={}){
 let r;
 try{
  r=await fetch('/api/'+action,{method:'POST',headers:{'X-Pulse':token,'Content-Type':'application/json'},body:JSON.stringify(fields)});
 }catch{throw Error('本地服务已断开，请重新启动 VersionPulse。')}
 const body=await r.json();
 if(!r.ok)throw Error(body.error||'会话已失效，请通过启动窗口重新打开页面。');
 return body;
}
function options(id,values){
 $(id).replaceChildren(...values.map(([v,t])=>new Option(t,v)));
 $(id).disabled=values.length===0;
}
function save(name,text){
 const url=URL.createObjectURL(new Blob(['\ufeff'+text],{type:'text/plain;charset=utf-8'}));
 const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),5000);
}
function ask(title,detail,done){
 $('prompt').textContent=title;$('detail').textContent=detail;
 $('ok').onclick=()=>{$('confirm').close();done()};$('confirm').showModal();
}
function editTiming(r){
 $('which').textContent=[r.app,r.version,r.task,new Date(r.timestamp).toLocaleString('zh-CN')].join(' · ');
 $('edit_ms').value=r.task_ms??'';
 $('timing-error').textContent='';
 $('timing-form').onsubmit=async e=>{
   e.preventDefault();
   const previous=[$('a').value,$('b').value];
   const all=$('all').checked;
   await api('timing',{id:r.id,task_ms:$('edit_ms').value,demo});
   $('timing').close();
   const same=key(r)===key(current[0]);
   await load(false,key(r));
   if(same&&previous.every(v=>current.some(x=>x.version===v))){
     $('a').value=previous[0];$('b').value=previous[1];await compare();
   }
   $('all').checked=all;renderTable();
 };
 $('timing').showModal();$('edit_ms').focus();
}
function renderTable(){
 const list=$('all').checked?rows:current;
 $('total').textContent=list.length+' 条';
 $('history-msg').textContent=demo?'虚构数据，仅演示分析；导出可查看 CSV 列名。':'记录保存在本机。CSV 包含全部本机记录及导入数据。';
 const lines=list.map(r=>{
   const tr=document.createElement('tr');
   for(const v of [new Date(r.timestamp).toLocaleString('zh-CN',{hour12:false}),r.app+' · '+r.task,r.version,
       r.device+' / '+r.mode+' / '+r.power+' / '+r.seconds+'s',fmt(r.cpu_pct)+'%',fmt(r.rss_mib)+' MiB']){
     tr.append(el('td',v));
   }
   const time=el('td','');
   const duration=r.task_ms===null?'—':fmt(r.task_ms)+' ms';
   if(demo)time.textContent=duration;
   else{
    const edit=el('button',r.task_ms===null?'补录':duration,'edit-time');
    edit.title='编辑本次的任务耗时';edit.onclick=()=>editTiming(r);time.append(edit);
   }
   tr.append(time);
   const td=el('td','');
   if(!demo){
    const del=el('button','删除');
    del.onclick=()=>ask('删除这次采样？',r.app+' · '+r.task+' · '+r.timestamp+'。删除后不能恢复。',async()=>{
     await api('delete',{id:r.id});await load(false,key(r));
    });
    td.append(del);
   }
   tr.append(td);return tr;
 });
 $('data').replaceChildren(...lines);
}
async function load(source,prefer=''){
 notice();const rev=++serial;
 const data=await api('list',{demo:source});
 if(rev!==serial)return;
 demo=source;rows=data.rows;
 $('live').setAttribute('aria-pressed',String(!demo));$('demo').setAttribute('aria-pressed',String(demo));
 $('source').textContent=demo?'示例 · 虚构':'本机库';$('source').className='chip'+(demo?' demo':'');
 $('export').disabled=!rows.length;
 $('all').checked=false;
 groups=[...new Map(rows.map(r=>[key(r),r])).values()];
 options('group',groups.map((r,i)=>[i,r.app+' · '+r.task+' · '+r.mode+' · '+r.power+' · '+r.seconds+'s · '+r.device]));
 const i=groups.findIndex(r=>key(r)===prefer);
 if(i>=0)$('group').selectedIndex=i;
 await group();
}
async function group(){
 const ref=groups[$('group').selectedIndex];
 $('conditions').replaceChildren();
 current=ref?rows.filter(r=>key(r)===key(ref)):[];
 if(ref){
   for(const [k,v] of [['应用',ref.app],['任务',ref.task],['设备',ref.device],['启动背景',ref.mode],['供电 / 窗口',ref.power+' · '+ref.seconds+' 秒']]){
     const row=el('div','','row');row.append(el('span',k),el('b',v));$('conditions').append(row);
   }
 }
 const vs=[...new Set(current.map(r=>r.version))].sort((a,b)=>a.localeCompare(b,'en',{numeric:true}));
 const choices=vs.map(v=>[v,v]);
 options('a',choices);options('b',choices);
 $('b').selectedIndex=vs.length-1;
 renderTable();await compare();
}
function chart(pair){
 const values=pair.flatMap(g=>g.values);
 const lo=Math.min(...values),hi=Math.max(...values);
 const gap=Math.max((hi-lo)*.15,hi*.008,.001),left=Math.max(0,lo-gap),right=hi+gap;
 const x=v=>15+290*(v-left)/(right-left);
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
 svg.setAttribute('viewBox','0 0 320 104');svg.setAttribute('aria-hidden','true');
 function node(type,attrs,text=''){
   const n=document.createElementNS(svg.namespaceURI,type);
   for(const k in attrs)n.setAttribute(k,attrs[k]);n.textContent=text;svg.append(n);
 }
 for(let i=0;i<=4;i++){
  const p=15+290*i/4;
  node('line',{x1:p,x2:p,y1:4,y2:82,stroke:'#e1e9f2','stroke-dasharray':'3 3'});
  if(i%2===0)node('text',{x:p,y:100,fill:'#586e87','font-size':11,'text-anchor':['start','middle','end'][i/2]},fmt(left+i*(right-left)/4));
 }
 pair.forEach((g,i)=>{
   const y=21+i*42,ink=['#385cd9','#038672'][i];
   node('line',{x1:15,x2:305,y1:y,y2:y,stroke:'#e1e9f2'});
   if(!g.values.length)return;
   node('rect',{x:x(g.low),y:y-13,width:Math.max(1,x(g.high)-x(g.low)),height:26,rx:6,fill:ink,opacity:.16});
   g.values.forEach((v,j)=>node('circle',{cx:x(v),cy:y+([0,-4,4][j%3]),r:3.8,fill:ink,opacity:.78}));
   node('line',{x1:x(g.mid),x2:x(g.mid),y1:y-16,y2:y+16,stroke:ink,'stroke-width':2.5});
 });
 return svg;
}
function metric(name,result,vs){
 const [label,unit,dUnit]=metrics[name];
 const card=el('section','','card metric'),header=el('div','','row');
 const delta=result.delta===null?'—':(result.delta>0?'+':'')+fmt(result.delta);
 header.append(el('h2',label),el('span',result.label,'chip'));
 const heading=el('div',delta+' ','delta');heading.append(el('small',dUnit));
 const top=el('div','','metric-top');top.append(header,heading);card.append(top);
 if(name==='task_ms'){
   card.classList.add('duration');
   top.append(el('small','有效值 A '+result.counts[0]+' 次 · B '+result.counts[1]+' 次'));
 }
 if(result.counts.some(Boolean))card.append(chart(result.pair));
 else card.append(el('p','每版至少补录 5 个有效值。空值不计为 0。'));
 const stats=el('div','','numbers');
 for(const text of ['版本','中位数','中间 50%'])stats.append(el('small',text));
 report+='\n'+label+' · B − A = '+delta+' '+dUnit+' · '+result.label+'\n';
 result.pair.forEach((g,i)=>{
   const v=el('span',vs[i]);v.prepend(el('i','','dot '+(i?'b':'a')));
   const range=g.mid===null?'—':fmt(g.low)+' – '+fmt(g.high);
   const mid=g.mid===null?'—':fmt(g.mid)+unit;
   stats.append(v,el('span',mid),el('span',range));
   report+=vs[i]+'：中位数 '+mid+'，中间 50% '+range+unit+'，样本数 '+g.values.length+'\n';
 });
 card.append(stats);return card;
}
function empty(title,msg){
 const div=el('div','','card empty');div.append(el('h2',title),el('p',msg));
 const btn=el('button',demo?'查看本机记录':'查看示例数据');
 btn.onclick=()=>load(!demo);div.append(btn);$('output').replaceChildren(div);
}
async function compare(){
 const rev=++serial;$('report').disabled=true;
 const a=$('a').value,b=$('b').value,r=current[0];
 if(!r)return empty('先记录更新前的表现','读取进程 ID 并采集第一个版本，或导入已有 CSV。');
 if(a===b){
   const candidates=rows.filter(x=>x.app===r.app&&x.version!==a);
   const names={device:'设备',task:'任务标签',mode:'启动背景',power:'供电',seconds:'窗口时长'};
   const diffs=candidates.map(x=>Object.keys(names).filter(k=>r[k]!==x[k])).sort((x,y)=>x.length-y.length);
   const hint=!diffs.length?'目前只有一个版本，请先保留基线，升级后以相同条件再采样。':
     !diffs[0].length?'基线 A 和对比 B 选中了同一版本。请在任一版本菜单中选择另一个版本。':
     '最接近的另一个版本仍有不同的条件：'+diffs[0].map(k=>names[k]).join('、')+'。请按相同条件补采，或勾选「显示所有条件」核对。';
   return empty('需要两个不同版本',hint);
 }
 if(r.power==='未知')return empty('供电状态未知','只保留样本，不做版本比较。请在采集时确认供电条件。');
 const data=await api('compare',{demo,sample:r.id,a,b});
 if(rev!==serial)return;
 report='VersionPulse / '+(demo?'虚构示例数据':'本机库（含导入）')+'\n生成时间：'+new Date().toISOString()+'\n'+
   [r.device,r.app,r.task,r.mode,r.power,r.seconds+' 秒'].join(' · ')+'\n版本 A: '+a+' → B: '+b+'\n';
 const cards=el('div','','metrics');for(const n in metrics)cards.append(metric(n,data[n],[a,b]));
 const note=el('div','','note');
 const line='基线 '+data.counts[0]+' 次 / 对比 '+data.counts[1]+' 次 · 未纳入其他条件或版本 '+data.excluded+' 次';
 const info='圆点是单次采样，色带为中间 50%，竖线为中位数。B − A 仅供观察；各指标每版需 5 个有效值。';
 note.append(el('b',line),el('div',info));$('output').replaceChildren(cards,note);
 report+='\n'+line+'\n'+info+'\n单进程，不含子进程；CPU 按整机逻辑核心归一，内存为窗口内每秒采样中位数。\n任务耗时为独立计时后手填，不是自动采集启动耗时。缺失值不计入该项。\n中间区间是含端点插值的 P25–P75，不是置信区间。请人工确认工作量一致。\n\n记录明细（UTC，版本，CPU %，内存 MiB，任务耗时 ms，ID）\n';
 for(const x of current.filter(r=>r.version===a||r.version===b))report+=[x.timestamp,x.version,x.cpu_pct,x.rss_mib,x.task_ms??'—',x.id].join('   ')+'\n';
 $('report').disabled=false;
}
$('a').onchange=$('b').onchange=compare;$('group').onchange=group;
$('demo').onclick=()=>load(true);$('live').onclick=()=>load(false);$('all').onchange=renderTable;
$('export').onclick=async()=>save('VersionPulse-'+(demo?'demo':'samples')+'.csv',(await api('export',{demo})).csv);
$('report').onclick=()=>save('VersionPulse-report.txt',report);
$('upload').onclick=()=>$('csv').click();
$('csv').onchange=async()=>{
 const file=$('csv').files[0];if(!file)return;$('csv').value='';
 if(file.size>3800000)throw Error('CSV 过大，请分批导入');
 const text=await file.text();
 ask('将 CSV 合并到本机记录？','保留原记录，重复 ID 同值跳过，冲突时整批取消。请只导入真实记录，并确认设备代号可信。',async()=>{
   const r=await api('import',{text});await load(false);notice('成功导入 '+r.count+' 条新记录。');
 });
};
document.querySelectorAll('.close').forEach(btn=>btn.onclick=()=>btn.closest('dialog').close());
$('help').onclick=()=>$('manual').showModal();
$('record').onclick=()=>{$('capture-error').textContent='';$('capture').showModal()};
$('pid').oninput=()=>{target=null;$('sampleform').hidden=true};
$('apps').onclick=async()=>{
 const data=await api('apps');
 options('picker',[['','选择窗口进程'],...data.apps.map(([pid,name])=>[pid,name+' · '+pid])]);
 $('picker').hidden=false;
};
$('picker').onchange=()=>{
 $('pid').value=$('picker').value;$('pid').oninput();
 if($('pid').value)$('read').click();
};
$('capture').onclose=()=>{options('picker',[]);$('picker').hidden=true};
$('read').onclick=async()=>{
 $('capture-error').textContent='';$('sampleform').hidden=true;
 const pid=Number($('pid').value),r=await api('read',{pid});
 if(pid!==Number($('pid').value))return;
 target=r;$('app').value=r.app;$('version').value=r.version;$('version').readOnly=!!r.version;
 $('power').value=r.power==='未知'?'':r.power;$('power').disabled=r.power!=='未知';
 $('sampleform').hidden=false;
};
$('sampleform').onsubmit=async e=>{
 e.preventDefault();
 const fields={...target};
 for(const k of ['version','task','mode','power','seconds','task_ms'])fields[k]=$(k).value.trim();
 $('start').disabled=true;
 try{
   await api('start',fields);
   $('task_ms').value='';$('capture').close();running=true;await load(false);await statusTick();
 }finally{$('start').disabled=false}
};
async function statusTick(){
 if(closed)return;
 const s=await api('status');if(closed)return;
 $('record').disabled=s.left!==null;$('sampling').hidden=s.left===null;
 if(s.left!==null){running=true;$('timer').textContent='正在采样 '+(target?.app||'')+' · 还剩 '+s.left+' 秒'}
 else if(running){
   running=false;await load(false);notice(s.message);
 }
}
$('cancel').onclick=()=>api('stop');
$('quit').onclick=()=>ask('退出 VersionPulse？','进行中的采样会取消，已保存的样本会保留。',async()=>{
 closed=true;await api('quit');sessionStorage.removeItem('pulse');
 document.body.replaceChildren(el('div','VersionPulse 已退出，现在可以关闭这个标签页。','empty'));
});
async function boot(){
 const data=await api('list');
 await load(!data.rows.length);
 await statusTick();
 const poll=async()=>{
   if(closed)return;
   try{await statusTick();setTimeout(poll,running?550:1500)}
   catch(e){if(!closed)failed(e)}
 };
 setTimeout(poll,1000);
}
boot();
