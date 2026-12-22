import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { language, t } from "../i18n";
import type { ColorMode } from "./useCompanion";
import { Host } from "./host";

const pending = new Set<Promise<void>>();
// A page that arrives later brings its own styles. They have to reach the
// console's window before the page is shown there.
export const stylesReady = () => Promise.all([...pending]).then(() => {});

function mirrorStyles(from: Document, to: Document) {
  const copy = (node: Node) => {
    const link = node instanceof HTMLLinkElement && node.rel === "stylesheet";
    if (!link && !(node instanceof HTMLStyleElement)) return;
    const twin = to.importNode(node, true);
    if (link) {
      (twin as HTMLLinkElement).href = (node as HTMLLinkElement).href;
      const loaded = new Promise<void>(done => { twin.addEventListener("load", () => done()); twin.addEventListener("error", () => done()); })
        .finally(() => pending.delete(loaded));
      pending.add(loaded);
    }
    to.head.append(twin);
  };
  from.head.childNodes.forEach(copy);
  const observer = new MutationObserver(changes => changes.forEach(change => change.addedNodes.forEach(copy)));
  observer.observe(from.head, { childList: true });
  return () => { observer.disconnect(); pending.clear(); };
}

// Draws the console into a window of its own. It stays part of this page: one
// connection, one set of settings, one character. Its content is mounted here
// all the time, so drafts survive closing the window.
export function ConsoleWindow({ open, theme, mode, onFail, children }: {
  open: boolean; theme: string; mode: ColorMode; onFail: () => void; children: (ready: boolean) => ReactNode;
}) {
  const [box] = useState(() => {
    const el = document.createElement("div");
    el.id = "root";
    return el;
  });
  const [host, setHost] = useState<Window>();
  const paper = useRef<HTMLDivElement>(null);
  const fail = useRef(onFail);
  fail.current = onFail;

  const last = useRef<Window | null>(null);

  useLayoutEffect(() => {
    if (!open) return;
    const native = window.petApi?.consoleWindow;
    let leave = () => {}, timer = 0, tries = 0;
    const enter = () => {
      let child: Window | null = null;
      try {
        // A window that is still closing would take this page down with it.
        if (native && (!last.current || last.current.closed)) child = window.open("about:blank", "jikimao-console");
        child?.document.body.append(box);
      } catch { child = null; }
      if (!child || !native) {
        if (native && ++tries < 12) timer = window.setTimeout(enter, 50);
        else { native?.close(); fail.current(); }
        return;
      }
      last.current = child;
      const stop = mirrorStyles(document, child.document);
      setHost(child);
      // Never show a window that is still white or unstyled.
      let live = true;
      const patience = new Promise<void>(done => window.setTimeout(done, 1500));
      void Promise.race([stylesReady(), patience]).then(() => {
        if (live) timer = window.setTimeout(() => native.show(paper.current ? canvasColor(paper.current) : undefined), 30);
      });
      leave = () => {
        live = false;
        stop();
        native.close();
        document.adoptNode(box);
        setHost(undefined);
      };
    };
    enter();
    return () => { window.clearTimeout(timer); leave(); };
  }, [open, box]);

  const locale = language();
  useEffect(() => {
    if (!host || host.closed) return;
    host.document.documentElement.lang = locale === "zh" ? "zh-CN" : locale;
    host.document.title = t("极其猫控制台");
  }, [host, locale]);

  return createPortal(<Host.Provider value={host ?? window}>
    <div className="pet-root console-root" ref={paper} data-theme={theme} data-mode={mode}>{children(!!host)}</div>
  </Host.Provider>, box);
}

// The native background shows for a moment while the window is being resized.
function canvasColor(el: HTMLElement) {
  const color = el.ownerDocument.defaultView?.getComputedStyle(el).getPropertyValue("--ui-canvas").trim() ?? "";
  const rgb = color.match(/^rgba?\((\d+), (\d+), (\d+)/);
  return rgb ? "#" + rgb.slice(1).map(n => Number(n).toString(16).padStart(2, "0")).join("") : /^#[0-9a-f]{6}$/i.test(color) ? color : undefined;
}
