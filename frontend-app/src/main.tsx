import React from "react";
import ReactDOM from "react-dom/client";
import "./styles.css";
import { useUiLanguage } from "./LanguagePicker";

// Select the renderer before importing any API-mode audio, screen or socket code.
const Pet = React.lazy<React.ComponentType>(async () => {
  if (window.parent !== window && location.hash === "#studio-preview") {
    return { default: (await import("./components/StudioPreview")).StudioPreviewPage };
  }
  if (window.petApi?.brainMode === "agy") return { default: (await import("./AgyPet")).AgyPet };
  return { default: (await import("./App")).App };
});

function LocalizedPet() {
  // Re-render in place. Language changes must not reset a form, mic or socket.
  useUiLanguage();
  return <Pet />;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <React.Suspense fallback={null}>
      <LocalizedPet />
    </React.Suspense>
  </React.StrictMode>
);
