import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { followSuiteTheme } from "@amy-workspaice/suite/theme";
import { takeIdentityFromUrl, takeKeyFromUrl } from "./api";
import "./brand/fonts/fonts.css";
import "./brand/tokens.css";
import "@amy-workspaice/suite/links.css";
import "./styles.css";
import "@amy-workspaice/suite/wouldappear.css";

takeKeyFromUrl();

followSuiteTheme("docs");

void takeIdentityFromUrl().then((signInError) =>
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App signInError={signInError} />
    </StrictMode>,
  ),
);
