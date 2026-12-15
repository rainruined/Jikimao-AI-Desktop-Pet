import type { Live2DModelInfo, OutfitMenu } from "../types/pet";

// Older catalogs can expose the rig ID as the label. Keep the ID for IPC,
// motion bindings and saved positions, and only translate the built-in forms.
const forms = new Map([
  ["StarCat_Reactions", { label: "常态", order: 0 }],
  ["jikimao", { label: "Q 版", order: 1 }],
  ["jikimao_orbit", { label: "轻量版", order: 2 }],
]);
const defaultNames = new Set(["", "极其猫", "gemini chan", "starcat", "starcat_reactions", "jikimao"]);

export function roleLabel(name: string, owner: boolean) {
  return owner && defaultNames.has(name.trim().toLowerCase()) ? "jikimao" : name;
}

export function outfitFor(model: Live2DModelInfo) {
  const outfit = model.outfit;
  if (model.imported || (model.name === "jikimao_orbit" && model.url !== "builtin:orbit")) return outfit;
  const form = forms.get(model.name);
  if (!form) return outfit;
  // User-created characters can wear a built-in form under their own name.
  if (outfit?.group && outfit.group !== "jikimao") return { ...outfit, label: form.label };
  return { group: "jikimao", title: roleLabel(outfit?.title ?? "", true), ...form };
}

export function outfitLabel(model: Live2DModelInfo) {
  if (model.imported && model.label) return model.label;
  return outfitFor(model)?.label || model.label || model.name;
}

export function outfitMenuTitle(menu: Pick<OutfitMenu, "group" | "title">, totalMenus: number, genericLabel: string) {
  return totalMenus <= 1 || menu.group === "jikimao" ? genericLabel : menu.title;
}

// One entry per character in both menus. Do not send model files or rig data over IPC.
export function groupOutfits(models: Live2DModelInfo[], current?: string) {
  const groups = new Map<string, OutfitMenu>();
  const singles: Live2DModelInfo[] = [];
  for (const model of models) {
    const outfit = outfitFor(model);
    if (!outfit?.group || !outfit.title || !outfit.label) {
      singles.push(model);
      continue;
    }
    let menu = groups.get(outfit.group);
    if (!menu) {
      menu = { group: outfit.group, title: outfit.title, items: [] };
      groups.set(outfit.group, menu);
    }
    menu.items.push({
      name: model.name,
      label: outfit.label,
      order: outfit.order ?? 0,
      checked: current === model.name,
    });
  }
  const menus = Array.from(groups.values());
  for (const menu of menus) menu.items.sort((a, b) => a.order - b.order);
  return { menus, singles };
}
