const { contextBridge } = require("electron");

contextBridge.exposeInMainWorld("yardheroDesktop", {
  platform: process.platform,
  isDesktopApp: true,
});
