'use strict';
const $ = id => document.getElementById(id);
const data = JSON.parse($('payload').textContent);
const rows = data.rows;
const DAY = 86400000;
const NS = 'http://www.w3.org/2000/svg';
const pct = x => Number.isFinite(x) ? `${(x * 100).toFixed(2)}%` : '—';
const num = x => Number.isFinite(x) ? x.toLocaleString('zh-CN', {maximumFractionDigits:2}) : '—';
const date = r => r.time.slice(0,10);
const stamp = r => r.time.slice(0,19).replace('T',' ');
const mean = xs => xs.length ? xs.reduce((a,b)=>a+b,0)/xs.length : NaN;
const ratio = (a,b) => Number.isFinite(a) && Number.isFinite(b) && b > 0 ? a/b : NaN;
const last = xs => xs[xs.length-1];
const node = (tag,text) => { const e=document.createElement(tag); if(text!==undefined)e.textContent=text; return e; };
const svgNode = (tag,attrs,parent,text) => {
  const el=document.createElementNS(NS,tag);
  for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);
  if(text!==undefined)el.textContent=text;
  parent.append(el);return el;
};
const series = (name,values,color='blue',dash='') => ({name,values,color,dash});
let lo=0, hi=rows.length-1, view='monthly', page=0;
const hidden=new Set();

// 统计与图表使用同一段样本。全区间包含启动交易的成本，局部区间从首个样本开始。
function stats(rs, base) {
  let peak=base, peakTime=rs[0].time, worst=0, peakAt=peakTime, troughAt=peakTime;
  const dd=rs.map(r=>{
    if(r.equity>=peak){peak=r.equity;peakTime=r.time;}
    const d=ratio(r.equity,peak)-1;
    if(d<worst){worst=d;peakAt=peakTime;troughAt=r.time;}
    return d;
  });
  const ret=ratio(last(rs).equity,base)-1;
  const years=(Date.parse(last(rs).time)-Date.parse(rs[0].time))/DAY/365;
  const annual=years>0&&ret>=-1 ? (1+ret)**(1/years)-1 : NaN;
  const days=[...new Map(rs.map(r=>[date(r),r])).values()];
  const daily=days.slice(1).map((r,i)=>Date.parse(date(r))-Date.parse(date(days[i]))===DAY ? ratio(r.equity,days[i].equity)-1 : NaN).filter(Number.isFinite);
  const period=rs.slice(1).map((r,i)=>ratio(r.equity,rs[i].equity)-1).filter(Number.isFinite);
  const avg=mean(daily), sd=daily.length>1 ? Math.sqrt(daily.reduce((a,x)=>a+(x-avg)**2,0)/(daily.length-1)) : NaN;
  const wins=period.filter(x=>x>0), losses=period.filter(x=>x<0);
  let bestRun=0,worstRun=0,w=0,l=0;
  let bestPeriod=0,worstPeriod=0;
  for(const p of period){
    w=p>0?w+1:0;l=p<0?l+1:0;
    bestRun=Math.max(bestRun,w);worstRun=Math.max(worstRun,l);
    bestPeriod=Math.max(bestPeriod,p);worstPeriod=Math.min(worstPeriod,p);
  }
  return {dd,worst,peakAt,troughAt,ret,annual,years,sharpe:ratio(avg,sd)*Math.sqrt(365),calmar:ratio(annual,-worst),
    dayWin:ratio(daily.filter(x=>x>0).length,daily.length), ulcer:Math.sqrt(mean(dd.map(x=>x*x))), wins,losses,period,bestRun,worstRun,sd,bestPeriod,worstPeriod};
}

