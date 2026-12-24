// Bind each authenticated model socket to the Meeting window and selected device.
const {ipcMain} = require("electron");
const {createHash} = require("node:crypto");
const permits = new Map();
let target, digest;
// The app keeps its key in the renderer, so saved state identifies it by digest.
exports.digest = credential => createHash("sha256").update(credential).digest("hex");
exports.bind = (id, keyDigest) => {
  const next = typeof id === "string" && /^[a-zA-Z0-9_.-]{1,128}$/.test(id) ? id : undefined;
  if (next === target && keyDigest === digest) return;
  permits.clear();
  target = next;
  digest = keyDigest;
};
exports.register = (documentUrl, mainWindow) => {
  function reserve(event, url, credential) {
    const frame = event.senderFrame;
    if (!target || !digest || typeof credential !== "string" || exports.digest(credential) !== digest || !frame || mainWindow()?.webContents !== event.sender ||
        event.sender.mainFrame !== frame || frame.url.split(/[?#]/, 1)[0] !== documentUrl ||
        typeof url !== "string" || url.length > 8192) return false;
    let endpoint;
    try { endpoint = new URL(url); } catch { return false; }
    if (endpoint.origin !== "ws://127.0.0.1:60000" || endpoint.username || endpoint.password ||
        !["/api/v1/models/running/ws", "/v1/asr/listen", "/v1/asr/recognize/ws"].includes(endpoint.pathname)) return false;
    permits.set(endpoint.pathname, {url:endpoint.href,frame,until:performance.now()+5000});
    return true;
  }
  ipcMain.on("tiiny-meeting:model-socket", (event, url, credential) => {
    event.returnValue = reserve(event, url, credential);
  });
};
exports.admit = (details, origin) => {
  if (!["null","file://"].includes(details.requestHeaders[origin]) || details.resourceType !== "webSocket") return;
  const path = new URL(details.url).pathname;
  const permit = permits.get(path);
  if (!permit || permit.url !== details.url || permit.frame !== details.frame ||
      details.webContents?.mainFrame !== permit.frame || performance.now() > permit.until) return;
  permits.delete(path);
  delete details.requestHeaders[origin];
  details.requestHeaders["X-Device-Id"] = target;
};
