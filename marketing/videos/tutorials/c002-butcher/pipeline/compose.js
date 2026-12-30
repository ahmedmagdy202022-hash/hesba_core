// Renders every unique frame of frames.json to layers/<id>.png (1920x1080). Colours = repo tokens; fonts = repo woff2.
const {chromium}=require("playwright");const fs=require("fs");const path=require("path");
const R="/home/user/hesba_core/static/hesba/", D=__dirname, OUT=D+"/layers/";fs.mkdirSync(OUT,{recursive:true});
const frames=JSON.parse(fs.readFileSync(D+"/frames.json","utf8"));
const WX=192,WY=22,BAR=64,SC=1.2,CW=1536,CH=864;
const css=`@font-face{font-family:Kufi;font-weight:700;src:url(file://${R}fonts/noto-kufi-arabic/noto-kufi-arabic-arabic-700-normal.woff2)}
@font-face{font-family:Plex;font-weight:600;src:url(file://${R}fonts/ibm-plex-sans-arabic/ibm-plex-sans-arabic-arabic-600-normal.woff2)}
@font-face{font-family:Plex;font-weight:600;src:url(file://${R}fonts/ibm-plex-sans-arabic/ibm-plex-sans-arabic-latin-600-normal.woff2);unicode-range:U+0000-00FF}
${fs.readFileSync(R+"css/tokens.css","utf8")}
*{margin:0;box-sizing:border-box}html,body{width:1920px;height:1080px;overflow:hidden}
body{background:radial-gradient(1400px 900px at 70% 20%,#123a6e 0%,var(--hs-navy) 55%,#061c3a 100%);direction:rtl;font-family:Plex}
.win{position:absolute;left:${WX}px;top:${WY}px;width:${CW}px;height:${CH+BAR}px;border-radius:18px;overflow:hidden;background:#fff;box-shadow:0 30px 80px rgba(0,0,0,.45)}
.bar{height:${BAR}px;background:#eef1f5;display:flex;align-items:center;gap:18px;padding:0 22px;direction:ltr;border-bottom:1px solid #d9dee6}
.dots{display:flex;gap:9px}.dots i{width:14px;height:14px;border-radius:50%;background:#c9d0da;display:block}
.addr{flex:1;height:40px;border-radius:20px;background:#fff;border:1px solid #d3d9e2;display:flex;align-items:center;padding:0 20px;font:600 21px Plex;color:#3b4a5e;direction:ltr;justify-content:space-between}
.star{width:30px;height:30px;position:relative}
.content{position:relative;width:${CW}px;height:${CH}px;background:#fff}
.content img{display:block;width:${CW}px;height:${CH}px}
.hl{position:absolute;border:4px solid var(--hs-gold-bright,#F2D58E);border-radius:12px;box-shadow:0 0 0 4px rgba(242,213,142,.25),0 0 28px 6px rgba(242,213,142,.45)}
.cap{position:absolute;left:0;right:0;top:${WY+BAR+CH+14}px;height:${1080-(WY+BAR+CH+14)}px;display:flex;align-items:center;justify-content:center}
.cap h2{font:700 46px/1.25 Kufi;color:#fff;white-space:nowrap;padding:0 34px;border-right:5px solid var(--hs-gold-bright,#F2D58E);text-shadow:0 3px 14px rgba(0,0,0,.3)}
.card{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:38px}
.card img{height:150px}.card h1{font:700 92px/1.3 Kufi;color:#fff;text-shadow:0 6px 24px rgba(0,0,0,.3)}
.card p{font:600 38px Plex;color:var(--hs-gold-bright,#F2D58E)}
.rules{position:absolute;left:${Math.round(440*SC)}px;top:${Math.round(468*SC)}px;width:${Math.round(560*SC)}px;background:#fff;border:3px solid var(--hs-gold-bright,#F2D58E);border-radius:18px;padding:22px 30px;box-shadow:0 18px 50px rgba(9,40,81,.18)}
.rules div{font:700 34px/1.9 Kufi;color:var(--hs-navy);display:flex;gap:16px;align-items:center}
.rules div b{width:16px;height:16px;border-radius:50%;background:var(--hs-teal,#02AEB7);display:inline-block}`;
const starSvg=(on)=>`<svg class="star" viewBox="0 0 24 24"><path d="M12 2.8l2.8 5.9 6.4.8-4.7 4.4 1.2 6.4L12 17.2l-5.7 3.1 1.2-6.4-4.7-4.4 6.4-.8z" fill="${on?"#F2D58E":"none"}" stroke="${on?"#8A6A1F":"#5b6b80"}" stroke-width="1.6" stroke-linejoin="round"/></svg>`;
const esc=s=>String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;");
function html(f){
  if(f.card) return `<div class="card"><img src="file://${R}brand/hesba-logo-reversed.png"><h1>${esc(f.title)}</h1>${f.sub?`<p>${esc(f.sub)}</p>`:""}</div>`;
  const hl=(f.hl||[]).map(b=>{const p=6;return `<div class="hl" style="left:${b.x*SC-p}px;top:${b.y*SC-p}px;width:${b.w*SC+2*p}px;height:${b.h*SC+2*p}px"></div>`}).join("");
  const RULES=["٨ حروف أو أكتر","مش أرقام بس","مش كلمة سهلة ومعروفة"];
  const rules=f.rules?`<div class="rules">${RULES.slice(0,f.rules).map(r=>`<div><b></b>${r}</div>`).join("")}</div>`:"";
  const starHl=f.hl_star?`<div class="hl" style="left:${CW-22-30-10-8}px;top:-${BAR-12+0}px;width:46px;height:46px"></div>`:"";
  return `<div class="win"><div class="bar"><div class="dots"><i></i><i></i><i></i></div><div class="addr"><span>${esc(f.url||"")}</span>${starSvg(!!f.star)}</div></div>
  <div class="content">${f.shot?`<img src="file://${D}/shots/${f.shot}.png">`:""}${hl}${rules}${starHl}</div></div>
  ${f.cap?`<div class="cap"><h2>${esc(f.cap)}</h2></div>`:""}`;
}
(async()=>{const b=await chromium.launch();try{const pg=await b.newPage({viewport:{width:1920,height:1080}});
const only=process.argv.slice(2);
for(const [id,f] of Object.entries(frames)){ if(only.length&&!only.includes(id))continue;
  fs.writeFileSync(D+"/tmp.html",`<!doctype html><html lang="ar"><meta charset="utf-8"><style>${css}</style><body>${html(f)}</body></html>`);
  await pg.goto("file://"+D+"/tmp.html");await pg.evaluate(()=>document.fonts.ready);
  if(f.cap){const ow=await pg.$eval(".cap h2",e=>e.scrollWidth);if(ow>1840)throw new Error("caption overflow "+id);}
  await pg.screenshot({path:OUT+id+".png"});}
const ok=await pg.evaluate(()=>[...document.fonts].filter(x=>x.status==="loaded").map(x=>x.family+x.weight).join(","));console.log("fonts:",ok);
}finally{await b.close();}})();
