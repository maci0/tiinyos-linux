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
  const openPlugins = () => ipcRenderer.send("tiiny-linux:plugins");
  window.addEventListener("keydown", event => {
    if (event.ctrlKey && event.shiftKey && event.code === "KeyP" && !event.repeat) {
      event.preventDefault();
      openPlugins();
    }
  });
  window.addEventListener("DOMContentLoaded", () => {
    const button = document.createElement("button");
    button.textContent = "Plugin Store";
    button.style.cssText = "position:fixed;bottom:14px;right:18px;z-index:1000;border:1px solid #8885;border-radius:18px;padding:7px 14px;background:Canvas;color:CanvasText;cursor:pointer;font:500 13px system-ui";
    button.onclick = openPlugins;
    document.body.append(button);
  });
}
