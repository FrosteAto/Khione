// Opens an empty page, which nobody sees, with Feishin's own storage, and runs choose.js in it.
const { app, BrowserWindow, session } = require("electron");
const fs = require("fs");
const path = require("path");

app.setPath("userData", path.join(app.getPath("appData"), "feishin"));
app.whenReady().then(async () => {
  const page = new BrowserWindow({ show: false });
  await page.loadFile(path.join(__dirname, "empty.html"));
  console.log(await page.webContents.executeJavaScript(fs.readFileSync(path.join(__dirname, "choose.js"), "utf8")));
  session.defaultSession.flushStorageData();
  app.quit();
}).catch((problem) => {
  console.error(problem);
  app.exit(1);
});
