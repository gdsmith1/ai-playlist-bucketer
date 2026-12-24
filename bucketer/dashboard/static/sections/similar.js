(()=>{const S=D.similar_network;if(!S.rows.length)return;
 const h=el("h2",{textContent:"Similar to your outliers"}),sub=el("div",{className:"sub",textContent:"Artists Last.fm considers similar to your outlier artists ("+S.with_neighbours+" of "+S.outliers+" have any). Similar artists already in your playlist hint at where an outlier belongs, and \"leans\" names the bucket those artists mostly sit in (big buckets win more often). The ones not in your playlist are ideas for new listening."});
 const rec=el("div",{className:"simrec"},el("b",{textContent:"Suggested most often, not in your playlist: "}),...lfmArtists(S.recommended.map(r=>r.artist)));
 const rows=S.rows.map(r=>el("tr",{},el("td",{},lfmArtist(r.artist)),el("td",{},...(r.inside.length?lfmArtists(r.inside):["-"])),el("td",{textContent:r.leans||"-"}),el("td",{},...(r.outside.length?lfmArtists(r.outside):["-"]))));
 const t=el("table",{},el("thead",{},el("tr",{},...["outlier artist","in playlist","leans","not in playlist"].map(x=>el("th",{textContent:x})))),el("tbody",{},...rows));
 $("detail").before(h,sub,rec,el("div",{className:"scroll"},t))})();
