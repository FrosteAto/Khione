// Colours of frosteato.com, exactly. They're set on :host, the page's own element: its parts are in
// a shadow tree, where :root means nothing.
export const SHARED_TOKENS_CSS = `
:host {
  /* A short page fills the screen too, or Home Assistant's own background shows below it. */
  min-height: 100vh;
  --bg: #fefae0;
  --card-bg: #f5eed8;
  --ink: #283618;
  --muted: #606c38;
  --accent: #704d2c;
  --accent-soft: #d4a373;
  --khione-green: #8bb862;
  --khione-purple: #5d4799;
  --khione-blue: #40c4db;
  --khione-yellow: #c9a23d;
  --band-bg: #bfcb9a;
  --band-ink: #4d3014;
  /* For words: the brand colours above are too pale to read as text on
     these backgrounds. --on-accent is what's written on top of --accent. */
  --green-ink: #4c7230;
  --blue-ink: #1c6b7a;
  --yellow-ink: #7d5f16;
  --purple-ink: #5d4799;
  --on-accent: #fff;
  /* What the menu button takes up at the top, on a narrow screen. */
  --menu-room: 0px;
  color-scheme: light;
}
:host([data-theme="dark"]) {
  --bg: #0a1b15;
  --card-bg: #09221d;
  --ink: #fefae0;
  --muted: #d9c4a8;
  --accent: #ccd5ae;
  --accent-soft: #ccd5ae;
  --band-bg: #05130d;
  --band-ink: #ccd5ae;
  --green-ink: #a3cf7d;
  --blue-ink: #7fd4e3;
  --yellow-ink: #d9b86a;
  --purple-ink: #b6a3e8;
  --on-accent: #0a1b15;
  color-scheme: dark;
}
@media (prefers-color-scheme: dark) {
  :host(:not([data-theme="light"])) {
    --bg: #0a1b15;
    --card-bg: #09221d;
    --ink: #fefae0;
    --muted: #d9c4a8;
    --accent: #ccd5ae;
    --accent-soft: #ccd5ae;
    --band-bg: #05130d;
    --band-ink: #ccd5ae;
    --green-ink: #a3cf7d;
    --blue-ink: #7fd4e3;
    --yellow-ink: #d9b86a;
    --purple-ink: #b6a3e8;
    --on-accent: #0a1b15;
    color-scheme: dark;
  }
}
:host([data-narrow]) { --menu-room: 44px; }
* { box-sizing: border-box; }
`;
