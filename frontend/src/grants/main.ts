import { FamilyPage } from "./controller/page.ts";

const root = document.querySelector<HTMLElement>("#family-app");
const dialogs = document.querySelector<HTMLElement>("#family-dialogs");
if (!root || !dialogs) throw new Error("家庭与授权页面入口不完整");
new FamilyPage(root, dialogs);
