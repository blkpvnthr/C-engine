const canvas=document.getElementById('ghost'), ctx=canvas.getContext('2d');
const hero=document.querySelector('.hero'), art=document.querySelector('.hero-art'), motion=document.getElementById('motion');
const reduced=matchMedia('(prefers-reduced-motion: reduce)');let paused=reduced.matches, elapsed=0, last=0, width=0,height=0,dpr=1, frame, visible=true;
// Coordinates align with the iceberg image, in image-space. Each trace rises out of a different ridge.
const traces=[
 {x:.374,y:.343,dx:.15,dy:.10,seed:21,color:[14,165,194],delay:0},
 {x:.442,y:.309,dx:.13,dy:.12,seed:48,color:[28,182,204],delay:1.5},
 {x:.514,y:.249,dx:.14,dy:.12,seed:72,color:[9,164,198],delay:3.0},
 {x:.559,y:.218,dx:.135,dy:.11,seed:94,color:[16,180,206],delay:4.3},
 {x:.607,y:.198,dx:.12,dy:.10,seed:39,color:[49,157,197],delay:2.1},
 {x:.749,y:.104,dx:.12,dy:.065,seed:116,color:[22,166,192],delay:5.0},
 {x:.866,y:.203,dx:.10,dy:.11,seed:82,color:[22,166,192],delay:6.0}
];
function resize(){const r=art.getBoundingClientRect();width=r.width;height=r.height;art.style.setProperty('--glacier-waterline',Math.max(0,project(0,.469)[1])+'px');dpr=Math.min(window.devicePixelRatio||1,2);canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);draw(elapsed);}
function project(x,y){const scale=Math.max(width/1448,height/1086),iw=1448*scale,ih=1086*scale;return [x*iw+(width-iw)*(matchMedia("(max-width:650px)").matches?.75:.5),y*ih+(height-ih)/2]}
function rand(seed){let s=seed;return()=>{s=(s*1664525+1013904223)>>>0;return s/4294967296;}}
function draw(t){ctx.clearRect(0,0,width,height);for(const tr of traces){const local=((t*.001-tr.delay+10000)%12+12)%12;const alpha=paused?.73:Math.min(1,local/1.7,(12-local)/2.5);if(alpha<=0)continue;const [ox,oy]=project(tr.x,tr.y),[ex,ey]=project(tr.x+tr.dx,tr.y-tr.dy);const rise=paused?1:Math.min(1,local/3.2);const dx=ex-ox,dy=ey-oy;const rng=rand(tr.seed);const pts=[[ox,oy]];let drift=0;for(let j=1;j<=21;j++){let p=j/21;drift=(drift*.45+(rng()-.5)*.22);pts.push([ox+dx*p,oy+dy*p+Math.sin(p*15)*9+drift*Math.abs(dy)]);}
const total=Math.max(2,Math.round(pts.length*rise));const rgb=tr.color.join(',');ctx.save();ctx.globalAlpha=alpha;const grad=ctx.createLinearGradient(ox,oy,ex,ey);grad.addColorStop(0,'rgba('+rgb+',0.03)');grad.addColorStop(.16,'rgba('+rgb+',.85)');grad.addColorStop(.78,'rgba('+rgb+',.7)');grad.addColorStop(1,'rgba('+rgb+',.92)');ctx.strokeStyle=grad;ctx.lineWidth=1.9;ctx.lineJoin='round';ctx.lineCap='round';ctx.shadowColor='rgba('+rgb+',.65)';ctx.shadowBlur=12;ctx.beginPath();pts.slice(0,total).forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));ctx.stroke();ctx.shadowBlur=0;
const [px,py]=pts[total-1];ctx.fillStyle='rgba('+rgb+',.85)';ctx.beginPath();ctx.arc(px,py,2.4,0,Math.PI*2);ctx.fill();
ctx.globalAlpha=alpha*.18;ctx.strokeStyle='rgb('+rgb+')';ctx.lineWidth=.8;ctx.beginPath();ctx.moveTo(ox,oy);ctx.lineTo(ox,oy-20);ctx.stroke();ctx.restore();}}
function tick(t){if(!paused&&visible){if(last)elapsed+=Math.min(t-last,50);draw(elapsed);}last=t;frame=requestAnimationFrame(tick);}
function update(){motion.textContent=paused?'▶':'Ⅱ';motion.setAttribute('aria-label',paused?'Play animation':'Pause animation');motion.title=paused?'Play animation':'Pause animation';hero.classList.toggle('paused',paused);draw(elapsed);}
motion.addEventListener('click',()=>{paused=!paused;update()});reduced.addEventListener('change',e=>{paused=e.matches;update()});new ResizeObserver(resize).observe(art);update();new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;last=0;}).observe(art);requestAnimationFrame(tick);
const menu=document.querySelector('.menu'),nav=document.getElementById('navigation');
function setMenu(open){nav.classList.toggle('open',open);menu.setAttribute('aria-expanded',String(open));}
menu.addEventListener('click',()=>setMenu(!nav.classList.contains('open')));
nav.querySelectorAll('a').forEach(a=>a.addEventListener('click',()=>setMenu(false)));
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&nav.classList.contains('open')){setMenu(false);menu.focus();}});
matchMedia('(max-width:980px)').addEventListener('change',()=>setMenu(false));
const tabs=[...document.querySelectorAll('[data-mode]')];
function activate(btn){
 tabs.forEach(t=>{const selected=t===btn;t.setAttribute('aria-selected',String(selected));t.tabIndex=selected?0:-1;});
 document.getElementById('blocks').hidden=btn.dataset.mode!=='blocks';
 document.getElementById('code').hidden=btn.dataset.mode!=='code';
}
tabs.forEach((btn,i)=>{
 btn.addEventListener('click',()=>activate(btn));
 btn.addEventListener('keydown',e=>{
  let target;
  if(e.key==='ArrowRight')target=tabs[(i+1)%tabs.length];
  if(e.key==='ArrowLeft')target=tabs[(i+tabs.length-1)%tabs.length];
  if(e.key==='Home')target=tabs[0];
  if(e.key==='End')target=tabs[tabs.length-1];
  if(target){e.preventDefault();activate(target);target.focus();}
 });
});

