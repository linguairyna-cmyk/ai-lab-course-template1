// AI LAB animated graphics (M8). Own code. One composition "Graphic": transparent 1080x1920,
// its look and length come from the props the Toolkit passes (see ../render.mjs and scripts/motion_graphics.py).
import React from 'react';
import {AbsoluteFill, Composition, Easing, interpolate, registerRoot, spring, useCurrentFrame, useVideoConfig} from 'remotion';
import {Scene3D, is3D} from './three.jsx';

const W = 1080, H = 1920;
const Y = {top: 360, center: 860, bottom: 1180};   // bottom stays above the subtitle zone

const ease = (f, a, b) => interpolate(f, [a, b], [0, 1], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.bezier(0.22, 1, 0.36, 1)});
const fadeOut = (f, total, fps) => interpolate(f, [total - Math.round(0.25 * fps), total], [1, 0], {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'});

const textStyle = (s, size) => ({fontFamily: `"${s.font}", sans-serif`, fontWeight: s.weight, fontSize: size, color: s.text_color,
  lineHeight: 1.12, textShadow: s.plate ? 'none' : '0 4px 18px rgba(0,0,0,0.55)'});
const plate = (s) => (s.plate ? {background: s.plate, borderRadius: 28, padding: '22px 34px'} : {});

function Words({p, s}) {
  const f = useCurrentFrame(); const {fps, durationInFrames} = useVideoConfig();
  const words = p.text.split(/\s+/).filter(Boolean);
  const span = Math.max(1, Math.round(durationInFrames * 0.6));
  return (
    <div style={{...plate(s), display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: '0 22px', maxWidth: 900}}>
      {words.map((w, i) => {
        const start = Math.round((i / words.length) * span);
        const k = spring({frame: f - start, fps, config: {damping: 14, stiffness: 180}});
        const accent = p.accent_word && w.replace(/[.,!?:;«»"]/g, '').toLowerCase() === p.accent_word.toLowerCase();
        return <span key={i} style={{...textStyle(s, accent ? 112 : 92), color: accent ? s.accent : s.text_color,
          opacity: Math.min(1, k * 1.4), transform: `translateY(${(1 - k) * 40}px) scale(${0.85 + 0.15 * k})`, display: 'inline-block'}}>{w}</span>;
      })}
    </div>);
}

function Marker({p, s}) {
  const f = useCurrentFrame(); const {fps} = useVideoConfig();
  const inK = ease(f, 0, Math.round(0.3 * fps)), sweep = ease(f, Math.round(0.25 * fps), Math.round(0.9 * fps));
  return (
    <div style={{position: 'relative', opacity: inK, transform: `translateY(${(1 - inK) * 24}px)`, maxWidth: 940, textAlign: 'center'}}>
      <div style={{position: 'absolute', left: -14, right: -14, top: '52%', height: '46%', background: s.accent, opacity: 0.85,
        borderRadius: 10, transformOrigin: 'left center', transform: `scaleX(${sweep}) skewX(-8deg)`}}/>
      <span style={{...textStyle(s, 96), position: 'relative'}}>{p.text}</span>
    </div>);
}

function Counter({p, s}) {
  const f = useCurrentFrame(); const {fps, durationInFrames} = useVideoConfig();
  const k = ease(f, Math.round(0.15 * fps), Math.max(Math.round(0.3 * fps), Math.round(durationInFrames * 0.65)));
  const value = p.from + (p.to - p.from) * k;
  const shown = Number.isInteger(p.from) && Number.isInteger(p.to) ? Math.round(value).toLocaleString('uk-UA')
    : value.toLocaleString('uk-UA', {minimumFractionDigits: 1, maximumFractionDigits: 1});
  const pop = spring({frame: f, fps, config: {damping: 12}});
  return (
    <div style={{...plate(s), textAlign: 'center', transform: `scale(${0.8 + 0.2 * pop})`, opacity: Math.min(1, pop * 1.5)}}>
      <div style={{...textStyle(s, 210), color: s.accent, fontVariantNumeric: 'tabular-nums'}}>{p.prefix}{shown}{p.suffix}</div>
      {p.label ? <div style={textStyle(s, 64)}>{p.label}</div> : null}
    </div>);
}

function Chart({p, s}) {
  const f = useCurrentFrame(); const {fps} = useVideoConfig();
  const max = Math.max(...p.values, 1), barW = Math.min(150, Math.floor(820 / p.values.length) - 30);
  return (
    <div style={{...plate(s), display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 26}}>
      {p.title ? <div style={textStyle(s, 64)}>{p.title}</div> : null}
      <div style={{display: 'flex', alignItems: 'flex-end', gap: 30, height: 560}}>
        {p.values.map((v, i) => {
          const k = ease(f, Math.round((0.1 + 0.18 * i) * fps), Math.round((0.6 + 0.18 * i) * fps));
          return (
            <div key={i} style={{display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 12}}>
              <div style={{...textStyle(s, 46), opacity: k}}>{v.toLocaleString('uk-UA')}</div>
              <div style={{width: barW, height: Math.max(6, 440 * (v / max) * k), background: i === p.values.length - 1 ? s.accent : s.text_color,
                opacity: i === p.values.length - 1 ? 1 : 0.85, borderRadius: '14px 14px 4px 4px'}}/>
              <div style={textStyle(s, 40)}>{p.labels[i]}</div>
            </div>);
        })}
      </div>
    </div>);
}

function Cards({p, s}) {
  const f = useCurrentFrame(); const {fps, durationInFrames} = useVideoConfig();
  const gap = Math.max(Math.round(0.25 * fps), Math.round((durationInFrames * 0.55) / p.items.length));
  return (
    <div style={{display: 'flex', flexDirection: 'column', gap: 26, width: 860}}>
      {p.items.map((t, i) => {
        const k = spring({frame: f - i * gap, fps, config: {damping: 15, stiffness: 160}});
        return (
          <div key={i} style={{background: s.plate || 'rgba(20,20,24,0.82)', borderRadius: 26, padding: '28px 36px', display: 'flex', gap: 26,
            alignItems: 'center', opacity: Math.min(1, k * 1.4), transform: `translateX(${(1 - k) * 160}px)`}}>
            <div style={{...textStyle({...s, plate: true}, 64), color: s.accent, minWidth: 54}}>{i + 1}</div>
            <div style={textStyle({...s, plate: true}, 58)}>{t}</div>
          </div>);
      })}
    </div>);
}

const KINDS = {words: Words, marker: Marker, counter: Counter, chart: Chart, cards: Cards};

function Graphic({type, params, style, position, layer}) {
  const f = useCurrentFrame(); const {fps, durationInFrames} = useVideoConfig();
  if (is3D(type)) return <AbsoluteFill style={{backgroundColor: 'transparent'}}><Scene3D type={type} params={params} style={style} position={position} layer={layer}/></AbsoluteFill>;
  const Kind = KINDS[type];
  if (!Kind) throw new Error(`Unknown graphic type: ${type}`);
  const top = Y[position] ?? Y.center;
  return (
    <AbsoluteFill style={{backgroundColor: 'transparent'}}>
      <div style={{position: 'absolute', top, left: 0, width: W, display: 'flex', justifyContent: 'center', opacity: fadeOut(f, durationInFrames, fps)}}>
        <Kind p={params} s={style}/>
      </div>
    </AbsoluteFill>);
}

const Root = () => (
  <Composition id="Graphic" component={Graphic} width={W} height={H} fps={30} durationInFrames={60}
    defaultProps={{type: 'words', params: {text: 'Приклад'}, style: {font: 'Montserrat', weight: 800, text_color: '#FFFFFF', accent: '#FFC83D', plate: null}, position: 'center', seconds: 2, fps: 30}}
    calculateMetadata={({props}) => ({fps: props.fps, durationInFrames: Math.max(1, Math.round(props.seconds * props.fps))})}/>
);
registerRoot(Root);
