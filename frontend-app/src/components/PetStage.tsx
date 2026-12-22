import React from "react";
import type { Live2DStageHandle, Live2DStageProps } from "./Live2DStage";
import { OrbitStage } from "./orbit/OrbitStage";
import { hasCore, isOrbit } from "./orbit/orbit";

export type { Live2DStageHandle } from "./Live2DStage";

// Keep the Cubism adapter outside the startup graph. It checks the Core global
// at module evaluation, before a React component could otherwise handle it.
const CubismStage = React.lazy(async () => ({ default: (await import("./Live2DStage")).Live2DStage }));

export const Live2DStage = React.forwardRef<Live2DStageHandle, Live2DStageProps>(function PetStage(props, ref) {
  // An explicit error handler (AGY) owns recovery in its mode. The desktop
  // keeps the same role and offers a usable fallback until the next outfit.
  const [failed, setFailed] = React.useState<Live2DStageProps["modelInfo"]>(null);
  React.useEffect(() => setFailed(previous => previous === props.modelInfo ? previous : null), [props.modelInfo]);
  if (!props.modelInfo) return null;
  const builtin = isOrbit(props.modelInfo);
  if (builtin) return <OrbitStage {...props} ref={ref}/>;
  if (!hasCore()) return <OrbitStage {...props} ref={ref} fallback="core"/>;
  const invalid = typeof props.modelInfo.url !== "string" || !props.modelInfo.url.trim();
  if ((invalid || failed === props.modelInfo) && !props.onModelError) {
    return <OrbitStage {...props} ref={ref} fallback="model"/>;
  }
  return <React.Suspense fallback={null}>
    <CubismStage {...props} ref={ref} onModelError={props.onModelError ?? (() => setFailed(props.modelInfo))}/>
  </React.Suspense>;
});
