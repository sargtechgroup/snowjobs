const { app, BrowserWindow, Menu, shell, dialog, ipcMain } = require("electron");
const path = require("path");
const fs = require("fs");

const DEFAULT_URL = "https://groundworkr.com/staff";
const CONFIG_FILE = path.join(app.getPath("userData"), "groundworkr-admin-config.json");

function readConfig() {
  try {
    return JSON.parse(fs.readFileSync(CONFIG_FILE, "utf8"));
  } catch {
    return { serverUrl: DEFAULT_URL };
  }
}

function saveConfig(cfg) {
  try {
    fs.writeFileSync(CONFIG_FILE, JSON.stringify(cfg, null, 2), "utf8");
  } catch {}
}

let mainWindow = null;

function createWindow() {
  const cfg = readConfig();
  const serverUrl = process.env.GROUNDWORKR_ADMIN_URL || cfg.serverUrl || DEFAULT_URL;

  const iconCandidate = path.join(__dirname, "..", "frontend", "assets", "images", "icon.png");
  // Use a standard Chrome User-Agent so Google Sign-In works cleanly inside the Staff Portal
  const cleanUA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
  mainWindow = new BrowserWindow({
    title: "GroundWorkr Staff — Operations Console",
    width: 1380,
    height: 880,
    minWidth: 960,
    minHeight: 640,
    backgroundColor: "#F7F7F5",
    icon: fs.existsSync(iconCandidate) ? iconCandidate : undefined,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  mainWindow.webContents.setUserAgent(cleanUA);

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: "deny" };
  });

  mainWindow.webContents.on("did-fail-load", (_e, code, desc) => {
    if (code === -3) return; // aborted navigation
    const html = `<!doctype html><html><body style="font-family:Segoe UI,sans-serif;background:#F7F7F5;color:#111;display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
      <div style="background:#fff;padding:32px;border-radius:14px;border:1px solid #ddd;max-width:420px;text-align:center">
        <h2 style="color:#2F5233;margin-top:0">Cannot reach GroundWorkr Server</h2>
        <p style="color:#555;font-size:14px">${desc} (${code})</p>
        <p style="color:#777;font-size:12px">${serverUrl}</p>
        <button onclick="location.href='${serverUrl}'" style="background:#2F5233;color:#fff;border:none;padding:10px 20px;border-radius:8px;font-weight:700;cursor:pointer">Retry Connection</button>
      </div></body></html>`;
    mainWindow.loadURL("data:text/html;charset=utf-8," + encodeURIComponent(html));
  });

  mainWindow.loadURL(serverUrl, { userAgent: cleanUA });

  const menu = Menu.buildFromTemplate([
    {
      label: "GroundWorkr Admin",
      submenu: [
        { label: "Reload Console", accelerator: "CmdOrCtrl+R", click: () => mainWindow.reload() },
        {
          label: "Sign Out",
          click: async () => {
            await mainWindow.webContents.executeJavaScript('localStorage.removeItem("gw_staff_token"); localStorage.removeItem("gw_vault_token"); localStorage.removeItem("yh_admin_token"); location.reload();');
          },
        },
        { type: "separator" },
        {
          label: "Reset to Live Azure Server",
          click: () => {
            saveConfig({ serverUrl: DEFAULT_URL });
            mainWindow.loadURL(DEFAULT_URL);
          },
        },
        {
          label: "Open in Web Browser",
          click: () => shell.openExternal(serverUrl),
        },
        { type: "separator" },
        { role: "quit", label: "Exit GroundWorkr Admin" },
      ],
    },
    {
      label: "Edit",
      submenu: [
        { role: "undo" },
        { role: "redo" },
        { type: "separator" },
        { role: "cut" },
        { role: "copy" },
        { role: "paste" },
        { role: "selectAll" },
      ],
    },
    {
      label: "View",
      submenu: [
        { role: "resetZoom" },
        { role: "zoomIn" },
        { role: "zoomOut" },
        { type: "separator" },
        { role: "togglefullscreen" },
      ],
    },
    {
      label: "Help",
      submenu: [
        {
          label: "About GroundWorkr Admin",
          click: () => {
            dialog.showMessageBox(mainWindow, {
              type: "info",
              title: "GroundWorkr Admin",
              message: "GroundWorkr Operations & Admin Desktop App",
              detail: `Connected server:\n${serverUrl}\n\nOperated by SargTech Group`,
            });
          },
        },
      ],
    },
  ]);
  Menu.setApplicationMenu(menu);
}

ipcMain.handle("open-external", (_event, url) => {
  if (
    typeof url === "string" &&
    (url.startsWith("https://groundworkr.com/") ||
      url.startsWith("https://www.groundworkr.com/") ||
      url.startsWith("http://localhost:"))
  ) {
    return shell.openExternal(url);
  }
  return false;
});

app.whenReady().then(() => {
  createWindow();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});
