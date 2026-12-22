import { createContext, useContext, useEffect, useRef } from "react";

// The window a component is drawn in. All scripts run in the pet's page, also
// for the console in its own window. Whatever listens for keys, clicks or
// messages, or asks what has the focus, has to use this one.
export const Host = createContext<Window>(window);
export const useHost = () => useContext(Host);

export const realm = (el: Element) => (el.ownerDocument.defaultView ?? window) as Window & typeof globalThis;

// Escape as the last resort of a page. Dialogs and menus have had their turn.
export function useEscape(run?: () => void) {
  const host = useHost();
  const latest = useRef(run);
  latest.current = run;
  const active = !!run;
  useEffect(() => {
    if (!active) return;
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented && !e.isComposing) latest.current?.();
    };
    host.addEventListener("keydown", key);
    return () => host.removeEventListener("keydown", key);
  }, [host, active]);
}
