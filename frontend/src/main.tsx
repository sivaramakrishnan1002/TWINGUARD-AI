import React from 'react';
import { createRoot } from 'react-dom/client';
import 'maplibre-gl/dist/maplibre-gl.css';
import App from './ui/App';
import './ui/styles.css';

// A trackpad pinch (or Ctrl + mouse wheel) over a panel would otherwise zoom
// the whole browser page. Maps (Mapbox, Cesium, flat map) still get the event
// and zoom themselves; we only cancel the browser's page zoom. Listening in the
// bubble phase lets the map handlers run first. Ctrl + / Ctrl - keyboard zoom
// is left alone for accessibility.
window.addEventListener(
  'wheel',
  (e) => {
    if (e.ctrlKey) e.preventDefault();
  },
  { passive: false },
);
// Safari's pinch gesture events.
for (const type of ['gesturestart', 'gesturechange']) {
  document.addEventListener(type, (e) => e.preventDefault(), { passive: false });
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
