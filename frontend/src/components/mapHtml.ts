export type Pin = { id: string; lat: number; lng: number; label: string };
export type SurgeZone = { id: string; name: string; lat: number; lng: number; radius_km: number; multiplier: number; reason?: string };
export type WorkRadius = { lat: number; lng: number; radiusKm: number };

// Leaflet + CARTO Voyager basemap shown inside a WebView (phone) or iframe (web).
export const mapHtml = (pins: Pin[], zones: SurgeZone[] = [], workRadius: WorkRadius | null = null, cartoKey = "") => {
  const key = (cartoKey || process.env.EXPO_PUBLIC_CARTO_API_KEY || "").trim();
  const tileUrl = `https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png${key ? `?key=${encodeURIComponent(key)}` : ""}`;
  return `<!DOCTYPE html><html><head>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<style>html,body,#m{height:100%;margin:0}.surge-lbl{background:rgba(217,72,15,0.92);color:#fff;border:none;border-radius:99px;padding:3px 8px;font-weight:700;font-size:11px;box-shadow:0 2px 6px rgba(0,0,0,0.25)}.rad-lbl{background:rgba(47,82,51,0.92);color:#fff;border:none;border-radius:99px;padding:3px 9px;font-weight:700;font-size:11px;box-shadow:0 2px 6px rgba(0,0,0,0.22)}</style></head><body><div id="m"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script><script>
var pins=${JSON.stringify(pins).replace(/</g, "\\u003c")};
var zones=${JSON.stringify(zones).replace(/</g, "\\u003c")};
var workRadius=${JSON.stringify(workRadius).replace(/</g, "\\u003c")};
var map=L.map('m');
L.tileLayer(${JSON.stringify(tileUrl)},{subdomains:'abcd',maxZoom:19,attribution:'&copy; OpenStreetMap &copy; CARTO'}).addTo(map);
var b=[];
var radLayer=null;
if(workRadius && workRadius.lat != null && workRadius.lng != null){
  radLayer=L.circle([workRadius.lat,workRadius.lng],{
    radius:(workRadius.radiusKm||30)*1000,
    color:'#2F5233',
    fillColor:'#2F5233',
    fillOpacity:0.10,
    weight:2,
    dashArray:'6, 6'
  }).addTo(map);
  L.circleMarker([workRadius.lat,workRadius.lng],{
    radius:8,
    color:'#ffffff',
    weight:3,
    fillColor:'#227D3D',
    fillOpacity:1
  }).addTo(map).bindTooltip('You · '+workRadius.radiusKm+' km radius',{permanent:false,direction:'top',className:'rad-lbl'});
}
zones.forEach(function(z){
  b.push([z.lat,z.lng]);
  var c=L.circle([z.lat,z.lng],{
    radius:(z.radius_km||6)*1000,
    color:'#D9480F',
    fillColor:'#FF6B35',
    fillOpacity:0.24,
    weight:2
  }).addTo(map);
  c.bindTooltip('⚡ '+(z.name||'Surge')+' ×'+Number(z.multiplier||1.5).toFixed(2),{permanent:true,direction:'center',className:'surge-lbl'});
});
pins.forEach(function(p){
  b.push([p.lat,p.lng]);
  var d=document.createElement('div');d.textContent=p.label;d.style.fontWeight='600';d.style.cursor='pointer';
  d.onclick=function(){if(!p.id)return;var m=JSON.stringify({job:p.id});
    if(window.ReactNativeWebView)window.ReactNativeWebView.postMessage(m);else parent.postMessage(m,'*');};
  L.marker([p.lat,p.lng]).addTo(map).bindPopup(d);
});
if(radLayer){
  map.fitBounds(radLayer.getBounds(),{padding:[24,24]});
}else if(b.length){
  map.fitBounds(b,{padding:[36,36],maxZoom:13});
}else{
  map.setView([43.65,-79.38],10);
}
</script></body></html>`;
};
