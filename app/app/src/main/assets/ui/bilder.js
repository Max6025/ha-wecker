/* Strichsymbole und die 30 Kategoriebilder aus dem Mockup; seit 2.13 dazu die Symbole fuer Stoppuhr und Timer. */
/* ===================== Strichsymbole der Oberfläche ===================== */
var ICONS={
 /* Stoppuhr und Timer (App 2.13) */
 stoppuhr:'<circle cx="12" cy="13.6" r="7"/><path d="M12 13.6V9.8"/><path d="M9.8 3h4.4M12 3v3.6M18 7.2l1.5-1.5"/>',
 timer:'<path d="M7 3.4h10M7 20.6h10"/><path d="M8 3.4c0 4.6 4 5.2 4 8.6s-4 4-4 8.6M16 3.4c0 4.6-4 5.2-4 8.6s4 4 4 8.6"/>',
 flagge:'<path d="M6 20.4V4.4"/><path d="M6 4.8h11l-2.4 3.5 2.4 3.5H6"/>',
 pause:'<path d="M9 5.6v12.8M15 5.6v12.8"/>',
 stopp:'<rect x="6.4" y="6.4" width="11.2" height="11.2" rx="2.4"/>',
 start:'<path d="M8.4 5.4l9.6 6.6-9.6 6.6z"/>',
 neu:'<path d="M5 12a7 7 0 1 0 2.3-5.2"/><path d="M5 4.4v3.6h3.6"/>',
 wecker:'<path d="M12 4.6a6.4 6.4 0 0 1 6.4 6.4v3.4l1.6 2.8H4l1.6-2.8V11A6.4 6.4 0 0 1 12 4.6z"/><path d="M9.6 19.4a2.4 2.4 0 0 0 4.8 0"/><path d="M3.4 5.2 6 3M20.6 5.2 18 3"/>',
 regler:'<path d="M6 3.6v6M6 14.4v6M12 3.6v3.2M12 11.8v8.6M18 3.6v8.6M18 17.4v3"/><circle cx="6" cy="12" r="2.4"/><circle cx="12" cy="9.4" r="2.4"/><circle cx="18" cy="15" r="2.4"/>',
 schild:'<path d="M4 7h16M4 12h16M4 17h9.5"/>',
 raster:'<rect x="3.6" y="3.6" width="7" height="7" rx="2.2"/><rect x="13.4" y="3.6" width="7" height="7" rx="2.2"/><rect x="3.6" y="13.4" width="7" height="7" rx="2.2"/><rect x="13.4" y="13.4" width="7" height="7" rx="2.2"/>',
 ton:'<path d="M9.4 17.6V6.2l9.2-2v11.2"/><ellipse cx="6.8" cy="17.6" rx="2.6" ry="2.2"/><ellipse cx="16" cy="15.4" rx="2.6" ry="2.2"/>',
 vibration:'<rect x="7.6" y="2.8" width="8.8" height="18.4" rx="2.6"/><path d="M4 9.2v5.6M20 9.2v5.6M1.4 10.6v2.8M22.6 10.6v2.8"/>',
 schlummer:'<circle cx="12" cy="13.4" r="7.6"/><path d="M12 9.6v3.8l2.6 1.8"/><path d="M9.2 2.6h5.6"/>',
 laut:'<path d="M4 9.6h3.2L12 5.6v12.8L7.2 14.4H4z"/><path d="M15.4 9.6a3.6 3.6 0 0 1 0 4.8M18.2 7a7.2 7.2 0 0 1 0 10"/>',
 schlaf:'<path d="M20 14.6A8.6 8.6 0 0 1 9.4 4a8.6 8.6 0 1 0 10.6 10.6z"/><path d="M17 3.4h3.6M18.8 1.6v3.6"/>',
 schutz:'<path d="M12 3l7 3v5.2c0 4.4-3 8.1-7 9.6-4-1.5-7-5.2-7-9.6V6z"/><path d="M9.2 12.2l2 2 3.8-4"/>',
 anstieg:'<path d="M4 18.4v-2.6M8.6 18.4v-5.6M13.4 18.4v-8.8M18 18.4V5.6"/><path d="M3 21h18"/>'
};
function icon(name,size,sw){
 return '<svg width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" '+
  'stroke-width="'+(sw||1.7)+'" stroke-linecap="round" stroke-linejoin="round">'+(ICONS[name]||"")+'</svg>';
}
Array.prototype.forEach.call(document.querySelectorAll("[data-icon]"),function(el){
 el.outerHTML=icon(el.dataset.icon,19,1.7);
});

