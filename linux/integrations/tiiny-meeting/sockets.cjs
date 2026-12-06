// Bind each authenticated model socket to the Meeting window and selected device.
const {ipcMain} = require("electron");
const permits = new Map();
let target, key;
exports.bind = (id, credential) => {
  permits.clear();
  target = typeof id === "string" && /^[a-zA-Z0-9_.-]{1,128}$/.test(id) ? id : undefined;
  key = credential;
};
exports.register = (documentUrl, mainWindow) => {
  function reserve(event, url, credential) {
    const frame = event.senderFrame;
    if (!target || !key || key !== credential || !frame || mainWindow()?.webContents !== event.sender ||
        event.sender.mainFrame !== frame || frame.url.split(/[?#]/, 1)[0] !== documentUrl ||
        typeof url !== "string" || url.length > 8192) return false;
    let endpoint;
    try { endpoint = new URL(url); } catch { return false; }
    if (endpoint.origin !== "ws://127.0.0.1:60000" || endpoint.username || endpoint.password ||
        !["/services/model/api/v1/models/running/ws", "/services/model/v1/asr/listen"].includes(endpoint.pathname)) return false;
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
