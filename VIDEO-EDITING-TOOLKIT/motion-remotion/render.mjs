// Render AI LAB animated graphics to transparent ProRes 4444 clips.
// Usage: node render.mjs <job.json>   job = {"items": [{"props": {...}, "out": "/abs/path.mov"}]}
// Called by VIDEO-EDITING-TOOLKIT/scripts/motion_graphics.py, which validates every item first.
import {bundle} from '@remotion/bundler';
import {renderMedia, selectComposition} from '@remotion/renderer';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));

function findBrowser() {
  // A browser already on the machine (the cloud sandbox ships one); otherwise Remotion downloads its own.
  if (process.env.AI_LAB_REMOTION_BROWSER) return process.env.AI_LAB_REMOTION_BROWSER;
  const root = '/opt/pw-browsers';
  if (!fs.existsSync(root)) return null;
  for (const dir of fs.readdirSync(root).filter((d) => d.startsWith('chromium_headless_shell-')).sort().reverse()) {
    for (const sub of fs.readdirSync(path.join(root, dir))) {
      const exe = path.join(root, dir, sub, 'chrome-headless-shell');
      if (fs.existsSync(exe)) return exe;
    }
  }
  return null;
}

const job = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const browserExecutable = findBrowser();
const serveUrl = await bundle({entryPoint: path.join(here, 'src', 'index.jsx')});
for (const item of job.items) {
  const composition = await selectComposition({serveUrl, id: 'Graphic', inputProps: item.props, browserExecutable});
  await renderMedia({
    composition, serveUrl, inputProps: item.props, browserExecutable, outputLocation: item.out,
    codec: 'prores', proResProfile: '4444', imageFormat: 'png', pixelFormat: 'yuva444p10le',
    chromiumOptions: {gl: 'swangle'}, logLevel: 'error',
  });
  console.log(`rendered ${item.out}`);
}