// 每张图只有一个左侧纵轴；回撤用单独的右侧 0%～-100% 刻度，从顶部向下填充。
function plot(id,title,rs,lines,{format=num,log=false,zero=false}={}) {
  const root=$(id);root.replaceChildren(node('h3',title));
  if(lines.length>1){
    const legend=node('div');legend.className='legend';
    for(const s of lines){
      const key=id+s.name,b=node('button',s.name), mark=node('i');
      mark.style.setProperty('--series',`var(--${s.color})`);mark.style.borderTopStyle=s.dash?'dashed':'solid';b.prepend(mark);
      b.setAttribute('aria-pressed',String(!hidden.has(key)));
      b.onclick=()=>{hidden.has(key)?hidden.delete(key):hidden.add(key);plot(id,title,rs,lines,{format,log,zero});root.querySelectorAll('button')[lines.indexOf(s)].focus();};legend.append(b);
    }
    root.append(legend);
  }
  const active=lines.filter(s=>!hidden.has(id+s.name));
  const left=active.filter(s=>s.axis!=='right');
  const right=active.filter(s=>s.axis==='right');
  if(!active.length){root.append(node('p','区间内没有可绘制的样本。'));return;}
  const transform=v=>Number.isFinite(v)&&(!log||v>0)?(log?Math.log(v):v):NaN;
  let min=zero?0:Infinity,max=zero?0:-Infinity;
  for(const s of left)for(const v of s.values){const n=transform(v);if(Number.isFinite(n)){min=Math.min(min,n);max=Math.max(max,n);}}
  if(!left.length||!Number.isFinite(min)||!Number.isFinite(max)){min=0;max=1;}
  if(min===max){const pad=Math.abs(min)*.03||.01;min-=pad;max+=pad;}
  const wrap=node('div');wrap.className='chart';root.append(wrap);
  const W=Math.max(280,Math.floor(root.clientWidth));
  // 高度随图宽变化：宽屏下主图接近参考网页的大图高度
  const H=id==='navChart'?Math.round(Math.min(820,Math.max(440,W*0.4))):Math.round(Math.min(240,Math.max(160,W*0.14)));
  const R=id==='navChart'?60:22, L=80, T=20, B=H-40;
  const svg=svgNode('svg',{viewBox:`0 0 ${W} ${H}`,tabindex:'0',role:'img','aria-label':`${title}，按左右方向键读值`},wrap);
  const x0=Date.parse(rs[0].time), x1=Date.parse(last(rs).time);
  const xs=rs.map(r=>L+(x1===x0?.5:(Date.parse(r.time)-x0)/(x1-x0))*(W-L-R));
  const y=n=>B-(n-min)/(max-min)*(B-T);
  const label=(x,Y,text,anchor)=>svgNode('text',{x,y:Y,fill:'var(--muted)','font-size':13,'text-anchor':anchor},svg,text);
  if(left.length){
    for(let i=0;i<=3;i++){const n=min+(max-min)*i/3,Y=y(n);svgNode('line',{x1:L,x2:W-R,y1:Y,y2:Y,stroke:'var(--grid)'},svg);label(L-6,Y+4,format(log?Math.exp(n):n),'end');}
  } else {
    for(let i=0;i<=4;i++){const Y=T+(B-T)*i/4;svgNode('line',{x1:L,x2:W-R,y1:Y,y2:Y,stroke:'var(--grid)'},svg);}
  }
  const ticks=W<520?2:Math.min(9,Math.max(4,Math.round(W/230)));
  for(let i=0;i<ticks;i++){const f=i/(ticks-1);label(L+f*(W-L-R),H-12,new Date(x0+(x1-x0)*f).toISOString().slice(0,10),i===0?'start':i===ticks-1?'end':'middle');if(x0===x1)break;}
  // 回撤参考右轴：0% 在顶部，-100% 在底部，不参与左轴缩放
  const ydd=v=>T+Math.min(1,Math.max(0,-v))*(B-T);
  if(right.length){
    for(const v of [0,-0.25,-0.5,-0.75,-1])label(W-4,ydd(v)+4,pct(v),'end');
  }
  for(const s of right){
    const fillParts=[], lineParts=[];
    let seg=[];
    const flush=()=>{
      if(!seg.length)return;
      lineParts.push(seg.map((p,i)=>`${i?'L':'M'}${p[0].toFixed(2)},${p[1].toFixed(2)}`).join(''));
      fillParts.push(`M${seg[0][0].toFixed(2)},${T}L${seg.map(p=>`${p[0].toFixed(2)},${p[1].toFixed(2)}`).join('L')}L${last(seg)[0].toFixed(2)},${T}Z`);
      seg=[];
    };
    s.values.forEach((v,i)=>{if(!Number.isFinite(v)){flush();return;}seg.push([xs[i],ydd(v)]);});
    flush();
    svgNode('path',{d:fillParts.join(''),fill:`var(--${s.color})`,'fill-opacity':.2,stroke:'none',pointerEvents:'none'},svg);
    svgNode('path',{d:lineParts.join(''),fill:'none',stroke:`var(--${s.color})`,'stroke-width':1.8,pointerEvents:'none'},svg);
  }
  // 曲线与坐标轴围成的面积：以 y=0 的轴为基线；0 不在纵轴范围内（如对数刻度）时填充到图底。
  // 实线为策略本体，填充颜色；虚线为参照/绝对值，不填充，避免多层叠色。
  const baseY=y(Math.min(Math.max(0,min),max));
  const leftPaths=left.map(s=>{
    const lineParts=[], fillParts=[];
    let seg=[];
    const flush=()=>{
      if(!seg.length)return;
      lineParts.push(seg.map((p,i)=>`${i?'L':'M'}${p[0].toFixed(2)},${p[1].toFixed(2)}`).join(''));
      fillParts.push(`M${seg[0][0].toFixed(2)},${baseY.toFixed(2)}L${seg.map(p=>`${p[0].toFixed(2)},${p[1].toFixed(2)}`).join('L')}L${last(seg)[0].toFixed(2)},${baseY.toFixed(2)}Z`);
      seg=[];
    };
    s.values.forEach((v,i)=>{const n=transform(v);if(!Number.isFinite(n)){flush();return;}seg.push([xs[i],y(n)]);});
    flush();
    return {s,line:lineParts.join(''),fill:fillParts.join('')};
  });
  for(const {s,fill} of leftPaths){
    if(s.dash||!fill)continue;
    svgNode('path',{d:fill,fill:`var(--${s.color})`,'fill-opacity':.12,stroke:'none',pointerEvents:'none'},svg);
  }
  for(const {s,line} of leftPaths){
    const color=`var(--${s.color})`;
    svgNode('path',{d:line,fill:'none',stroke:color,'stroke-width':2.5,'stroke-dasharray':s.dash},svg);
    // 只有一个点时路径画不出线，补一个圆点
    if(s.values.filter(v=>Number.isFinite(transform(v))).length===1){
      const i=s.values.findIndex(v=>Number.isFinite(transform(v)));
      svgNode('circle',{cx:xs[i],cy:y(transform(s.values[i])),r:5,fill:color},svg);
    }
  }
  const hair=svgNode('line',{y1:T,y2:B,stroke:'var(--muted)',visibility:'hidden','stroke-dasharray':'3 3',pointerEvents:'none'},svg);
  const tip=node('div');tip.className='tip';tip.hidden=true;wrap.append(tip);
  let focus=0;
  function show(i){focus=i;hair.setAttribute('x1',xs[i]);hair.setAttribute('x2',xs[i]);hair.setAttribute('visibility','visible');
    tip.textContent=stamp(rs[i])+' UTC\n'+active.map(s=>`${s.name}  ${(s.format||format)(s.values[i])}`).join('\n');tip.hidden=false;
    tip.style.left=`${Math.max(0,Math.min(xs[i]+10,W-tip.offsetWidth))}px`;svg.setAttribute('aria-label',`${title} ${tip.textContent}`);}
  function clear(){tip.hidden=true;hair.setAttribute('visibility','hidden');}
  svg.onpointermove=e=>{const box=svg.getBoundingClientRect(), x=(e.clientX-box.left)*W/box.width;let a=0,b=xs.length-1;while(a<b){const m=(a+b)>>1;if(x>(xs[m]+xs[m+1])/2)a=m+1;else b=m;}show(a);};
  svg.onpointerleave=clear;svg.onfocus=()=>show(focus);svg.onblur=clear;
  svg.onkeydown=e=>{if(!['ArrowLeft','ArrowRight','Home','End','Escape'].includes(e.key))return;e.preventDefault();if(e.key==='Escape'){clear();return;}show(e.key==='Home'?0:e.key==='End'?xs.length-1:Math.max(0,Math.min(xs.length-1,focus+(e.key==='ArrowRight'?1:-1))));};
}

