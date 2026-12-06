"use strict";

// GIO reads XDG settings during Electron startup, before the app is ready.
const {app} = require("electron");
app.disableHardwareAcceleration();
app.whenReady().then(async () => {
  const {name, path, icon} = await app.getApplicationInfoForProtocol("http://example.invalid/");
  const image = icon.isEmpty() ? "" : icon.resize({width:24,height:24}).toDataURL();
  process.stdout.write(JSON.stringify({name,path,image}), () => app.exit(0));
}).catch(() => app.exit(1));
