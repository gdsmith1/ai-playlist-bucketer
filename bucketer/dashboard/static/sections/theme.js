/* theme: toggle between the Aero look (default) and the original Monokai look; choice is remembered in localStorage */
{const root=document.documentElement,btn=document.getElementById("themebtn"),mono=document.getElementById("theme-monokai"),aero=document.getElementById("theme-aero"),scenery=document.getElementById("scenery");
 const apply=t=>{const m=t==="monokai";root.dataset.theme=t;mono.media=m?"all":"not all";aero.media=m?"not all":"all";scenery.hidden=m;
  btn.textContent=m?"Switch to Aero":"Switch to Monokai";btn.setAttribute("aria-pressed",m);btn.setAttribute("aria-label",m?"Monokai theme on; switch to Aero":"Aero theme on; switch to Monokai")};
 apply(root.dataset.theme);
 btn.onclick=()=>{const t=root.dataset.theme==="monokai"?"aero":"monokai";apply(t);try{localStorage.setItem("dashboard-theme",t)}catch(e){}}}
