import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { feature, mesh } from 'topojson-client';
import atlas from 'world-atlas/countries-110m.json';
import { categoryInfo } from './data.js';

const radians = Math.PI / 180;
const markerDistance = 30;
const hoursToMs = 3_600_000;

function geoVector(latitude, longitude) {
  const lat = latitude * radians;
  const lon = longitude * radians;
  return new THREE.Vector3(Math.cos(lat) * Math.cos(lon), Math.sin(lat), -Math.cos(lat) * Math.sin(lon));
}

function earthTexture() {
  const canvas = document.createElement('canvas');
  canvas.width = 2048;
  canvas.height = 1024;
  const context = canvas.getContext('2d');
  if (!context) throw new Error('Canvas 2D unavailable');
  const { width, height } = canvas;
  const line = (points, close = false) => {
    points.forEach(([longitude, latitude], index) => {
      const x = (longitude + 180) * width / 360;
      const y = (90 - latitude) * height / 180;
      if (index) context.lineTo(x, y);
      else context.moveTo(x, y);
    });
    if (close) context.closePath();
  };

  context.fillStyle = '#11161b';
  context.fillRect(0, 0, width, height);
  const land = feature(atlas, atlas.objects.land);
  const landFeatures = land.type === 'FeatureCollection' ? land.features : [land];
  context.fillStyle = '#2e373d';
  context.strokeStyle = '#536067';
  context.lineWidth = 0.95;
  for (const { geometry } of landFeatures) {
    const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.coordinates;
    for (const polygon of polygons) {
      context.beginPath();
      for (const ring of polygon) line(ring, true);
      context.fill('evenodd');
      context.stroke();
    }
  }

  context.beginPath();
  context.lineWidth = 0.8;
  context.strokeStyle = '#606d73';
  for (const border of mesh(atlas, atlas.objects.countries, (first, second) => first !== second).coordinates) line(border);
  context.stroke();

  context.beginPath();
  context.strokeStyle = 'rgba(130, 148, 160, 0.22)';
  context.lineWidth = 0.75;
  for (let longitude = -180; longitude < 180; longitude += 15) line([[longitude, -90], [longitude, 90]]);
  for (let latitude = -75; latitude < 90; latitude += 15) line([[-180, latitude], [180, latitude]]);
  context.stroke();

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 4;
  return texture;
}

function occluded(position, camera) {
  return position.dot(camera.position) <= 1.015;
}

function groupMarkers(markers, camera, width, height) {
  const groups = [];
  const cells = new Map();
  const projection = new THREE.Vector3();
  for (const marker of markers) {
    if (occluded(marker.position, camera)) continue;
    projection.copy(marker.position).multiplyScalar(1.012).project(camera);
    const x = (projection.x + 1) * width / 2;
    const y = (1 - projection.y) * height / 2;
    if (x < 5 || x > width - 5 || y < 5 || y > height - 5) continue;
    const cellX = Math.floor(x / markerDistance);
    const cellY = Math.floor(y / markerDistance);
    let group;
    for (let dx = -1; dx <= 1; dx += 1) {
      for (let dy = -1; dy <= 1; dy += 1) {
        const nearby = cells.get(`${cellX + dx}:${cellY + dy}`) ?? [];
        for (const candidate of nearby) {
          if ((!group || candidate.rank < group.rank)
              && (x - candidate.x) ** 2 + (y - candidate.y) ** 2 < markerDistance ** 2) group = candidate;
        }
      }
    }
    if (group) {
      group.members.push(marker.event);
    } else {
      const fresh = { x, y, rank: groups.length, members: [marker.event] };
      groups.push(fresh);
      const key = `${cellX}:${cellY}`;
      if (!cells.has(key)) cells.set(key, []);
      cells.get(key).push(fresh);
    }
  }
  return groups;
}

