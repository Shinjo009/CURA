import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Composer } from "./Composer";

vi.mock("../lib/api", () => ({
  transcribeVoice: vi.fn(),
  getDocument: vi.fn(),
  uploadDocument: vi.fn(),
}));

function installSpeech(finalText: string) {
  class FakeRecognition {
    lang = "";
    interimResults = false;
    continuous = false;
    maxAlternatives = 1;
    onstart: (() => void) | null = null;
    onresult: ((event: { resultIndex: number; results: Array<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null = null;
    onerror: ((event: { error: string }) => void) | null = null;
    onend: (() => void) | null = null;
    start = vi.fn(() => {
      this.onstart?.();
      this.onresult?.({
        resultIndex: 0,
        results: [
          { isFinal: false, 0: { transcript: "What is " } },
          { isFinal: true, 0: { transcript: finalText } },
        ],
      });
    });
    stop = vi.fn(() => this.onend?.());
    abort = vi.fn();
  }
  vi.stubGlobal("SpeechRecognition", FakeRecognition);
  return FakeRecognition;
}

describe("Composer voice input", () => {
  beforeEach(() => {
    installSpeech("मेरा कोलेस्ट्रॉल कितना है?");
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("renders the microphone button", () => {
    render(<Composer disabled={false} onSend={vi.fn()} />);
    expect(screen.getByLabelText("Start voice input")).toBeTruthy();
  });

  it("puts recognised text in the box and sends only when Send is pressed", async () => {
    const onSend = vi.fn();
    render(<Composer disabled={false} onSend={onSend} />);
    fireEvent.click(screen.getByLabelText("Start voice input"));
    await waitFor(() =>
      expect((screen.getByLabelText("Message Cura") as HTMLInputElement).value).toContain("कोलेस्ट्रॉल")
    );
    expect(onSend).not.toHaveBeenCalled();
    fireEvent.submit(screen.getByLabelText("Message Cura").closest("form") as HTMLFormElement);
    expect(onSend).toHaveBeenCalledWith("मेरा कोलेस्ट्रॉल कितना है?", []);
  });

  it("explains permission denial", async () => {
    class Denied {
      lang = "";
      interimResults = false;
      continuous = false;
      maxAlternatives = 1;
      onstart: (() => void) | null = null;
      onresult: (() => void) | null = null;
      onerror: ((event: { error: string }) => void) | null = null;
      onend: (() => void) | null = null;
      start = vi.fn(() => this.onerror?.({ error: "not-allowed" }));
      stop = vi.fn();
      abort = vi.fn();
    }
    vi.stubGlobal("SpeechRecognition", Denied);
    render(<Composer disabled={false} onSend={vi.fn()} />);
    fireEvent.click(screen.getByLabelText("Start voice input"));
    await waitFor(() => expect(screen.getByText(/Microphone access is blocked/i)).toBeTruthy());
  });

  it("explains an unsupported browser", () => {
    vi.stubGlobal("SpeechRecognition", undefined);
    vi.stubGlobal("webkitSpeechRecognition", undefined);
    render(<Composer disabled={false} onSend={vi.fn()} />);
    fireEvent.click(screen.getByLabelText("Start voice input"));
    expect(screen.getByText(/isn't available in this browser/i)).toBeTruthy();
  });

  it("does not upload audio", async () => {
    const { transcribeVoice } = await import("../lib/api");
    render(<Composer disabled={false} onSend={vi.fn()} />);
    fireEvent.click(screen.getByLabelText("Start voice input"));
    await waitFor(() => expect(screen.getByLabelText("Stop voice input")).toBeTruthy());
    expect(transcribeVoice).not.toHaveBeenCalled();
  });
});

describe("Composer voice availability", () => {
  afterEach(() => cleanup());

  it("does not offer the microphone when the server has no speech-to-text", () => {
    render(<Composer disabled={false} onSend={vi.fn()} voiceEnabled={false} />);
    expect(screen.queryByLabelText("Start voice input")).toBeNull();
    expect(screen.getByLabelText("Attach PDF")).toBeTruthy();
  });
});
