(()=>{const N=D.noise,KEY="dashboard-noise-tags";let marked=new Set();
 try{marked=new Set(JSON.parse(localStorage.getItem(KEY)||"[]"))}catch(e){}
 N.rows.forEach(r=>{if(r.reasons.includes("blocklist"))marked.add(r.tag)});
 const h=el("h2",{textContent:"Tags that may not be genres"}),
  sub=el("div",{className:"sub",textContent:"Tags that name a person or band, or sit on just one album, are probably not genres: "+N.flagged+" of "+N.tags+" tags here ("+N.blocklist+" known names, "+N.single+" on one album). Known names start ticked. Tick any others that aren't genres and copy the list; ticks stay in this browser and don't change the buckets or what the model sees."});
 const count=el("span",{className:"sub"}),body=el("tbody"),why={blocklist:"known name","single album":"one album"};
 const save=()=>{count.textContent=marked.size+" ticked";try{localStorage.setItem(KEY,JSON.stringify([...marked]))}catch(e){}};
 N.rows.forEach(r=>{const box=el("input",{type:"checkbox",checked:marked.has(r.tag),ariaLabel:r.tag+" is not a genre",onchange:()=>{box.checked?marked.add(r.tag):marked.delete(r.tag);save()}});
  body.append(el("tr",{},el("td",{},box),el("td",{},chip(r.tag)),el("td",{textContent:r.albums}),el("td",{textContent:r.songs}),el("td",{textContent:r.reasons.map(x=>why[x]||x).join(", ")}),el("td",{textContent:r.example})))});
 const copy=el("button",{className:"chip",textContent:"copy ticked tags (JSON)",onclick:()=>{const t=JSON.stringify([...marked].sort());(navigator.clipboard?navigator.clipboard.writeText(t):Promise.reject()).catch(()=>prompt("Ticked tags",t))}});
 const det=el("details",{},el("summary",{textContent:"Flagged tags ("+N.flagged+")"}),el("div",{},copy," ",count),
  el("div",{className:"scroll qlist"},el("table",{},el("thead",{},el("tr",{},...["not a genre","tag","albums","songs","why flagged","example album"].map(t=>el("th",{textContent:t})))),body)),
  N.flagged>N.rows.length?el("div",{className:"sub",textContent:"+"+(N.flagged-N.rows.length)+" more one-album tags not listed"}):"");
 save();$("detail").before(h,sub,det)})();