export function createGlobe(container, onSelect, onUnavailable) {
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(32, 1, 0.05, 25);
  const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true, powerPreference: 'low-power' });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.domElement.tabIndex = 0;
  renderer.domElement.setAttribute('aria-label', '3D world globe. Arrow keys rotate it. Plus and minus zoom, and Home resets the view.');
  const markerLayer = document.createElement('div');
  markerLayer.className = 'markers';
  container.replaceChildren(renderer.domElement, markerLayer);
  const currentDirection = new THREE.Vector3();
  const targetDirection = new THREE.Vector3();
  const rotation = new THREE.Quaternion();
  const step = new THREE.Quaternion();

  const earth = new THREE.Mesh(new THREE.SphereGeometry(1, 96, 64), new THREE.MeshLambertMaterial({ map: earthTexture() }));
  scene.add(earth);
  scene.add(new THREE.AmbientLight('#e1e7ee', 1.55));
  const light = new THREE.DirectionalLight('#e1effb', 1.65);
  light.position.set(1, 1.8, 1.4);
  scene.add(light);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enablePan = false;
  controls.enableDamping = !matchMedia('(prefers-reduced-motion: reduce)').matches;
  controls.dampingFactor = 0.15;
  controls.rotateSpeed = 0.65;
  controls.zoomSpeed = 0.7;
  controls.minDistance = 1.38;
  controls.maxDistance = 9;

  let width = 0;
  let height = 0;
  let pendingFrame;
  let destination;
  let markers = [];
  let visibleButtons = new Map();
  let lookback = 168 * hoursToMs;
  let unavailable = false;
  let wasRotated = false;
  let hasCenteredOnEvent = false;

  function reset() {
    const fitDistance = 4.05 * Math.max(1, 1 / camera.aspect);
    const direction = markers[0]?.position.clone() ?? geoVector(23, -16);
    destination = direction.multiplyScalar(Math.min(controls.maxDistance, fitDistance));
    scheduleFrame();
  }

  function scheduleFrame() {
    if (!pendingFrame && !unavailable) pendingFrame = requestAnimationFrame(render);
  }

  function positionMarkers() {
    const visible = new Map();
    for (const { x, y, members } of groupMarkers(markers, camera, width, height)) {
      const representative = members[0];
      const id = JSON.stringify(members.map((event) => event.id));
      let button = visibleButtons.get(id);
      if (!button) {
        button = document.createElement('button');
        button.type = 'button';
        button.className = 'marker';
        button.addEventListener('click', () => onSelect(button.events, button));
        markerLayer.append(button);
      }
      button.events = members;
      const cluster = members.length > 1;
      const description = cluster ? `${members.length} overlapping developments` : representative.headline;
      const age = Math.max(0, Date.now() - Date.parse(representative.published_at));
      const size = (cluster ? 19 : 8) + Math.sqrt(representative.significance) * 1.25;
      const alpha = Math.max(0.52, 1 - 0.48 * age / lookback);
      button.textContent = cluster ? String(members.length) : '';
      button.classList.toggle('marker-cluster', cluster);
      button.title = description;
      button.setAttribute('aria-label', description);
      button.style.setProperty('--marker-color', categoryInfo(representative.category).color);
      button.style.setProperty('--marker-size', `${size}px`);
      button.style.setProperty('--marker-opacity', String(alpha));
      button.style.transform = `translate3d(${x}px, ${y}px, 0) translate(-50%, -50%)`;
      visible.set(id, button);
    }
    for (const [id, button] of visibleButtons) {
      if (!visible.has(id)) button.remove();
    }
    visibleButtons = visible;
  }

  function render() {
    pendingFrame = undefined;
    if (unavailable || !width || !height) return;
    if (destination) {
      const amount = controls.enableDamping ? 0.21 : 1;
      const distance = THREE.MathUtils.lerp(camera.position.length(), destination.length(), amount);
      currentDirection.copy(camera.position).normalize();
      targetDirection.copy(destination).normalize();
      rotation.setFromUnitVectors(currentDirection, targetDirection);
      step.identity().slerp(rotation, amount);
      camera.position.copy(currentDirection).applyQuaternion(step).multiplyScalar(distance);
      if (camera.position.distanceTo(destination) < 0.005) {
        camera.position.copy(destination);
        destination = undefined;
      } else {
        scheduleFrame();
      }
    }
    controls.update();
    renderer.render(scene, camera);
    positionMarkers();
  }

  const resize = new ResizeObserver(([entry]) => {
    ({ width, height } = entry.contentRect);
    if (!width || !height) return;
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    renderer.setSize(width, height, false);
    if (!wasRotated) {
      reset();
      camera.position.copy(destination);
      hasCenteredOnEvent = markers.length > 0;
    }
    scheduleFrame();
  });

  function control(action) {
    wasRotated = true;
    if (action === 'reset') {
      reset();
      return;
    }
    const end = destination?.clone() ?? camera.position.clone();
    if (action === 'in' || action === 'out') {
      const length = end.length() * (action === 'in' ? 0.79 : 1.27);
      end.setLength(THREE.MathUtils.clamp(length, controls.minDistance, controls.maxDistance));
    } else {
      const coordinates = new THREE.Spherical().setFromVector3(end);
      if (action === 'ArrowLeft') coordinates.theta -= 0.18;
      if (action === 'ArrowRight') coordinates.theta += 0.18;
      if (action === 'ArrowUp') coordinates.phi = Math.max(0.025, coordinates.phi - 0.18);
      if (action === 'ArrowDown') coordinates.phi = Math.min(Math.PI - 0.025, coordinates.phi + 0.18);
      end.setFromSpherical(coordinates);
    }
    destination = end;
    scheduleFrame();
  }

  controls.addEventListener('start', () => {
    destination = undefined;
    wasRotated = true;
  });
  controls.addEventListener('change', scheduleFrame);
  renderer.domElement.addEventListener('keydown', (event) => {
    const actions = { '+': 'in', '=': 'in', '-': 'out', Home: 'reset', ArrowLeft: 'ArrowLeft', ArrowRight: 'ArrowRight', ArrowUp: 'ArrowUp', ArrowDown: 'ArrowDown' };
    const action = actions[event.key];
    if (!action) return;
    event.preventDefault();
    control(action);
  });
  renderer.domElement.addEventListener('webglcontextlost', (event) => {
    event.preventDefault();
    unavailable = true;
    controls.dispose();
    resize.disconnect();
    if (pendingFrame) cancelAnimationFrame(pendingFrame);
    container.replaceChildren();
    onUnavailable();
  }, { once: true });
  resize.observe(container);

  return {
    control,
    focus(latitude, longitude) {
      if (unavailable || !Number.isFinite(latitude) || !Number.isFinite(longitude)) return;
      wasRotated = true;
      const distance = Math.min(controls.maxDistance, Math.max(controls.minDistance * 1.45, Math.min(camera.position.length(), 2.85)));
      destination = geoVector(latitude, longitude).multiplyScalar(distance);
      scheduleFrame();
    },
    setEvents(events, hours) {
      lookback = Math.max(1, hours) * hoursToMs;
      markers = [...events].sort((a, b) => b.significance - a.significance
        || Date.parse(b.published_at) - Date.parse(a.published_at) || a.id.localeCompare(b.id)).map((event) => ({
        event,
        position: geoVector(event.location.latitude, event.location.longitude),
      }));
      if (!hasCenteredOnEvent && markers.length && width && !wasRotated) {
        hasCenteredOnEvent = true;
        reset();
      }
      scheduleFrame();
    },
  };
}
