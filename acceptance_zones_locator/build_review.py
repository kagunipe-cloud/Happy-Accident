#!/usr/bin/env python3
"""Build zones_review.html -- a drawing of the zones, for looking at only.

Nothing in the method uses this. The x axis is PRINT INDEX, not a clock, and the price
envelope is bucketed by equal print COUNT purely so it renders.

v2, 2026-09-26:
  - NO rendering floor. All 5,331 zones are embedded; the slider reaches zero.
    (v1 stopped at 0.5% of segment business, which silently hid the 87.3x-87.5x zones --
     they top out at 0.42%. That was a defect in the drawing, not in the method.)
  - Slider is logarithmic, so the thin end is actually controllable.
  - Coarse-zone window: hide zones doing more than N times the floor, so lowering the
    floor drops the bigger zones out of view instead of piling them up.
  - Nesting filter: all / innermost only / outermost only. Parameter-free.
"""
import numpy as np, pandas as pd, json, os, pathlib

# resolves to this file's own folder, so the package runs wherever it is put
W = str(pathlib.Path(__file__).resolve().parent) + "/"
p   = np.fromfile(W+'p.bin', dtype=np.int32)
cum = np.fromfile(W+'cum.bin', dtype=np.int64)
sz  = np.empty_like(cum); sz[0]=cum[0]; sz[1:]=np.diff(cum)
TOT = int(cum[-1]); n = len(p)

f = pd.read_csv(W+'z_all.csv').sort_values('done', ascending=False).reset_index(drop=True)

rows=[]
for a,b,lo,hi,done in zip(f.a.values,f.b.values,f.lo.values,f.hi.values,f.done.values):
    t = np.bincount(p[a:b], weights=sz[a:b])
    idx = [int(i) for i in np.argsort(-t)[:5] if t[i] > 0]
    rows.append([int(a),int(b),int(lo),int(hi),int(done),idx])

NB=1900; edges=np.linspace(0,n,NB+1).astype(int)
env=[[int(edges[k]),int(edges[k+1]),int(p[edges[k]:edges[k+1]].min()),int(p[edges[k]:edges[k+1]].max())]
     for k in range(NB) if edges[k+1]>edges[k]]

payload={"n":n,"tot":TOT,"pmin":int(p.min()),"pmax":int(p.max()),"env":env,"zones":rows}

