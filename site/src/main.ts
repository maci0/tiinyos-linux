import { agents } from "./page/agents.ts";
import { copyButtons } from "./page/copy.ts";
import { routes } from "./page/routes.ts";
import { terminal } from "./page/terminal.ts";
import { world } from "./page/world.ts";

world(terminal());
copyButtons();
routes();
agents();
