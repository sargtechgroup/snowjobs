const { contextBridge } = require("electron");

contextBridge.exposeInMainWorld("groundworkrDesktop", {
  platform: process.platform,
  isDesktopApp: true,
});
