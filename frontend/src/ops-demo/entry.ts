const applications = {
  overview: async () => (await import("../ops-models/overview.ts")).mountOverview(),
  models: () => import("../ops-models/versions.ts"),
  training: () => import("../ops-training/main.ts"),
  datasets: () => import("../ops-datasets/main.ts"),
  monitoring: () => import("../ops-monitoring/service.ts"),
  releases: () => import("../ops-releases/main.ts"),
  logs: () => import("../ops-monitoring/logs.ts"),
};

type EntryPage = keyof typeof applications;

function entryPage(value: string | undefined): value is EntryPage {
  return value !== undefined && Object.hasOwn(applications, value);
}

async function start(): Promise<void> {
  const page = document.body.dataset.opsPage;
  if (!entryPage(page)) return;

  if (document.body.hasAttribute("data-shenban-demo")) {
    const { showSamples } = await import("./views.ts");
    showSamples(page);
  } else {
    await applications[page]();
  }
}

void start();