/* ===================== Bildbibliothek (30 Bilder, je mit eigener Farbe) ===================== */
var BILDER={
 sonne:{n:"Sonnenaufgang",c:"#FFB457",s:'<g stroke="#FFC24D" stroke-width="3.4" stroke-linecap="round"><path d="M32 6v7M12.5 14.5l5 5M51.5 14.5l-5 5M4 36h7M53 36h7"/></g><circle cx="32" cy="36" r="14" fill="#FFC24D"/><circle cx="28" cy="32" r="7" fill="#FFE789"/><path d="M4 44h56v4a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3z" fill="#D97A2B"/>'},
 kegel:{n:"Leitkegel",c:"#F2C94C",s:'<path d="M28.5 10h7l12 36h-31z" fill="#F2A33C"/><path d="M30 10h4l1.4 5h-6.8z" fill="#FFD98A"/><path d="M26.4 25h11.2l1.4 5H25z" fill="#FFF7E2"/><path d="M23 35h18l1.6 5.6H21.4z" fill="#FFF7E2"/><rect x="11" y="46" width="42" height="7.5" rx="3.6" fill="#D1731F"/>'},
 hantel:{n:"Hantel",c:"#45D6B4",s:'<rect x="14" y="28.5" width="36" height="7" rx="3.5" fill="#C8D9EA"/><rect x="3" y="21" width="9" height="22" rx="4" fill="#17A58B"/><rect x="52" y="21" width="9" height="22" rx="4" fill="#17A58B"/><rect x="13" y="17" width="10" height="30" rx="4.5" fill="#2FC4A6"/><rect x="41" y="17" width="10" height="30" rx="4.5" fill="#2FC4A6"/><rect x="15.6" y="21" width="4.4" height="22" rx="2.2" fill="#D7FFF4" opacity=".6"/>'},
 transporter:{n:"Transporter",c:"#FF8FA3",s:'<path d="M4 20h30v26H4z" fill="#E05270"/><path d="M34 27h11l10 9.5V46H34z" fill="#FF8FA3"/><path d="M37.5 29.5h6.6l6.4 6H37.5z" fill="#D6E9FF"/><rect x="8" y="25" width="20" height="9" rx="2" fill="#FFD3DC" opacity=".85"/><rect x="2" y="46" width="60" height="4" rx="2" fill="#8E2F49"/><circle cx="17" cy="50" r="6.5" fill="#20283F"/><circle cx="17" cy="50" r="2.6" fill="#9FB2CE"/><circle cx="46" cy="50" r="6.5" fill="#20283F"/><circle cx="46" cy="50" r="2.6" fill="#9FB2CE"/>'},
 tasse:{n:"Kaffeetasse",c:"#A98BFF",s:'<path d="M10 23h32v13a16 16 0 0 1-32 0z" fill="#8A66EE"/><ellipse cx="26" cy="23" rx="16" ry="4.6" fill="#EFE8FF"/><ellipse cx="26" cy="23" rx="12" ry="3.2" fill="#6B452A"/><path d="M43 27h3.5a7 7 0 0 1 0 14H43" fill="none" stroke="#6A44D4" stroke-width="4.6" stroke-linecap="round"/><rect x="6" y="51" width="40" height="5.5" rx="2.7" fill="#5B36BC"/><g stroke="#D9CCFF" stroke-width="3" stroke-linecap="round" opacity=".8"><path d="M20 14c-2.6-3 2.6-4.6 0-7.6M32 14c-2.6-3 2.6-4.6 0-7.6"/></g>'},
 klemmbrett:{n:"Notizen",c:"#7FE0A0",s:'<rect x="12" y="9" width="40" height="47" rx="6" fill="#E6F7EC"/><rect x="24" y="4" width="16" height="9" rx="4.5" fill="#2F9E63"/><rect x="19" y="21" width="26" height="4" rx="2" fill="#9FD9B4"/><rect x="19" y="29" width="18" height="4" rx="2" fill="#9FD9B4"/><path d="M21 42.5l6 6 12-13" fill="none" stroke="#2F9E63" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>'},
 mond:{n:"Mond",c:"#8FA8FF",s:'<path d="M40 8a24 24 0 1 0 14 42A26 26 0 0 1 40 8z" fill="#9FB6FF"/><circle cx="34" cy="28" r="4" fill="#7F96E0"/><circle cx="26" cy="42" r="3" fill="#7F96E0"/><circle cx="54" cy="14" r="3" fill="#FFF3B0"/><circle cx="12" cy="16" r="2.2" fill="#FFF3B0"/><circle cx="18" cy="8" r="1.8" fill="#FFF3B0"/>'},
 wecker:{n:"Wecker",c:"#FF7A6B",s:'<circle cx="16" cy="16" r="7.5" fill="#E05B4C"/><circle cx="48" cy="16" r="7.5" fill="#E05B4C"/><rect x="16" y="50" width="9" height="9" rx="3.5" fill="#E05B4C"/><rect x="39" y="50" width="9" height="9" rx="3.5" fill="#E05B4C"/><circle cx="32" cy="34" r="21" fill="#FF8C7E"/><circle cx="32" cy="34" r="15.5" fill="#FFE9E4"/><path d="M32 24v10l7 5" stroke="#B8463A" stroke-width="3.6" fill="none" stroke-linecap="round"/>'},
 laufschuh:{n:"Laufschuh",c:"#46C9F5",s:'<path d="M5 41h25l13-9 11 4a7 7 0 0 1 7 7v3H5z" fill="#46C9F5"/><path d="M5 46h56v5H5z" fill="#1E7FA8"/><path d="M14 41V28l8 5-2 8z" fill="#C7EFFF"/><path d="M34 34l6 5M40 32l6 5" stroke="#1E7FA8" stroke-width="2.6" stroke-linecap="round"/>'},
 fahrrad:{n:"Fahrrad",c:"#5FE0A8",s:'<circle cx="16" cy="42" r="12" fill="none" stroke="#5FE0A8" stroke-width="5"/><circle cx="48" cy="42" r="12" fill="none" stroke="#5FE0A8" stroke-width="5"/><path d="M16 42l12-18h10l10 18M28 24h11" stroke="#2FA87A" stroke-width="4" fill="none" stroke-linecap="round" stroke-linejoin="round"/><circle cx="32" cy="42" r="3.4" fill="#2FA87A"/><path d="M36 18h8" stroke="#2FA87A" stroke-width="4" stroke-linecap="round"/>'},
 ball:{n:"Ball",c:"#E8EEF8",s:'<circle cx="32" cy="34" r="21" fill="#EDF2FA"/><path d="M32 22l9 6.6-3.4 11h-11.2L23 28.6z" fill="#28324A"/><path d="M32 13l-8 4.6 2.6 5.4zM50 27l-7.6 1.6-.6-6.4zM14 27l7.6 1.6.6-6.4zM22 52l2.4-7 5.6 3.4zM42 52l-2.4-7-5.6 3.4z" fill="#28324A" opacity=".8"/>'},
 pille:{n:"Tablette",c:"#FF9BC2",s:'<rect x="6" y="22" width="52" height="22" rx="11" fill="#FFC2D8"/><path d="M6 33a11 11 0 0 1 11-11h15v22H17A11 11 0 0 1 6 33z" fill="#FF7FAE"/><circle cx="46" cy="30" r="3" fill="#FFFFFF" opacity=".75"/>'},
 dusche:{n:"Dusche",c:"#74B4FF",s:'<rect x="11" y="6" width="5" height="12" rx="2.5" fill="#9FB6CC"/><path d="M3 18h31l-6 10H9z" fill="#74B4FF"/><g fill="#BFDDFF"><circle cx="14" cy="38" r="3.4"/><circle cx="25" cy="45" r="3.4"/><circle cx="36" cy="37" r="3.4"/><circle cx="46" cy="47" r="3.4"/><circle cx="20" cy="54" r="2.6"/><circle cx="39" cy="56" r="2.6"/></g>'},
 pfote:{n:"Pfote",c:"#D4A373",s:'<circle cx="32" cy="42" r="13" fill="#D4A373"/><circle cx="15" cy="28" r="6.5" fill="#C08F5E"/><circle cx="27" cy="19" r="6.8" fill="#C08F5E"/><circle cx="42" cy="21" r="6.8" fill="#C08F5E"/><circle cx="52" cy="33" r="6" fill="#C08F5E"/>'},
 vogel:{n:"Vogel",c:"#58C7E8",s:'<path d="M12 36a17 17 0 0 1 30-11l11-5-4 10 6 5-11 3a17 17 0 0 1-32-2z" fill="#58C7E8"/><circle cx="37" cy="28" r="2.8" fill="#13415A"/><path d="M24 33c4 4 10 5 15 3" stroke="#2A8FB0" stroke-width="3" fill="none" stroke-linecap="round"/><path d="M20 47l-3 11M30 49l-1 9" stroke="#2A8FB0" stroke-width="3.4" stroke-linecap="round"/>'},
 pflanze:{n:"Pflanze",c:"#63C96B",s:'<path d="M23 44h18l-2.5 16h-13z" fill="#C98B5A"/><path d="M32 44c0-11-6-17-15-18 0 11 5 17 15 18z" fill="#4CAF55"/><path d="M32 44c0-13 7-20 17-21-1 13-7 20-17 21z" fill="#63C96B"/><path d="M32 44V26" stroke="#2F8C3C" stroke-width="3" stroke-linecap="round"/>'},
 werkzeug:{n:"Werkzeug",c:"#B8C4D6",s:'<path d="M45 6a13 13 0 0 0-11 19.6L12 47.6l5.4 5.4 22-22A13 13 0 0 0 56 20l-7.6 7.6-6.4-2-2-6.4z" fill="#B8C4D6"/><path d="M14 49.6l3 3" stroke="#7D8CA3" stroke-width="3" stroke-linecap="round"/>'},
 bohrmaschine:{n:"Bohrmaschine",c:"#FFA14D",s:'<rect x="6" y="18" width="28" height="18" rx="4" fill="#FFA14D"/><rect x="34" y="22" width="10" height="10" rx="2" fill="#CBD6E4"/><rect x="44" y="25" width="15" height="4" rx="2" fill="#8E9BAE"/><path d="M12 36h11l-2.5 20H11z" fill="#E0842F"/><rect x="9" y="22" width="9" height="6" rx="2" fill="#FFD3A3"/>'},
 gluehbirne:{n:"Glühbirne",c:"#FFD95C",s:'<path d="M32 6a16 16 0 0 1 10 28.5V41H22v-6.5A16 16 0 0 1 32 6z" fill="#FFD95C"/><path d="M26 30l6-12 6 12" stroke="#C79B20" stroke-width="2.8" fill="none"/><rect x="22" y="44" width="20" height="5.5" rx="2.7" fill="#B8A24A"/><rect x="24" y="52" width="16" height="5.5" rx="2.7" fill="#B8A24A"/>'},
 blitz:{n:"Strom",c:"#FFE066",s:'<path d="M37 4 15 36h13l-5 24 26-34H35z" fill="#FFE066"/><path d="M37 4 28 25h8z" fill="#FFF6C2"/>'},
 koffer:{n:"Koffer",c:"#C98B5A",s:'<rect x="5" y="19" width="54" height="35" rx="6" fill="#C98B5A"/><path d="M24 19v-5h16v5" stroke="#8E5E33" stroke-width="5" fill="none" stroke-linecap="round"/><rect x="5" y="31" width="54" height="7" fill="#8E5E33"/><rect x="28" y="30" width="8" height="9" rx="2" fill="#F0C79B"/>'},
 laptop:{n:"Laptop",c:"#9AA8BF",s:'<rect x="12" y="12" width="40" height="28" rx="3.5" fill="#9AA8BF"/><rect x="16" y="16" width="32" height="20" rx="2" fill="#223050"/><path d="M4 44h56l-4 9H8z" fill="#C3CEDE"/><rect x="26" y="46" width="12" height="3" rx="1.5" fill="#8E9BAE"/>'},
 telefon:{n:"Telefon",c:"#6FD6B0",s:'<path d="M18 8c6 0 9 10 6.6 14.4l-5.4 4.2c3 6.6 8.4 12 15 15l4.2-5.4C42.8 34 53 37 53 43v8c0 4.4-4 7.6-9.4 6.6C24 54 10 40 6.4 17.4 5.6 12 9 8 13.4 8z" fill="#6FD6B0"/><path d="M40 10a16 16 0 0 1 14 14" stroke="#2F9E7B" stroke-width="3.4" fill="none" stroke-linecap="round"/>'},
 kalender:{n:"Kalender",c:"#FF8A5C",s:'<rect x="7" y="12" width="50" height="45" rx="6" fill="#FFF1E8"/><rect x="7" y="12" width="50" height="13" rx="6" fill="#FF8A5C"/><rect x="17" y="5" width="5.5" height="13" rx="2.7" fill="#D9613A"/><rect x="41" y="5" width="5.5" height="13" rx="2.7" fill="#D9613A"/><g fill="#FFC2A8"><rect x="15" y="31" width="10" height="8" rx="2"/><rect x="29" y="31" width="10" height="8" rx="2"/><rect x="43" y="31" width="7" height="8" rx="2"/><rect x="15" y="43" width="10" height="8" rx="2"/><rect x="29" y="43" width="10" height="8" rx="2"/></g>'},
 geschenk:{n:"Geschenk",c:"#FF6FA5",s:'<rect x="6" y="25" width="52" height="31" rx="5" fill="#FF6FA5"/><rect x="6" y="25" width="52" height="10" rx="4" fill="#FF9BC2"/><rect x="27" y="25" width="10" height="31" fill="#FFD6E6"/><path d="M32 25c-6-10-18-10-16-2 1 4 9 4 16 2zM32 25c6-10 18-10 16-2-1 4-9 4-16 2z" fill="#FFD6E6"/>'},
 torte:{n:"Torte",c:"#FFB3C7",s:'<rect x="9" y="30" width="46" height="25" rx="5" fill="#FFB3C7"/><rect x="9" y="38" width="46" height="6" fill="#FF8AA8"/><g fill="#FFF0A0"><rect x="19" y="15" width="4.4" height="13" rx="2.2"/><rect x="29.8" y="15" width="4.4" height="13" rx="2.2"/><rect x="40.6" y="15" width="4.4" height="13" rx="2.2"/></g><g fill="#FFC14D"><circle cx="21.2" cy="12" r="3.2"/><circle cx="32" cy="12" r="3.2"/><circle cx="42.8" cy="12" r="3.2"/></g>'},
 einkauf:{n:"Einkauf",c:"#7FD4FF",s:'<path d="M5 11h8l8 30h26l6-20H18" stroke="#7FD4FF" stroke-width="5.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/><circle cx="26" cy="52" r="5.4" fill="#4FA8D8"/><circle cx="45" cy="52" r="5.4" fill="#4FA8D8"/>'},
 zug:{n:"Zug",c:"#8E7BFF",s:'<rect x="11" y="9" width="42" height="35" rx="9" fill="#8E7BFF"/><rect x="17" y="17" width="30" height="14" rx="3" fill="#D6D0FF"/><rect x="26" y="36" width="12" height="4" rx="2" fill="#D6D0FF"/><circle cx="21" cy="49" r="5.4" fill="#3F2FA8"/><circle cx="43" cy="49" r="5.4" fill="#3F2FA8"/><path d="M15 54l-6 6M49 54l6 6" stroke="#3F2FA8" stroke-width="3.4" stroke-linecap="round"/>'},
 flugzeug:{n:"Flugzeug",c:"#7FB2FF",s:'<path d="M59 7 5 30l19 7 4 18 9-13 14 10z" fill="#7FB2FF"/><path d="M59 7 24 37l4 18z" fill="#4D86D6"/>'},
 buch:{n:"Buch",c:"#E4825C",s:'<path d="M7 11h19a6 6 0 0 1 6 4 6 6 0 0 1 6-4h19v39H38a6 6 0 0 0-6 4 6 6 0 0 0-6-4H7z" fill="#E4825C"/><path d="M32 15v39" stroke="#A8542F" stroke-width="3"/><g fill="#FFE2D2"><rect x="11" y="19" width="16" height="3.4" rx="1.7"/><rect x="11" y="26" width="16" height="3.4" rx="1.7"/><rect x="37" y="19" width="16" height="3.4" rx="1.7"/><rect x="37" y="26" width="16" height="3.4" rx="1.7"/></g>'}
};
function bild(id,size,cls){
 var b=BILDER[id]||BILDER.sonne;
 return '<svg class="'+(cls||"")+'" width="'+size+'" height="'+size+'" viewBox="0 0 64 64">'+b.s+'</svg>';
}

