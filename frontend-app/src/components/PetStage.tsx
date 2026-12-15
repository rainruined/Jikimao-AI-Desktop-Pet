import React from "react";
import type { Live2DStageHandle, Live2DStageProps } from "./Live2DStage";
import { OrbitStage } from "./orbit/OrbitStage";
import { hasCore, isOrbit } from "./orbit/orbit";

export type { Live2DStageHandle } from "./Live2DStage";

// Keep the Cubism adapter outside the startup graph. It checks the Core global
// at module evaluation, before a React component could otherwise handle it.
const CubismStage = React.lazy(async () => ({ default: (await import("./Live2DStage")).Live2DStage }));

export const Live2DStage = React.forwardRef<Live2DStageHandle, Live2DStageProps>(function PetStage(props, ref) {
  if (!props.modelInfo?.url) return null;
  const builtin = isOrbit(props.modelInfo);
  if (builtin || !hasCore()) return <OrbitStage {...props} ref={ref} fallback={!builtin}/>;
  return <React.Suspense fallback={null}><CubismStage {...props} ref={ref}/></React.Suspense>;
});
