"use strict";

const {ipcRenderer} = require("electron");

if (process.isMainFrame && location.protocol === "tiiny-app:" && location.hostname === "desktop") {
  let modelSources;
  ipcRenderer.on("tiiny-linux:model-sources", (_event, rows) => { modelSources = new Map(rows); });
  ipcRenderer.invoke("tiiny-linux:model-sources").then(rows => { modelSources ??= new Map(rows); }).catch(error => console.warn("Model Store sources:", error.message));
  require("electron").contextBridge.exposeInMainWorld("tiinyLinuxModelSource", id => modelSources?.get(id));
  const downloadFailures = new Map();
  ipcRenderer.on("tiiny-linux:download-failure", (_event, id, started, reason) => {
    if (!Number.isSafeInteger(started)) return;
    downloadFailures.delete(id);
    downloadFailures.set(id, {started, reason});
    if (downloadFailures.size > 64) downloadFailures.delete(downloadFailures.keys().next().value);
  });
  require("electron").contextBridge.exposeInMainWorld("tiinyLinuxDownloadFailure", (id, started) => {
    const failure = downloadFailures.get(id);
    return failure && failure.started === started ? failure.reason : undefined;
  });
  ipcRenderer.on("tiiny-linux:catalog-changed", () => {
    window.dispatchEvent(new Event("tiiny-linux:catalog-changed"));
  });
  let inventoryRead;
  require("electron").contextBridge.exposeInMainWorld("tiinyLinuxInventory", () => {
    if (inventoryRead) return inventoryRead;
    const read = ipcRenderer.invoke("tiiny-linux:inventory").finally(() => {
      if (inventoryRead === read) inventoryRead = undefined;
    });
    inventoryRead = read;
    return read;
  });
  const selector = ".agent-store-detail button[data-linux-agent]";
  ipcRenderer.on("tiiny-linux:inventory-changed", () => {
    inventoryRead = undefined;
    window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
  });
  require("electron").contextBridge.exposeInMainWorld("tiinyLinuxDownloads", () => ipcRenderer.invoke("tiiny-linux:downloads"));
  require("electron").contextBridge.exposeInMainWorld("tiinyLinuxDownloadRead", (name, id) => ipcRenderer.send("tiiny-linux:download-read", name, id));
  ipcRenderer.on("tiiny-linux:downloads", (_event, snapshot) => {
    window.dispatchEvent(new CustomEvent("tiiny-linux-downloads", {detail:snapshot}));
  });
  document.addEventListener("click", event => {
    if (!event.isTrusted) return;
    if (event.target.closest?.("[data-linux-plugins]")) {
      ipcRenderer.send("tiiny-linux:plugins");
      return;
    }
    const control = event.target.closest?.(":is(.agent-store-detail,.recent-downloads-panel) [data-linux-download-id] button");
    if (control && !control.disabled) {
      const {linuxAgent, linuxDownloadId, linuxControl} = control.closest("[data-linux-download-id]").dataset;
      ipcRenderer.send("tiiny-linux:agents-launch", linuxControl || "cancel", linuxAgent, linuxDownloadId);
      return;
    }
    const button = event.target.closest?.(selector);
    if (button && !button.disabled && button.dataset.action) {
      ipcRenderer.send("tiiny-linux:agents-launch", button.dataset.action, button.dataset.linuxAgent, button.dataset.downloadId);
    }
  });
}

if (process.isMainFrame && location.protocol === "tiiny-app:" && location.hostname === "desktop") {
  window.addEventListener("keydown", event => {
    if (event.isTrusted && event.ctrlKey && event.shiftKey && event.code === "KeyP" && !event.repeat) {
      event.preventDefault();
      ipcRenderer.send("tiiny-linux:plugins");
    }
  });
  // The sidebar row marks the document. Without it, offer a button that steps aside
  // whenever it would lie over one of the app's own controls.
  window.addEventListener("DOMContentLoaded", () => {
    if (document.documentElement.dataset.linuxPluginEntry || !["/", "/index.html"].includes(location.pathname)) return;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Plugin Store";
    button.dataset.linuxPlugins = "";
    button.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:1000;height:32px;padding:0 14px;" +
      "border:1px solid var(--ui-border,#8885);border-radius:16px;background:var(--ui-surface,Canvas);color:var(--ui-text,CanvasText);" +
      "font:500 13px system-ui;visibility:hidden";
    document.body.append(button);
    const controls = "a,button,input,textarea,select,summary,[role=button],[role=menuitem],[role=option],[role=dialog],[contenteditable]";
    setInterval(() => {
      if (document.hidden) return;
      const own = button.getBoundingClientRect();
      const covers = [...document.querySelectorAll(controls)].some(control => {
        if (control === button || !control.checkVisibility({visibilityProperty:true})) return false;
        const {left, right, top, bottom} = control.getBoundingClientRect();
        return left < own.right && right > own.left && top < own.bottom && bottom > own.top;
      });
      button.style.visibility = covers ? "hidden" : "visible";
    }, 500);
  });
}
