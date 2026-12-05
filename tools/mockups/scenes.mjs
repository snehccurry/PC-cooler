// PC Cooler mockup scenes (1600x1000 CSS px, rendered at 2x by generate.mjs).
//
// Screens are docs/screenshots/<name>.png, referenced by name without ".png". Every scene
// becomes docs/mockups/<NN>-<id>.webp, numbered in the order below.
import { place } from './frames.mjs';
import { backdrop, copy } from './layout.mjs';

export const APP = {
  name: 'PC Cooler',
  icon: 'pc_cooler/assets/icon.png',
  fonts: 'pc_cooler/assets/fonts',
  css: '.copy{--accent:#6fd0ff}',
};

const T = APP.name;

// Floating panels, cut out of their screenshots (fractions of the image, and its pixel size).
const TRAY = { src: 'tray-menu-dark', clip: [0.0785, 0.0648, 0.9215, 0.9352], size: [764, 926], radius: 1.2, ring: true };
const toast = (col, row) => ({
  src: 'toast-dark',
  clip: col ? [0.5225, row ? 0.5625 : 0.1458, 0.9475, row ? 0.854 : 0.4375] : [0.0525, row ? 0.5625 : 0.1458, 0.4775, row ? 0.854 : 0.4375],
  size: [1600, 576], radius: 3.6, ring: false,
});
const ARCTIC = toast(0, 0);
const GLIDE = toast(1, 0);
const TURBO = toast(0, 1);
// The Insights screenshot is the whole page; show its top part.
const insights = (theme) => ({ src: `insights-${theme}`, clip: [0, 0, 1, 0.6], size: [2108, 3348], radius: 1.4, ring: theme === 'dark' });

// Window screenshots are 2560x1600; these cut out one part of the page.
const WIN = [2560, 1600];
const rangeCard = (theme) => ({ src: `mode-range-${theme}`, clip: [0.19, 0.265, 0.97, 0.64], size: WIN, radius: 1.2, ring: theme === 'dark' });
// The share and import sheets, cut out of their windows.
const SHARE_SHEET = { src: 'share-light', clip: [0.2657, 0.2467, 0.7339, 0.7533], size: WIN, radius: 2.2, ring: false };
const IMPORT_SHEET = { src: 'import-dark', clip: [0.2583, 0.1786, 0.7417, 0.8201], size: WIN, radius: 2.2, ring: true };
const GAME_HERO = { src: 'dashboard-game-dark', clip: [0.19, 0.11, 0.97, 0.435], size: WIN, radius: 1.2, ring: true };

const night = (glows) => backdrop({ base: 'linear-gradient(140deg,#050c18 0%,#0a1d36 55%,#081426 100%)', glows });

