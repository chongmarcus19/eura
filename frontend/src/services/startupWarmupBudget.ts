export const STARTUP_WARMUP_BUDGET_MS = 1200;

export function waitWithinStartupBudget(
  warmup: Promise<void>,
  budgetMs = STARTUP_WARMUP_BUDGET_MS,
): Promise<void> {
  return new Promise((resolve) => {
    const timeout = setTimeout(resolve, budgetMs);
    const finish = () => {
      clearTimeout(timeout);
      resolve();
    };
    warmup.then(finish, finish);
  });
}
