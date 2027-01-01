import { expect, test } from "@playwright/test";
import { screenTests, type Screen } from "@amy-workspaice/suite/testing";

const SCREENS: Screen[] = [
  { name: "documents", path: "/" },
  { name: "space", path: "/s/WEB" },
  { name: "shared", path: "/shared" },
  { name: "trash", path: "/trash" },
  { name: "settings", path: "/settings" },
];

screenTests(test, expect, SCREENS);
