export type Theme = "light" | "dark";
export const THEME_KEY = "pv.theme";

/** Runs before first paint to avoid a flash of the wrong theme. */
export const THEME_INIT_SCRIPT = [
  "(function(){try{",
  "var t=localStorage.getItem('" + THEME_KEY + "');",
  "if(t!=='light'&&t!=='dark'){t=matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light'}",
  "document.documentElement.dataset.theme=t;",
  "}catch(e){document.documentElement.dataset.theme='light'}})();",
].join("");

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    // Storage unavailable: theme still applies for this page view.
  }
}
