/** Longest stretch of start-up work in one task, milliseconds. */
const BUDGET = 12;

/** Resolves at once while the current task has time left, otherwise in a new task. */
export type Pause = () => Promise<void>;

export function nextTask(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

export function pacer(): Pause {
  let began = performance.now();
  return async () => {
    if (performance.now() - began < BUDGET) return;
    await nextTask();
    began = performance.now();
  };
}

/** Runs sliced work to its end without a break. */
export function finish(work: Iterator<void>): void {
  let step = work.next();
  while (step.done !== true) step = work.next();
}
