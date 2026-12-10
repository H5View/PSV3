import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { feature, mesh } from 'topojson-client';
import atlas from 'world-atlas/countries-50m.json';
import { categoryInfo } from './data.js';

const radians = Math.PI / 180;
const markerDistance = 30;
const hoursToMs = 3_600_000;

function geoVector(latitude, longitude) {
  const lat = latitude * radians;
  const lon = longitude * radians;
  return new THREE.Vector3(Math.cos(lat) * Math.cos(lon), Math.sin(lat), -Math.cos(lat) * Math.sin(lon));
}

function earthTexture(maxAnisotropy = 4) {
  const canvas = document.createElement('canvas');
  canvas.width = 4096;
  canvas.height = 2048;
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

  context.fillStyle = '#0e1217';
  context.fillRect(0, 0, width, height);

  context.beginPath();
  context.strokeStyle = 'rgba(122, 140, 156, 0.14)';
  context.lineWidth = 1;
  for (let longitude = -180; longitude < 180; longitude += 15) {
    if (longitude !== 0) line([[longitude, -90], [longitude, 90]]);
  }
  for (let latitude = -75; latitude < 90; latitude += 15) {
    if (latitude !== 0) line([[-180, latitude], [180, latitude]]);
  }
  context.stroke();

  context.beginPath();
  context.strokeStyle = 'rgba(141, 180, 210, 0.24)';
  context.lineWidth = 1.25;
  line([[0, -90], [0, 90]]);
  line([[-180, 0], [180, 0]]);
  context.stroke();

  const land = feature(atlas, atlas.objects.land);
  const landFeatures = land.type === 'FeatureCollection' ? land.features : [land];
  context.fillStyle = '#21272f';
  context.strokeStyle = '#404b57';
  context.lineWidth = 1.3;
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
  context.lineWidth = 1.1;
  context.strokeStyle = '#4d5a67';
  for (const border of mesh(atlas, atlas.objects.countries, (first, second) => first !== second).coordinates) line(border);
  context.stroke();

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = Math.min(8, maxAnisotropy);
  return texture;
}

function createAtmosphere() {
  const geometry = new THREE.SphereGeometry(1.032, 64, 48);
  const material = new THREE.ShaderMaterial({
    side: THREE.BackSide,
    transparent: true,
    depthWrite: false,
    uniforms: {},
    vertexShader: `
      varying vec3 vNormal;
      varying vec3 vView;
      void main() {
        vec4 mv = modelViewMatrix * vec4(position, 1.0);
        vNormal = normalize(normalMatrix * normal);
        vView = normalize(-mv.xyz);
        gl_Position = projectionMatrix * mv;
      }
    `,
    fragmentShader: `
      varying vec3 vNormal;
      varying vec3 vView;
      void main() {
        float rim = pow(clamp(1.0 - dot(-vNormal, vView), 0.0, 1.0), 3.6);
        gl_FragColor = vec4(0.55, 0.71, 0.84, rim * 0.22);
      }
    `,
  });
  return new THREE.Mesh(geometry, material);
}

function groupMarkers(markers, camera, width, height, selectedId) {
  const groups = [];
  const cells = new Map();
  const projection = new THREE.Vector3();
  const camX = camera.position.x;
  const camY = camera.position.y;
  const camZ = camera.position.z;
  for (let i = 0; i < markers.length; i += 1) {
    const marker = markers[i];
    const p = marker.position;
    if (p.x * camX + p.y * camY + p.z * camZ <= 1.015) continue;
    projection.set(p.x * 1.012, p.y * 1.012, p.z * 1.012).project(camera);
    const x = (projection.x + 1) * width * 0.5;
    const y = (1 - projection.y) * height * 0.5;
    if (x < 5 || x > width - 5 || y < 5 || y > height - 5) continue;
    const cellX = Math.floor(x / markerDistance);
    const cellY = Math.floor(y / markerDistance);
    let group;
    for (let dx = -1; dx <= 1; dx += 1) {
      for (let dy = -1; dy <= 1; dy += 1) {
        const nearby = cells.get(`${cellX + dx}:${cellY + dy}`);
        if (!nearby) continue;
        for (let k = 0; k < nearby.length; k += 1) {
          const candidate = nearby[k];
          if ((!group || candidate.rank < group.rank)
              && (x - candidate.x) ** 2 + (y - candidate.y) ** 2 < markerDistance ** 2) group = candidate;
        }
      }
    }
    if (group) {
      group.members.push(marker.event);
      if (marker.event.id === selectedId) group.hasSelected = true;
    } else {
      const fresh = {
        x, y, rank: groups.length, members: [marker.event],
        hasSelected: marker.event.id === selectedId,
      };
      groups.push(fresh);
      const key = `${cellX}:${cellY}`;
      const bucket = cells.get(key);
      if (bucket) bucket.push(fresh);
      else cells.set(key, [fresh]);
    }
  }
  return groups;
}

