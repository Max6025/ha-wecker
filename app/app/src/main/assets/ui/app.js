/* Oberflaeche der Wecker-App. Aufbau, Masse und Bedienlogik 1:1 nach dem
   Mockup (Hora Wecker, Stand 08.11.2026). Alle Daten kommen ueber die
   Bruecke window.Android aus dem Kotlin-Backend und gehen dort auch hin. */
(function(){
"use strict";

var A=window.Android||null;
var $=function(s){return document.querySelector(s)};
var $$=function(s){return Array.prototype.slice.call(document.querySelectorAll(s))};
var pad=function(n){return ("0"+n).slice(-2)};
function fmt(h,m){return pad(h)+":"+pad(m)}
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]})}

/* ===================== Bühne ===================== */
var WOLKEN=5, LEBEN_MIN=10, LEBEN_MAX=17, TON_VON=186, TON_BIS=262;
var z=function(a,b){return a+Math.random()*(b-a)};
function Buehne(wurzel,anzahl){
 this.wurzel=wurzel; this.formen=[]; this.aktiv=false;
 for(var i=0;i<anzahl;i++){
  var el=document.createElement("div"); el.className="wolke";
  wurzel.appendChild(el); this.formen.push({el:el,tAus:0,tNeu:0});
 }
}
Buehne.prototype._gebaeren=function(f){
 var el=f.el, groesse=z(38,72);
 el.style.width=groesse+"vw";
 el.style.height=groesse*z(.7,1.2)+"vw";
 el.style.setProperty("--weich",Math.round(groesse*z(.8,1.3))+"px");
 el.style.background="radial-gradient(circle at "+z(32,68)+"% "+z(32,68)+"%, hsl("+
   z(TON_VON,TON_BIS)+" "+z(82,98)+"% "+z(48,64)+"%), transparent 72%)";
 el.style.transition="none";
 el.style.left=z(-22,86)+"vw";
 el.style.top=z(-25,50)+"vh";
 el.style.transform="translate3d(0,0,0) scale("+z(.8,1.05)+")";
 el.style.opacity="0";
 void el.offsetWidth;
 var leben=z(LEBEN_MIN,LEBEN_MAX), blende=Math.min(6,leben/4);
 el.style.transition="transform "+leben+"s cubic-bezier(.37,.16,.32,.96), opacity "+blende+"s ease-in-out";
 el.style.transform="translate3d("+z(-42,42)+"vw, "+z(-24,28)+"vh, 0) scale("+z(.8,1.6)+")";
 el.style.opacity=String(z(.55,.9));
 clearTimeout(f.tAus); clearTimeout(f.tNeu);
 var self=this;
 f.tAus=setTimeout(function(){el.style.opacity="0"},(leben-blende)*1000);
 f.tNeu=setTimeout(function(){self._gebaeren(f)},leben*1000);
};
Buehne.prototype.starten=function(){
 if(this.aktiv)return; this.aktiv=true; var self=this;
 this.formen.forEach(function(f,i){
  clearTimeout(f.tAus); clearTimeout(f.tNeu);
  f.tNeu=setTimeout(function(){self._gebaeren(f)}, i*z(400,1600));
 });
};
Buehne.prototype.stoppen=function(){
 this.aktiv=false;
 this.formen.forEach(function(f){clearTimeout(f.tAus);clearTimeout(f.tNeu);f.el.style.opacity="0"});
};
var buehne=null;
(function(){
 var wurzel=document.getElementById("stage");
 var ruhig=window.matchMedia&&window.matchMedia("(prefers-reduced-motion: reduce)").matches;
 buehne=new Buehne(wurzel,ruhig?3:WOLKEN);
 if(ruhig){
  buehne.formen.forEach(function(f,i){
   var el=f.el,g=42+i*8;
   el.style.width=g+"vw"; el.style.height=g*.9+"vw";
   el.style.setProperty("--weich",Math.round(g*1.2)+"px");
   el.style.background="radial-gradient(circle, hsl("+(200+i*22)+" 90% 56%), transparent 72%)";
   el.style.left=(-10+i*34)+"vw"; el.style.top=(-12+i*14)+"vh"; el.style.opacity=".6";
  });
 }else{
  buehne.starten();
  document.addEventListener("visibilitychange",function(){
   if(document.hidden)buehne.stoppen(); else buehne.starten();
  });
 }
})();

/* ===================== Daten ===================== */
var DAYS=[1,2,3,4,5,6,0], DL=["Mo","Di","Mi","Do","Fr","Sa","So"];
/* Schicht-Wecker: Art des Tages im Schichtplan (wie Home Assistant sie nennt), Name, Kurzname der Kachel */
var SCHICHT=[["frueh","Früh","Früh"],["spaet","Spät","Spät"],["nacht","Nacht","Nacht"],["frei","Frei","Frei"],
 ["tag12","Tag 12 h","T12"],["nacht12","Nacht 12 h","N12"],["arbeit","Arbeit","Arb."]];
function schichtGewaehlt(a){ var l=(a&&a.schichten)||[]; return SCHICHT.filter(function(s){return l.indexOf(s[0])>-1}) }
var DLONG={0:"Sonntag",1:"Montag",2:"Dienstag",3:"Mittwoch",4:"Donnerstag",5:"Freitag",6:"Samstag"};
/* Wecktoene kommen aus dem Handy (Alarm- und Klingeltoene), Wert ist die URI, leer = Standard */
var TONES=[{n:"Standard (Alarmton des Handys)",v:""}];
try{ if(A) TONES=JSON.parse(A.toene()); }catch(e){}
function tonName(v){ for(var i=0;i<TONES.length;i++) if(TONES[i].v===(v||"")) return TONES[i].n.replace(" (Alarmton des Handys)",""); return v?"Eigener Ton":"Standard"; }
var VIBES=["Herzschlag","Kurz","Stakkato","Welle","Aus"];
var SNOOZE=[5,7,9];
var VORWARN=[2,5,10,15,30];
var PERMS={notify:"Benachrichtigungen",fullscreen:"Vollbild-Weckruf",exact:"Exakte Alarme",battery:"Akku-Optimierung",promote:"Live-Benachrichtigung",overlay:"Über anderen Apps anzeigen"};

var S=null;
function leer(){
 return {vol:75,fade:true,vib:true,defTone:"",defSnooze:9,
  cats:[{id:"k1",n:"Aufstehen",bild:"sonne",c:"#FFB457"}],alarms:[],
  api:{url:"",id:"",on:true,letzter:""},prewarn:5,
  sleep:{on:false,start:"22:30",end:"06:30",notify:true,active:false},perms:{},version:""};
}
/* Ohne Bruecke (Vorschau im Browser am Rechner): Beispieldaten des Mockups */
function demo(){
 var s=leer(), t=Date.now();
 s.cats=[{id:"k1",n:"Aufstehen",bild:"sonne",c:"#FFB457"},{id:"k2",n:"Arbeit",bild:"werkzeug",c:"#B8C4D6"},
  {id:"k3",n:"Baustelle",bild:"kegel",c:"#F2C94C"},{id:"k4",n:"Training",bild:"hantel",c:"#45D6B4"},
  {id:"k5",n:"Abfahrt",bild:"transporter",c:"#FF8FA3"},{id:"k6",n:"Pause",bild:"tasse",c:"#A98BFF"},
  {id:"k7",n:"Erinnerung",bild:"klemmbrett",c:"#7FE0A0"}];
 s.alarms=[
  {id:1,h:5,m:30,label:"Frühschicht",cat:"k2",days:[],schichten:["frueh"],on:true,tone:"",vibe:"Herzschlag",snooze:9,next:t+15*3600e3},
  {id:2,h:6,m:10,label:"Aufstehen",cat:"k1",days:[1,2,3,4,5],on:true,tone:"",vibe:"Welle",snooze:9,next:t+16*3600e3},
  {id:3,h:6,m:45,label:"Laufrunde Isar",cat:"k4",days:[2,4],on:true,tone:"",vibe:"Kurz",snooze:5,next:t+40*3600e3},
  {id:4,h:7,m:15,label:"Abfahrt Baustelle",cat:"k5",days:[1,2,3,4,5],on:true,tone:"",vibe:"Stakkato",snooze:5,next:t+17*3600e3},
  {id:5,h:9,m:30,label:"Brotzeit",cat:"k6",days:[1,2,3,4,5],on:false,tone:"",vibe:"Aus",snooze:5,next:null},
  {id:6,h:12,m:0,label:"Material bestellen",cat:"k7",days:[3],on:true,tone:"",vibe:"Kurz",snooze:10,next:t+60*3600e3},
  {id:7,h:13,m:30,label:"Messgerät kalibrieren",cat:"k3",days:[],on:false,tone:"",vibe:"Stakkato",snooze:10,next:null}];
 s.perms={notify:true,fullscreen:true,exact:true,battery:true,promote:true,overlay:true};
 return s;
}
/* Zustand aus dem Backend holen */
function laden(){
 var n=null;
 try{ if(A) n=JSON.parse(A.zustand()); }catch(e){}
 S=n||demo();
 if(!S.cats||!S.cats.length) S.cats=leer().cats;
 if(!S.alarms) S.alarms=[];
 if(!S.api) S.api=leer().api;
 if(!S.sleep) S.sleep=leer().sleep;
 if(!S.perms) S.perms={};
}
/* Zustand ins Backend schreiben; es plant die Weckrufe neu und meldet an HA,
   und gibt den bereinigten Zustand (neue IDs, naechste Ausloesung) zurueck */
