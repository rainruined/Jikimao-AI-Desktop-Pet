import { useMemo, useSyncExternalStore } from "react";

type Send = (text: string) => void | boolean | Promise<boolean>;
type Snapshot = { value: string; error: boolean };

// The desktop input and the console can be mounted at the same time, even
// while one window is hidden. They share the pending send as well as the text.
class Draft {
  private current: Snapshot;
  private sending = false;
  private listeners = new Set<() => void>();

  constructor(private drafts?: Map<string, string>, private key?: string) {
    this.current = { value: key && drafts?.get(key) || "", error: false };
  }

  snapshot = () => this.current;
  subscribe = (notify: () => void) => {
    this.listeners.add(notify);
    return () => { this.listeners.delete(notify); };
  };

  private update(value: string, error = false) {
    if (this.key && this.drafts) {
      if (value) this.drafts.set(this.key, value);
      else this.drafts.delete(this.key);
    }
    this.current = { value, error };
    for (const notify of this.listeners) notify();
  }

  edit = (text: string) => this.update(text);

  async submit(shown: Snapshot, send: Send) {
    const message = shown.value.trim();
    if (!message || this.sending || this.current !== shown) return;
    this.sending = true;
    let sent = false;
    try {
      sent = (await send(message)) !== false;
    } catch {
      // Keep the original text for a retry.
    } finally {
      this.sending = false;
    }
    // Even identical text typed again while waiting is a new draft.
    if (this.current === shown) this.update(sent ? "" : shown.value, !sent);
  }
}

const sessions = new WeakMap<Map<string, string>, Map<string, Draft>>();
function draftFor(drafts?: Map<string, string>, key?: string) {
  if (!drafts || !key) return new Draft();
  let session = sessions.get(drafts);
  if (!session) sessions.set(drafts, session = new Map());
  let draft = session.get(key);
  if (!draft) session.set(key, draft = new Draft(drafts, key));
  return draft;
}

// One unsent message per character, wherever it is typed. The bar on the
// desktop and the console edit the same one, so moving between them loses
// nothing. It is ephemeral, survives a reconnect, and the key keeps it from
// appearing under a different character.
export function useDraft(open: boolean, drafts?: Map<string, string>, key?: string) {
  const draft = useMemo(() => draftFor(drafts, key), [drafts, key]);
  const shown = useSyncExternalStore(draft.subscribe, draft.snapshot);
  const submit = (send: Send) => open && draft.submit(shown, send);
  return { ...shown, edit: draft.edit, submit };
}
