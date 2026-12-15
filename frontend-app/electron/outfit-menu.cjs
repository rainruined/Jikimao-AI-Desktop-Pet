"use strict";

function outfitMenus(menus, sendAction) {
  if (!Array.isArray(menus)) return [];
  return menus.flatMap(menu => {
    if (typeof menu?.title !== "string" || !Array.isArray(menu.items)) return [];
    const items = menu.items.filter(item =>
      typeof item?.name === "string" && typeof item.label === "string");
    if (!items.length) return [];
    return [{
      label: menu.title,
      submenu: items.map(item => ({
        label: item.label,
        // Electron selects the first radio item when none is checked.
        type: items.some(it => it.checked) ? "radio" : "normal",
        checked: Boolean(item.checked),
        click: () => { if (!item.checked) sendAction("outfit:" + item.name); },
      })),
    }];
  });
}

module.exports = { outfitMenus };