function save(pushen){
 var n=null;
 try{ if(A) n=JSON.parse(A.speichern(JSON.stringify(S), pushen!==false)); }catch(e){}
 if(n) S=n;
}
laden();

function kat(id){
 for(var i=0;i<S.cats.length;i++) if(S.cats[i].id===id) return S.cats[i];
 return S.cats[0];
}
function nextOf(a){ return (a.on&&a.next)?new Date(a.next):null }
function upcoming(){
 var l=[];
 S.alarms.forEach(function(a){var d=nextOf(a);if(d)l.push({a:a,d:d})});
 l.sort(function(x,y){return x.d-y.d});
 return l;
}
function dur(ms){
 var min=Math.max(0,Math.round(ms/60000)),h=Math.floor(min/60),m=min%60;
 return h?(h+" Std "+m+" Min"):(m+" Min");
}
/* Restzeit-Pille der Hero-Box: unter 12 Stunden eine Dauer ("in 2 Std 10 Min"),
   sonst Tag und Uhrzeit ("morgen 09:00", "Samstag 09:00", "Sa, 15.11. 09:00") */
function heroRest(d){
 var n=new Date(), ms=d-n;
 if(ms<=12*3600e3) return "in "+dur(ms);
 var tag;
 if(d.toDateString()===n.toDateString()) tag="heute";
 else{
  var t=new Date(n.getFullYear(),n.getMonth(),n.getDate()+1);
  if(d.toDateString()===t.toDateString()) tag="morgen";
  else if(ms<6*86400e3) tag=DLONG[d.getDay()];
  else tag=DL[DAYS.indexOf(d.getDay())]+", "+d.getDate()+"."+(d.getMonth()+1)+".";
 }
 return tag+" "+fmt(d.getHours(),d.getMinutes());
}
function relDay(d){
 var n=new Date();
 if(d.toDateString()===n.toDateString())return "heute";
 var t=new Date(n.getFullYear(),n.getMonth(),n.getDate()+1);
 if(d.toDateString()===t.toDateString())return "morgen";
 return DLONG[d.getDay()];
}
function repeatText(a){
 var sch=schichtGewaehlt(a);
 if(sch.length)return sch.map(function(s){return s[1]}).join(", ");
 if(a.days.length===0)return "einmalig";
 if(a.days.length===7)return "täglich";
 if(a.days.length===5&&[1,2,3,4,5].every(function(d){return a.days.indexOf(d)>-1}))return "Mo–Fr";
 if(a.days.length===2&&a.days.indexOf(6)>-1&&a.days.indexOf(0)>-1)return "Wochenende";
 return DAYS.filter(function(d){return a.days.indexOf(d)>-1}).map(function(d){return DL[DAYS.indexOf(d)]}).join(" ");
}
function haptik(ms){ if(S.vib&&A)try{A.haptik(ms)}catch(e){} }

/* ===================== Mehrere Wecker auf einmal ===================== */
/* "Auswaehlen" oben rechts: dann waehlt ein Tipp die Kachel, und die Leiste unten bietet
   Alle / Ein / Aus / Loeschen. Geloescht wird erst beim zweiten Tipp. */
var wahlAn=false, wahl=[], wegTimer=null;
function wegZurueck(){ clearTimeout(wegTimer); var b=$("#w-weg"); b.classList.remove("sicher"); b.textContent="Löschen"; }
function wahlSetzen(an){
 wahlAn=an; wahl=[]; wegZurueck();
 $("#nav").hidden=an; $("#wahlLeiste").hidden=!an;
 renderAlarms();
}
function wahlKippen(id){
 var k=wahl.indexOf(id); if(k>-1)wahl.splice(k,1); else wahl.push(id);
 haptik(8); wegZurueck(); renderAlarms();
}
function gewaehlte(){ return S.alarms.filter(function(a){return wahl.indexOf(a.id)>-1}) }
$("#wahlBtn").addEventListener("click",function(){ haptik(10); wahlSetzen(!wahlAn); });
$("#w-alle").addEventListener("click",function(){
 wahl=wahl.length===S.alarms.length?[]:S.alarms.map(function(a){return a.id});
 haptik(8); wegZurueck(); renderAlarms();
});
function wahlSchalten(an){
 gewaehlte().forEach(function(a){ a.on=an; if(!an){a.skipNext=false;a.snoozedUntil=0;} });
 haptik(14); save(); wahlSetzen(false);
}
$("#w-ein").addEventListener("click",function(){ wahlSchalten(true) });
$("#w-aus").addEventListener("click",function(){ wahlSchalten(false) });
$("#w-weg").addEventListener("click",function(){
 var b=$("#w-weg");
 if(!b.classList.contains("sicher")){
  b.classList.add("sicher"); b.textContent=wahl.length+" löschen?"; haptik(18);
  clearTimeout(wegTimer); wegTimer=setTimeout(wegZurueck,3500);
  return;
 }
 S.alarms=S.alarms.filter(function(a){return wahl.indexOf(a.id)<0});
 haptik(24); save(); wahlSetzen(false);
});