export const scenes = [
  {
    id: 'hero', w: 1600, h: 1000,
    html: night([[1220, 240, 760, '#5CC8FF', 0.34], [260, 930, 620, '#7c3aed', 0.3], [1540, 960, 420, '#38bdf8', 0.22]])
      + copy({ app: T, title: 'Cool and quiet when you don\'t need the power. <em>Full speed when you do.</em>', lead: 'Pick a mode, switch with a hotkey, and let Glide follow the load for you. For Windows 10 and 11.', align: 'left' })
      + place('laptop', { src: 'hero-dark', x: 1050, y: 480, width: 1020, shadow: 'deep' })
      + place('card', { ...TRAY, x: 1455, y: 790, width: 235, shadow: 'deep', z: 3 }),
  },
  {
    id: 'modes', w: 1600, h: 1000,
    html: night([[300, 220, 600, '#5CC8FF', 0.3], [1380, 860, 640, '#a78bfa', 0.3]])
      + copy({ title: 'A mode for every kind of work', lead: 'Arctic, Focus, Glide, Turbo and Auto, or make your own. Each one sets the CPU limit, boost and cooling, and shows a small toast when it takes over.' })
      + place('windows', { src: 'modes-dark', title: T, x: 700, y: 296, width: 1040, anchor: 'top', shadow: 'soft', z: 1 })
      + place('card', { ...ARCTIC, x: 1320, y: 860, width: 400, shadow: 'deep', z: 2 }),
  },
  {
    id: 'glide', w: 1600, h: 1000,
    html: night([[1300, 240, 700, '#a78bfa', 0.38], [240, 900, 560, '#5CC8FF', 0.24]])
      + copy({ title: 'Glide: fast when you need it, <em>cool when you don\'t</em>', lead: 'Glide moves the CPU limit between 50% and 100% with the load: it rises quickly when work arrives and eases down slowly when it\'s done.' })
      + place('windows', { src: 'glide-detail-dark', title: T, x: 720, y: 296, width: 1040, anchor: 'top', shadow: 'soft', z: 1 })
      + place('card', { ...GLIDE, x: 1310, y: 800, width: 440, shadow: 'deep', z: 2 }),
  },
  {
    id: 'mode-editor-and-hotkeys', w: 1600, h: 1000,
    html: night([[1400, 220, 620, '#5CC8FF', 0.3], [220, 860, 600, '#22d3ee', 0.2], [840, 1040, 520, '#6366f1', 0.25]])
      + copy({ title: 'Make your own modes. <em>Switch with a hotkey.</em>', lead: 'Set the CPU limit range, battery cap, energy preference, boost and cooling for each mode, and give every action a global hotkey.' })
      + place('windows', { src: 'mode-editor-dark', title: T, x: 600, y: 300, width: 900, anchor: 'top', shadow: 'soft', z: 1 })
      + place('windows', { src: 'hotkeys-dark', title: T, x: 1020, y: 410, width: 900, anchor: 'top', shadow: 'deep', z: 2 }),
  },
  {
    id: 'app-rules', w: 1600, h: 1000,
    html: night([[260, 260, 560, '#fb923c', 0.2], [1420, 860, 680, '#5CC8FF', 0.28]])
      + copy({ title: 'App rules <em>switch modes for you</em>', lead: 'Use Turbo while a game runs, or only while it\'s in front. When the program closes, your own mode comes back.' })
      + place('windows', { src: 'rules-dark', title: T, x: 700, y: 296, width: 1040, anchor: 'top', shadow: 'soft', z: 1 })
      + place('card', { ...TURBO, x: 1300, y: 790, width: 440, shadow: 'deep', z: 2 }),
  },
  {
    id: 'insights', w: 1600, h: 1000,
    html: night([[300, 860, 600, '#38bdf8', 0.26], [1380, 260, 620, '#a78bfa', 0.3]])
      + copy({ title: 'See what it did, <em>in light or dark</em>', lead: 'Cool time, average CPU limit and temperature, time in each mode and every switch, for 24 hours, 7 or 30 days. Stored only on your PC.' })
      + place('card', { ...insights('light'), x: 560, y: 300, width: 640, anchor: 'top', rotate: -2.5, shadow: 'soft', z: 1 })
      + place('card', { ...insights('dark'), x: 1040, y: 330, width: 640, anchor: 'top', rotate: 2.5, shadow: 'deep', z: 2 }),
  },
  {
    id: 'cpu-range', w: 1600, h: 1000,
    html: night([[1300, 260, 680, '#fb923c', 0.26], [260, 900, 600, '#5CC8FF', 0.26]])
      + copy({ title: 'Set the minimum and maximum <em>for every mode</em>', lead: 'Drag the two handles to pick the CPU range Windows may use. The minimum can never pass the maximum, and Reset brings the default back.' })
      + place('card', { ...rangeCard('dark'), x: 560, y: 285, width: 780, anchor: 'top', rotate: -2, shadow: 'deep', z: 1 })
      + place('card', { ...rangeCard('light'), x: 1040, y: 610, width: 780, anchor: 'top', rotate: 2, shadow: 'soft', z: 2 }),
  },
  {
    id: 'automatic-game-mode', w: 1600, h: 1000,
    html: night([[300, 240, 620, '#fb923c', 0.24], [1400, 880, 660, '#5CC8FF', 0.28]])
      + copy({ title: 'Start a game. <em>Turbo takes over by itself.</em>', lead: 'Automatic game mode spots games from Steam, Epic, GOG, Xbox, Riot, Battle.net and EA, and full-screen games. Your own mode returns when the game closes.' })
      + place('windows', { src: 'automatic-dark', title: T, x: 660, y: 296, width: 1000, anchor: 'top', shadow: 'soft', z: 1 })
      + place('card', { ...GAME_HERO, x: 1180, y: 800, width: 700, shadow: 'deep', z: 2 }),
  },
  {
    id: 'share-plans', w: 1600, h: 1000,
    html: night([[1360, 240, 640, '#a78bfa', 0.3], [240, 900, 600, '#22d3ee', 0.22]])
      + copy({ title: 'Share your plans <em>with a code</em>', lead: 'Copy a short PCC1 code or save a .pccplan file. Whoever imports it sees every change first, then adds the modes or overwrites their own.' })
      + place('card', { ...SHARE_SHEET, x: 455, y: 330, width: 620, anchor: 'top', rotate: -2, shadow: 'soft', z: 1 })
      + place('card', { ...IMPORT_SHEET, x: 1150, y: 270, width: 620, anchor: 'top', rotate: 1.5, shadow: 'deep', z: 2 }),
  },
];
