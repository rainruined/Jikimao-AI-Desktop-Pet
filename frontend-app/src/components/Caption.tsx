import { CircleAlert, Loader2 } from "lucide-react";
import { spoken } from "../services/chatLog";
import { localizeNotice } from "../services/localizeNotice";
import type { ToolNotice } from "../services/toolFeedback";

// The console covers the pet and her speech bubble. What she says, and why
// something did not work, still has to reach the person using another page.
export function Caption({ text, notice }: { text: string; notice: ToolNotice | null }) {
  const say = spoken(text);
  if (!say.main && !notice) return null;
  return <div className="console-caption" role="status" data-caption>
    {notice?.status === "running" ? <Loader2 className="cs-spin" size={17}/> : notice?.status === "error" ? <CircleAlert size={17}/> : null}
    <p>{notice ? localizeNotice(notice.text) : <>{say.main}{say.sub && <small>{say.sub}</small>}</>}</p>
  </div>;
}
