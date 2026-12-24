const cards=D.clusters.map((c,i)=>{const more=el("div",{className:"more"},...c.tags.map(chip));
 if(c.covers.length)more.append(el("div",{className:"thumbs"},...c.covers.map(v=>art(v.url,v.title))));
 more.append(lst("e.g. ",c.examples.map(e=>el("span",{},lfmPair(e.artist,e.album)," ("+e.songs+(e.songs==1?" song":" songs")+")")),3));
 if(c.similar.length)more.append(lst("similar artists not in your playlist: ",c.similar.map(lfmArtist),5,", "));
 more.append(el("button",{className:"more",textContent:"Browse "+c.albums+" albums",onclick:()=>openBucket(c.seed)}));
 const head=el("button",{className:"head",type:"button",onclick:()=>card.classList.toggle("open")},el("span",{className:"rank",textContent:"#"+(i+1)}),
  el("h3",{textContent:c.label_tags.join(" · "),title:"Called "+c.seed+" in the charts and tables"}),el("span",{className:"sub",textContent:c.albums+" albums · "+c.songs+" songs"}),
  el("span",{className:"sub",title:"How often this bucket's tags appear on the same albums. High means the tags mostly label the same records; low means the bucket joins tags that rarely meet.",textContent:c.cohesion==null?"cohesion n/a (one tag)":"cohesion "+Math.round(c.cohesion*100)+"%"}));
 const card=el("div",{className:"card"+(D.clusters.length<=12?" open":"")},head,more);card.style.setProperty("--c",COLORS[i%COLORS.length]);$("clusters").append(card);return card});
if(cards.length>tv("toolsMin"))$("clusters").before(el("div",{className:"tools"},el("button",{className:"btn",textContent:"Expand all",onclick:()=>cards.forEach(c=>c.classList.add("open"))}),
 el("button",{className:"btn",textContent:"Collapse all",onclick:()=>cards.forEach(c=>c.classList.remove("open"))}),el("span",{className:"sub",textContent:" click a bucket to open it"})));