/* ===================== Weckerliste ===================== */
var heroVorher=null, heroZeitVorher=0;
function huerde(){
 var p=S.perms||{};
 if(p.notify===false) return {t:"Benachrichtigungen sind gesperrt. Ohne sie gibt es weder Weckruf noch Vorwarnung. Hier tippen und erlauben.",k:"notify"};
 if(p.fullscreen===false) return {t:"Vollbild-Weckruf ist gesperrt. Bei ausgeschaltetem Bildschirm kommt sonst nur eine Benachrichtigung. Hier tippen und erlauben.",k:"fullscreen"};
 if(p.overlay===false) return {t:"„Über anderen Apps anzeigen“ ist gesperrt. Bei eingeschaltetem Handy kommt sonst nur eine Benachrichtigung statt der Weckruf-Seite. Hier tippen und erlauben.",k:"overlay"};
 if(p.exact===false) return {t:"Exakte Alarme sind nicht erlaubt, der Wecker klingelt sonst ungenau. Hier tippen und erlauben.",k:"exact"};
 if(p.battery===false) return {t:"Akku-Optimierung ist aktiv. Android kann den Weckruf verzögern. Hier tippen und ausnehmen.",k:"battery"};
 return null;
}
function renderAlarms(){
 /* Auswahl: nur Wecker, die es noch gibt; ohne Wecker gibt es nichts auszuwaehlen */
 wahl=wahl.filter(function(id){return S.alarms.some(function(a){return a.id===id})});
 if(wahlAn&&!S.alarms.length){ wahlAn=false; $("#nav").hidden=false; $("#wahlLeiste").hidden=true; }
 var g=$("#grid"); g.innerHTML="";
 var up=upcoming(), nx=up[0];
 var heroId=nx?nx.a.id:0, heroZeit=nx?nx.d.getTime():0;

 var hero=document.createElement("button"); hero.className="hero";
 if(nx){
  var a=nx.a, k=kat(a.cat);
  hero.style.setProperty("--c",k.c);
  hero.innerHTML=
   bild(k.bild,128,"art")+
   '<div class="hrow"><span class="eyebrow">Nächster Weckruf</span><span class="countdown" id="heroCd">'+heroRest(nx.d)+'</span></div>'+
   '<div class="htime">'+fmt(a.h,a.m)+'</div>'+
   '<div class="hlabel">'+esc(a.label||"Wecker")+'</div>'+
   '<div class="hmeta"><i></i>'+relDay(nx.d)+' · '+esc(k.n)+' · '+repeatText(a)+'</div>';
  hero.addEventListener("click",function(){ if(!wahlAn)openEdit(a.id) });
 }else{
  hero.style.setProperty("--c","#6E86B8");
  hero.innerHTML='<div class="hrow"><span class="eyebrow">Nächster Weckruf</span></div>'+
   '<div class="htime">--:--</div><div class="hlabel">Kein aktiver Wecker</div>'+
   '<div class="hmeta"><i></i>'+(S.alarms.length?"alle Wecker ausgeschaltet":"noch kein Wecker angelegt")+'</div>';
  hero.addEventListener("click",function(){openEdit(null)});
 }
 if(heroVorher!==null && heroVorher!==heroId){
  hero.classList.add("neu", (heroZeit&&heroZeitVorher&&heroZeit<heroZeitVorher)?"hoch":"runter");
 }
 heroVorher=heroId; heroZeitVorher=heroZeit;
 g.appendChild(hero);

 S.alarms.slice().sort(function(a,b){return (a.h*60+a.m)-(b.h*60+b.m)||a.id-b.id}).forEach(function(a){
  var k=kat(a.cat);
  var t=document.createElement("button");
  var gew=wahl.indexOf(a.id)>-1;
  t.className="tile"+(a.on?"":" off")+(wahlAn?" wahl":"")+(gew?" gewaehlt":""); t.style.setProperty("--c",k.c);
  t.setAttribute("aria-label",(a.label||"Wecker")+" "+fmt(a.h,a.m));
  var sch=schichtGewaehlt(a);
  /* Schicht-Wecker: an welchem Tag er als naechstes klingelt, steht sonst nirgends */
  var nd=sch.length?nextOf(a):null;
  var days=sch.length
   ? sch.map(function(s){return '<span class="d on s">'+(sch.length>2?s[2]:s[1])+'</span>'}).join('')+
     (nd?'<span class="wann">'+DL[DAYS.indexOf(nd.getDay())]+' '+nd.getDate()+'.'+(nd.getMonth()+1)+'.</span>':'')
   : a.days.length===0
   ? '<span class="once">Einmalig</span>'
   : DAYS.map(function(d,i){return '<span class="d'+(a.days.indexOf(d)>-1?" on":"")+'">'+DL[i]+'</span>'}).join('');
  var label=esc(a.label||"Wecker");
  if(a.on&&a.hinweis) label+=' <span class="skip">· '+esc(a.hinweis)+'</span>';
  else if(a.on&&a.skipNext) label+=' <span class="skip">· nächster übersprungen</span>';
  else if(a.on&&a.snoozedUntil&&a.snoozedUntil>Date.now()) label+=' <span class="skip">· schlummert</span>';
  t.innerHTML=
   bild(k.bild,104,"art")+
   '<div class="row1"><span class="chip'+(k.n.length>8?" lang":"")+'">'+bild(k.bild,17)+'<span>'+esc(k.n)+'</span></span>'+
   (wahlAn
    ? '<span class="haken" role="checkbox" aria-checked="'+gew+'"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg></span>'
    : '<span class="sw" role="switch" aria-checked="'+a.on+'" data-tog="'+a.id+'" tabindex="0"></span>')+'</div>'+
   '<div class="ttime">'+fmt(a.h,a.m)+'</div>'+
   '<div class="label">'+label+'</div>'+
   '<div class="days">'+days+'</div>';
  kachelBedienung(t,a.id);
  g.appendChild(t);
 });

 var n=S.alarms.length,on=S.alarms.filter(function(a){return a.on}).length;
 $("#alarmCount").textContent=wahlAn?(wahl.length+" ausgewählt"):n?(on+" von "+n+" aktiv · lange drücken zum Bearbeiten"):"";
 $("#emptyState").hidden=n>0;
 var wb=$("#wahlBtn"); wb.hidden=!n; wb.textContent=wahlAn?"Fertig":"Auswählen"; wb.classList.toggle("an",wahlAn);
 $("#addBtn").parentNode.hidden=wahlAn;
 $("#w-alle").textContent=(n&&wahl.length===n)?"Keine":"Alle";
 ["#w-ein","#w-aus","#w-weg"].forEach(function(q){ $(q).disabled=!wahl.length });

 var w=$("#warnRow"), h=huerde();
 if(h){ w.hidden=false; w.innerHTML=icon("schutz",19,1.8)+'<span>'+h.t+'</span>'; w.onclick=function(){ if(A)A.berechtigung(h.k) }; }
 else { w.hidden=true; }

 requestAnimationFrame(chipsAnpassen);
}
/* Kategoriename soll immer vollständig lesbar sein: Schrift so weit verkleinern, bis sie passt */
function chipsAnpassen(){
 $$(".tile .chip").forEach(function(c){
  c.style.fontSize="";
  var fs=parseFloat(getComputedStyle(c).fontSize)||10, schutz=0;
  while(c.scrollWidth>c.clientWidth+0.5 && fs>6 && schutz++<24){ fs-=0.4; c.style.fontSize=fs.toFixed(1)+"px"; }
 });
}
window.addEventListener("resize",function(){requestAnimationFrame(chipsAnpassen)});
/* Kurz tippen: an/aus. Lange drücken: Einstellungen des Weckers. */
function kachelBedienung(el,id){
 var timer=null, lang=false, bewegt=false, x0=0, y0=0;
 el.addEventListener("contextmenu",function(e){e.preventDefault()});
 el.addEventListener("pointerdown",function(e){
  lang=false; bewegt=false; x0=e.clientX; y0=e.clientY;
  el.classList.add("halten");
  clearTimeout(timer);
  timer=setTimeout(function(){
   lang=true; el.classList.remove("halten");
   if(wahlAn)return;
   haptik(18);
   openEdit(id);
  },480);
 });
 el.addEventListener("pointermove",function(e){
  if(Math.abs(e.clientX-x0)>10||Math.abs(e.clientY-y0)>10){bewegt=true;clearTimeout(timer);el.classList.remove("halten")}
 });
 el.addEventListener("pointerup",function(){clearTimeout(timer);el.classList.remove("halten")});
 el.addEventListener("pointercancel",function(){clearTimeout(timer);bewegt=true;el.classList.remove("halten")});
 el.addEventListener("click",function(){
  if(bewegt)return;
  if(wahlAn){ wahlKippen(id); return; }
  if(lang)return;
  toggle(id);
 });
}
function toggle(id){
 var a=S.alarms.filter(function(x){return x.id===id})[0]; if(!a)return;
 a.on=!a.on; if(!a.on){a.skipNext=false;a.snoozedUntil=0;}
 save(); renderAlarms();
}
function show(v){
 /* eine Benachrichtigung kann auf eine andere Seite fuehren: dann ist die Auswahl vorbei */
 if(wahlAn&&v!=="alarms")wahlSetzen(false);
 $$(".view").forEach(function(s){s.classList.toggle("on",s.id==="v-"+v)});
 $$("#nav button").forEach(function(b){if(b.dataset.v===v)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current")});
 if(v==="settings") renderSettings();
}
$("#nav").addEventListener("click",function(e){var b=e.target.closest("button");if(b)show(b.dataset.v)});
function openSheet(s){var e=$(s);e.classList.add("on");e.setAttribute("aria-hidden","false")}
function closeSheet(s){var e=$(s);e.classList.remove("on");e.setAttribute("aria-hidden","true"); if(s==="#s-pick"&&A)try{A.tonStopp()}catch(err){} }
/* Zurueck-Taste von Android: oberste Systemseite schliessen, sonst false */
window.zurueck=function(){
 var offen=$$(".sheet.on");
 if(!offen.length){
  if(wahlAn){ wahlSetzen(false); return true; }
  if(!$("#v-alarms").classList.contains("on")){ show("alarms"); return true; }
  return false;
 }
 offen.sort(function(a,b){return (parseInt(getComputedStyle(b).zIndex)||0)-(parseInt(getComputedStyle(a).zIndex)||0)});
 closeSheet("#"+offen[0].id);
 return true;
};

/* ===================== Einstellungen ===================== */
function renderSettings(){
 $("#p-cats-v").textContent=S.cats.length+" ›";
 $("#p-tone-v").textContent=tonName(S.defTone)+" ›";
 $("#p-snooze-v").textContent=(S.defSnooze?S.defSnooze+" Min":"Aus")+" ›";
 $("#p-vol").value=S.vol; $("#p-vol-v").textContent=S.vol+"%";
 $("#p-fade").setAttribute("aria-checked",String(!!S.fade));
 $("#p-vib").setAttribute("aria-checked",String(!!S.vib));
 $("#p-prewarn-v").textContent=(S.prewarn?S.prewarn+" Min vorher":"Aus")+" ›";
 $("#p-sleep-v").textContent=(S.sleep.on?S.sleep.start+"–"+S.sleep.end:"Aus")+" ›";
 var v=$("#p-api-v"), api=S.api;
 if(!api.id){v.textContent="nicht eingerichtet ›";v.className="val bad";}
 else if(!api.on){v.textContent="Push aus ›";v.className="val";}
 else {v.textContent="Push aktiv ›";v.className="val gut";}
 $$("[data-perm]").forEach(function(b){
  var ok=S.perms[b.dataset.perm], val=b.querySelector(".val");
  if(ok===true){val.textContent="erlaubt ›";val.className="val gut";}
  else if(ok===false){val.textContent="gesperrt ›";val.className="val bad";}
  else {val.textContent="›";val.className="val";}
 });
 $("#version").textContent=S.version?("HA Wecker "+S.version):"";
}
$$("[data-perm]").forEach(function(b){ b.addEventListener("click",function(){ if(A)A.berechtigung(b.dataset.perm) }) });
$("#p-testring").addEventListener("click",function(){ if(A)A.testWeckruf(15) });
$("#p-vol").addEventListener("input",function(){S.vol=Number(this.value);$("#p-vol-v").textContent=S.vol+"%"});
$("#p-vol").addEventListener("change",function(){save(false)});
$("#p-fade").addEventListener("click",function(){S.fade=!S.fade;this.setAttribute("aria-checked",String(S.fade));save(false)});
$("#p-vib").addEventListener("click",function(){S.vib=!S.vib;this.setAttribute("aria-checked",String(S.vib));save(false)});
$("#addBtn").addEventListener("click",function(){openEdit(null)});

/* ===================== Wecker bearbeiten ===================== */
var draft=null, editingId=null, editArt="tage";
function openEdit(id){
 var a=id?S.alarms.filter(function(x){return x.id===id})[0]:null;
 editingId=id||null;
 draft=a?JSON.parse(JSON.stringify(a))
  :{id:0,h:6,m:30,label:"",cat:S.cats[0].id,days:[],schichten:[],on:true,tone:S.defTone||"",vibe:"Herzschlag",snooze:S.defSnooze};
 if(!draft.schichten)draft.schichten=[];
 editArt=draft.schichten.length?"schicht":"tage";
 if(!kat(draft.cat)||kat(draft.cat).id!==draft.cat) draft.cat=S.cats[0].id;
 $("#e-title").textContent=a?"Wecker bearbeiten":"Neuer Wecker";
 $("#e-delete").hidden=!a;
 $("#e-label").value=draft.label;
 buildPicker(draft.h,draft.m); buildDays(); buildArt(); syncEditRows(); openSheet("#s-edit");
}
function akzent(){
 var c=kat(draft.cat).c;
 $("#s-edit").style.setProperty("--accent",c);
 $("#s-pick").style.setProperty("--accent",c);
}
function syncEditRows(){
 var k=kat(draft.cat);
 $("#e-cat-v").innerHTML='<span class="catdot" style="background:'+k.c+'22">'+bild(k.bild,22)+'</span>'+esc(k.n)+' ›';
 $("#e-tone-v").textContent=tonName(draft.tone)+" ›";
 $("#e-vibe-v").textContent=draft.vibe+" ›";
 $("#e-snooze-v").textContent=(draft.snooze?draft.snooze+" Min":"Aus")+" ›";
 akzent();
}
function buildDays(){
 var w=$("#daysPick"); w.innerHTML="";
 DAYS.forEach(function(d,i){
  var b=document.createElement("button"); b.textContent=DL[i];
  b.setAttribute("aria-pressed",String(draft.days.indexOf(d)>-1));
  b.addEventListener("click",function(){
   var k=draft.days.indexOf(d); if(k>-1)draft.days.splice(k,1); else draft.days.push(d);
   b.setAttribute("aria-pressed",String(draft.days.indexOf(d)>-1));
  });
  w.appendChild(b);
 });
}
/* Wochentage oder Schicht: beide Auswahlen bleiben stehen, bis gesichert wird - erst dann gilt die sichtbare */
function buildArt(){
 $$("#artPick button").forEach(function(b){
  b.setAttribute("aria-pressed",String(b.dataset.art===editArt));
  b.onclick=function(){ editArt=b.dataset.art; haptik(8); buildArt(); };
 });
 $("#daysPick").hidden=editArt!=="tage";
 var w=$("#schichtPick"); w.hidden=editArt!=="schicht"; w.innerHTML=""; w.classList.remove("fehlt");
 SCHICHT.forEach(function(s){
  var b=document.createElement("button"); b.textContent=s[1];
  b.setAttribute("aria-pressed",String(draft.schichten.indexOf(s[0])>-1));
  b.addEventListener("click",function(){
   var k=draft.schichten.indexOf(s[0]); if(k>-1)draft.schichten.splice(k,1); else draft.schichten.push(s[0]);
   w.classList.remove("fehlt");
   b.setAttribute("aria-pressed",String(draft.schichten.indexOf(s[0])>-1));
   nachtHinweis();
  });
  w.appendChild(b);
 });
 nachtHinweis();
}
/* Ein Schicht-Wecker klingelt am Tag nach der Schicht - das sieht man der Auswahl nicht an */
function nachtHinweis(){ $("#schichtHinweis").hidden=editArt!=="schicht"; }
var ITEM=46;

/* Ein Rad: endlos, mit Klick bei jedem Schritt und Übertrag auf die Stunde */
function Rad(el,max){
 this.el=el; this.max=max; this.wert=0; this.offset=0; this.aufUeberlauf=null;
 this.posten=[];
 for(var i=0;i<7;i++){ var d=document.createElement("div"); el.appendChild(d); this.posten.push(d); }
 this._binden(); this.zeichnen();
}
Rad.prototype.zeichnen=function(weich){
 var self=this, n=this.max+1;
 this.posten.forEach(function(d,i){
  var rel=i-3, v=((self.wert+rel)%n+n)%n;
  d.textContent=pad(v);
  d.style.transition=weich?"transform .16s cubic-bezier(.3,.9,.4,1)":"none";
  d.style.transform="translateY("+(rel*ITEM+self.offset)+"px)";
  d.style.opacity=rel===0?1:(Math.abs(rel)===1?".5":".22");
 });
};
Rad.prototype.setzen=function(v){ this.wert=((v%(this.max+1))+this.max+1)%(this.max+1); this.offset=0; this.zeichnen(); };
Rad.prototype.schritt=function(d){
 for(var i=0;i<Math.abs(d);i++){
  var s=d>0?1:-1, neu=this.wert+s;
  if(neu>this.max){ neu=0; if(this.aufUeberlauf)this.aufUeberlauf(1); }
  else if(neu<0){ neu=this.max; if(this.aufUeberlauf)this.aufUeberlauf(-1); }
  this.wert=neu;
 }
};
/* Übertrag: die Stunde rutscht sichtbar eine Stelle weiter statt umzuspringen */
Rad.prototype.huepfen=function(d){
 var self=this;
 this.schritt(d);
 this.offset=d>0?ITEM:-ITEM;
 this.zeichnen();
 this.el.classList.add("springt");
 requestAnimationFrame(function(){
  requestAnimationFrame(function(){
   self.offset=0;
   self.posten.forEach(function(el,i){
    var rel=i-3;
    el.style.transition="transform .42s cubic-bezier(.22,1.3,.36,1), opacity .3s ease";
    el.style.transform="translateY("+(rel*ITEM)+"px)";
    el.style.opacity=rel===0?1:(Math.abs(rel)===1?".5":".22");
   });
  });
 });
 clearTimeout(this._sprungT);
 this._sprungT=setTimeout(function(){ self.el.classList.remove("springt") },480);
};
Rad.prototype._binden=function(){
 var self=this, zieht=false, y0=0, letzte=0;
 this.el.addEventListener("pointerdown",function(e){
  zieht=true; y0=e.clientY; letzte=0; self.el.setPointerCapture(e.pointerId);
 });
 this.el.addEventListener("pointermove",function(e){
  if(!zieht)return;
  var dy=e.clientY-y0, schritte=Math.round(-dy/ITEM);
  if(schritte!==letzte){ self.schritt(schritte-letzte); letzte=schritte; klickTon(); }
  self.offset=dy+schritte*ITEM;
  self.zeichnen();
 });
 function los(){
  if(!zieht)return; zieht=false;
  self.offset=0; self.zeichnen(true);
 }
 this.el.addEventListener("pointerup",los);
 this.el.addEventListener("pointercancel",function(){zieht=false;self.offset=0;self.zeichnen(true)});
 this.el.addEventListener("wheel",function(e){
  e.preventDefault();
  self.schritt(e.deltaY>0?1:-1); klickTon(); self.zeichnen();
 },{passive:false});
};

var radH=new Rad($("#rad-h"),23), radM=new Rad($("#rad-m"),59);
radM.aufUeberlauf=function(d){ radH.huepfen(d); };   /* 59 -> 00 zieht die Stunde mit */
function buildPicker(h,m){ radH.setzen(h); radM.setzen(m); }
function readPicker(){ draft.h=radH.wert; draft.m=radM.wert; }

$("#e-cancel").addEventListener("click",function(){closeSheet("#s-edit")});
$("#e-save").addEventListener("click",function(){
 if(editArt==="schicht"){
  /* ohne gewaehlte Schicht gaebe es nie einen Termin */
  if(!draft.schichten.length){
   var w=$("#schichtPick"); w.classList.remove("fehlt"); void w.offsetWidth; w.classList.add("fehlt"); haptik(30);
   return;
  }
  draft.days=[];
 }else draft.schichten=[];
 readPicker();
 draft.label=$("#e-label").value.trim();
 if(editingId){for(var i=0;i<S.alarms.length;i++)if(S.alarms[i].id===editingId)S.alarms[i]=draft;}
 else{draft.id=0;draft.on=true;S.alarms.push(draft);}
 save(); renderAlarms(); closeSheet("#s-edit"); show("alarms");
});
$("#e-delete").addEventListener("click",function(){
 S.alarms=S.alarms.filter(function(a){return a.id!==editingId});
 save(); renderAlarms(); closeSheet("#s-edit");
});
$("#e-preview").addEventListener("click",function(){
 readPicker();
 var d=JSON.parse(JSON.stringify(draft)); d.label=$("#e-label").value.trim(); d.kat=kat(d.cat);
 if(A)A.weckrufVorschau(JSON.stringify(d));
});

/* ===================== Auswahllisten ===================== */
/* eigene: {n:"Eigene Zeit", einheit:"Min", min:1, max:180} haengt eine Zeile mit Eingabefeld an */
function openPick(title,items,current,onPick,render,eigene){
 $("#k-title").textContent=title;
 var l=$("#k-list"); l.innerHTML="";
 var alle=function(){Array.prototype.forEach.call(l.children,function(c){c.firstChild.classList.remove("on")})};
 items.forEach(function(it){
  var b=document.createElement("button"); b.className="item";
  b.innerHTML='<span class="radio'+(it.v===current?" on":"")+'"></span>'+esc(it.n)+'<span class="val">'+(render?render(it):"")+'</span>';
  b.addEventListener("click",function(){ alle(); b.firstChild.classList.add("on"); onPick(it.v); });
  l.appendChild(b);
 });
 if(eigene){
  var fest=items.some(function(it){return it.v===current});
  var row=document.createElement("div"); row.className="item";
  row.innerHTML='<span class="radio'+(!fest&&current>0?" on":"")+'"></span>'+esc(eigene.n)+
   '<input type="number" inputmode="numeric" min="'+eigene.min+'" max="'+eigene.max+'" placeholder="'+(eigene.platzhalter||"")+'" value="'+(!fest&&current>0?current:"")+'">'+
   '<span class="val">'+esc(eigene.einheit||"")+'</span>';
  var inp=row.querySelector("input");
  function uebernehmen(){
   var v=Math.round(Number(inp.value));
   if(!(v>=eigene.min&&v<=eigene.max)) return;
   alle(); row.firstChild.classList.add("on"); onPick(v);
  }
  inp.addEventListener("input",uebernehmen);
  inp.addEventListener("focus",function(){ if(inp.value) uebernehmen(); });
  row.querySelector(".radio").addEventListener("click",function(){ inp.focus(); });
  l.appendChild(row);
 }
 openSheet("#s-pick");
}
$("#k-back").addEventListener("click",function(){closeSheet("#s-pick")});
function vibeBars(it){
 if(it.v==="Aus")return"";
 var pat={"Herzschlag":[14,6,14,4],"Kurz":[8,4],"Stakkato":[6,6,6,6,6],"Welle":[4,8,14,8,4]}[it.v]||[6];
 return '<span class="bars">'+pat.map(function(h){return '<i style="height:'+h+'px"></i>'}).join("")+'</span>';
}
function playTone(name){ if(A)try{A.tonVorschau(name)}catch(e){} }
$("#e-cat").addEventListener("click",function(){
 openPick("Kategorie",S.cats.map(function(k){return{n:k.n,v:k.id}}),draft.cat,
  function(v){draft.cat=v;syncEditRows();},
  function(it){var k=kat(it.v);return '<span class="catdot" style="background:'+k.c+'22">'+bild(k.bild,26)+'</span>'});
});
$("#e-tone").addEventListener("click",function(){
 openPick("Weckton",TONES,draft.tone||"",function(v){draft.tone=v;syncEditRows();playTone(v)});
});
$("#e-vibe").addEventListener("click",function(){
 openPick("Vibration",VIBES.map(function(t){return{n:t,v:t}}),draft.vibe,function(v){draft.vibe=v;syncEditRows();if(A&&v!=="Aus")A.vibrationVorschau(v)},vibeBars);
});
var EIGENE_ZEIT={n:"Eigene Zeit",einheit:"Min",min:1,max:180,platzhalter:"z. B. 12"};
function snoozeItems(){ var items=SNOOZE.map(function(s){return{n:s+" Minuten",v:s}}); items.push({n:"Aus",v:0}); return items; }
$("#e-snooze").addEventListener("click",function(){
 openPick("Schlummern",snoozeItems(),draft.snooze,function(v){draft.snooze=v;syncEditRows()},null,EIGENE_ZEIT);
});
$("#p-tone").addEventListener("click",function(){
 $("#s-pick").style.setProperty("--accent","#74B4FF");
 openPick("Standardton",TONES,S.defTone||"",
  function(v){S.defTone=v;save(false);renderSettings();playTone(v)});
});
$("#p-snooze").addEventListener("click",function(){
 $("#s-pick").style.setProperty("--accent","#74B4FF");
 openPick("Schlummerdauer",snoozeItems(),S.defSnooze,function(v){S.defSnooze=v;save(false);renderSettings()},null,EIGENE_ZEIT);
});
$("#p-prewarn").addEventListener("click",function(){
 $("#s-pick").style.setProperty("--accent","#74B4FF");
 var items=VORWARN.map(function(s){return{n:s+" Minuten vorher",v:s}}); items.push({n:"Aus",v:0});
 openPick("Vorwarnung",items,S.prewarn,function(v){S.prewarn=v;save();renderSettings()});
});

/* ===================== Home Assistant ===================== */
$("#p-api").addEventListener("click",function(){
 $("#s-api").style.setProperty("--accent","#74B4FF");
 $("#api-url").value=S.api.url||"";
 $("#api-id").value=S.api.id||"";
 $("#api-on").setAttribute("aria-checked",String(S.api.on!==false));
 $("#api-status").textContent=""; $("#api-status").className="apistatus";
 apiLetzter(); apiPruefen(false); openSheet("#s-api");
});
function apiLetzter(){ $("#api-last").textContent=S.api.letzter?("Letzter Push: "+S.api.letzter):""; }
/* Testen erst freigeben, wenn die ID da ist; Eingaben sofort sichern (ohne Push) */
function apiPruefen(sichern){
 var u=$("#api-url").value.trim(), i=$("#api-id").value.trim(), on=$("#api-on").getAttribute("aria-checked")==="true";
 $("#api-test").disabled=!i;
 S.api.url=u; S.api.id=i; S.api.on=on;
 if(sichern!==false&&A)try{A.apiSpeichern(u,i,on)}catch(e){}
}
$("#api-url").addEventListener("input",apiPruefen);
$("#api-id").addEventListener("input",apiPruefen);
$("#api-id").addEventListener("blur",function(){ try{ var n=JSON.parse(A.zustand()); S.api=n.api; $("#api-url").value=S.api.url; $("#api-id").value=S.api.id; }catch(e){} });
$("#api-on").addEventListener("click",function(){ this.setAttribute("aria-checked",String(this.getAttribute("aria-checked")!=="true")); apiPruefen(); });
$("#api-test").addEventListener("click",function(){
 apiPruefen();
 var st=$("#api-status"); st.className="apistatus"; st.textContent="Verbindung wird geprüft …";
 if(A)A.apiTesten();
});
window.apiErgebnis=function(ok,text){
 var st=$("#api-status"); st.className="apistatus "+(ok?"gut":"schlecht"); st.textContent=text;
 try{ var n=JSON.parse(A.zustand()); S.api.letzter=n.api.letzter; }catch(e){}
 apiLetzter();
};
$("#api-back").addEventListener("click",function(){closeSheet("#s-api");renderSettings()});

/* ===================== Schlafenszeit ===================== */
function renderSleep(){
 $("#sl-on").setAttribute("aria-checked",String(!!S.sleep.on));
 $("#sl-notify").setAttribute("aria-checked",String(S.sleep.notify!==false));
 $("#sl-start-v").textContent=S.sleep.start+" ›";
 $("#sl-end-v").textContent=S.sleep.end+" ›";
}
$("#p-sleep").addEventListener("click",function(){
 $("#s-sleep").style.setProperty("--accent","#74B4FF");
 renderSleep(); openSheet("#s-sleep");
});
$("#sl-back").addEventListener("click",function(){closeSheet("#s-sleep");renderSettings()});
$("#sl-on").addEventListener("click",function(){S.sleep.on=!S.sleep.on;save();renderSleep()});
$("#sl-notify").addEventListener("click",function(){S.sleep.notify=!(S.sleep.notify!==false);save();renderSleep()});

var rad2H=new Rad($("#rad2-h"),23), rad2M=new Rad($("#rad2-m"),59), zeitZiel=null;
rad2M.aufUeberlauf=function(d){ rad2H.huepfen(d); };
function openTime(title,wert,onSave){
 $("#t-title").textContent=title;
 var p=(wert||"06:30").split(":");
 rad2H.setzen(Number(p[0])||0); rad2M.setzen(Number(p[1])||0);
 $("#s-time").style.setProperty("--accent","#74B4FF");
 zeitZiel=onSave; openSheet("#s-time");
}
$("#t-cancel").addEventListener("click",function(){closeSheet("#s-time")});
$("#t-save").addEventListener("click",function(){
 if(zeitZiel)zeitZiel(fmt(rad2H.wert,rad2M.wert));
 closeSheet("#s-time");
});
$("#sl-start").addEventListener("click",function(){openTime("Beginn",S.sleep.start,function(v){S.sleep.start=v;save();renderSleep()})});
$("#sl-end").addEventListener("click",function(){openTime("Ende",S.sleep.end,function(v){S.sleep.end=v;save();renderSleep()})});

/* ===================== Kategorien ===================== */
$("#p-cats").addEventListener("click",function(){renderCatList();openSheet("#s-cats")});
$("#c-back").addEventListener("click",function(){closeSheet("#s-cats");renderSettings()});
function anzahlMit(id){return S.alarms.filter(function(a){return a.cat===id}).length}
function renderCatList(){
 var l=$("#catList"); l.innerHTML="";
 S.cats.forEach(function(k){
  var b=document.createElement("button"); b.className="catrow";
  var n=anzahlMit(k.id), bi=BILDER[k.bild]||BILDER.sonne;
  b.innerHTML='<span class="bildbox" style="background:'+k.c+'22">'+bild(k.bild,34)+'</span>'+
   '<span class="cn"><b>'+esc(k.n)+'</b><span>'+bi.n+' · '+(n===1?"1 Wecker":n+" Wecker")+'</span></span>'+
   '<span class="pfeil">›</span>';
  b.addEventListener("click",function(){openCatEdit(k.id)});
  l.appendChild(b);
 });
}
$("#catAdd").addEventListener("click",function(){openCatEdit(null)});

var catDraft=null, catEditId=null;
function openCatEdit(id){
 var k=id?kat(id):null;
 catEditId=id||null;
 catDraft=k?JSON.parse(JSON.stringify(k)):{id:"",n:"",bild:"mond",c:BILDER.mond.c};
 if(!BILDER[catDraft.bild]) catDraft.bild="sonne";
 catDraft.c=BILDER[catDraft.bild].c;   /* feste Farbe des Bildes */
 $("#ce-title").textContent=k?"Kategorie bearbeiten":"Neue Kategorie";
 $("#ce-name").value=catDraft.n;
 $("#ce-delete").hidden=!k||S.cats.length<2;
 buildBildGitter(); syncCatPreview(); openSheet("#s-cat");
}
function syncCatPreview(){
 $("#s-cat").style.setProperty("--accent",catDraft.c);
 var name=$("#ce-name").value.trim()||catDraft.n||"Neue Kategorie";
 $("#ce-preview").innerHTML='<span class="bildbox" style="background:'+catDraft.c+'22">'+bild(catDraft.bild,54)+'</span>'+
  '<span><b>'+esc(name)+'</b><span>'+BILDER[catDraft.bild].n+' · Farbe gehört zum Bild</span></span>';
}
$("#ce-name").addEventListener("input",syncCatPreview);
function buildBildGitter(){
 var g=$("#ce-bilder"); g.innerHTML="";
 Object.keys(BILDER).forEach(function(id){
  var b=document.createElement("button");
  b.innerHTML=bild(id,36); b.title=BILDER[id].n;
  b.style.background=BILDER[id].c+(id===catDraft.bild?"33":"14");
  b.setAttribute("aria-pressed",String(id===catDraft.bild));
  b.addEventListener("click",function(){
   catDraft.bild=id; catDraft.c=BILDER[id].c;   /* jedes Bild hat seine feste Farbe */
   buildBildGitter(); syncCatPreview();
  });
  g.appendChild(b);
 });
}
$("#ce-cancel").addEventListener("click",function(){closeSheet("#s-cat")});
$("#ce-save").addEventListener("click",function(){
 catDraft.n=$("#ce-name").value.trim()||BILDER[catDraft.bild].n;
 catDraft.c=BILDER[catDraft.bild].c;
 if(catEditId){ for(var i=0;i<S.cats.length;i++) if(S.cats[i].id===catEditId) S.cats[i]=catDraft; }
 else { catDraft.id=""; S.cats.push(catDraft); }
 save(); renderCatList(); renderAlarms(); closeSheet("#s-cat");
});
$("#ce-delete").addEventListener("click",function(){
 if(S.cats.length<2)return;
 S.cats=S.cats.filter(function(k){return k.id!==catEditId});
 var ersatz=S.cats[0].id;
 S.alarms.forEach(function(a){if(a.cat===catEditId)a.cat=ersatz});
 save(); renderCatList(); renderAlarms(); closeSheet("#s-cat");
});

/* ===================== Klick des Zeitrads ===================== */
var AC=null;
function klickTon(){
 if(A)try{A.radTick()}catch(e){}
 try{
  AC=AC||new (window.AudioContext||window.webkitAudioContext)();
  if(AC.state==="suspended")AC.resume();
  var o=AC.createOscillator(), g=AC.createGain(), t=AC.currentTime;
  o.type="square"; o.frequency.setValueAtTime(1500,t);
  g.gain.setValueAtTime(0.045,t); g.gain.exponentialRampToValueAtTime(0.0001,t+.035);
  o.connect(g); g.connect(AC.destination); o.start(t); o.stop(t+.04);
 }catch(e){}
}

/* ===================== Stoppuhr und Timer (seit 2.13) ===================== */
/* Zeiten haengen an der Uhr, nicht an einem Zaehler: Stoppuhr und Timer laufen
   weiter, waehrend eine andere Seite offen oder die App zu ist.
   Die Stoppuhr lebt nur in der Seite (gemerkt im localStorage); ihren Stand
   legt sie bei jeder Aenderung im Backend ab, das ihn an Home Assistant meldet
   (seit 2.14, Kurzzeit.kt). Der Timer liegt
   im Backend (Kurzzeit.kt), denn er muss auch bei geschlossener App klingeln;
   abgelaufen oeffnet Android die Weckruf-Seite (ring.html), nicht diese hier. */
function zeitTeile(ms){
 var hs=Math.floor(ms/10), s=Math.floor(hs/100), std=Math.floor(s/3600);
 return {g:(std?std+":":"")+pad(Math.floor(s/60)%60)+":"+pad(s%60), k:","+pad(hs%100), lang:std>0};
}
function zeitText(ms){ var t=zeitTeile(ms); return t.g+t.k }
function uhrText(t){ var d=new Date(t); return pad(d.getHours())+":"+pad(d.getMinutes()) }
function reiterPunkt(v,an){ var b=$('#nav button[data-v="'+v+'"]'); if(b)b.classList.toggle("aktiv",!!an) }
function rundInhalt(el,symbol,text,gross){
 el.innerHTML='<span class="kreis">'+icon(symbol,gross?32:24,gross?2:1.8)+'</span><span>'+esc(text)+'</span>';
}

/* Ring: Mitte 140/140, Halbmesser 118. Der Bogen laeuft im Uhrzeigersinn ab 12 Uhr. */
var RING_R=118, RING_U=2*Math.PI*RING_R;
function striche(el){
 var s="";
 for(var i=0;i<60;i++){
  var lang=i%5===0, a=i*6*Math.PI/180, r1=lang?93:99, r2=105;
  s+='<line'+(lang?' class="lang"':'')+' x1="'+(140+r1*Math.sin(a)).toFixed(2)+'" y1="'+(140-r1*Math.cos(a)).toFixed(2)+
   '" x2="'+(140+r2*Math.sin(a)).toFixed(2)+'" y2="'+(140-r2*Math.cos(a)).toFixed(2)+'"/>';
 }
 el.innerHTML=s;
}
function ringStellen(bogen,kopf,f){
 f=Math.max(0,Math.min(1,f));
 bogen.style.strokeDasharray=(f*RING_U).toFixed(1)+" "+(RING_U+20).toFixed(1);
 var a=f*2*Math.PI;
 kopf.setAttribute("cx",(140+RING_R*Math.sin(a)).toFixed(2));
 kopf.setAttribute("cy",(140-RING_R*Math.cos(a)).toFixed(2));
}
striche($("#sw-striche")); striche($("#tm-striche"));

/* ---------- Stoppuhr ---------- */
/* seit = Uhrzeit des letzten Starts, summe = davor gelaufene Zeit; so ueberlebt
   der Lauf auch, wenn Android die Seite im Hintergrund wegraeumt. */
var SW={laeuft:false,seit:0,summe:0,runden:[]};
/* Fuer Home Assistant: wann zuerst gestartet (beginn), angehalten (halt),
   fortgesetzt (weiter), zurueckgesetzt (zurueck), und was zuletzt passiert ist. */
var SW_ZEITEN=["beginn","halt","weiter","zurueck","ereignisUm"];
SW_ZEITEN.forEach(function(k){ SW[k]=0 }); SW.ereignis="";
var SW_MERKER="hawecker_stoppuhr";
function swSichern(ereignis){
 if(ereignis){ SW.ereignis=ereignis; SW.ereignisUm=Date.now(); }
 var text=JSON.stringify(SW);
 try{ localStorage.setItem(SW_MERKER,text); }catch(e){}
 if(A&&A.stoppuhrMelden)try{ A.stoppuhrMelden(text); }catch(e){}
}
/* Den Stand holen: aus dem Backend (dort kann auch die Benachrichtigung die Uhr bedienen, seit 2.15),
   sonst - Vorschau am Rechner, erste Oeffnung nach einem Update - aus dem localStorage. */
function swLaden(){
 try{
  var roh="";
  if(A&&A.stoppuhr)try{ roh=A.stoppuhr()||"" }catch(e){}
  if(roh.length<3)roh=localStorage.getItem(SW_MERKER)||"null";
  var n=JSON.parse(roh);
  if(!n||typeof n.summe!=="number"||!Array.isArray(n.runden))return;
  SW.summe=Math.max(0,n.summe); SW.laeuft=!!n.laeuft;
  /* eine Startzeit in der Zukunft gibt es nur nach einer verstellten Uhr */
  SW.seit=Math.min(+n.seit||0,Date.now());
  SW.runden=n.runden.filter(function(x){ return x&&x.zeit>0&&x.gesamt>0 });
  SW_ZEITEN.forEach(function(k){ SW[k]=+n[k]||0 }); SW.ereignis=String(n.ereignis||"");
 }catch(e){}
}
swLaden();
function swJetzt(){ return Math.floor((SW.summe+(SW.laeuft?Date.now()-SW.seit:0))/10)*10 }
function swLetzte(){ return SW.runden.length?SW.runden[SW.runden.length-1].gesamt:0 }
function swLaengste(){ var m=0; SW.runden.forEach(function(x){ if(x.zeit>m)m=x.zeit }); return m }
function swZeit(){
 var jetzt=swJetzt(), t=zeitTeile(jetzt), lauf=jetzt-swLetzte();
 $("#sw-gross").textContent=t.g; $("#sw-klein").textContent=t.k;
 $("#sw-zeit").classList.toggle("lang",t.lang);
 $("#sw-runde").textContent="Runde "+(SW.runden.length+1)+" · "+zeitText(lauf);
 /* der Bogen ist der Sekundenzeiger: eine Umdrehung je Minute */
 ringStellen($("#sw-bogen"),$("#sw-kopf"),(jetzt%60000)/60000);
 var rz=$("#sw-akt-rz"), gz=$("#sw-akt-gz"), b=$("#sw-akt-balken");
 if(rz)rz.textContent=zeitText(lauf);
 if(gz)gz.textContent=zeitText(jetzt);
 if(b){ var m=swLaengste(); b.style.width=Math.min(100,m?lauf/m*100:(lauf%60000)/600)+"%"; }
}
function swZeichnen(frisch){
 var jetzt=swJetzt(), null_=!SW.laeuft&&jetzt===0, n=SW.runden.length;
 var min=-1,max=-1;
 SW.runden.forEach(function(x,i){
  if(min<0||x.zeit<SW.runden[min].zeit)min=i;
  if(max<0||x.zeit>SW.runden[max].zeit)max=i;
 });
 $("#sw-sub").textContent=null_?"Bereit":(SW.laeuft?"Läuft":"Angehalten");
 $("#sw-blatt").classList.toggle("null",null_);

 var runde=$("#sw-k-runde"), haupt=$("#sw-k-haupt"), neu=$("#sw-k-neu");
 runde.disabled=!SW.laeuft;
 neu.disabled=SW.laeuft||null_;
 haupt.classList.toggle("stopp",SW.laeuft);
 rundInhalt(haupt,SW.laeuft?"stopp":"start",SW.laeuft?"Stopp":(null_?"Start":"Weiter"),true);

 /* Liste: oben die laufende Runde, darunter die fertigen, neueste zuerst.
    Der Balken zeigt die Rundenzeit im Verhaeltnis zur laengsten Runde. */
 var zeilen=[], laengste=n?SW.runden[max].zeit:0, marken=n>=2&&SW.runden[min].zeit!==SW.runden[max].zeit;
 if(!null_){
  zeilen.push('<div class="rzeile"><span class="rnr">'+pad(n+1)+'</span><span class="rbalken"><i class="akt" id="sw-akt-balken"></i></span>'+
   '<span class="rz" id="sw-akt-rz"></span><span class="gz" id="sw-akt-gz"></span></div>');
 }
 for(var i=n-1;i>=0;i--){
  var x=SW.runden[i], art=marken&&i===min?"gut":(marken&&i===max?"schlecht":""),
      wort=art==="gut"?", schnellste Runde":(art==="schlecht"?", langsamste Runde":"");
  zeilen.push('<div class="rzeile'+(frisch&&i===n-1?" frisch":"")+'" aria-label="Runde '+(i+1)+wort+'"><span class="rnr">'+pad(i+1)+
   '</span><span class="rbalken"><i class="'+art+'" style="width:'+Math.max(4,x.zeit/laengste*100).toFixed(1)+'%"></i></span>'+
   '<span class="rz">'+zeitText(x.zeit)+'</span><span class="gz">'+zeitText(x.gesamt)+'</span></div>');
 }
 $("#sw-liste").innerHTML=zeilen.join("");
 $("#sw-rkopf").hidden=!zeilen.length;
 reiterPunkt("stopwatch",SW.laeuft);
 swZeit();
}
$("#sw-k-haupt").addEventListener("click",function(){
 var jetzt=Date.now(), was;
 if(SW.laeuft){ SW.summe+=jetzt-SW.seit; SW.laeuft=false; SW.halt=jetzt; was="angehalten"; }
 else{
  var erster=SW.summe===0&&!SW.runden.length;
  if(erster){ SW.beginn=jetzt; SW.halt=0; SW.weiter=0; } else SW.weiter=jetzt;
  SW.seit=jetzt; SW.laeuft=true; was=erster?"gestartet":"fortgesetzt";
 }
 haptik(14); swSichern(was); swZeichnen(); zeitTaktStarten();
});
$("#sw-k-runde").addEventListener("click",function(){
 if(!SW.laeuft)return;
 var jetzt=swJetzt(), zeit=jetzt-swLetzte();
 if(zeit<=0)return;
 SW.runden.push({zeit:zeit,gesamt:jetzt,um:Date.now()});
 haptik(10); swSichern("runde"); swZeichnen(true);
});
$("#sw-k-neu").addEventListener("click",function(){
 if(SW.laeuft||swJetzt()===0)return;
 SW.summe=0; SW.seit=0; SW.runden=[]; SW.beginn=0; SW.halt=0; SW.weiter=0; SW.zurueck=Date.now();
 haptik(14); swSichern("zurueckgesetzt"); swZeichnen();
});
rundInhalt($("#sw-k-runde"),"flagge","Runde");
rundInhalt($("#sw-k-neu"),"neu","Zurücksetzen");

/* ---------- Timer ---------- */
/* zustand: neu | laeuft | pause | fertig. "fertig" heisst: er klingelt gerade
   auf der Weckruf-Seite; hier sieht das aus wie "neu".
   Ohne Bruecke (Vorschau am Rechner) laeuft der Timer nur in der Seite. */
var TM={zustand:"neu",wahl:600,dauer:0,grund:0,ende:0,rest:0,zuletzt:[]};
var TM_ECHT=!!(A&&A.timer);
if(!TM_ECHT)TM.zuletzt=[180,1200,2700];
function tmRuf(name,wert){
 try{
  var n=JSON.parse(wert===undefined?A[name]():A[name](wert));
  TM.zustand=n.zustand; TM.dauer=n.dauer; TM.grund=n.grund; TM.ende=n.ende; TM.rest=n.rest; TM.zuletzt=n.zuletzt||[];
 }catch(e){}
}
/* Ringfarbe nach dem Anteil der Restzeit an der Gesamtdauer (Max, 14.12.2026, am Beispiel 1 Minute:
   bis 15 s Rest keine Aenderung, 15 s -> 10 s Uebergang zu Orange, 10 s -> 3 s Uebergang zu Rot).
   Als Anteile: 25 %, 1/6 und 5 %. Je Farbe zwei Werte fuer den Verlauf des Bogens. */
var TM_ORANGE_AB=.25, TM_ORANGE_DA=1/6, TM_ROT_DA=.05;
var TM_FARBEN=[[[169,210,255],[78,151,245]],[[255,201,138],[255,138,60]],[[255,160,146],[240,72,56]]];
function tmFarbe(f){
 var von=0,t=0;
 if(f<=TM_ROT_DA)von=2;
 else if(f<TM_ORANGE_DA){ von=1; t=(TM_ORANGE_DA-f)/(TM_ORANGE_DA-TM_ROT_DA); }
 else if(f<TM_ORANGE_AB){ t=(TM_ORANGE_AB-f)/(TM_ORANGE_AB-TM_ORANGE_DA); }
 var nach=Math.min(2,von+1);
 function mischen(i){ return TM_FARBEN[von][i].map(function(v,k){ return Math.round(v+(TM_FARBEN[nach][i][k]-v)*t) }).join(",") }
 var a=mischen(0), b=mischen(1), stufen=$$("#tmVerlauf stop");
 stufen[0].setAttribute("stop-color","rgb("+a+")"); stufen[1].setAttribute("stop-color","rgb("+b+")");
 $("#tm-blatt").style.setProperty("--glut","rgba("+b+",.8)");
 document.documentElement.style.setProperty("--tmfarbe","rgb("+b+")");
}
var SCHNELL=[[300,"5 min"],[600,"10 min"],[900,"15 min"],[1800,"30 min"]];
var WAHL_MAX=23*3600+59*60+59;
function dauerText(s){
 var std=Math.floor(s/3600), min=Math.floor(s/60)%60, sek=s%60;
 return (std?std+":"+pad(min):pad(min))+":"+pad(sek);
}
function tmAktiv(){ return TM.zustand==="laeuft"||TM.zustand==="pause" }
function tmRest(){ return TM.zustand==="laeuft"?TM.ende-Date.now():TM.rest }
function tmZeitSetzen(s){ var z=$("#tm-zeit"); z.textContent=dauerText(s); z.classList.toggle("lang",s>=3600); }
/* Auswahl: der Ring ist eine Stunde, der Griff sitzt bei den gewaehlten Minuten */
function tmWahlZeichnen(){
 if(tmAktiv())return;
 tmZeitSetzen(TM.wahl);
 tmFarbe(1);
 ringStellen($("#tm-bogen"),$("#tm-kopf"),TM.wahl/3600);
 $("#tm-blatt").classList.toggle("null",TM.wahl===0);
 $("#tm-k-haupt").disabled=!TM.wahl;
 $$("#tm-schnell button").forEach(function(k){ k.setAttribute("aria-pressed",String(+k.dataset.s===TM.wahl)) });
}
function tmWaehlen(s){ TM.wahl=Math.max(0,Math.min(WAHL_MAX,s)); tmWahlZeichnen(); }
function tmZeit(){
 if(!tmAktiv()||!TM.dauer)return;
 var rest=Math.max(0,tmRest());
 tmZeitSetzen(Math.ceil(rest/1000));
 /* laufend: der Bogen ist die Restzeit und wird kuerzer */
 ringStellen($("#tm-bogen"),$("#tm-kopf"),rest/TM.dauer);
 tmFarbe(rest/TM.dauer);
}
/* Zuletzt benutzte Dauern (hoechstens drei): antippen startet sofort */
function tmZuletzt(){
 $("#tm-zuletzt-titel").hidden=!TM.zuletzt.length;
 $("#tm-zuletzt").innerHTML=TM.zuletzt.map(function(s){
  return '<button data-s="'+s+'" aria-label="Timer '+dauerText(s)+' starten">'+icon("start",16,2)+dauerText(s)+'</button>';
 }).join("");
}
function tmZeichnen(){
 var aktiv=tmAktiv(), pause=TM.zustand==="pause", blatt=$("#tm-blatt"), h=$("#tm-k-haupt");
 $("#tm-sub").textContent=!aktiv?"Kein Timer aktiv":(pause?"Angehalten":"Läuft · fertig um "+uhrText(TM.ende)+" Uhr");
 blatt.classList.toggle("griff",!aktiv);
 if(aktiv)blatt.classList.remove("null");
 $("#tm-kopf").setAttribute("r",aktiv?6:11);
 $("#tm-zeit").disabled=aktiv;
 $("#tm-neu-unten").hidden=aktiv; $("#tm-aktiv-unten").hidden=!aktiv;
 if(aktiv){ rundInhalt(h,pause?"start":"pause",pause?"Weiter":"Pause",true); h.disabled=false; tmZeit(); }
 else{ rundInhalt(h,"start","Start",true); tmZuletzt(); tmWahlZeichnen(); }
 reiterPunkt("timer",TM.zustand==="laeuft");
}
function tmStarten(s){
 if(!s)return;
 if(TM_ECHT)tmRuf("timerStarten",s);
 else{
  TM.grund=s; TM.dauer=s*1000; TM.ende=Date.now()+TM.dauer; TM.zustand="laeuft";
  TM.zuletzt=[s].concat(TM.zuletzt.filter(function(x){return x!==s})).slice(0,3);
 }
 haptik(14); tmZeichnen(); zeitTaktStarten();
}
$("#tm-zuletzt").addEventListener("click",function(e){
 var b=e.target.closest("button"); if(b&&!tmAktiv())tmStarten(+b.dataset.s);
});
$("#tm-k-haupt").addEventListener("click",function(){
 if(!tmAktiv()){ tmStarten(TM.wahl); return; }
 if(TM.zustand==="laeuft"){
  if(TM_ECHT)tmRuf("timerPause"); else{ TM.rest=Math.max(0,TM.ende-Date.now()); TM.zustand="pause"; }
 }else{
  if(TM_ECHT)tmRuf("timerWeiter"); else{ TM.ende=Date.now()+TM.rest; TM.zustand="laeuft"; }
 }
 haptik(14); tmZeichnen(); zeitTaktStarten();
});
$("#tm-k-ab").addEventListener("click",function(){
 if(TM_ECHT)tmRuf("timerAbbrechen"); else TM.zustand="neu";
 haptik(14); tmZeichnen();
});

/* Schnellwahl */
$("#tm-schnell").innerHTML=SCHNELL.map(function(x){
 return '<button data-s="'+x[0]+'" aria-pressed="false">'+x[1]+'</button>';
}).join("");
$("#tm-schnell").addEventListener("click",function(e){
 var b=e.target.closest("button"); if(b&&!tmAktiv())tmWaehlen(+b.dataset.s);
});

/* Am Ring drehen: eine Umdrehung ist eine Stunde, gerastet auf ganze Minuten */
var zb=$("#tm-zb"), zbZieht=false;
function zbLage(e){
 var r=zb.getBoundingClientRect(), dx=e.clientX-(r.left+r.width/2), dy=e.clientY-(r.top+r.height/2);
 var a=Math.atan2(dx,-dy); if(a<0)a+=2*Math.PI;
 return {min:Math.round(a/(2*Math.PI)*60), abstand:Math.sqrt(dx*dx+dy*dy)/(r.width/2)};
}
zb.addEventListener("pointerdown",function(e){
 if(tmAktiv())return;
 var p=zbLage(e), alt=Math.min(60,Math.round(TM.wahl/60));
 if(p.abstand<.6||p.abstand>1.1)return;           /* nur auf dem Ring, nicht in der Mitte */
 if(alt<=5&&p.min>=55)p.min=0;                     /* Griff bei null angefasst, knapp links von 12 Uhr */
 else if(alt>=55&&p.min<=5)p.min=60;
 zbZieht=true; zb.setPointerCapture(e.pointerId);
 if(p.min*60!==TM.wahl){ tmWaehlen(p.min*60); klickTon(); }
 e.preventDefault();
});
zb.addEventListener("pointermove",function(e){
 if(!zbZieht)return;
 var p=zbLage(e), alt=Math.min(60,Math.round(TM.wahl/60)), min=p.min;
 if(alt>=45&&min<=15)min=60;                       /* nicht ueber 12 Uhr hinaus springen */
 else if(alt<=15&&min>=45)min=0;
 if(min*60!==TM.wahl){ tmWaehlen(min*60); klickTon(); }
});
function zbEnde(){ zbZieht=false }
zb.addEventListener("pointerup",zbEnde);
zb.addEventListener("pointercancel",zbEnde);

/* Genaue Dauer: Zeit antippen, drei Raeder wie beim Wecker */
var rad3H=new Rad($("#rad3-h"),23), rad3M=new Rad($("#rad3-m"),59), rad3S=new Rad($("#rad3-s"),59);
$("#tm-zeit").addEventListener("click",function(){
 if(tmAktiv())return;
 rad3H.setzen(Math.floor(TM.wahl/3600)); rad3M.setzen(Math.floor(TM.wahl/60)%60); rad3S.setzen(TM.wahl%60);
 openSheet("#s-dauer");
});
$("#d-cancel").addEventListener("click",function(){ closeSheet("#s-dauer") });
$("#d-save").addEventListener("click",function(){
 tmWaehlen(rad3H.wert*3600+rad3M.wert*60+rad3S.wert); closeSheet("#s-dauer");
});

/* Stand des Timers aus dem Backend holen: beim Oeffnen der App, nach dem
   Klingeln, und solange er bei null auf die Weckruf-Seite wartet. */
function tmLaden(){
 if(!TM_ECHT)return;
 var vorher=TM.zustand+"|"+TM.ende+"|"+TM.rest+"|"+TM.zuletzt.join(",");
 tmRuf("timer");
 if(vorher!==TM.zustand+"|"+TM.ende+"|"+TM.rest+"|"+TM.zuletzt.join(",")) tmZeichnen();
}
var tmGefragt=0;
function tmAbgelaufen(){
 if(!TM_ECHT){ TM.zustand="neu"; tmZeichnen(); return; }
 tmZeit();
 var jetzt=Date.now();
 if(jetzt-tmGefragt>400){ tmGefragt=jetzt; tmLaden(); }
}

/* ---------- gemeinsamer Takt, nur solange etwas laeuft ---------- */
var zeitTaktAn=false;
function zeitTakt(){
 if(SW.laeuft)swZeit();
 if(TM.zustand==="laeuft"){
  if(TM.ende-Date.now()<=0)tmAbgelaufen(); else tmZeit();
 }
 if(SW.laeuft||TM.zustand==="laeuft")requestAnimationFrame(zeitTakt); else zeitTaktAn=false;
}
function zeitTaktStarten(){ if(!zeitTaktAn){ zeitTaktAn=true; requestAnimationFrame(zeitTakt); } }
/* Android meldet: der Timer hat sich geaendert (abgelaufen, gestoppt, "Nochmal") */
window.timerNeu=function(){ tmLaden(); zeitTaktStarten(); };
/* Android meldet: die Stoppuhr wurde in ihrer Benachrichtigung bedient. Nur lesen und zeichnen -
   nicht zurueckschreiben, der Stand kommt ja gerade von dort. */
window.stoppuhrNeu=function(){
 swLaden();
 try{ localStorage.setItem(SW_MERKER,JSON.stringify(SW)); }catch(e){}
 swZeichnen(); zeitTaktStarten();
};
/* Antippen einer Benachrichtigung oeffnet gleich die richtige Seite */
window.zeigen=function(v){ if($("#v-"+v))show(v); };

if(TM_ECHT)tmRuf("timer");
if(TM.grund>0)TM.wahl=Math.min(WAHL_MAX,TM.grund);
/* den Stand der Stoppuhr im Backend ablegen (gemeldet wird nur, wenn er dort noch nicht liegt) */
swSichern();
swZeichnen();
tmZeichnen();
zeitTaktStarten();

/* ===================== Takt und Android-Rueckrufe ===================== */
var zuletztGeladen=Date.now();
function tick(){
 var n=new Date(), up=upcoming();
 var cd=$("#heroCd");
 if(cd&&up.length) cd.textContent=heroRest(up[0].d);
 if(n.getSeconds()===0){
  /* jede Minute den Stand aus dem Backend holen (Schlummern, Ueberspringen, Rechte) */
  if(!$$(".sheet.on").length) window.aktualisieren(true); else renderAlarms();
 }
}
/* Stand aus dem Backend holen. Neu gezeichnet wird nur, wenn sich etwas
   geaendert hat - sonst wuerde die Hero-Animation nach einem Schalten sofort
   wieder abgebrochen, weil das Backend die Aenderung ein zweites Mal meldet. */
window.aktualisieren=function(erzwingen){
 var vorher=JSON.stringify([S.alarms,S.cats,S.perms,S.sleep]);
 laden();
 var nachher=JSON.stringify([S.alarms,S.cats,S.perms,S.sleep]);
 if(erzwingen||vorher!==nachher) renderAlarms();
 if($("#v-settings").classList.contains("on")) renderSettings();
 tmLaden(); zeitTaktStarten();
};
window.setInsets=function(t,r,b,l){
 var s=document.documentElement.style;
 s.setProperty("--sat",t+"px"); s.setProperty("--sar",r+"px"); s.setProperty("--sab",b+"px"); s.setProperty("--sal",l+"px");
};

setInterval(tick,1000);
renderAlarms(); renderSettings(); tick();
})();
