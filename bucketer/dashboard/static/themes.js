/* THE single place where the two themes differ in JavaScript. Every section reads these through tv("<key>"); no section branches on the theme itself.
   The theme is fixed per page load (theme.js reloads on toggle), so values are read once at render time.
   Add a new difference here (both columns) and use tv() at the call site. Markup that one theme alone owns uses data-theme-only instead (see THEMES.md). */
const THEME_VALUES={
 aero:{
  palette:["#00b4e6","#3ddc1e","#ff9f1a","#2f6fe0","#14d1b8","#c6e61f"],
  muted:"#9db8c8",good:"#3ddc1e",mid:"#00b4e6",third:"#2f7fd8",warn:"#ffb21a",
  heat:(td,a)=>{td.style.background=ramp(a);if(a>HOT)td.classList.add("hot")},
  matrix:(td,a)=>{td.style.background=ramp(a);if(a>HOT)td.classList.add("hot")},
  fx:true,truncateLists:true,toolsMin:1,fitTag:"span",fitBarsInPlaylist:true,splitTiles:true,warnClass:true,
  emptyNote:text=>el("div",{className:"note empty"},el("span",{className:"orb","aria-hidden":"true"}),el("div",{},el("h3",{textContent:"Nothing here yet"}),el("p",{textContent:text})))},
 monokai:{  // the original look: values copied from main before the Aero redesign
  palette:["#a6e22e","#66d9ef","#f92672","#fd971f","#ae81ff","#e6db74"],
  muted:"#75715e",good:"#a6e22e",mid:"#66d9ef",third:"#ae81ff",warn:"#fd971f",
  heat:(td,a)=>{td.style.setProperty("--a",(0.08+0.92*a).toFixed(2));if(a>HOT)td.classList.add("hot")},
  matrix:(td,a)=>{td.style.background="rgba(174,129,255,"+(.08+.8*a)+")"},
  fx:false,truncateLists:false,toolsMin:12,fitTag:"div",fitBarsInPlaylist:false,splitTiles:false,warnClass:false,
  emptyNote:text=>el("div",{className:"note",textContent:"Nothing here yet. "+text})}};
const HOT=.55,RAMP=[[0,[255,255,255]],[.5,[0,180,230]],[1,[10,58,150]]];  // Aero's white-to-blue heat ramp
function ramp(a){a=Math.max(0,Math.min(1,a));let k=1;while(a>RAMP[k][0])k++;const [p,c0]=RAMP[k-1],[q,c1]=RAMP[k],t=(a-p)/(q-p);return "rgb("+c0.map((c,i)=>Math.round(c+(c1[i]-c)*t)).join(",")+")"}
const tv=key=>(THEME_VALUES[document.documentElement.dataset.theme]||THEME_VALUES.monokai)[key];
