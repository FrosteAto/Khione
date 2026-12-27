// Khione Mocha with its own mauve, unless somebody has chosen a theme already. Feishin fills in
// every setting that isn't there. Without a version number it doesn't take these few for ones
// from an older Feishin, which it would try to convert.
(() => {
  const saved = JSON.parse(localStorage.getItem("store_settings") ?? '{"state":{}}');
  const general = saved.state.general ?? {};
  if ((general.theme ?? "defaultDark") !== "defaultDark") return `left on ${general.theme}`;
  saved.state.general = { ...general, theme: "khione-mocha", useThemeAccentColor: true, useThemePrimaryShade: true };
  localStorage.setItem("store_settings", JSON.stringify(saved));
  return "Khione Mocha is on";
})();
