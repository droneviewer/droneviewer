#!/usr/bin/env node
/* Regression : debug navigateur envoye automatiquement.
   Le spectateur ne copie plus rien ; le portail montre seulement
   "Debug en cours". Les evenements video/demo doivent etre assez
   riches pour diagnostiquer, filtres par verbosite, sans secret. */
import fs from "node:fs";
import assert from "node:assert";

const html = fs.readFileSync(
  "roles/app/files/portal/index.html", "utf8");

// Instantane et selection de lot : fonctions pures extraites.
const helpersStart = html.indexOf("/* DEBUG-HELPERS-START */");
const helpersEnd = html.indexOf("/* DEBUG-HELPERS-END */");
assert(helpersStart >= 0 && helpersEnd > helpersStart);
const helpers = new Function(
  html.slice(helpersStart, helpersEnd) +
  "\nreturn { boardStateLabel, rtcStatsLabel, " +
  "formatDebugSnapshot, selectDebugBatch };")();

const board = {
  mode: "client", stream_active: false, demo_active: true,
  video_engine: "go2rtc"
};
assert(helpers.boardStateLabel(board).includes("source=démo"));
const snapshot = helpers.formatDebugSnapshot({
  board, live: true, videoWidth: 1920, videoHeight: 1080,
  readyState: 4, paused: false, currentTime: 12.34,
  waitWidth: 1920, waitHeight: 1080, waitPaused: true,
  peerState: "connected", iceState: "connected",
  signalingState: "stable", sbs: false, fullscreen: false,
  visible: true, secureContext: true,
  rtc: { codec: "video/H264", w: 1920, h: 1080, fps: 30,
         kbps: 2500, lost: 2, jitter_ms: 4, rtt_ms: 12,
         decoded: 300, dropped: 1, freezes: 0 }
});
for (const needle of ["source=démo", "démo=oui",
    "affichage=direct", "vidéo=1920x1080", "ready=4",
    "webrtc=connected", "codec=video/H264", "débit=2500kbit/s"]) {
  assert(snapshot.includes(needle), needle + " absent: " + snapshot);
}
const queue = [
  { seq: 1, level: 1 }, { seq: 2, level: 3 },
  { seq: 3, level: 2 }, { seq: 4, level: 1 }
];
assert.deepEqual(
  helpers.selectDebugBatch(queue, 2, 50).map((e) => e.seq),
  [1, 3, 4]);
assert.deepEqual(
  helpers.selectDebugBatch(queue, 1, 1).map((e) => e.seq), [1]);

// File d'en-tete : nettoyage et niveaux, sans vrai navigateur.
const headStart = html.indexOf("window.__dvDebugQueue = [];");
const headEnd = html.indexOf("</script>", headStart);
assert(headStart >= 0 && headEnd > headStart);
const fakeWindow = {
  isSecureContext: true,
  addEventListener: () => {}
};
const fakeDocument = { visibilityState: "visible" };
const fakeNavigator = {
  userAgent: "Mozilla/5.0 (Linux; Android 10) Chrome/159 Mobile",
  onLine: true
};
const fakeConsole = { error: () => {}, warn: () => {} };
new Function(
  "window", "document", "navigator", "location",
  "innerWidth", "innerHeight", "console",
  html.slice(headStart, headEnd))(
  fakeWindow, fakeDocument, fakeNavigator,
  { protocol: "https:", pathname: "/" }, 411, 729, fakeConsole);
assert(fakeWindow.__dvDebugQueue.length >= 2);
assert(fakeWindow.__dvDebugQueue[0].message.includes("page protocole=https:"));
assert(fakeWindow.__dvDebugQueue[0].message.includes("navigateur=Chrome"));
fakeWindow.__dvDebugEvent(
  1, "error",
  "https://192.168.1.23/admin?token=secret aa:bb:cc:dd:ee:ff");
const cleaned = fakeWindow.__dvDebugQueue.at(-1).message;
assert(!cleaned.includes("192.168.1.23"), cleaned);
assert(!cleaned.includes("token=secret"), cleaned);
assert(!cleaned.includes("aa:bb:cc:dd:ee:ff"), cleaned);
assert(cleaned.includes("https://[hôte]/admin"), cleaned);

// Copie du lien TV conservee : synchrone, jamais de vide annonce.
const copyStart = html.indexOf("function copyTextSync(text) {");
const copyEnd = html.indexOf("/* ---------- Debug :", copyStart);
assert(copyStart >= 0 && copyEnd > copyStart);
let copiedData = null;
class FakeTextarea {
  constructor() {
    this.value = ""; this.style = {};
    this.selectionStart = 0; this.selectionEnd = 0;
  }
  focus() {}
  select() {
    this.selectionStart = 0;
    this.selectionEnd = this.value.length;
  }
  setSelectionRange(a, b) {
    this.selectionStart = a; this.selectionEnd = b;
  }
  remove() {}
}
const listeners = [];
const fakeDoc = {
  createElement: () => new FakeTextarea(),
  body: { appendChild: () => {} },
  addEventListener: (kind, fn) => {
    if (kind === "copy") listeners.push(fn);
  },
  removeEventListener: () => {},
  execCommand: () => {
    const event = {
      clipboardData: {
        setData: (_type, data) => { copiedData = data; }
      },
      preventDefault: () => {}
    };
    listeners.forEach((fn) => fn(event));
    return true;
  }
};
const copyTextSync = new Function(
  "document", html.slice(copyStart, copyEnd) +
  "\nreturn copyTextSync;")(fakeDoc);
assert.equal(copyTextSync("lien-tv"), true);
assert.equal(copiedData, "lien-tv");

// Instrumentation et transfert presents ; ancien bouton absent.
for (const needle of [
    'id="debugIndicator"', "Debug en cours",
    'fetch("/api/debug/state"', 'fetch("/api/debug/logs"',
    "navigator.sendBeacon", "applyDebugState",
    "logDebugSnapshot", "noteBoardState",
    "piste reçue", "connexion WebRTC", "vidéo \" + name",
    "image figée", "collectDebugStats", "rtcStatsLabel",
    "démo="]) {
  assert(html.includes(needle), needle + " absent");
}
for (const absent of [
    "btnDebugLogs", "copyDebugLogs", "Copier les logs",
    "debug_logs"]) {
  assert(!html.includes(absent), absent + " encore present");
}

console.log("transfert debug navigateur, indicateur seul : OK");
