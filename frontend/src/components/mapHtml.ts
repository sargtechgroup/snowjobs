export type Pin = { id: string; lat: number; lng: number; label: string };

// Leaflet + OpenStreetMap page shown inside a WebView (phone) or iframe (web). No API key needed.
export const mapHtml = (pins: Pin[]) => `<!DOCTYPE html><html><head>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<style>html,body,#m{height:100%;margin:0}</style></head><body><div id="m"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script><script>
var pins=${JSON.stringify(pins).replace(/</g, "\\u003c")};
var map=L.map('m');
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{attribution:'&copy; OpenStreetMap'}).addTo(map);
var b=[];
pins.forEach(function(p){
  b.push([p.lat,p.lng]);
  var d=document.createElement('div');d.textContent=p.label;d.style.fontWeight='600';d.style.cursor='pointer';
  d.onclick=function(){var m=JSON.stringify({job:p.id});
    if(window.ReactNativeWebView)window.ReactNativeWebView.postMessage(m);else parent.postMessage(m,'*');};
  L.marker([p.lat,p.lng]).addTo(map).bindPopup(d);
});
if(b.length)map.fitBounds(b,{padding:[30,30],maxZoom:14});else map.setView([39.5,-98.35],3);
</script></body></html>`;
