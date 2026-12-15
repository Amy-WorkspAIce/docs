import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { followSuiteTheme } from "./suite/theme";
import { takeIdentityFromUrl, takeKeyFromUrl } from "./api";
// Brand foundation, vendored from github.com/Amy-WorkspAIce/brand: fonts, then tokens.
import "./brand/fonts/fonts.css";
import "./brand/tokens.css";
import "./styles.css";

takeKeyFromUrl();

// Follow the theme set in the hub (when this app was opened from one).
followSuiteTheme("docs");

// Signing in with a hub account (the Open button's one-time token) happens before the app
// starts, so it starts signed in.
void takeIdentityFromUrl().then((signInError) =>
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App signInError={signInError} />
    </StrictMode>,
  ),
);
