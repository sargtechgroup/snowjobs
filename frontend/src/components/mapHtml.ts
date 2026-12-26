export type Pin = { id: string; lat: number; lng: number; label: string };
export type SurgeZone = { id: string; name: string; lat: number; lng: number; radius_km: number; multiplier: number; reason?: string };

// Leaflet + OpenStreetMap page shown inside a WebView (phone) or iframe (web). No API key needed.
export const mapHtml = (pins: Pin[], zones: SurgeZone[] = []) => `<!DOCTYPE html><html><head>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<style>html,body,#m{height:100%;margin:0}.surge-lbl{background:rgba(217,72,15,0.92);color:#fff;border:none;border-radius:99px;padding:3px 8px;font-weight:700;font-size:11px;box-shadow:0 2px 6px rgba(0,0,0,0.25)}</style></head><body><div id="m"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script><script>
var pins=${JSON.stringify(pins).replace(/</g, "\\u003c")};
var zones=${JSON.stringify(zones).replace(/</g, "\\u003c")};
var map=L.map('m');
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{attribution:'&copy; OpenStreetMap'}).addTo(map);
var b=[];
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
if(b.length)map.fitBounds(b,{padding:[36,36],maxZoom:13});else map.setView([43.65,-79.38],10);
</script></body></html>`;
