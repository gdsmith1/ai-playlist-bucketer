/* theme: toggle between the registered themes (THEMES in render.py, embedded as data-themes on the button); choice is remembered in localStorage. JS-rendered values come from tv() in themes.js and are read once at render, so a toggle reloads the page (the tab lives in the URL hash). */
{const root=document.documentElement,btn=document.getElementById("themebtn"),themes=JSON.parse(btn.dataset.themes),keys=themes.map(t=>t.key);
 const label=k=>themes.find(t=>t.key===k).label;
 const apply=k=>{root.dataset.theme=k;themes.forEach(t=>{document.getElementById("theme-"+t.key).media=t.key===k?"all":"not all"});
  const next=keys[(keys.indexOf(k)+1)%keys.length];btn.textContent="Switch to "+label(next);btn.setAttribute("aria-label",label(k)+" theme on; switch to "+label(next))};
 apply(keys.includes(root.dataset.theme)?root.dataset.theme:keys[0]);
 btn.onclick=()=>{const k=keys[(keys.indexOf(root.dataset.theme)+1)%keys.length];try{localStorage.setItem("dashboard-theme",k)}catch(e){}location.reload()}}
