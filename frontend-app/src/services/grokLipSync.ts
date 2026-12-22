import type { Live2DModel } from "pixi-live2d-display-lipsyncpatch/cubism4";
import type { adaptCubism } from "./starCat";

// Grok's painted mouths are switches. Changing ParamFeeling would erase
// the tears along with the closed mouth, so override just the mouth meshes.
export function attachGrokLipSync(model: Live2DModel, core: ReturnType<typeof adaptCubism>, volume: () => number) {
  const ids = core.getModel().drawables.ids;
  const talking = ["Mouth_Lip_Open", "Mouth_Teeth", "Mouth_Tongue", "Mouth_Cavity"];
  const shapes = new Set([...talking, "Mouth_Closed", "Lip_Cry", "Lip_Defiant", "Mouth_Smirk_Fang", "Mouth_Pout"]);
  const indices = new Set([...shapes].map(id => ids.indexOf(id)));
  if (indices.has(-1)) return null;
  const opening = new Set(talking.map(id => ids.indexOf(id)));
  const closed = ids.indexOf("Mouth_Closed");
  const opacity = core.getDrawableOpacity.bind(core);
  const visible = core.getDrawableDynamicFlagIsVisible.bind(core);
  let speaking = false;
  let open = false;
  function show(index: number) {
    return open ? opening.has(index) : index === closed;
  }
  core.getDrawableOpacity = i => speaking && indices.has(i) ? Number(show(i)) : opacity(i);
  core.getDrawableDynamicFlagIsVisible = i => speaking && indices.has(i) ? show(i) : visible(i);
  const rig = model.internalModel as unknown as { on(event: "beforeModelUpdate", callback: () => void): void };
  rig.on("beforeModelUpdate", () => {
    if (!speaking) return;
    // Run after motions and expressions. Cubism restores the base pose
    // immediately after this frame, so quiet playback needs no saved state.
    const value = volume();
    open = value > .06;
    core.setParameterValueById("ParamLip", 0);
    core.setParameterValueById("ParamMouthOpenY", open ? Math.min(1, .14 + value) : 0);
  });
  return (voiced: boolean) => { speaking = voiced; };
}
