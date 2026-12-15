export function localVoiceEndpoint(url: string) {
  try {
    const parsed = new URL(url);
    return ["http:", "https:", "ws:", "wss:"].includes(parsed.protocol) &&
      ["localhost", "127.0.0.1", "[::1]"].includes(parsed.hostname) && !parsed.username && !parsed.password;
  } catch {
    return false;
  }
}

/** One VAD in the renderer. Keep registration private to the initiating window and socket. */
class VoiceInput {
  private socket?: () => WebSocket | null;
  private onSaved?: () => void;
  private session?: { socket: WebSocket; token?: string };
  private utterance?: { token?: string };

  bind(socket: () => WebSocket | null, onSaved: () => void) {
    this.socket = socket;
    this.onSaved = onSaved;
    return () => {
      this.socket = undefined;
      this.onSaved = undefined;
      this.session = undefined;
    };
  }

  ready() {
    const socket = this.socket?.();
    return Boolean(socket && localVoiceEndpoint(socket.url) && (!this.session || socket === this.session.socket));
  }

  hold() {
    const socket = this.socket?.();
    if (!socket || !localVoiceEndpoint(socket.url) || this.session) return false;
    this.session = { socket };
    return true;
  }

  arm(token?: string) {
    if (this.session) this.session.token = token;
  }

  release() {
    this.session = undefined;
  }

  saved() {
    this.onSaved?.();
  }

  beginUtterance() {
    // Snapshot the token, including a pending confirmation with no token yet.
    this.utterance = this.session && { token: this.session.token };
    return Boolean(this.session);
  }

  canProbe() {
    return !this.session && !this.utterance && this.ready();
  }

  endUtterance(): string | null | undefined {
    const sample = this.utterance;
    this.utterance = undefined;
    if (!sample && !this.session) return undefined; // ordinary conversation
    if (!sample?.token || sample.token !== this.session?.token || !this.ready()) return null; // discard
    return sample.token;
  }
}

export const voiceInput = new VoiceInput();

// A verdict can arrive after the mic stopped or a different line started.
// Only the current turn and the same watch mode can consume it.
export class SpeechInterrupt {
  private sequence = 0;
  private waiting?: { id: number; watching: boolean };
  private interrupted = false;

  beginTurn() {
    this.invalidate();
    this.interrupted = false;
  }
  stopTurn() {
    this.invalidate();
    this.interrupted = true;
  }
  acceptsAudio() { return !this.interrupted; }
  invalidate() { this.waiting = undefined; }

  request(watching: boolean) {
    if (this.interrupted || this.waiting) return;
    this.waiting = { id: ++this.sequence, watching };
    return this.sequence;
  }
  accept(id: unknown, watching: boolean, confirmed: unknown) {
    if (!this.waiting || id !== this.waiting.id) return false;
    const matched = this.waiting.watching === watching;
    this.invalidate();
    return confirmed === true && matched && !this.interrupted;
  }
}
