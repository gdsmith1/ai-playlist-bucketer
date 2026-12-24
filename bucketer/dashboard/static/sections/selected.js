{const host=$("panel-selected");
if(!D.jev){host.append(tv("emptyNote")("This tab fills in after a model sorts your albums into the buckets you choose. It then shows how many songs landed in each bucket, how the model scored each album, and what fit nowhere (the other bucket). This page was made before that step."))}
else{const J=D.jev,recs=D.album_records,T=J.threshold,keys=J.buckets.map(b=>b.key);
 const sec=el("div",{id:"yourbuckets"});host.append(sec);
 const stat=(k,v,sub)=>el("div",{className:"stat"},el("b",{textContent:v}),k,sub?el("div",{className:"sub",textContent:sub}):"");
 const split=(k,x)=>tv("splitTiles")?stat("albums in "+k,x.albums,x.songs+" songs"):stat("in "+k,unit(x));
 const unit=x=>x.albums+" albums · "+x.songs+" songs";
 const sp=n=>(100*n/Math.max(1,D.songs)).toFixed(1)+"%";
 const h2=(t,s)=>{sec.append(el("h2",{textContent:t}));if(s)sec.append(el("div",{className:"sub",textContent:s}))};
 const colorOf=k=>COLORS[keys.indexOf(k)%COLORS.length];
 const best=r=>Object.entries(r.jev.scores).sort((a,b)=>b[1]-a[1])[0]||["",0];
 const isOther=r=>!r.jev.matched.length;
 const drill=el("div",{className:"drill",hidden:true});
 function browse(title,rows){const list=el("div",{className:"scroll"});albumTable(rows,list);
  drill.hidden=false;drill.replaceChildren(el("div",{className:"drillhead"},el("h3",{textContent:title+": "+rows.length+" albums"}),el("button",{className:"more",textContent:"Close",onclick:()=>{drill.hidden=true}})),list);
  drill.scrollIntoView({block:"nearest"})}
 const hbars=(rows,aria)=>{const top=Math.max(1,...rows.map(r=>r.value));
  return el("div",{role:"img","aria-label":aria},...rows.map(r=>{const i=el("i");i.style.width=(100*r.value/top)+"%";i.style.background=r.color;
   return el("div",{className:"hbar",title:r.label+": "+r.text},el("span",{className:"t",textContent:r.label}),el("div",{className:"track"},i),el("span",{className:"n",textContent:r.text}))}))};

 h2("Selected buckets","The buckets you chose, filled in by the model. It scored every album against every bucket: an album goes into each bucket where its score reaches "+T+", and into other if it reaches none.");
 sec.append(el("div",{className:"stats"},stat("buckets",J.bucket_count),split("one bucket",J.one),split("2+ buckets",J.several),split("other",J.other),stat("score threshold",T)));

 h2("Songs per bucket","A song counts in every bucket its album went into, so the bars can add up to more than "+D.songs+" songs. Other holds the songs whose album went into none. Percentages are of all songs.");
 const rows=J.buckets.map(b=>({label:b.key,value:b.songs,text:b.songs+" songs · "+sp(b.songs),color:colorOf(b.key)}));
 rows.push({label:"other",value:J.other.songs,text:J.other.songs+" songs · "+sp(J.other.songs),color:tv("muted")});
 sec.append(hbars(rows,"Songs per selected bucket and other"));

 h2("How many buckets each album went into");
 const mc=[0,0,0,0],ms=[0,0,0,0];recs.forEach(r=>{const n=Math.min(3,r.jev.matched.length);mc[n]++;ms[n]+=r.songs});
 sec.append(hbars(["0 (other)","1","2","3 or more"].map((l,i)=>({label:l,value:mc[i],text:mc[i]+" albums · "+ms[i]+" songs",color:i?[0,tv("good"),tv("mid"),tv("third")][i]:tv("muted")})),"How many buckets each album went into"));

 h2("Buckets");
 const cards=el("div",{className:"cards"});
 const mk=(title,badge,sub,color,body,cls)=>{const card=el("div",{className:"card"});card.style.setProperty("--c",color);
  const head=el("button",{className:"head",type:"button",onclick:()=>card.classList.toggle("open")},el("h3",{textContent:title}),badge?el("span",{className:"badge "+(cls||badge),textContent:badge}):"",el("span",{className:"sub",textContent:sub}));
  card.append(head,body);cards.append(card);return card};
 J.buckets.forEach(b=>{const body=el("div",{className:"more"});
  if(b.description)body.append(el("div",{className:"ex",textContent:b.description}));
  if(b.shared)body.append(el("div",{className:"sub",textContent:b.shared+" of these albums are also in another bucket"}));
  if(b.agreement){const a=b.agreement;body.append(el("div",{className:"ex",title:"The model's picks for this bucket compared with the albums whose Last.fm tags put them in the recommended bucket of the same name. Large \"only\" counts mean the two disagree about what belongs here.",
   textContent:"model vs tags: "+a.both+" both · "+a.jev_only+" model only · "+a.tags_only+" tags only ("+a.jev+" by the model, "+a.tags+" by tags)"}))}
  body.append(b.top.length?lst("highest scores: ",b.top.map(t=>el("span",{},lfmPair(t.artist,t.album)," ("+t.score.toFixed(2)+")")),3):el("div",{className:"ex",textContent:"highest scores: none"}));
  body.append(el("button",{className:"more",textContent:"Browse "+b.albums+" albums",onclick:()=>browse(b.key,recs.filter(r=>r.jev.matched.includes(b.key)).sort((x,y)=>y.jev.scores[b.key]-x.jev.scores[b.key]||y.songs-x.songs))}));
  mk(b.key,b.source,b.albums+" albums · "+b.songs+" songs",colorOf(b.key),body,b.source=="custom"?"custom":"")});
 {const body=el("div",{className:"more"},el("div",{className:"ex",textContent:"Albums that scored below "+T+" in every bucket."}),
   el("button",{className:"more",textContent:"Browse "+J.other.albums+" albums",onclick:()=>browse("other",recs.filter(isOther))}));
  mk("other","fallback",unit(J.other),tv("muted"),body)}
 sec.append(cards,drill);

 h2("Score distribution","Every score the model gave, one per album and bucket. The dashed line is the threshold; the highlighted bars just below it (within "+J.borderline_below+") are near-misses that a slightly lower threshold would let in.");
 const sel=el("select",{"aria-label":"bucket for the score histogram"},el("option",{value:"",textContent:"all buckets"}),...keys.map(k=>el("option",{value:k,textContent:k})));
 const histBox=el("div");sec.append(el("div",{className:"filters"},sel),histBox);
 const STEP=0.25;
 function drawHist(){const only=sel.value,vals=[];recs.forEach(r=>Object.entries(r.jev.scores).forEach(([k,v])=>{if(keys.includes(k)&&(!only||k==only))vals.push(v)}));
  if(!vals.length){histBox.replaceChildren(el("div",{className:"sub",textContent:"no scores"}));return}
  const lo=Math.min(0,Math.floor(Math.min(...vals)/STEP)*STEP),hi=Math.max(T,Math.max(...vals))+1e-9,n=Math.max(1,Math.ceil((hi-lo)/STEP)),bins=Array(n).fill(0);
  vals.forEach(v=>{bins[Math.min(n-1,Math.floor((v-lo)/STEP))]++});const top=Math.max(...bins);
  const hist=el("div",{className:"hist",role:"img","aria-label":"Histogram of "+vals.length+" scores, threshold "+T+", "+vals.filter(v=>v>=T-J.borderline_below&&v<T).length+" within "+J.borderline_below+" below it"});
  bins.forEach((c,i)=>{const a=lo+i*STEP,col=el("div",{className:"col",title:a.toFixed(2)+" to "+(a+STEP).toFixed(2)+": "+c+" scores"},el("span",{textContent:c||""}));
   const bar=el("i");bar.style.height=(100*c/top*.85)+"%";bar.style.background=a>=T-1e-9?tv("good"):a>=T-J.borderline_below-1e-9?tv("warn"):tv("muted");col.append(bar);hist.append(col)});
  const line=el("div",{className:"thr"},el("span",{textContent:"threshold "+T}));line.style.left="calc(4px + (100% - 8px) * "+((T-lo)/(n*STEP))+")";hist.append(line);
  histBox.replaceChildren(hist,el("div",{className:"haxis"},...bins.map((c,i)=>el("span",{textContent:(lo+i*STEP).toFixed(2)}))))}
 sel.onchange=drawHist;drawHist();

 h2("What if the threshold were different","How many songs would end up in other at each threshold, worked out from the scores the model already gave. A lower threshold leaves fewer songs in other but puts more albums in several buckets. The current threshold is outlined.");
 const ths=[...new Set([0.5,0.75,1,1.25,1.5,T])].sort((a,b)=>a-b);
 sec.append(el("div",{className:"whatif"},...ths.map(t=>{const o=recs.filter(r=>Math.max(...keys.map(k=>r.jev.scores[k]??-Infinity))<t);
  const s=el("div",{className:"stat"+(t==T?" cur":""),title:o.length+" albums"},el("b",{textContent:o.reduce((n,r)=>n+r.songs,0)+" songs"}),"in other at "+t+(t==T?" (current)":""),el("div",{className:"sub",textContent:o.length+" albums · "+sp(o.reduce((n,r)=>n+r.songs,0))}));return s})));

 h2("Bucket overlap","Albums the model put in both the row's bucket and the column's; the diagonal is each bucket's size. Brighter cells share more of the smaller bucket. Heavy overlap means two buckets may describe the same music.");
 {const m=keys.map(a=>keys.map(b=>recs.filter(r=>r.jev.matched.includes(a)&&r.jev.matched.includes(b)).length));
  const tbl=el("table",{className:"ov"},el("thead",{},el("tr",{},el("th"),...keys.map(k=>el("th",{textContent:k,scope:"col"})))),
   el("tbody",{},...keys.map((a,i)=>el("tr",{},el("th",{className:"rh",textContent:a,scope:"row"}),...keys.map((b,j)=>{const td=el("td",{textContent:m[i][j],className:i==j?"d":"",title:a+" and "+b+": "+m[i][j]+" albums"});
    if(i!=j){tv("matrix")(td,m[i][j]/Math.max(1,Math.min(m[i][i],m[j][j])))}return td})))));
  sec.append(el("div",{className:"scroll",style:"padding:8px"},tbl))}

 h2("What fell into other","The largest albums and artists that scored below "+T+" everywhere, with the bucket they came closest to. A score just under "+T+" is a near-miss; a low one suggests a bucket is missing.");
 {const oth=recs.filter(isOther).sort((a,b)=>b.songs-a.songs);
  const row=(cells)=>el("tr",{},...cells.map(v=>v instanceof Node?el("td",{},v):el("td",{textContent:v})));
  const tbl=(heads,body)=>el("div",{className:"scroll",style:"max-height:340px"},el("table",{},el("thead",{},el("tr",{},...heads.map(h=>el("th",{textContent:h})))),el("tbody",{},...body)));
  sec.append(el("h3",{textContent:"Albums"}),tbl(["artist","album","songs","closest bucket","score"],oth.slice(0,20).map(r=>{const[k,v]=best(r);return row([lfmArtist(r.artist),lfmAlbum(r.artist,r.album),r.songs,k,v.toFixed(2)])})));
  const by={};oth.forEach(r=>{const a=by[r.artist]||(by[r.artist]={artist:r.artist,albums:0,songs:0,top:r});a.albums++;a.songs+=r.songs;if(best(r)[1]>best(a.top)[1])a.top=r});
  sec.append(el("h3",{textContent:"Artists"}),tbl(["artist","albums","songs","closest bucket","score"],Object.values(by).sort((a,b)=>b.songs-a.songs).slice(0,15).map(a=>{const[k,v]=best(a.top);return row([lfmArtist(a.artist),a.albums,a.songs,k,v.toFixed(2)])})))}

 h2("Borderline albums","Scores that missed the threshold by "+J.borderline_below+" or less, one row per album and bucket: "+J.borderline.total+" in all"+(J.borderline.total>J.borderline.rows.length?" (top "+J.borderline.rows.length+" shown)":"")+". A slightly lower threshold would add these albums to those buckets.");
 const body=el("tbody");J.borderline.rows.forEach(b=>body.append(el("tr",{},el("td",{},lfmArtist(b.artist)),el("td",{},lfmAlbum(b.artist,b.album)),...[b.bucket,b.score.toFixed(2)].map(v=>el("td",{textContent:v})))));
 sec.append(el("div",{className:"scroll",style:"max-height:320px"},el("table",{},el("thead",{},el("tr",{},...["artist","album","bucket","score"].map(h=>el("th",{textContent:h})))),body)))}}
