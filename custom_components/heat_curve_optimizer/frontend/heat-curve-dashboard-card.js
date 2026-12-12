class HeatCurveDashboardCard extends HTMLElement {
  setConfig(config) {
    this.config = config || {};
    if (!this.shadowRoot) this.attachShadow({mode:"open"});
  }
  set hass(hass) { this._hass=hass; this.render(); }
  getCardSize(){ return 12; }
  getGridOptions(){ return {columns:"full",rows:"auto"}; }
  connectedCallback(){ this._tab=this._tab||"overview"; }
  entity(id){
    const key=id.split(".")[1];
    const explicit=this.config?.[key==="i_applied_the_recommendation"?"applied_button":key];
    if(typeof explicit==="string" && explicit.trim()) return explicit.trim();
    const states=this._hass?.states||{};
    if(states[id]) return id;
    const matches=Object.keys(states).filter(e=>e.startsWith(id+"_") && /^\d+$/.test(e.slice(id.length+1)));
    return matches.length===1 ? matches[0] : id;
  }
  v(id, fallback="—"){ const s=this._hass?.states?.[this.entity(id)]; return s ? s.state : fallback; }
  a(id,key,fallback=null){ return this._hass?.states?.[this.entity(id)]?.attributes?.[key] ?? fallback; }
  esc(v){ return String(v??"—").replace(/[&<>"']/g,m=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"}[m])); }
  async selectSource(mode){
    if(this._historyBusy) return;
    if(mode==="history" && !window.confirm("Potwierdź, że ogrzewanie było aktywne w wybranym okresie. Import nie usuwa profilu budynku.")) return;
    this._historyBusy=true; this._historyMessage=""; this.render();
    try {
      await this._hass.callService("heat_curve_optimizer","select_data_source",{
        entity_id:this.entity("sensor.recommendation"),mode,
        hours:this._historyHours||([24,48,72,168].includes(Number(this.a("sensor.recommendation","analysis_hours",24)))?Number(this.a("sensor.recommendation","analysis_hours",24)):24),confirm_heating:mode==="history"
      });
      this._historyMessage="Polecenie wykonane. Sprawdź status importu poniżej.";
    } catch(e) { this._historyMessage="Błąd: "+(e.message||String(e)); }
    finally { this._historyBusy=false; this.render(); }
  }
  render(){
    if(!this.shadowRoot||!this._hass)return;
    const rec=this.v("sensor.recommendation","unavailable"), adj=this.a("sensor.recommendation","recommended_adjustment_c",null);
    const conf=this.v("sensor.confidence","0"), cov=this.v("sensor.data_coverage","0");
    const zones=this.a("sensor.recommendation","zones",{})||{}, rooms=this.a("sensor.recommendation","room_diagnostics",{})||{};
    const hyd=this.a("sensor.recommendation","hydraulic_diagnostics",{})||{}, curve=this.a("sensor.recommendation","curve_shape_advice",{})||{};
    const profile=this.a("sensor.recommendation","house_profile",{})||{}, response=this.a("sensor.recommendation","estimated_response_hours",null);
    const reason=this.a("sensor.recommendation","reason",this.v("sensor.diagnostic_reason",""));
    const outside=this.a("sensor.recommendation","outdoor_average","—");
    const target=this.a("sensor.recommendation","target_average","—");
    const attr=(key,fallback)=>this.a("sensor.recommendation",key,fallback);
    const historyState=attr("history_import_status","not_requested");
    const historyLabel=({imported:"Zaimportowano",no_history:"Brak prawidłowej historii",import_failed:"Błąd importu",waiting_for_sensors:"Oczekiwanie na czujniki",not_requested:"Nie uruchomiono"})[historyState]||historyState;
    const historyHours=this._historyHours||Number(attr("analysis_hours",24));
    const status=rec==="stabilizing"?"Stabilizacja":rec==="raise"?"Podnieś":rec==="lower"?"Obniż":rec==="no_change"?"Bez zmian":rec==="zone_conflict"?"Konflikt stref":rec;
    const roomRows=Object.entries(rooms.rooms||{}).map(([id,r])=>`<div class="row"><span>${this.esc(id.split(".").pop().replaceAll("_"," "))}</span><b>${this.esc(r.average)} °C</b><em class="${r.error>0.3?"bad":r.error<-.3?"warn":"ok"}">${r.error>0?"+":""}${this.esc(r.error)} °C</em></div>`).join("")||'<div class="muted">Dane pojawią się po zebraniu historii.</div>';
    const nav=[["overview","mdi:view-dashboard-outline","Przegląd"],["rooms","mdi:home-thermometer-outline","Pomieszczenia"],["learning","mdi:brain","Nauka budynku"],["system","mdi:pipe","Instalacja"]].map(([id,icon,label])=>`<button class="nav ${this._tab===id?"active":""}" data-tab="${id}"><ha-icon icon="${icon}"></ha-icon><span>${label}</span></button>`).join("");
    const gauge=(value,label)=>`<div class="gauge" style="--p:${Math.max(0,Math.min(100,Number(value)||0))}"><div><b>${this.esc(value)}%</b><small>${label}</small></div></div>`;
    const spark=(vals)=>{ if(!vals.length)return ""; const w=520,h=115,min=Math.min(...vals),max=Math.max(...vals),d=Math.max(.1,max-min); return vals.map((v,i)=>`${(i/(vals.length-1||1)*w).toFixed(1)},${(h-(v-min)/d*h).toFixed(1)}`).join(" "); };
    const tempSeries=Object.values(rooms.rooms||{}).map(r=>Number(r.average)).filter(Number.isFinite);
    const profileBars=Object.entries(profile).map(([k,p])=>{const e=Number(p.average_error||0),h=Math.min(46,8+Math.abs(e)*30);return `<div class="barwrap"><div class="bar ${e>0.3?"cold":e<-.3?"hot":"good"}" style="height:${h}px"></div><small>${this.esc(k)}</small><b>${e>0?"+":""}${e.toFixed(1)}</b></div>`}).join("");
    this.shadowRoot.innerHTML=`
<style>
:host{display:block;--blue:#1788ff;--cyan:#25c7ff;font-family:Inter,Roboto,Arial,sans-serif;color:#eaf2ff}:host{display:block;width:100%;max-width:100%;min-width:0;box-sizing:border-box;container-type:inline-size;container-name:heatcurve}.shell{box-sizing:border-box;width:100%;max-width:100%;overflow:hidden;background:linear-gradient(145deg,#08131f,#0b1b2b);border:1px solid #20364d;border-radius:22px;padding:22px;box-shadow:0 18px 50px #0007}.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:18px}.brand{display:flex;gap:14px;align-items:center}.logo{font-size:26px;font-weight:900;letter-spacing:2px}.sub,.muted{color:#8fa5bc;font-size:13px}.weather{text-align:right;font-size:25px;font-weight:700}.layout{display:grid;grid-template-columns:minmax(170px,210px) minmax(0,1fr);gap:16px}.layout main{min-width:0;width:100%}.sidebar{background:#091522;border:1px solid #20364d;border-radius:16px;padding:12px;height:max-content;position:sticky;top:8px}.nav{width:100%;display:flex;align-items:center;gap:10px;background:transparent;color:#9fb1c5;border:0;border-radius:10px;padding:12px;margin:3px 0;text-align:left;cursor:pointer}.nav.active{background:linear-gradient(90deg,#0879ff,#1553a9);color:#fff}.nav ha-icon{--mdc-icon-size:20px}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px;width:100%}.card{background:linear-gradient(145deg,#102235,#0c1928);border:1px solid #284059;border-radius:16px;padding:18px;min-width:0}.card h3{margin:0 0 14px;font-size:18px}.status{display:flex;align-items:center;gap:10px;color:#42e696;font-weight:700}.dot{width:12px;height:12px;border-radius:50%;background:#42e696;box-shadow:0 0 18px #42e696}.metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:15px}.metric{background:#0b1826;border-radius:12px;padding:12px}.metric b{display:block;font-size:22px;margin-top:5px}.recommend{display:grid;grid-template-columns:.8fr 1.2fr;gap:12px}.big{font-size:38px;font-weight:800;color:#5aa7ff}.btn{margin-top:13px;background:#0879ff;border:0;color:white;border-radius:10px;padding:13px 16px;width:100%;font-weight:700;cursor:pointer}.btn:disabled{opacity:.4;cursor:not-allowed}.lower{grid-column:1/-1;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}.row{display:grid;grid-template-columns:1fr auto auto;gap:14px;padding:9px 0;border-bottom:1px solid #23374a;text-transform:capitalize}.row em{font-style:normal}.ok{color:#43e58f}.warn{color:#ff9c45}.bad{color:#ff5f63}.bars{height:100px;display:flex;align-items:flex-end;gap:10px}.barwrap{height:92px;flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center}.bar{width:70%;min-width:16px;border-radius:5px 5px 2px 2px}.cold{background:#2479e8}.hot{background:#ff8a2b}.good{background:#38cf80}.barwrap small{font-size:9px;color:#91a8bf;margin-top:4px}.barwrap b{font-size:10px}.kv{display:flex;justify-content:space-between;padding:9px 0;border-bottom:1px solid #23374a}.gauge{--p:0;width:112px;height:112px;border-radius:50%;background:conic-gradient(var(--cyan) calc(var(--p)*1%),#183149 0);display:grid;place-items:center;position:relative}.gauge:after{content:"";position:absolute;inset:10px;background:#0c1a29;border-radius:50%}.gauge>div{z-index:1;text-align:center}.gauge b{display:block;font-size:23px}.gauge small{color:#8fa5bc}.chart{height:140px;width:100%;margin-top:12px}.chart polyline{fill:none;stroke:var(--blue);stroke-width:3;vector-effect:non-scaling-stroke}.chart .target{stroke:#7389a0;stroke-dasharray:7 6;stroke-width:1.5}.viewhide{display:none!important}.curve{font-size:22px;color:#62aaff;font-weight:800}@container heatcurve (width < 1100px){.grid{grid-template-columns:1fr}.lower{grid-template-columns:1fr 1fr}.recommend{grid-template-columns:1fr}.metrics{grid-template-columns:repeat(3,minmax(0,1fr))}}
@container heatcurve (width < 850px){:host{padding-bottom:76px}.shell{border-radius:14px;padding:14px;overflow:visible}.layout{display:block}.sidebar{position:sticky;z-index:20;left:auto;right:auto;bottom:8px;height:auto;display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:4px;padding:6px;background:#091522ee;backdrop-filter:blur(12px);box-shadow:0 8px 30px #000a;margin-top:12px}.nav{min-width:0;width:100%;margin:0;padding:8px 3px;gap:4px;flex-direction:column;justify-content:center;text-align:center;font-size:11px}.nav ha-icon{--mdc-icon-size:21px}.nav span{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}.grid{grid-template-columns:1fr}.lower{grid-template-columns:1fr}.recommend{grid-template-columns:1fr}.metrics{grid-template-columns:repeat(3,minmax(0,1fr))}.metric{padding:9px}.metric b{font-size:18px}.top{align-items:flex-start}.logo{font-size:20px}.weather{font-size:21px}.gauge{width:96px;height:96px}.card{padding:14px}}
@container heatcurve (width < 420px){.shell{padding:11px}.brand{gap:8px}.sub{font-size:11px}.metrics{gap:6px}.metric{padding:8px 6px}.metric span{font-size:11px}.metric b{font-size:16px}.nav{font-size:10px}}
 .history-controls{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.history-controls select{background:#0b1826;color:inherit;border:1px solid #284059;border-radius:8px;padding:10px;max-width:100%}.history-controls .btn{width:auto;flex:1;min-width:120px}.history-controls label{font-size:13px}
</style>
<div class="shell">
 <div class="top"><div class="brand"><ha-icon icon="mdi:home-thermometer-outline"></ha-icon><div><div class="logo">HEAT CURVE</div><div class="sub">inteligentny doradca ogrzewania</div></div></div><div class="weather">${this.esc(outside)} °C<div class="sub">na zewnątrz</div></div></div>
 <div class="layout"><aside class="sidebar">${nav}</aside><main><div class="grid">
  <section class="card tab-overview"><h3>Stan systemu</h3><div style="display:flex;gap:18px;align-items:center"><div>${gauge(cov,"pokrycie")}</div><div style="flex:1"><div class="status"><i class="dot"></i>${this.v("switch.data_collection")==="on"?"Zbieranie danych aktywne":"Zbieranie wstrzymane"}</div><div class="metrics"><div class="metric"><span>Pokrycie</span><b>${this.esc(cov)}%</b></div><div class="metric"><span>Pewność</span><b>${this.esc(conf)}%</b></div><div class="metric"><span>Cel</span><b>${this.esc(target)}°</b></div></div></section>
  <section class="card"><h3>Rekomendacja</h3><div class="recommend"><div><div class="big">${adj==null?"—":`${adj>0?"+":""}${this.esc(adj)} °C`}</div><div class="curve">${this.esc(status)}</div></div><div class="muted">${this.esc(reason)}</div></div><button class="btn" id="applied" ${!["raise","lower"].includes(rec)?"disabled":""}>✓ Zastosowałem rekomendację</button></section>
  <section class="card tab-overview" style="grid-column:1/-1"><h3>Źródło danych</h3>
   <div class="kv"><span>Tryb</span><b>${attr("history_mode","live")==="history"?"Historia Recorder + bieżące":"Bieżące pomiary"}</b></div>
   <div class="history-controls"><label for="history-hours">Okno analizy</label><select id="history-hours" ${this._historyBusy?"disabled":""}>${[24,48,72,168].map(h=>`<option value="${h}" ${h===historyHours?"selected":""}>${h===168?"7 dni":h+" h"}</option>`).join("")}</select></div>
   <div class="history-controls"><button class="btn" id="import-history" ${this._historyBusy?"disabled":""}>${this._historyBusy?"Przetwarzanie…":"Importuj historię i przelicz"}</button><button class="btn" id="live-data" ${this._historyBusy?"disabled":""}>Zbieraj bieżące dane</button></div>
   <p class="muted" role="status">${this.esc(this._historyMessage||"Import wymaga potwierdzenia aktywnego ogrzewania i uprawnień administratora. Profil pozostaje zachowany.")}</p>
   <div class="kv"><span>Status importu</span><b>${this.esc(historyLabel)}</b></div>
   <div class="kv"><span>Zaimportowane próbki</span><b>${this.esc(attr("imported_samples",0))}</b></div>
   <div class="kv"><span>Zapisane / kwalifikowane</span><b>${this.esc(attr("stored_samples",0))} / ${this.esc(attr("eligible_samples",0))}</b></div>
   <div class="kv"><span>Aktywne okno</span><b>${this.esc(attr("analysis_hours","—"))} h</b></div>
   <div class="kv"><span>Ostatni import</span><b>${this.esc(attr("last_history_import",null)?new Date(attr("last_history_import")).toLocaleString("pl-PL"):"—")}</b></div>
   <div class="kv"><span>Stabilizacja</span><b>${this.esc(attr("stabilization_remaining_hours","—"))} h</b></div>
   <div class="muted">${this.esc(attr("history_error",""))}</div>
  </section>
  <section class="card tab-overview" style="grid-column:1/-1"><h3>Temperatury — podgląd</h3><svg class="chart" viewBox="0 0 520 115" preserveAspectRatio="none"><line class="target" x1="0" y1="57" x2="520" y2="57"></line><polyline points="${spark(tempSeries)}"></polyline></svg><div class="sub">Średnie temperatury aktualnie obserwowanych pomieszczeń · linia pomocnicza pokazuje poziom odniesienia.</div></section>\n  <div class="lower">
   <section class="card tab-rooms"><h3>Pomieszczenia</h3>${roomRows}</section>
   <section class="card tab-learning"><h3>Nauka budynku</h3><div class="kv"><span>Czas reakcji</span><b>${response??"uczę się"}${response?" h":""}</b></div><div class="kv"><span>Wniosek krzywej</span><b>${this.esc(curve.recommendation||"wait")}</b></div><div class="bars">${profileBars||'<span class="muted">Za mało danych profilu.</span>'}</div></section>
   <section class="card tab-system"><h3>Instalacja</h3><div class="kv"><span>Zasilanie</span><b>${this.esc(hyd.supply_average)} °C</b></div><div class="kv"><span>Powrót</span><b>${this.esc(hyd.return_average)} °C</b></div><div class="kv"><span>ΔT</span><b>${this.esc(hyd.delta_t_average)} °C</b></div><div class="kv"><span>Status hydrauliki</span><b>${this.esc(hyd.status||"—")}</b></div></section>
  </div>
 </div>
</div>`;
    const applyTab=()=>this.shadowRoot.querySelectorAll("[class*=tab-]").forEach(el=>{const match=[...el.classList].find(x=>x.startsWith("tab-")); el.classList.toggle("viewhide",this._tab!=="overview" && match!==`tab-${this._tab}`);});
    applyTab();
    this.shadowRoot.getElementById("history-hours")?.addEventListener("change",e=>{this._historyHours=Number(e.target.value);});
    this.shadowRoot.getElementById("import-history")?.addEventListener("click",()=>this.selectSource("history"));
    this.shadowRoot.getElementById("live-data")?.addEventListener("click",()=>this.selectSource("live"));
    this.shadowRoot.querySelectorAll(".nav").forEach(btn=>btn.addEventListener("click",()=>{this._tab=btn.dataset.tab;this.render();}));
    this.shadowRoot.getElementById("applied")?.addEventListener("click",()=>this._hass.callService("button","press",{entity_id:this.entity("button.i_applied_the_recommendation")}));
  }
}
customElements.define("heat-curve-dashboard-card",HeatCurveDashboardCard);
window.customCards=window.customCards||[];
window.customCards.push({type:"heat-curve-dashboard-card",name:"Heat Curve Dashboard Card",description:"Responsive dashboard for Heat Curve Optimizer"});