// ---- 一体式区间缩略图：缩略图 + 左右手柄 + 可拖动选区 ----
let brush = null;
function nearestIndex(clientX){
  const box=brush.svg.getBoundingClientRect();
  const x=(clientX-box.left)*brush.W/box.width;
  const t=brush.x0+(x/brush.W)*(brush.x1-brush.x0);
  const times=brush.times;
  let a=0,b=times.length-1;
  while(a<b){const m=(a+b)>>1;if(times[m]<t)a=m+1;else b=m;}
  if(a>0 && Math.abs(times[a-1]-t)<Math.abs(times[a]-t)) a--;
  return a;
}
function updateBrush(){
  if(!brush)return;
  const {bx,sel,maskL,maskR,left,right,mid,n}=brush;
  const pLo=bx(lo), pHi=bx(hi);
  sel.setAttribute('x',pLo); sel.setAttribute('width',Math.max(1,pHi-pLo));
  maskL.setAttribute('x',0); maskL.setAttribute('width',pLo);
  maskR.setAttribute('x',pHi); maskR.setAttribute('width',Math.max(0,brush.W-pHi));
  const hw=14;
  left.setAttribute('x',pLo-hw/2); right.setAttribute('x',pHi-hw/2);
  mid.setAttribute('x',pLo+hw/2); mid.setAttribute('width',Math.max(0,pHi-pLo-hw));
  left.setAttribute('aria-valuemax',hi); left.setAttribute('aria-valuenow',lo); left.setAttribute('aria-valuetext',date(rows[lo]));
  right.setAttribute('aria-valuemin',lo); right.setAttribute('aria-valuenow',hi); right.setAttribute('aria-valuetext',date(rows[hi]));
}
function buildBrush(){
  const root=$('brush'); root.replaceChildren();
  const W=Math.max(280,Math.floor(root.clientWidth||900)), H=72;
  const svg=svgNode('svg',{viewBox:`0 0 ${W} ${H}`,role:'group','aria-label':'观察区间缩略图：拖动两端调整起止，拖动选区平移'},root);
  const n=rows.length;
  const times=rows.map(r=>Date.parse(r.time));
  const x0=times[0], x1=times[n-1];
  const bx=i=>x1===x0?W/2:(times[i]-x0)/(x1-x0)*W;
  const values=rows.map(r=>r.equity);
  const vmin=Math.min(...values), vmax=Math.max(...values), span=(vmax-vmin)||1;
  const by=v=>H-8-(v-vmin)/span*(H-16);
  const pts=values.map((v,i)=>`${i?'L':'M'}${bx(i).toFixed(1)},${by(v).toFixed(1)}`).join('');
  svgNode('path',{d:`${pts}L${bx(n-1).toFixed(1)},${H}L0,${H}Z`,fill:'var(--blue)','fill-opacity':.12,stroke:'none',pointerEvents:'none'},svg);
  svgNode('path',{d:pts,fill:'none',stroke:'var(--blue)','stroke-width':1.6,'stroke-opacity':.55,pointerEvents:'none'},svg);
  // 选区外压暗
  const maskL=svgNode('rect',{y:0,height:H,fill:'var(--bg)','fill-opacity':.72,pointerEvents:'none'},svg);
  const maskR=svgNode('rect',{y:0,height:H,fill:'var(--bg)','fill-opacity':.72,pointerEvents:'none'},svg);
  const sel=svgNode('rect',{y:0,height:H,fill:'var(--blue)','fill-opacity':.10,stroke:'var(--blue)','stroke-width':1.4,pointerEvents:'none'},svg);
  const mid=svgNode('rect',{y:0,height:H,fill:'transparent',cursor:'grab'},svg);
  const left=svgNode('rect',{x:0,y:0,width:14,height:H,rx:5,fill:'var(--blue)',cursor:'ew-resize',tabindex:0,role:'slider','aria-label':'区间起点','aria-orientation':'horizontal'},svg);
  const right=svgNode('rect',{x:0,y:0,width:14,height:H,rx:5,fill:'var(--blue)',cursor:'ew-resize',tabindex:0,role:'slider','aria-label':'区间终点','aria-orientation':'horizontal'},svg);
  brush={svg,W,H,bx,times,x0,x1,sel,maskL,maskR,left,right,mid,n};
  let drag=null;
  const stop=()=>{drag=null;};
  function down(e,kind){
    e.preventDefault();
    drag={kind,startIndex:nearestIndex(e.clientX),lo0:lo,hi0:hi};
    if(svg.setPointerCapture)try{svg.setPointerCapture(e.pointerId);}catch(_){}
  }
  left.addEventListener('pointerdown',e=>down(e,'left'));
  right.addEventListener('pointerdown',e=>down(e,'right'));
  mid.addEventListener('pointerdown',e=>down(e,'move'));
  svg.addEventListener('pointermove',e=>{
    if(!drag)return;
    const d=nearestIndex(e.clientX)-drag.startIndex;
    if(d===0)return;
    if(drag.kind==='left'){
      const nl=Math.min(Math.max(drag.lo0+d,0),hi);
      if(nl!==lo)setRange(nl,hi);
    }else if(drag.kind==='right'){
      const nh=Math.max(Math.min(drag.hi0+d,n-1),lo);
      if(nh!==hi)setRange(lo,nh);
    }else{
      const width=drag.hi0-drag.lo0;
      const nl=Math.min(Math.max(drag.lo0+d,0),n-1-width);
      if(nl!==lo)setRange(nl,nl+width);
    }
  });
  svg.addEventListener('pointerup',stop);
  svg.addEventListener('pointercancel',stop);
  const key=(e,which)=>{
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
    e.preventDefault();
    const step=e.shiftKey?10:1;
    if(which==='left'){
      const v=e.key==='Home'?0:e.key==='End'?hi:Math.min(hi,Math.max(0,lo+(e.key==='ArrowRight'?step:-step)));
      setRange(v,hi);
    }else{
      const v=e.key==='Home'?lo:e.key==='End'?n-1:Math.max(lo,Math.min(n-1,hi+(e.key==='ArrowRight'?step:-step)));
      setRange(lo,v);
    }
    (which==='left'?left:right).focus();
  };
  left.addEventListener('keydown',e=>key(e,'left'));
  right.addEventListener('keydown',e=>key(e,'right'));
}

