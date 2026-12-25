#!/usr/bin/env node
/* Regression : le bouton "Copier les logs" ne doit jamais
   annoncer un succes en copiant du vide.
   Retour terrain du 2026-12-25 : case debug persistante,
   bouton visible, clic, puis collage vide dans un bloc-notes.
   En HTTP local, navigator.clipboard n'existe pas ; la copie
   doit donc etre synchrone, dans le geste du clic, avec la
   selection verifiee et le contenu impose par l'evenement
   copy. Ce test simule ces navigateurs sans navigateur reel :
   HTTP sans presse-papiers moderne, selection vide, refus. */
import fs from "node:fs";
import assert from "node:assert";

const html = fs.readFileSync(
  "roles/app/files/portal/index.html", "utf8");
const start = html.indexOf("let debugLogsArea");
const end = html.indexOf("btnDebugLogs.addEventListener");
assert(start >= 0 && end > start, "bloc copie logs introuvable");
const code = html.slice(start, end);

function makeWorld(scenario) {
  const world = {
    appended: [], copyListeners: [], execCalls: 0,
    clipboardWrites: [], copiedData: null, logLines: [],
  };
  class FakeTextarea {
    constructor() {
      this.value = ""; this.readOnly = false; this.style = {};
      this.selectionStart = 0; this.selectionEnd = 0;
      this.removed = false;
    }
    focus() {}
    select() {
      if (scenario.selectWorks) {
        this.selectionStart = 0;
        this.selectionEnd = this.value.length;
      }
    }
    setSelectionRange(a, b) {
      if (scenario.selectWorks) {
        this.selectionStart = a; this.selectionEnd = b;
      }
    }
    remove() { this.removed = true; }
  }
  const document = {
    createElement: () => new FakeTextarea(),
    body: { appendChild: (el) => world.appended.push(el) },
    addEventListener: (kind, fn) => {
      if (kind === "copy") world.copyListeners.push(fn);
    },
    removeEventListener: (kind, fn) => {
      world.copyListeners =
        world.copyListeners.filter(f => f !== fn);
    },
    execCommand: (cmd) => {
      world.execCalls++;
      assert.equal(cmd, "copy");
      // Le navigateur copie nativement la selection, ici vide
      // ou partielle : seul l'evenement copy peut imposer le
      // contenu exact, comme dans un vrai navigateur.
      const event = {
        clipboardData: {
          setData: (type, data) => {
            assert.equal(type, "text/plain");
            world.copiedData = data;
          },
        },
        preventDefault: () => { world.prevented = true; },
      };
      for (const fn of [...world.copyListeners]) fn(event);
      return scenario.execResult;
    },
  };
  const navigator = {};
  if (scenario.clipboard) {
    navigator.clipboard = {
      writeText: async (text) => {
        world.clipboardWrites.push(text);
        if (scenario.clipboardRejects)
          throw new Error("refuse");
      },
    };
  }
  const btnDebugLogs = { textContent: "Copier les logs" };
  const window = {
    __dvLogs: ["0.1s info page http://carte/ 400x800"],
    __dvLog: (kind, msg) => world.logLines.push(kind + " " + msg),
  };
  const factory = new Function(
    "document", "navigator", "window", "location",
    "castState", "btnDebugLogs", "setTimeout",
    code + "\nreturn { copyTextSync, copyDebugLogs };");
  world.api = factory(
    document, navigator, window, { protocol: "http:" },
    { mode: "client" }, btnDebugLogs, () => {});
  world.btn = btnDebugLogs;
  return world;
}

// 1. HTTP local : pas de navigator.clipboard, copie synchrone,
//    contenu exact impose malgre une selection native vide.
{
  const w = makeWorld({ selectWorks: true, execResult: true });
  await w.api.copyDebugLogs();
  assert(w.copiedData && w.copiedData.includes("logs client"),
    "contenu copie absent ou vide");
  assert(w.copiedData.includes("mode: client protocole: http:"));
  assert(w.copiedData.includes("0.1s info page"));
  assert.equal(w.btn.textContent, "Logs copiés");
  assert.equal(w.appended.filter(el => !el.removed).length, 0,
    "aucune zone manuelle ne doit rester");
  assert(w.logLines.some(l => l.includes("copie logs: selection")));
}

// 2. Selection vide : ne jamais copier, basculer sur
//    navigator.clipboard quand il existe (HTTPS accepte).
{
  const w = makeWorld({ selectWorks: false, execResult: true,
                        clipboard: true });
  await w.api.copyDebugLogs();
  assert.equal(w.execCalls, 0,
    "execCommand appele avec une selection vide");
  assert.equal(w.clipboardWrites.length, 1);
  assert(w.clipboardWrites[0].includes("logs client"));
  assert.equal(w.btn.textContent, "Logs copiés");
}

// 3. Tout refuse : rien n'est annonce copie, le texte reste
//    selectionne a l'ecran pour copie manuelle, et un second
//    clic remplace la zone au lieu de les empiler.
{
  const w = makeWorld({ selectWorks: true, execResult: false,
                        clipboard: true, clipboardRejects: true });
  await w.api.copyDebugLogs();
  assert.equal(w.btn.textContent,
    "Copie impossible : sélectionnez");
  const visible = w.appended.filter(el => !el.removed);
  assert.equal(visible.length, 1);
  assert(visible[0].value.includes("logs client"));
  assert(visible[0].style.cssText.includes("inset:10%"));
  await w.api.copyDebugLogs();
  assert.equal(w.appended.filter(el => !el.removed).length, 1,
    "les zones manuelles s'empilent");
  assert(w.logLines.some(l => l.includes("copie logs: refusee")));
}

console.log("copie logs presse-papiers : OK");