HTML = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Acceptance zones - review drawing</title>
<style>
:root{color-scheme:light}
*{box-sizing:border-box}
body{margin:0;background:#faf9f7;color:#1a1a1a;
     font:13px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
header{padding:18px 26px 12px;border-bottom:1px solid #e3e0da;background:#fff}
h1{margin:0 0 3px;font-size:17px;font-weight:600;letter-spacing:-.2px}
.sub{color:#6b6862;font-size:12px}
.wrap{padding:18px 26px 44px;max-width:1560px}
.ctl{display:flex;gap:22px;align-items:center;flex-wrap:wrap;
     background:#fff;border:1px solid #e3e0da;border-radius:7px;padding:13px 18px;margin-bottom:14px}
.ctl label{font-weight:600;font-size:11.5px;color:#44413c;white-space:nowrap}
input[type=range]{width:300px;accent-color:#1f3864}
.val{font:600 14px ui-monospace,SFMono-Regular,Menlo,monospace;color:#1f3864;min-width:178px}
.grp{display:flex;border:1px solid #d6d2ca;border-radius:6px;overflow:hidden}
.grp button{border:0;background:#fff;padding:6px 13px;font:500 12px inherit;color:#44413c;
            cursor:pointer;border-right:1px solid #e8e4dd}
.grp button:last-child{border-right:0}
.grp button:hover{background:#f4f2ee}
.grp button.on{background:#1f3864;color:#fff}
.grp button b{font:600 12px ui-monospace,SFMono-Regular,Menlo,monospace;display:block}
.grp button i{font-style:normal;font-size:9.5px;letter-spacing:.5px;color:#8a867f;display:block}
.grp button.on i{color:#b9c6de}
.grp button:disabled{opacity:.4;cursor:default}
.stats{display:flex;flex-wrap:wrap;border:1px solid #e3e0da;border-radius:7px;
       overflow:hidden;margin-bottom:14px;background:#fff}
.stat{padding:10px 20px;border-right:1px solid #eeebe5;flex:1;min-width:126px}
.stat .k{font-size:10px;text-transform:uppercase;letter-spacing:.7px;color:#8a867f}
.stat .v{font:600 17px ui-monospace,SFMono-Regular,Menlo,monospace;margin-top:2px}
canvas{border:1px solid #e3e0da;border-radius:7px;background:#fff;display:block;width:100%}
.marks{margin-top:13px;background:#fff;border:1px solid #e3e0da;border-radius:7px;padding:13px 18px}
.marks h3{margin:0 0 8px;font-size:11.5px;text-transform:uppercase;letter-spacing:.7px;color:#8a867f;font-weight:600}
.chip{display:inline-block;font:600 12px ui-monospace,Menlo,monospace;background:#eef1f7;
      color:#1f3864;border:1px solid #d6ddea;border-radius:5px;padding:3px 9px;margin:0 6px 6px 0}
.chip small{font-weight:400;color:#6b6862;margin-left:5px}
.note{color:#6b6862;font-size:11.5px;margin-top:12px;line-height:1.7}
.note b{color:#44413c}
</style></head><body>
<header>
  <h1>Acceptance zones &mdash; review drawing</h1>
  <div class="sub">Instrument 716552 only. Horizontal axis is print index, not a clock.
  All 5,331 zones are loaded; the slider reaches zero, so nothing is hidden by the drawing.</div>
</header>
<div class="wrap">
  <div class="ctl">
    <label for="fl">Business-done floor</label>
    <input type="range" id="fl" min="0" max="1000" value="914" step="1">
    <span class="val" id="flv"></span>
  </div>
  <div class="ctl">
    <label>Drop zones above</label>
    <span class="grp" id="gw">
      <button data-w="0" class="on">keep all</button
      ><button data-w="30"><b>&mdash;</b><i>30&times;</i></button
      ><button data-w="10"><b>&mdash;</b><i>10&times;</i></button
      ><button data-w="4"><b>&mdash;</b><i>4&times;</i></button>
    </span>
    <label style="margin-left:14px">Nesting</label>
    <span class="grp" id="gn">
      <button data-n="0" class="on">all</button><button data-n="1">innermost only</button
      ><button data-n="2">outermost only</button>
    </span>
  </div>
  <div class="stats">
    <div class="stat"><div class="k">Zones shown</div><div class="v" id="s1">&mdash;</div></div>
    <div class="stat"><div class="k">Distinct places</div><div class="v" id="s2">&mdash;</div></div>
    <div class="stat"><div class="k">Narrowest band</div><div class="v" id="s3">&mdash;</div></div>
    <div class="stat"><div class="k">Median band</div><div class="v" id="s4">&mdash;</div></div>
    <div class="stat"><div class="k">Top nodes named</div><div class="v" id="s5">&mdash;</div></div>
    <div class="stat"><div class="k">Price span marked</div><div class="v" id="s6">&mdash;</div></div>
  </div>
  <canvas id="c"></canvas>
  <div class="marks">
    <h3>The mark &mdash; busiest single tick in each zone shown</h3>
    <div id="mk"></div>
    <div class="note" id="nt"></div>
  </div>
</div>
<script>
const D = __PAYLOAD__;
const cv=document.getElementById('c'), cx=cv.getContext('2d');
const PAD={l:58,r:16,t:14,b:26};
let WIN=0, NEST=0;
const px=v=>v/100, fmt=x=>x.toLocaleString();
// log slider: 0 -> 0 exactly, 1..1000 -> 0.02% .. 60%
const LO=0.02, HI=60;
function pctOf(v){ return v===0 ? 0 : LO*Math.pow(HI/LO,(v-1)/999); }

// Nesting filter, O(n log n) by sweep -- no threshold anywhere.
// 2 = outermost only: drop every zone whose print span is contained in another shown zone.
// 1 = innermost only: drop every zone whose print span contains another shown zone.
function select(zs){
  if(!NEST) return zs;
  const v=[...zs], out=[];
  if(NEST===2){
    v.sort((x,y)=> x[0]-y[0] || y[1]-x[1]);
    let mb=-1;
    for(const z of v){ if(z[1]<=mb) continue; out.push(z); mb=z[1]; }
  }else{
    v.sort((x,y)=> x[1]-y[1] || y[0]-x[0]);
    let ma=-1;
    for(const z of v){ if(z[0]<=ma) { ma=Math.max(ma,z[0]); continue; } out.push(z); ma=Math.max(ma,z[0]); }
  }
  return out;
}
function places(zs){
  const n=zs.length; if(n>1100) return null;
  const par=[...Array(n).keys()];
  const find=x=>{while(par[x]!==x){par[x]=par[par[x]];x=par[x];}return x;};
  for(let i=0;i<n;i++)for(let j=i+1;j<n;j++){
    const it=Math.min(zs[i][1],zs[j][1])-Math.max(zs[i][0],zs[j][0]);
    if(it<=0)continue;
    const un=Math.max(zs[i][1],zs[j][1])-Math.min(zs[i][0],zs[j][0]);
    if(it/un>0.90){const a=find(i),b=find(j); if(a!==b)par[b]=a;}
  }
  const st=new Set(); for(let i=0;i<n;i++)st.add(find(i)); return st.size;
}

function draw(zs){
  const dpr=window.devicePixelRatio||1, w=cv.clientWidth, h=540;
  cv.width=w*dpr; cv.height=h*dpr; cv.style.height=h+'px';
  cx.setTransform(dpr,0,0,dpr,0,0); cx.clearRect(0,0,w,h);
  const iw=w-PAD.l-PAD.r, ih=h-PAD.t-PAD.b, lo=D.pmin-6, hi=D.pmax+6;
  const X=i=>PAD.l+iw*i/D.n, Y=v=>PAD.t+ih*(hi-v)/(hi-lo);
  cx.strokeStyle='#f0ede8'; cx.fillStyle='#8a867f'; cx.lineWidth=1;
  cx.font='10px ui-monospace,Menlo,monospace'; cx.textAlign='right';
  for(let v=Math.ceil(lo/25)*25; v<=hi; v+=25){
    cx.beginPath(); cx.moveTo(PAD.l,Y(v)+.5); cx.lineTo(w-PAD.r,Y(v)+.5); cx.stroke();
    cx.fillText(px(v).toFixed(2),PAD.l-8,Y(v)+3.5);
  }
  cx.fillStyle='#cfcbc3';
  for(const [i,j,mn,mx] of D.env){
    const x=X(i), ww=Math.max(1,X(j)-x);
    cx.fillRect(x,Y(mx),ww,Math.max(1,Y(mn)-Y(mx)));
  }
  const sorted=[...zs].sort((a,b)=>(b[3]-b[2])-(a[3]-a[2]));
  const al = zs.length>600 ? 0.030 : 0.055;
  for(const z of sorted){
    const x=X(z[0]), ww=Math.max(1.5,X(z[1])-x), y=Y(z[3]), hh=Math.max(1.5,Y(z[2])-y);
    cx.fillStyle='rgba(31,56,100,'+al+')'; cx.fillRect(x,y,ww,hh);
    cx.strokeStyle='rgba(31,56,100,'+(zs.length>600?0.22:0.40)+')';
    cx.lineWidth=1; cx.strokeRect(x+.5,y+.5,ww,hh);
  }
  cx.strokeStyle='rgba(192,0,0,0.78)'; cx.lineWidth=1.25;
  for(const z of sorted){
    const x=X(z[0]), x2=X(z[1]);
    z[5].forEach((t,k)=>{
      cx.globalAlpha = k===0 ? (zs.length>600?0.6:0.95) : (zs.length>600?0.16:0.32);
      cx.beginPath(); cx.moveTo(x,Y(t)+.5); cx.lineTo(x2,Y(t)+.5); cx.stroke();
    });
  }
  cx.globalAlpha=1; cx.fillStyle='#8a867f'; cx.textAlign='center';
  for(let k=0;k<=5;k++){const i=Math.round(D.n*k/5); cx.fillText(fmt(i),X(i),h-9);}
  cx.textAlign='left'; cx.fillText('print index →',PAD.l,h-9);
}

function update(){
  const raw=+document.getElementById('fl').value, pct=pctOf(raw);
  const fl=Math.round(D.tot*pct/100);
  document.getElementById('flv').innerHTML =
    (pct===0?'0%':pct.toFixed(pct<1?3:2)+'%')+' &nbsp;'+fmt(fl)+' contracts';
  // the ceiling speaks in contracts, off the same slider -- not in multiples
  for(const b of document.querySelectorAll('#gw button[data-w]')){
    const w=+b.dataset.w; if(!w) continue;
    b.disabled = fl===0;
    b.querySelector('b').textContent = fl===0 ? '—' : fmt(fl*w);
  }
  if(fl===0 && WIN){ WIN=0;
    [...document.getElementById('gw').children].forEach(b=>b.classList.remove('on'));
    document.getElementById('gw').children[0].classList.add('on'); }
  let zs=D.zones.filter(z=>z[4]>=fl);
  if(WIN) zs=zs.filter(z=>z[4]<=fl*WIN);
  zs=select(zs);
  draw(zs);
  const bands=zs.map(z=>z[3]-z[2]).sort((a,b)=>a-b);
  const tops={}; const all=new Set();
  zs.forEach(z=>{ if(z[5].length){tops[z[5][0]]=(tops[z[5][0]]||0)+1; z[5].forEach(t=>all.add(t));} });
  const np=places(zs);
  document.getElementById('s1').textContent=fmt(zs.length);
  document.getElementById('s2').textContent=np===null?'—':fmt(np);
  document.getElementById('s3').textContent=bands.length?bands[0]+'t':'—';
  document.getElementById('s4').textContent=bands.length?bands[bands.length>>1]+'t':'—';
  document.getElementById('s5').textContent=Object.keys(tops).length;
  document.getElementById('s6').textContent= all.size
    ? px(Math.min(...all)).toFixed(2)+'–'+px(Math.max(...all)).toFixed(2) : '—';
  const ord=Object.entries(tops).sort((a,b)=>b[1]-a[1]).slice(0,60);
  document.getElementById('mk').innerHTML = ord.length
    ? ord.map(([t,c])=>'<span class="chip">'+px(+t).toFixed(2)+'<small>'+c+'</small></span>').join('')
      + (Object.keys(tops).length>60?'<span style="color:#8a867f;font-size:11.5px"> +'+
         (Object.keys(tops).length-60)+' more</span>':'')
    : '<span style="color:#8a867f">nothing clears this floor</span>';
  const nar=bands.length?bands[0]:0;
  document.getElementById('nt').innerHTML =
    '<b>Reading it.</b> Solid red is the busiest tick in a zone; faded red are places two through five. '+
    'Marks run only across the prints the zone covers. Boxes are drawn widest-first so a nested zone '+
    'sits on top of its parent. Narrowest band shown is <b>'+nar+' ticks</b>, <b>'+
    (100*nar/345).toFixed(0)+'%</b> of the 345-tick range the instrument covered.<br>'+
    '<b>Drop zones above</b> turns the floor into a window rather than a threshold. The ceiling '+
    'is quoted in contracts off the same slider, so both ends move together &mdash; coarser zones '+
    'fall out as you slide down and come back as you slide up, and you can hold the next zone up '+
    'alongside the finer ones. '+
    '<b>Nesting</b> keeps only the innermost or only the outermost of any containing pair; neither '+
    'uses a threshold. Both are view filters &mdash; the zone set itself is never deduplicated.';
}
document.getElementById('fl').addEventListener('input',update);
document.getElementById('gw').addEventListener('click',e=>{
  if(e.target.tagName!=='BUTTON')return;
  [...e.currentTarget.children].forEach(b=>b.classList.remove('on'));
  e.target.classList.add('on'); WIN=+e.target.dataset.w; update();
});
document.getElementById('gn').addEventListener('click',e=>{
  if(e.target.tagName!=='BUTTON')return;
  [...e.currentTarget.children].forEach(b=>b.classList.remove('on'));
  e.target.classList.add('on'); NEST=+e.target.dataset.n; update();
});
window.addEventListener('resize',update);
update();
</script></body></html>"""

out=W+"zones_review.html"
with open(out,'w') as fh:
    fh.write(HTML.replace("__PAYLOAD__", json.dumps(payload, separators=(',',':'))))
print("wrote %s  (%.2f MB)  zones embedded: %d  (no rendering floor)"%(
    out, os.path.getsize(out)/1e6, len(rows)))
