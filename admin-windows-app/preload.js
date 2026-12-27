const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("groundworkrDesktop", {
  platform: process.platform,
  isDesktopApp: true,
  openExternal: (url) => ipcRenderer.invoke("open-external", url),
});
