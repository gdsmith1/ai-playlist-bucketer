const D=/*DATA*/null;const COLORS=tv("palette");
function lst(prefix,items,n,sep="; "){if(!tv("truncateLists"))n=items.length;const d=el("div",{className:"ex"},prefix,...joined(items.slice(0,n),sep));if(items.length>n)d.append(el("details",{},el("summary",{textContent:"+"+(items.length-n)+" more"}),...joined(items.slice(n),sep)));return d}
const $=id=>document.getElementById(id);
function el(tag,props,...kids){const e=document.createElement(tag);Object.assign(e,props||{});kids.forEach(k=>e.append(k));return e}
function joined(items,sep){return items.flatMap((x,i)=>i?[sep,x]:[x])}
/* Last.fm catalogue links (API terms 2.5): https://www.last.fm/music/<artist>[/<album>]. Each part is percent-encoded like last.fm's canonical URLs
   (space -> "+", ' -> %27, / -> %2F, e.g. /music/Guns+N%27+Roses, /music/AC%2FDC), and a literal "+" becomes %2B before encoding, so it ends up as
   %252B the way last.fm writes it (/music/%252B44). D.lastfm_names maps a shown
   name to the one Last.fm was asked for (primary artist, cleaned album; "" = unknown album, no page); other names, like similar artists, are already Last.fm's. */
const LFM_NAMES=D.lastfm_names||{artist:{},album:{}};
function lfmPart(s){return encodeURIComponent(s.replace(/\+/g,"%2B")).replace(/[!'()*]/g,c=>"%"+c.charCodeAt(0).toString(16).toUpperCase()).replace(/%20/g,"+")}
const lfmName=(map,name)=>Object.hasOwn(map,name)?map[name]:name;
function lfmUrl(artist,album){const a=lfmName(LFM_NAMES.artist,artist);if(!a)return null;if(album==null)return"https://www.last.fm/music/"+lfmPart(a);
 const b=lfmName(LFM_NAMES.album,album);return b?"https://www.last.fm/music/"+lfmPart(a)+"/"+lfmPart(b):null}
function lfm(text,artist,album){const href=lfmUrl(artist,album);if(!href)return document.createTextNode(text);
 const a=el("a",{className:"lfm",href,target:"_blank",rel:"noopener noreferrer",textContent:text,title:(album==null?artist:artist+" - "+album)+" on Last.fm"});
 a.onclick=a.onkeydown=e=>e.stopPropagation();return a}
const lfmArtist=name=>lfm(name,name),lfmAlbum=(artist,album)=>lfm(album,artist,album);
const lfmArtists=(names,sep=", ")=>joined(names.map(lfmArtist),sep);
const lfmPair=(artist,album)=>el("span",{},lfmArtist(artist)," - ",lfmAlbum(artist,album));
function show(tag){const i=D.info[tag];const d=$("detail");d.style.display="block";d.replaceChildren(el("b",{},tag),i?el("span",{}," ("+i.reach.toLocaleString()+" listeners) "+i.summary):el("span",{className:"sub"}," no description on Last.fm"))}
function art(url,title,cls){if(!url)return el("span",{className:"ph",textContent:"♪",title:title||"no cover on Last.fm"});
 const i=el("img",{src:url,alt:title||"",title:title||"",loading:"lazy",referrerPolicy:"no-referrer"});i.onerror=()=>i.replaceWith(el("span",{className:"ph",textContent:"♪",title:"cover failed to load"}));return i}
function chip(t){return el("button",{className:"chip",textContent:t,onclick:()=>show(t),title:D.info[t]?D.info[t].summary:""})}

/* ===== aero fx: glass tooltip, bubble burst on click, cursor bubble trail (all decorative, motion-safe) ===== */
if(tv("fx")){const rm=matchMedia("(prefers-reduced-motion:reduce)"),still=()=>rm.matches;
 const tip=el("div",{className:"gtip",role:"presentation"});tip.setAttribute("aria-hidden","true");document.body.append(tip);let cur=null;
 const put=(x,y)=>{const w=tip.offsetWidth,h=tip.offsetHeight;tip.style.left=Math.max(8,Math.min(innerWidth-w-8,x+14))+"px";tip.style.top=Math.max(8,y+18+h>innerHeight?y-h-10:y+18)+"px"};
 const off=()=>{if(cur){if(cur.dataset.tip)cur.setAttribute("title",cur.dataset.tip);delete cur.dataset.tip;cur=null}tip.classList.remove("on")};
 document.addEventListener("mouseover",e=>{const t=e.target.closest&&e.target.closest("[title]");if(!t||t==cur||!t.getAttribute("title"))return;off();cur=t;t.dataset.tip=t.getAttribute("title");t.removeAttribute("title");tip.textContent=t.dataset.tip;tip.classList.add("on");put(e.clientX,e.clientY)});
 document.addEventListener("mousemove",e=>{if(cur)put(e.clientX,e.clientY)});
 document.addEventListener("mouseout",e=>{if(cur&&!cur.contains(e.relatedTarget))off()});
 const bub=(x,y,sz,dx,dy,ms)=>{const b=el("span",{className:"fxb"});b.style.cssText="left:"+x+"px;top:"+y+"px;width:"+sz+"px;height:"+sz+"px";document.body.append(b);
  const a=b.animate([{transform:"translate(-50%,-50%) scale(.4)",opacity:.95},{transform:"translate(calc(-50% + "+dx+"px),calc(-50% + "+dy+"px)) scale(1)",opacity:0}],{duration:ms,easing:"ease-out"});a.onfinish=()=>b.remove()};
 document.addEventListener("click",e=>{if(still()||!e.target.closest||!e.target.closest(".btn,button.more,.tabs [role=tab],#homebtn"))return;
  for(let i=0;i<6;i++){const a=Math.PI*2*i/6+Math.random();bub(e.clientX,e.clientY,5+Math.random()*7,Math.cos(a)*(18+Math.random()*16),Math.sin(a)*(18+Math.random()*16)-6,520+Math.random()*200)}});
 let last=0;document.addEventListener("mousemove",e=>{const n=performance.now();if(n-last<70||still())return;last=n;bub(e.clientX,e.clientY,4+Math.random()*5,(Math.random()-.5)*14,-14-Math.random()*14,800)},{passive:true})}
