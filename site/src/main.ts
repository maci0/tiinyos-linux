import { agents } from "./page/agents.ts";
import { copyButtons } from "./page/copy.ts";
import { film } from "./page/film.ts";
import { lightbox } from "./page/lightbox.ts";
import { routes } from "./page/routes.ts";
import { terminal } from "./page/terminal.ts";
import { world } from "./page/world.ts";

world(terminal());
copyButtons();
film();
routes();
agents();
lightbox();
