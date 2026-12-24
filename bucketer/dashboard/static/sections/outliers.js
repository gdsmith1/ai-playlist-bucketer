$("outsub").textContent="Albums that no recommended bucket describes well, so a custom bucket may suit them better. Fit is how much of an album's tags (umbrella tags aside) belong to its closest bucket: 0% means none, 100% means all. Albums under "+Math.round(D.outlier_fit*100)+"% are listed here, along with albums that have no tags. Albums by the same artist share a row, and albums at 0% are collapsed below.";
let sortKey="fit",asc=true,zeroOpen=false;const cols=[["cover",""],["artist","artist"],["album","album"],["songs","songs"],["reason","reason"],["fit","fit"],["nearest","nearest bucket"],["tags","tags"]];
function fitCell(f,label){const w=Math.round(Math.max(0,Math.min(1,f))*100),b=el(tv("fitTag"),{className:"fitbar",title:"fit "+w+"%"},el("i"));b.firstChild.style.width=w+"%";return el("td",{className:"fit"},(label||w+"%")+" ",b)}
function outlierRow(o){const tr=el("tr");[o.cover,o.artist,o.album,o.songs,o.reason,o.fit,o.nearest||"",""].forEach((v,i)=>tr.append(i==0?el("td",{className:"cv"},art(v,o.artist+" - "+o.album)):i==5?fitCell(v):i==7?el("td",{},...o.tags.map(chip)):i==1?el("td",{},lfmArtist(v)):i==2?el("td",{},...joined(o.albums.map(a=>lfmAlbum(o.artist,a)),", ")):el("td",{textContent:v})));return tr}
function draw(){const q=$("q").value.toLowerCase();const rows=D.outliers.filter(o=>(o.artist+" "+o.album+" "+o.tags.join(" ")+" "+o.reason).toLowerCase().includes(q))
 .sort((a,b)=>{const x=a[sortKey],y=b[sortKey];const r=typeof x=="number"?x-y:String(x).localeCompare(String(y));return asc?r:-r});
 const zero=rows.filter(o=>o.fit==0),rest=rows.filter(o=>o.fit>0);
 $("oh").replaceChildren(...cols.map(([k,l])=>el("th",{textContent:l+(sortKey==k?(asc?" ▲":" ▼"):""),onclick:()=>{asc=sortKey==k?!asc:true;sortKey=k;draw()}})));
 $("ob").replaceChildren(...rest.map(outlierRow));$("oz").replaceChildren(...zero.map(outlierRow));
 const open=zeroOpen||(q&&zero.length>0);$("zerobox").hidden=!open||!zero.length;$("zerotoggle").hidden=!zero.length;
 $("zerotoggle").setAttribute("aria-expanded",String(open));$("zerotoggle").textContent=(open?"Hide ":"Show ")+zero.length+(zero.length==1?" album":" albums")+" with 0% fit (no tag in any bucket)"}
$("zerotoggle").onclick=()=>{zeroOpen=!zeroOpen;draw()};
$("q").oninput=draw;draw();
