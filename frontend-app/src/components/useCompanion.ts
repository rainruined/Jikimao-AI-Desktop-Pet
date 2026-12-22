import { useEffect, useState, useSyncExternalStore } from "react";
import { fetchLLMConfig } from "../services/api";
import { avatarFor, figureFor, subscribeAvatars } from "../services/avatars";
import {
  chatState, modelLabel, paletteFor, subscribeThemes, themeChoice,
  type ChatState, type CompanionRole,
} from "../services/companion";

export interface CompanionSummary {
  name?: string;
  state: ChatState;
  model: string;
  roles: CompanionRole[];
}
const waiting: CompanionSummary = { state: "pending", model: "", roles: [] };

// Keep connection material inside the API editor. The home screen only knows
// what to label its controls, and never probes a cloud server on startup.
export function useCompanion(base: string, role: string, enabled: boolean, refresh: number) {
  const [summary, setSummary] = useState<{id: string; value: CompanionSummary}>();
  // The switcher keeps listing everyone while the next character connects.
  const [roles, setRoles] = useState<CompanionRole[]>([]);
  const id = JSON.stringify([base, role, refresh]);
  useEffect(() => {
    if (!enabled || !role) {
      setSummary(undefined);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      controller.abort();
      setSummary({ id, value: { ...waiting, state: "unavailable" } });
    }, 8000);
    void fetchLLMConfig(base, controller.signal, role, role).then(config => {
      if (controller.signal.aborted) return;
      setRoles(config.connection_roles ?? []);
      setSummary({ id, value: {
        name: config.role_name, state: chatState(config), model: modelLabel(config),
        roles: config.connection_roles ?? [],
      } });
    }).catch(() => {
      if (!controller.signal.aborted) setSummary({ id, value: { ...waiting, state: "unavailable" } });
    }).finally(() => window.clearTimeout(timer));
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [id, enabled, role, base]);

  return { summary: enabled && summary?.id === id ? summary.value : { ...waiting, roles } };
}
export type Companion = ReturnType<typeof useCompanion>;

export function useTheme(role: string) {
  const choice = useSyncExternalStore(subscribeThemes, () => themeChoice(role));
  const palette = useSyncExternalStore(subscribeThemes, () => paletteFor(role));
  return { choice, palette };
}
export const useAvatar = (role: string) => useSyncExternalStore(subscribeAvatars, () => avatarFor(role));
export const useFigure = (role: string, model: string | undefined) => useSyncExternalStore(subscribeAvatars, () => figureFor(role, model));

export type ColorMode = "light" | "dark";
export type ColorPreference = ColorMode | "system";
const night = () => window.matchMedia("(prefers-color-scheme: dark)");
function watchNight(notify: () => void) {
  const query = night();
  query.addEventListener("change", notify);
  return () => query.removeEventListener("change", notify);
}
// Brightness belongs to this computer, colour belongs to the character.
export function useColorMode(preference: ColorPreference): ColorMode {
  const dark = useSyncExternalStore(watchNight, () => night().matches);
  return preference === "system" ? dark ? "dark" : "light" : preference;
}
