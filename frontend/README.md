# Public dashboard

From `frontend/`, run `npm ci` and `npm run build` using Node.js 22.12 or newer. The public Python service serves `dist/`. For frontend development, `npm run dev` serves the dashboard and proxies `/api` to the local public service at `127.0.0.1:8000`.

## Global View implementation

Three.js provides a WebGL globe and orbit controls. The view projects source coordinates onto the visible hemisphere, renders a GPU point layer for all mapped records, and clusters nearby interactive markers in screen space. It uses the selected category, time range, jurisdiction, historical UTC dates, and significance threshold from the published feed. The highest-scoring event in each cluster determines its color. Marker size follows significance and older events fade relative to the displayed time window. The mapped developments list preserves access on browsers without WebGL.

Globe.GL supplies a ready-made globe abstraction and data layers on Three.js. The first view needs one basemap and custom HTML markers and clustering, so direct Three.js keeps the rendering and picking logic in one place. CesiumJS offers WGS84 precision, terrain and streaming 3D Tiles, which are useful for high-resolution geospatial layers and unnecessary for a global event overview. [Three.js OrbitControls](https://threejs.org/docs/pages/OrbitControls), [Globe.GL](https://globe.gl/), [CesiumJS documentation](https://cesium.com/learn/cesiumjs-learn/).

The country boundaries are 1:50m Natural Earth data bundled through World Atlas. They are schematic. The dashboard requires no map account, imagery service, or runtime CDN. [World Atlas](https://github.com/topojson/world-atlas), [Natural Earth terms of use](https://www.naturalearthdata.com/about/terms-of-use/).

The masthead uses a provisional CSS emblem. Replace it with the official Phantom Strike emblem when an approved asset is available.
