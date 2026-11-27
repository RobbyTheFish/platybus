import { useCallback, useEffect, useRef, useState } from "react";

/** Copy text to the clipboard; `copied` is true for a moment afterwards. */
export function useCopy(): { copied: boolean; copy: (text: string) => void } {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  const copy = useCallback((text: string) => {
    const done = () => {
      setCopied(true);
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1500);
    };
    try {
      void navigator.clipboard?.writeText(text).then(done, () => undefined);
    } catch {
      // clipboard unavailable (insecure context): the text stays selectable on the page
    }
  }, []);
  return { copied, copy };
}
