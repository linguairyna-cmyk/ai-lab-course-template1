// AI LAB 3D graphics (M8, three.js through @remotion/three). Own code.
// glass: glass letters from the library font (outlines come in params.font_json, made by scripts/glyph_outlines.py)
// orbit: the person's short texts on cards circling the speaker; rendered twice (layer back / front) so the
//        Toolkit can put the speaker between the two layers with the person matte
// phone: a phone with the person's own screenshot on its screen (params.image_data), beside the speaker
import React, {useEffect, useMemo, useState} from 'react';
import {ThreeCanvas} from '@remotion/three';
import {continueRender, delayRender, interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import * as THREE from 'three';
import {useThree} from '@react-three/fiber';
import {FontLoader} from 'three/examples/jsm/loaders/FontLoader.js';
import {TextGeometry} from 'three/examples/jsm/geometries/TextGeometry.js';
import {RoomEnvironment} from 'three/examples/jsm/environments/RoomEnvironment.js';

const W = 1080, H = 1920, FOV = 35, CAM_Z = 10;
const UNIT = H / (2 * CAM_Z * Math.tan((FOV / 2) * Math.PI / 180));   // pixels per world unit at z = 0
const CENTRE_PX = {top: 480, center: 960, bottom: 1240};
const worldY = (position) => (960 - (CENTRE_PX[position] ?? 960)) / UNIT;
const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'};

function Environment() {
  const {gl, scene} = useThree();
  useEffect(() => {
    const pmrem = new THREE.PMREMGenerator(gl);
    const env = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environment = env;
    return () => { env.dispose(); pmrem.dispose(); };
  }, [gl, scene]);
  return null;
}

function fade(f, total, fps) {
  return Math.min(interpolate(f, [0, Math.round(0.2 * fps)], [0, 1], clamp),
    interpolate(f, [total - Math.round(0.25 * fps), total], [1, 0], clamp));
}

function Glass({p, s, position}) {
  const f = useCurrentFrame(); const {fps, durationInFrames} = useVideoConfig();
  const geometry = useMemo(() => {
    const font = new FontLoader().parse(p.font_json);
    const g = new TextGeometry(p.text, {font, size: 1, depth: 0.32, curveSegments: 10, bevelEnabled: true,
      bevelThickness: 0.06, bevelSize: 0.035, bevelSegments: 6});
    g.computeBoundingBox(); g.center();
    const width = g.boundingBox.max.x - g.boundingBox.min.x;
    const scale = Math.min(1.15, (900 / UNIT) / width);
    g.scale(scale, scale, scale);
    return g;
  }, [p.font_json, p.text]);
  const k = spring({frame: f, fps, config: {damping: 13, stiffness: 90}});
  const t = f / fps;
  const opacity = fade(f, durationInFrames, fps);
  const faceMaterial = useMemo(() => new THREE.MeshPhysicalMaterial({color: s.text_color, transparent: true, roughness: 0.18,
    metalness: 0, clearcoat: 1, clearcoatRoughness: 0.05, envMapIntensity: 1.6, iridescence: 0.6, iridescenceIOR: 1.35,
    depthWrite: false}), [s.text_color]);
  const edgeMaterial = useMemo(() => new THREE.MeshPhysicalMaterial({color: s.text_color, transparent: true, roughness: 0.04,
    metalness: 0.25, clearcoat: 1, envMapIntensity: 3.2, iridescence: 1, iridescenceIOR: 1.6, sheen: 0.6,
    sheenColor: new THREE.Color(s.accent)}), [s.text_color, s.accent]);
  faceMaterial.opacity = 0.22 * opacity; edgeMaterial.opacity = 0.92 * opacity;
  const sweep = interpolate(f, [0, durationInFrames], [-5, 5]);
  return (
    <group position={[0, worldY(position), 0]} rotation={[0.12 * (1 - k) + 0.05 * Math.sin(t * 1.3), -0.9 * (1 - k) + 0.12 * Math.sin(t * 0.9), 0]}
      scale={0.7 + 0.3 * k}>
      {/* TextGeometry groups: 0 = letter faces (clear, frosted), 1 = bevel and sides (bright glass edges) */}
      <mesh geometry={geometry} material={[faceMaterial, edgeMaterial]}/>
      <pointLight position={[sweep, 1.2, 2.5]} intensity={18 * opacity} color="#ffffff" distance={7}/>
    </group>);
}

function cardTexture(item, s, images) {
  const photo = typeof item === 'object' ? images[item.image_data] : null;
  const text = typeof item === 'object' ? item.text : item;
  const c = document.createElement('canvas');
  const x = c.getContext('2d');
  if (photo) {   // the person's own photo: rounded square with an accent border, caption plate under it if given
    c.width = 440; c.height = text ? 560 : 440;
    x.save(); x.beginPath(); x.roundRect(10, 10, 420, 420, 48); x.clip(); x.drawImage(photo, 10, 10, 420, 420); x.restore();
    x.beginPath(); x.roundRect(10, 10, 420, 420, 48); x.lineWidth = 10; x.strokeStyle = s.accent; x.stroke();
    if (text) {
      x.fillStyle = s.plate || 'rgba(20,20,24,0.88)'; x.beginPath(); x.roundRect(30, 450, 380, 100, 40); x.fill();
      let size = 64;
      do { x.font = `${s.weight} ${size}px "${s.font}"`; size -= 4; } while (x.measureText(text).width > 340 && size > 28);
      x.fillStyle = s.text_color; x.textAlign = 'center'; x.textBaseline = 'middle'; x.fillText(text, 220, 503);
    }
  } else {
    c.width = 640; c.height = 220;
    x.fillStyle = s.plate || 'rgba(20,20,24,0.88)';
    x.beginPath(); x.roundRect(6, 6, 628, 208, 60); x.fill();
    x.lineWidth = 6; x.strokeStyle = s.accent; x.stroke();
    let size = 96;
    do { x.font = `${s.weight} ${size}px "${s.font}"`; size -= 4; } while (x.measureText(text).width > 560 && size > 40);
    x.fillStyle = s.text_color; x.textAlign = 'center'; x.textBaseline = 'middle';
    x.fillText(text, 320, 114);
  }
  const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 4;
  return {tex, aspect: c.height / c.width, photo: Boolean(photo)};
}

function usePhotos(items) {   // load every photo before the first frame is taken
  const urls = items.filter((i) => typeof i === 'object').map((i) => i.image_data);
  const [images, setImages] = useState(urls.length ? null : {});
  const [handle] = useState(() => (urls.length ? delayRender('orbit photos') : null));
  useEffect(() => {
    if (!urls.length) return;
    Promise.all(urls.map((u) => new Promise((ok, fail) => { const im = new Image(); im.onload = () => ok([u, im]); im.onerror = fail; im.src = u; })))
      .then((pairs) => { setImages(Object.fromEntries(pairs)); continueRender(handle); });
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  return images;
}

function Orbit({p, s, position, layer}) {
  const f = useCurrentFrame(); const {fps, durationInFrames} = useVideoConfig();
  const images = usePhotos(p.items);
  const cards = useMemo(() => (images ? p.items.map((t) => cardTexture(t, s, images)) : []), [p.items, s, images]);
  const k = spring({frame: f, fps, config: {damping: 16, stiffness: 70}});
  const opacity = fade(f, durationInFrames, fps);
  // trajectory (params.path, checked in motion_graphics.py): tilt = how much we look down on the ring (degrees),
  // roll = ring turned to a diagonal (degrees), width, speed, direction
  const path = p.path || {};
  const R = {narrow: 1.05, medium: 1.3, wide: 1.4}[path.width || 'medium'];
  const tilt = Math.tan(((path.tilt ?? 19) * Math.PI) / 180);
  const roll = ((path.roll ?? 0) * Math.PI) / 180;
  const turn = (f / fps) * {slow: 0.5, normal: 0.9, fast: 1.6}[path.speed || 'normal'] * (path.direction === 'right' ? -1 : 1);
  return (
    <group position={[0, worldY(position), 0]}>
      {cards.map(({tex, aspect, photo}, i) => {
        const a = (2 * Math.PI * i) / cards.length + turn;
        const x0 = R * k * Math.sin(a), z = R * k * Math.cos(a), y0 = -tilt * z;
        const x = x0 * Math.cos(roll) - y0 * Math.sin(roll), y = x0 * Math.sin(roll) + y0 * Math.cos(roll);
        const front = z >= 0;
        if ((layer === 'back' && front) || (layer === 'front' && !front)) return null;
        const scale = (photo ? 0.95 : 1.35) * (0.8 + 0.2 * (z / R + 1) / 2);
        return (
          <mesh key={i} position={[x, y, z]} scale={[scale, scale * aspect, 1]} renderOrder={Math.round((z + R) * 100)}>
            <planeGeometry args={[1, 1]}/>
            <meshBasicMaterial map={tex} transparent depthWrite={false} opacity={opacity * (front ? 1 : 0.8)} toneMapped={false} side={THREE.DoubleSide}/>
          </mesh>);
      })}
    </group>);
}

// A modern full-screen phone in the style of recent iPhones (no logo or brand marks): 71.9 x 150 x 8.75 mm body
// with large rounded corners, thin black bezel, a Dynamic-Island-like pill, side buttons, a metal frame in one of
// the frame colours, and a full-width camera plateau on the back (seen while the phone turns in).
const PHONE_W = 2.0, PHONE_H = PHONE_W * 150 / 71.9, PHONE_D = PHONE_W * 8.75 / 71.9, PHONE_R = 0.34;
export const FRAME_COLOURS = {silver: '#d9dadc', deep_blue: '#2f3d55', orange: '#e2662b', black: '#2a2a2d'};

function roundedRect(w, h, r) {
  const shape = new THREE.Shape(), x = -w / 2, y = -h / 2;
  shape.moveTo(x + r, y); shape.lineTo(x + w - r, y); shape.quadraticCurveTo(x + w, y, x + w, y + r);
  shape.lineTo(x + w, y + h - r); shape.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  shape.lineTo(x + r, y + h); shape.quadraticCurveTo(x, y + h, x, y + h - r);
  shape.lineTo(x, y + r); shape.quadraticCurveTo(x, y, x + r, y);
  return shape;
}

function flatRounded(w, h, r) {   // a rounded rectangle whose UVs run 0..1 over its box (for the screenshot)
  const g = new THREE.ShapeGeometry(roundedRect(w, h, r), 24);
  const pos = g.attributes.position, uv = g.attributes.uv;
  for (let i = 0; i < pos.count; i++) uv.setXY(i, pos.getX(i) / w + 0.5, pos.getY(i) / h + 0.5);
  return g;
}

function Phone({p, s, position}) {
  const f = useCurrentFrame(); const {fps, durationInFrames} = useVideoConfig();
  const [texture, setTexture] = useState(null);
  const [handle] = useState(() => delayRender('phone screenshot'));
  useEffect(() => {
    new THREE.TextureLoader().load(p.image_data, (tex) => {
      tex.colorSpace = THREE.SRGBColorSpace; setTexture(tex); continueRender(handle);
    }, undefined, (err) => { throw err; });
  }, [p.image_data, handle]);
  const geo = useMemo(() => {
    const bevel = PHONE_D * 0.42;
    const body = new THREE.ExtrudeGeometry(roundedRect(PHONE_W - 2 * bevel, PHONE_H - 2 * bevel, PHONE_R - bevel),
      {depth: PHONE_D - 2 * bevel, bevelEnabled: true, bevelThickness: bevel, bevelSize: bevel, bevelSegments: 8, curveSegments: 24});
    body.translate(0, 0, -(PHONE_D - 2 * bevel) / 2);
    const glassFront = flatRounded(PHONE_W - 0.03, PHONE_H - 0.03, PHONE_R - 0.015);
    const screen = flatRounded(PHONE_W - 0.1, PHONE_H - 0.1, PHONE_R - 0.05);
    const plateau = new THREE.ExtrudeGeometry(roundedRect(PHONE_W - 0.12, 0.95, 0.24), {depth: 0.05, bevelEnabled: true,
      bevelThickness: 0.02, bevelSize: 0.02, bevelSegments: 4, curveSegments: 16});
    return {body, glassFront, screen, plateau};
  }, []);
  const frame = FRAME_COLOURS[p.frame] || FRAME_COLOURS.silver;
  const k = spring({frame: f, fps, config: {damping: 15, stiffness: 80}});
  const t = f / fps;
  const opacity = fade(f, durationInFrames, fps);
  const zFront = PHONE_D / 2;
  const mat = {transparent: true, opacity};
  return (
    // beside the speaker (right side), not over the face; turns in from its back
    <group scale={0.8} position={[0.82 + 2.6 * (1 - k), worldY(position) - 0.05 * Math.sin(t * 1.1), 0]}
      rotation={[0.08 + 0.04 * Math.sin(t * 0.8), -2.4 * (1 - k) - 0.28 + 0.08 * Math.sin(t * 0.6), 0.05 * (1 - k)]}>
      <mesh geometry={geo.body}>
        <meshPhysicalMaterial color={frame} metalness={0.85} roughness={0.32} clearcoat={0.6} envMapIntensity={1.6} {...mat}/>
      </mesh>
      <mesh geometry={geo.glassFront} position={[0, 0, zFront + 0.001]}>
        <meshBasicMaterial color="#050506" {...mat}/>
      </mesh>
      {texture ? (
        <mesh geometry={geo.screen} position={[0, 0, zFront + 0.002]}>
          <meshBasicMaterial map={texture} toneMapped={false} {...mat}/>
        </mesh>) : null}
      <mesh position={[0, PHONE_H / 2 - 0.2, zFront + 0.003]} rotation={[0, 0, Math.PI / 2]}>
        <capsuleGeometry args={[0.085, 0.42, 4, 16]}/>
        <meshBasicMaterial color="#000000" {...mat}/>
      </mesh>
      <mesh geometry={geo.glassFront} position={[0, 0, zFront + 0.004]}>
        <meshPhysicalMaterial color="#ffffff" roughness={0} metalness={0} clearcoat={1} envMapIntensity={2.2} transparent opacity={0.1 * opacity}/>
      </mesh>
      {[[-1, 1.0, 0.22], [-1, 0.62, 0.3], [-1, 0.2, 0.3], [1, 0.75, 0.55], [1, -0.55, 0.28]].map(([side, y, len], i) => (
        <mesh key={i} position={[side * (PHONE_W / 2 + 0.012), y, 0]}>
          <boxGeometry args={[0.03, len, PHONE_D * 0.45]}/>
          <meshPhysicalMaterial color={frame} metalness={0.85} roughness={0.3} {...mat}/>
        </mesh>))}
      <group position={[0, PHONE_H / 2 - 0.6, -zFront]} rotation={[0, Math.PI, 0]}>
        <mesh geometry={geo.plateau}>
          <meshPhysicalMaterial color={frame} metalness={0.85} roughness={0.28} {...mat}/>
        </mesh>
        {[[-0.55, 0.2], [-0.55, -0.22], [-0.13, 0]].map(([x, y], i) => (
          <group key={i} position={[x, y, 0.08]}>
            <mesh rotation={[Math.PI / 2, 0, 0]}><cylinderGeometry args={[0.17, 0.17, 0.04, 32]}/>
              <meshPhysicalMaterial color="#1b1b1f" metalness={0.5} roughness={0.15} clearcoat={1} {...mat}/></mesh>
            <mesh position={[0, 0, 0.025]}><circleGeometry args={[0.1, 32]}/>
              <meshPhysicalMaterial color="#0a0a14" roughness={0} clearcoat={1} envMapIntensity={2.5} {...mat}/></mesh>
          </group>))}
      </group>
    </group>);
}

const KINDS3D = {glass: Glass, orbit: Orbit, phone: Phone};
export const is3D = (type) => type in KINDS3D;

export function Scene3D({type, params, style, position, layer}) {
  const Kind = KINDS3D[type];
  return (
    <ThreeCanvas width={W} height={H} camera={{fov: FOV, position: [0, 0, CAM_Z], near: 0.1, far: 100}}
      gl={{alpha: true, antialias: true, preserveDrawingBuffer: true}} style={{backgroundColor: 'transparent'}}>
      <Environment/>
      <ambientLight intensity={0.35}/>
      <directionalLight position={[3, 4, 6]} intensity={1.6}/>
      <Kind p={params} s={style} position={position} layer={layer}/>
    </ThreeCanvas>);
}