// Header links open the appropriate view of the existing Strategy Lab demo.
document.querySelectorAll('[data-nav-view]').forEach(link=>link.addEventListener('click',()=>{
 const target=tabs.find(tab=>tab.dataset.mode===link.dataset.navView);
 if(target)activate(target);
}));

// Two views of one editable, illustrative strategy configuration.
const fields=['asset','frequency','period','objective','allocation'];
const get=id=>document.getElementById(id);
function renderStrategy(){
 const asset=get('asset').value, frequency=get('frequency').value, period=Number(get('period').value), objective=get('objective').value;
 const allocation=Math.min(100,Math.max(0,Number(get('allocation').value)||0));
 const reserve=100-allocation;
 get('reserve').textContent=reserve+'%';
 get('generated-code').textContent=[
  '# Illustrative strategy configuration',
  '# Not a live execution API', '',
  'strategy = {',
  '    "universe": ["'+asset+'"],',
  '    "frequency": "'+frequency+'",',
  '    "long_only": True,',
  '    "alpha": {"indicator": "SMA", "period": '+period+'},',
  '    "entry": "price > SMA",',
  '    "exit": "price < SMA",',
  '    "objective": "'+objective+'",',
  '    "max_invested": '+(allocation/100).toFixed(2)+',',
  '    "cash_reserve": '+(reserve/100).toFixed(2)+',',
  '    "validation": "backtest"',
  '}'
 ].join('\n');
}
fields.forEach(id=>get(id).addEventListener('input',renderStrategy));
get('allocation').addEventListener('change',()=>{get('allocation').value=Math.min(100,Math.max(0,Number(get('allocation').value)||0));renderStrategy();});
document.querySelectorAll('[data-target]').forEach(btn=>btn.addEventListener('click',()=>{const group=get(btn.dataset.target);group.focus({preventScroll:true});group.scrollIntoView({block:'nearest',behavior:reduced.matches?'instant':'smooth'});}));
get('copy-code').addEventListener('click',async()=>{const button=get('copy-code');try{await navigator.clipboard.writeText(get('generated-code').textContent);button.textContent='Copied';}catch{button.textContent='Select code to copy';}setTimeout(()=>button.textContent='Copy code',1800);});
renderStrategy();