export function createGlobe(container, onSelect, onUnavailable, onHover = null) {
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

  const earth = new THREE.Mesh(
    new THREE.SphereGeometry(1, 96, 64),
    new THREE.MeshLambertMaterial({ map: earthTexture(renderer.capabilities.getMaxAnisotropy()) }),
  );
  scene.add(earth);
  scene.add(createAtmosphere());
  scene.add(new THREE.AmbientLight('#dce4ec', 1.45));
  const light = new THREE.DirectionalLight('#e8f2fc', 1.75);
  light.position.set(1.2, 1.9, 1.5);
  scene.add(light);

  const pointsGeometry = new THREE.BufferGeometry();
  const pointsMaterial = new THREE.PointsMaterial({
    size: 0.028,
    vertexColors: true,
    transparent: true,
    opacity: 0.72,
    sizeAttenuation: true,
    depthWrite: false,
  });
  const pointCloud = new THREE.Points(pointsGeometry, pointsMaterial);
  scene.add(pointCloud);

  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enablePan = false;
  controls.enableDamping = !reducedMotion;
  controls.dampingFactor = 0.14;
  controls.rotateSpeed = 0.65;
  controls.zoomSpeed = 0.72;
  controls.minDistance = 1.38;
  controls.maxDistance = 8.5;
  controls.autoRotate = false;
  controls.autoRotateSpeed = 0.35;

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
  let selectedId = null;

  function reset() {
    const fitDistance = 3.85 * Math.max(1, 1 / camera.aspect);
    const direction = markers[0]?.position.clone() ?? geoVector(23, -16);
    destination = direction.multiplyScalar(Math.min(controls.maxDistance, fitDistance));
    scheduleFrame();
  }

  function scheduleFrame() {
    if (!pendingFrame && !unavailable) pendingFrame = requestAnimationFrame(render);
  }

  function positionMarkers() {
    const visible = new Map();
    const groups = groupMarkers(markers, camera, width, height, selectedId);
    const now = Date.now();
    for (let i = 0; i < groups.length; i += 1) {
      const { x, y, members, hasSelected } = groups[i];
      const representative = members[0];
      const cluster = members.length > 1;
      const id = representative.id;
      let button = visibleButtons.get(id);
      if (!button) {
        button = document.createElement('button');
        button.type = 'button';
        button.className = 'marker';
        button.addEventListener('click', () => {
          selectedId = button.events[0]?.id ?? null;
          positionMarkers();
          onSelect(button.events, button);
        });
        button.addEventListener('mouseenter', () => onHover?.(button.events));
        button.addEventListener('focus', () => onHover?.(button.events));
        button.addEventListener('mouseleave', () => onHover?.(null));
        button.addEventListener('blur', () => onHover?.(null));
        markerLayer.append(button);
      }
      button.events = members;
      const sigKey = `${members.length}:${hasSelected ? 1 : 0}:${lookback}`;
      if (button.dataset.sigKey !== sigKey) {
        button.dataset.sigKey = sigKey;
        const description = cluster ? `${members.length} overlapping developments` : representative.headline;
        const age = Math.max(0, now - Date.parse(representative.published_at));
        const size = (cluster ? 18 : 8) + Math.sqrt(representative.significance) * 1.15;
        const alpha = Math.max(0.56, 1 - 0.44 * age / lookback);
        button.textContent = cluster ? String(members.length) : '';
        button.classList.toggle('marker-cluster', cluster);
        button.classList.toggle('is-selected', hasSelected);
        button.title = description;
        button.setAttribute('aria-label', description);
        button.style.setProperty('--marker-color', categoryInfo(representative.category).color);
        button.style.setProperty('--marker-size', `${size}px`);
        button.style.setProperty('--marker-opacity', String(hasSelected ? 1 : alpha));
      }
      button.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0) translate(-50%, -50%)`;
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
    if (controls.autoRotate) scheduleFrame();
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
    if (action === 'spin') {
      if (reducedMotion) return false;
      controls.autoRotate = !controls.autoRotate;
      if (controls.autoRotate) scheduleFrame();
      return controls.autoRotate;
    }
    wasRotated = true;
    controls.autoRotate = false;
    if (action === 'reset') {
      reset();
      return false;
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
    return false;
  }

  controls.addEventListener('start', () => {
    destination = undefined;
    wasRotated = true;
    controls.autoRotate = false;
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
    pointsGeometry.dispose();
    if (pendingFrame) cancelAnimationFrame(pendingFrame);
    container.replaceChildren();
    onUnavailable();
  }, { once: true });
  resize.observe(container);

  return {
    control,
    selectEvent(id) {
      selectedId = id ?? null;
      if (!unavailable && width && height) positionMarkers();
    },
    focus(latitude, longitude, id = null) {
      if (id !== null) selectedId = id;
      if (unavailable || !Number.isFinite(latitude) || !Number.isFinite(longitude)) return;
      wasRotated = true;
      controls.autoRotate = false;
      const distance = Math.min(controls.maxDistance, Math.max(controls.minDistance * 1.45, Math.min(camera.position.length(), 2.65)));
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
      const positions = new Float32Array(markers.length * 3);
      const colors = new Float32Array(markers.length * 3);
      const color = new THREE.Color();
      for (let i = 0; i < markers.length; i += 1) {
        const p = markers[i].position;
        positions[i * 3] = p.x * 1.005;
        positions[i * 3 + 1] = p.y * 1.005;
        positions[i * 3 + 2] = p.z * 1.005;
        color.set(categoryInfo(markers[i].event.category).color);
        colors[i * 3] = color.r;
        colors[i * 3 + 1] = color.g;
        colors[i * 3 + 2] = color.b;
      }
      pointsGeometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
      pointsGeometry.setAttribute('color', new THREE.BufferAttribute(colors, 3));
      pointsGeometry.computeBoundingSphere();

      if (!hasCenteredOnEvent && markers.length && width && !wasRotated) {
        hasCenteredOnEvent = true;
        reset();
      }
      scheduleFrame();
    },
  };
}
