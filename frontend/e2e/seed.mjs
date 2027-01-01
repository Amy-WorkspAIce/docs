import { apiClient, waitHealthy } from "@amy-workspaice/suite/testing";

const url = process.env.AMY_URL ?? "http://127.0.0.1:8500";
const call = apiClient(url);
await waitHealthy(url);

await call("POST", "/api/spaces", { key: "WEB", name: "Website relaunch", description: "Plans and notes for the relaunch." });
const overview = await call("POST", "/api/documents", {
  title: "Launch plan",
  space: "WEB",
  markdown: "# Launch plan\n\nThe new website goes live in March after a short beta with ten customers who signed up last autumn.\n\n## Steps\n\n- Move DNS\n- Turn on analytics\n\n| Step | Who |\n| --- | --- |\n| Deploy | Sam |",
});
await call("POST", "/api/documents", { title: "Beta feedback", space: "WEB", parent: overview.id, markdown: "Customers liked the faster checkout." });
await call("POST", "/api/documents", { title: "Press release", space: "WEB", markdown: "# Press release\n\nOur new website launches in March, after a short beta with ten customers." });
await call("POST", "/api/documents", { title: "Personal notes", markdown: "Plain text that goes on for a while to see how it wraps on a narrow screen." });
console.log(JSON.stringify({ doc: overview.id }));
