import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { followSuiteTheme } from "./suite/theme";
import { takeKeyFromUrl } from "./api";
// Brand foundation, vendored from github.com/Amy-WorkspAIce/brand: fonts, then tokens.
import "./brand/fonts/fonts.css";
import "./brand/tokens.css";
import "./styles.css";

takeKeyFromUrl();

// Follow the theme set in the hub (when this app was opened from one).
followSuiteTheme("docs");

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
