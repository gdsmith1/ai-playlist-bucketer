(()=>{const Q=D.quality,pct=(n,of)=>of?Math.round(100*n/of)+"%":"0%";
 const h=el("h2",{textContent:"Data quality"}),sub=el("div",{className:"sub",textContent:"How much Last.fm knows about your albums. Album tags describe the record itself; when an album has none, its artist's tags stand in, which is less precise for artists who changed style."});
 const tiles=el("div",{className:"stats"});
 [["album tags",Q.album_level],["artist tags only",Q.artist_only],["no tags",Q.untagged],["no cover",Q.no_cover]].forEach(([k,v])=>
  tiles.append(el("div",{className:"stat"},el("b",{className:tv("warnClass")&&k!="album tags"&&v.albums?"warn":"",textContent:v.albums+" ("+pct(v.albums,Q.total.albums)+")"}),k,el("div",{className:"sub",textContent:v.songs+" songs, "+pct(v.songs,Q.total.songs)}))));
 const rows=Q.artist_only_list,body=el("tbody");
 rows.forEach(r=>body.append(el("tr",{},el("td",{className:"cv"},art(r.cover,r.artist+" - "+r.album)),el("td",{},lfmArtist(r.artist)),el("td",{},lfmAlbum(r.artist,r.album)),el("td",{textContent:r.songs}),el("td",{},...r.tags.map(chip)))));
 const more=Q.artist_only.albums-rows.length;
 const det=el("details",{},el("summary",{textContent:"Albums with only artist tags ("+Q.artist_only.albums+")"}),
  el("div",{className:"scroll qlist"},el("table",{},el("thead",{},el("tr",{},...["","artist","album","songs","artist tags"].map(t=>el("th",{textContent:t})))),body)),
  more>0?el("div",{className:"sub",textContent:"+"+more+" more with fewer songs"}):"");
 $("detail").before(h,sub,tiles,det)})();
