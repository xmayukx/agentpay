import { useEffect } from "react";

/** Runs `load` now and again a while after it has finished, so two never overlap. */
export function usePoll(load: () => Promise<void>, wait = 4000) {
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let stopped = false;
    const run = async () => {
      await load();
      if (!stopped) timer = setTimeout(run, wait);
    };
    run();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [load, wait]);
}