function table(parent,headers,records,className=''){
  const wrap=node('div');wrap.className='scroll';wrap.tabIndex=0;wrap.setAttribute('aria-label','数据表');
  const t=node('table');t.className=className;const h=t.createTHead().insertRow(),body=t.createTBody();
  for(const name of headers){const th=node('th',name);th.scope='col';h.append(th);}
  for(const record of records){const tr=body.insertRow();for(const val of record){const td=tr.insertCell();if(val instanceof Node)td.append(val);else td.textContent=val;}}
  wrap.append(t);parent.append(wrap);return t;
}
function periods(rs,base,len){
  let previous=base, previousPeriod=null;
  return [...new Map(rs.map(r=>[r.time.slice(0,len),r])).entries()].map(([key,r])=>{
    const ordinal=len===4 ? Number(key) : Number(key.slice(0,4))*12+Number(key.slice(5));
    // 跳过整月/整年的样本缺口，不能把跨期收益误标为单月/单年收益。
    const ret=previousPeriod===null||ordinal===previousPeriod+1 ? ratio(r.equity,previous)-1 : NaN;
    previous=r.equity;previousPeriod=ordinal;return [key,ret];});
}
function detail(rs,base){
  const d=$('detail');d.replaceChildren();
  for(const b of document.querySelectorAll('[data-view]'))b.setAttribute('aria-pressed',String(b.dataset.view===view));
  if(view==='config'){d.append(node('pre',JSON.stringify(data.config,null,2)));return;}
  if(view==='yearly'){table(d,['年份（UTC）','区间内收益'],periods(rs,base,4).map(([k,v])=>[k,pct(v)]));return;}
  if(view==='monthly'){
    const monthly=new Map(periods(rs,base,7));const years=periods(rs,base,4);
    d.append(node('p','按 UTC 月末可用样本 · 空白月份不插值 · 蓝正红负'));
    const t=table(d,['年份',...Array.from({length:12},(_,i)=>`${i+1}月`),'区间年收益'],years.map(([year,v])=>[year,...Array.from({length:12},(_,i)=>pct(monthly.get(`${year}-${String(i+1).padStart(2,'0')}`))),pct(v)]),'heat');
    years.forEach(([year],y)=>{for(let i=0;i<12;i++){const td=t.tBodies[0].rows[y].cells[i+1];const month=`${year}-${String(i+1).padStart(2,'0')}`,v=monthly.get(month);td.title=`${month}：${pct(v)}`;if(!Number.isFinite(v)){td.className='missing';continue;}td.tabIndex=0;if(v===0){td.style.background='var(--neutral)';continue;}td.dataset.sign=v>0?'+':'-';td.style.setProperty('--angle',v>0?'45deg':'135deg');td.style.background=`color-mix(in srgb,var(--${v>0?'gain':'loss'}) ${Math.min(42,8+Math.abs(v)*120)}%,var(--surface))`;}});return;
  }
  if(view==='solo'){
    d.append(node('p','顶层策略独立运行：每个策略使用独立账户和 100% 权重；不是组合收益归因。'));
    if(!data.comparisons.length){d.append(node('p','没有独立对照结果。可在配置中启用 compare_strategies。'));return;}
    table(d,['策略 ID','组合权重','独跑区间收益','独跑最大回撤','采样数 / 状态'],data.comparisons.map(s=>{
      if(s.error)return [s.id,'—','—','—',s.error];
      const points=s.points.filter(([t])=>Date.parse(t)>=Date.parse(rs[0].time)&&Date.parse(t)<=Date.parse(last(rs).time)).map(([time,equity])=>({time,equity}));
      if(!points.length)return [s.id,pct(s.weight),'—','—','区间无样本'];
      const m=stats(points,lo===0?data.initial:points[0].equity);return [s.id,pct(s.weight),pct(m.ret),pct(m.worst),points.length];}));return;
  }
  const chunk=rs.slice(page*100,(page+1)*100);
  const prev=node('button','上一页'),next=node('button','下一页');prev.disabled=page===0;next.disabled=(page+1)*100>=rs.length;
  prev.onclick=()=>{page--;detail(rs,base);};next.onclick=()=>{page++;detail(rs,base);};d.append(prev,node('span',` 第 ${page+1} 页 / ${Math.ceil(rs.length/100)} 页 `),next);
  table(d,['估值时间 UTC','权益 U','回撤','多头','空头','净敞口','未占用','多头数','空头数','最大多仓','最大空仓','BTC 价格','ETH 价格','累计成交额 U','累计手续费 U','累计资金费 U','累计成交笔数'],chunk.map((r,i)=>[stamp(r),num(r.equity),pct(statsForView.dd[page*100+i]),pct(ratio(r.long,r.equity)),pct(ratio(r.short,r.equity)),pct(ratio(r.long-r.short,r.equity)),pct(Math.max(0,1-ratio(r.long+r.short,r.equity))),r.nLong,r.nShort,pct(ratio(r.maxLong,r.equity)),pct(ratio(r.maxShort,r.equity)),num(r.btc),num(r.eth),num(r.volume),num(r.fees),num(r.funding),r.fills]));
}
let statsForView;
function render(){
  const rs=rows.slice(lo,hi+1), base=lo===0?data.initial:rs[0].equity;
  const m=statsForView=stats(rs,base);
  const first=rs[0],end=last(rs),delta=key=>end[key]-(lo===0?0:first[key]);
  const turnover=ratio(ratio(delta('volume'),base),m.years);
  $('range').textContent=`${stamp(first)} → ${stamp(end)} UTC · ${rs.length} 估值点 · 基准权益 ${num(base)} U`;
  const cards=[['累计收益',pct(m.ret),'最终权益 '+num(end.equity)+' U'],['年化收益',pct(m.annual),'365 天复利'],['最大回撤',pct(m.worst),'按采样点计算'],['夏普比率',num(m.sharpe),'相邻 UTC 日收益'],['卡玛比率',num(m.calmar),'年化 / 回撤'],['日胜率',pct(m.dayWin),'上涨日 / 有效日'],['年化换手',Number.isFinite(turnover)?num(turnover)+' 倍':'—','手续费 '+num(delta('fees'))+' U']];
  $('cards').replaceChildren(...cards.map(([name,value,hint])=>{const c=node('div');c.className='card';c.append(node('span',name),node('strong',value),node('small',hint));return c;}));
  const benchmark=k=>rs.map(r=>ratio(r[k],first[k]));
  // 回撤叠加到主图：右侧 0%～-100% 刻度，与上方 0% 轴围成的面积填充
  const ddSeries=series('回撤',m.dd,'yellow');
  ddSeries.axis='right';
  ddSeries.format=pct;
  plot('navChart','归一化净值（倍）与回撤',rs,[series('策略',rs.map(r=>ratio(r.equity,base))),series('BTC',benchmark('btc'),'orange','6 3'),series('ETH',benchmark('eth'),'aqua','2 3'),ddSeries],{log:$('scale').value==='log'});
  const pos=(key)=>rs.map(r=>ratio(r[key],r.equity));
  plot('exposure','多头 / 空头 / 未占用敞口',rs,[series('多头',pos('long')),series('空头绝对值',pos('short'),'orange','6 3'),series('未占用敞口',rs.map(r=>Math.max(0,1-ratio(r.long+r.short,r.equity))),'aqua','2 3')],{format:pct,zero:true});
  plot('net','净敞口（多头减空头）',rs,[series('净敞口',rs.map(r=>ratio(r.long-r.short,r.equity)))],{format:pct,zero:true});
  plot('counts','实持产品数量',rs,[series('多头',rs.map(r=>r.nLong)),series('空头',rs.map(r=>r.nShort),'orange','6 3')],{zero:true});
  plot('largest','单产品最大仓位',rs,[series('最大多仓',pos('maxLong')),series('最大空仓（绝对值）',pos('maxShort'),'orange','6 3')],{format:pct,zero:true});
  const metrics=[['累计净值',num(1+m.ret)],['年化收益',pct(m.annual)],['最大回撤',pct(m.worst)],['回撤峰值时刻',m.worst<0?stamp({time:m.peakAt}):'—'],['回撤谷底时刻',m.worst<0?stamp({time:m.troughAt}):'—'],['卡玛比率',num(m.calmar)],['溃疡指数',pct(m.ulcer)],['年化收益 / 溃疡指数',num(ratio(m.annual,m.ulcer))],['盈利 / 亏损周期',`${m.wins.length} / ${m.losses.length}`],['周期胜率',pct(ratio(m.wins.length,m.period.length))],['每周期平均收益',pct(mean(m.period))],['平均盈亏比',num(ratio(mean(m.wins),-mean(m.losses)))],['单周期最大盈利',pct(m.wins.length?m.bestPeriod:NaN)],['单周期最大亏损',pct(m.losses.length?m.worstPeriod:NaN)],['最大连续盈 / 亏周期',`${m.bestRun} / ${m.worstRun}`],['日收益标准差',pct(m.sd)],['成交笔数',num(delta('fills'))],['成交额',num(delta('volume'))+' U'],['资金费净支出',num(delta('funding'))+' U']];
  $('metrics').replaceChildren(...metrics.map(([k,v])=>{const row=node('div');row.append(node('dt',k),node('dd',v));return row;}));
  detail(rs,base);
  const a=Date.parse(first.time),b=Date.parse(end.time);
  const issue=data.problems.filter(([t])=>Date.parse(t)>=a&&Date.parse(t)<=b).map(([t,items])=>`${t}  ${items}`);
  const events=data.events.filter(e=>{const t=Date.parse(e.slice(0,25));return t>=a&&t<=b;});
  $('events').textContent=[...issue,...events].join('\n')||'该区间没有执行问题或账户事件。';
  if(!brush||Math.abs(brush.W-Math.floor($('brush').clientWidth))>2)buildBrush();
  updateBrush();
}
function setRange(a,b,preset='custom'){
  lo=a;hi=b;page=0;$('from').value=date(rows[a]);$('to').value=date(rows[b]);$('preset').value=preset;$('status').textContent='';render();
}
$('subtitle').textContent=`${data.run} · ${stamp(rows[0])} → ${stamp(last(rows))} UTC（实际估值） · 配置截止 ${data.config.backtest.end}`;
$('preset').onchange=()=>{const v=$('preset').value;if(v==='all')setRange(0,rows.length-1,v);else{const t=Date.parse(last(rows).time)-Number(v)*DAY;setRange(rows.findIndex(r=>Date.parse(r.time)>=t),rows.length-1,v);}};
$('apply').onclick=()=>{const a=$('from').value,b=$('to').value;const i=rows.findIndex(r=>date(r)>=a);let j=rows.length-1;while(j>=0&&date(rows[j])>b)j--;if(!a||!b||i<0||i>j){$('status').textContent='所选日期没有估值样本。';return;}setRange(i,j);};
$('scale').onchange=render;
$('theme').onclick=()=>{const dark=document.documentElement.dataset.theme!=='dark';document.documentElement.dataset.theme=dark?'dark':'light';$('theme').textContent=dark?'浅色主题':'深色主题';};
$('capture').onclick=()=>{const on=document.body.classList.toggle('capture');$('capture').setAttribute('aria-pressed',String(on));$('capture').textContent=on?'退出截图模式':'截图模式';};
$('print').onclick=()=>window.print();
for(const b of document.querySelectorAll('[data-view]'))b.onclick=()=>{view=b.dataset.view;page=0;detail(rows.slice(lo,hi+1),lo===0?data.initial:rows[lo].equity);};
let resize;
window.addEventListener('resize',()=>{clearTimeout(resize);resize=setTimeout(render,100);});
setRange(0,rows.length-1,'all');
