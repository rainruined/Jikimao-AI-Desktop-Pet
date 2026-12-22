import type { Live2DModelInfo } from "../types/pet";

// This is a cue for the local Live2D Phone animation only. Read the current
// spoken line, never the user's transcript, model instructions or tool output.
const dad = String.raw`(?:my\s+)?(?:dad(?:dy)?|father|papa)\b(?!['-])`;
const action = String.raw`(?:call(?:ing)?|text(?:ing)?|messag(?:e|ing)|phon(?:e|ing)|ring(?:ing)?|tell(?:ing)?|ping(?:ing)?|dm(?:ing)?)`;
const firstPerson = String.raw`(?:i(?:'m|'ll| am| will| need to| have to| should| gotta)|let me|time to|don't make me)\s+(?:(?:just|gonna|going to|totally|so)\s+)?`;
const english = [
  new RegExp(String.raw`\b${firstPerson}${action}\s+${dad}`, "i"),
  new RegExp(String.raw`^(?:calling|texting|messaging|telling|phoning)\s+${dad}`, "i"),
  new RegExp(String.raw`^${dad}(?: will| is going to) hear about (?:this|that)\b`, "i"),
  new RegExp(String.raw`\bwait (?:until|till) ${dad} hears about (?:this|that)\b`, "i"),
  /^(?:(?:hey|hello|oh|help|please)\s+)?(?:da+d+y*|papa|father)(?=\s*[,!?.]|$)/i,
];
const localized = [
  /^(?:(?:喂|救命|呜+)\s*)?(?:爸(?:爸)?|老爸|爹地|パパ|お父さん|아빠)(?=\s*[,!?.。~]|$|救我|快来|助けて)/,
  /^(?:我(?:要|去|得|先|现在|这就|马上|决定)?|等我|让我|赶紧|拿起手机|掏出手机)?(?:去|就|先|马上)?(?:打给|打电话给|找|叫|给|跟|向)(?:我|我的)?(?:老爸|爸爸|爸|爹地)(?:打(?:个)?电话|发(?:个)?(?:信息|短信|消息)|告状|求救|求助|撑腰|来帮忙|[!?.。~]|$)/,
  /^(?:今すぐ|もう|今から)?(?:パパ|お父さん)に(?:電話|連絡|メッセージ|言いつけ)(?!しな|しませ|ない)/,
  /^아빠(?:한테|에게) *(?:전화|문자|연락|이를 거)(?!하지 않| 안 )/,
];

function isPhoneLine(line: string): boolean {
  return line.split(/(?<=[.!?。])|[,、]\s*/u).some(part => {
    const words = part.trim();
    return english.some(re => re.test(words)) || localized.some(re => re.test(words));
  });
}

export class GrokPhoneCue {
  private grok = false;
  private waiting = false;
  private tails: string[] = [];
  private readyAt = -Infinity;

  connect(roleId: unknown) {
    this.grok = roleId === "grokchan";
    this.end();
  }

  begin(tap: boolean) {
    this.waiting = this.grok && !tap;
    this.tails = [];
  }

  end() {
    this.waiting = false;
    this.tails = [];
  }

  line(info: Live2DModelInfo | null, text: string, now = performance.now()) {
    if (!this.waiting || !text.trim()) return false;
    if (info?.name !== "GrokChan" || !info.motionGroups?.includes("Phone")) {
      this.end();
      return false;
    }
    // Keep each language's unfinished fragment separate across audio chunks.
    const rows = text.normalize("NFKC").replace(/[’‘]/g, "'").split(/\r?\n/).slice(0, 2)
      .map((s, i) => {
        const part = s.replace(/^(?:\s*(?:【[^】]{1,8}】|\[[\w-]{1,31}\]))+\s*/u, "").trim();
        const prev = this.tails[i] ?? "";
        return prev + (/[A-Za-z]$/.test(prev) && /^[A-Za-z]/.test(part) ? " " : "") + part;
      });
    if (!rows.some(isPhoneLine)) {
      this.tails = rows.map(s => /[.!?。…]$/.test(s) ? "" : s.slice(-80));
      return false;
    }
    this.end(); // Consume duplicates, even if the previous 6.2-second motion is still playing.
    if (now < this.readyAt) return false;
    this.readyAt = now + 8000;
    return true;
  }
}
