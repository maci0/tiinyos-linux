"use strict";

const {ipcRenderer} = require("electron");

if (process.isMainFrame && location.protocol === "tiiny-app:" && location.hostname === "desktop") {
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
