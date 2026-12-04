import { useEffect, useRef, useState } from "react";
import {
  bindNativeSpeechEvents,
  browserRecognitionMode,
  logVoiceEvent,
  nativeSpeechBridge,
  speechLanguage,
  speechRecognitionCtor,
  speechRetryLanguages,
  transcriptFromEvent,
  voiceErrorMessage,
  type SpeechRecognitionLike,
  type VoiceStatus,
} from "../lib/speech";

type Options = {
  language?: string;
  onFinal?: (text: string) => void;
  onInterim?: (text: string) => void;
  transcribe?: (blob: Blob) => Promise<string>;
};

export function useSpeechInput({ language = "auto", onFinal, onInterim, transcribe }: Options) {
  const [status, setStatus] = useState<VoiceStatus>("idle");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const recRef = useRef<SpeechRecognitionLike | null>(null);
  const onFinalRef = useRef(onFinal);
  const onInterimRef = useRef(onInterim);
  const wantListenRef = useRef(false);
  const langsRef = useRef<string[]>([]);
  const attemptRef = useRef(0);
  const retryingRef = useRef(false);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const transcribeRef = useRef(transcribe);
  transcribeRef.current = transcribe;
  onFinalRef.current = onFinal;
  onInterimRef.current = onInterim;

  useEffect(() => {
    const unbind = bindNativeSpeechEvents({
      onPartial: (text) => onInterimRef.current?.(text),
      onFinal: (text) => onFinalRef.current?.(text),
      onError: (code) => {
        wantListenRef.current = false;
        if (code === "not-allowed" || code === "permission") {
          setStatus("permission_denied");
          setError(voiceErrorMessage("permission_denied"));
          return;
        }
        setStatus("error");
        setError(voiceErrorMessage("error", code));
      },
      onEnd: () => setStatus((current) => (current === "listening" ? "idle" : current)),
    });
    return () => {
      wantListenRef.current = false;
      recRef.current?.abort();
      recRef.current = null;
      void nativeSpeechBridge()?.cancel().catch(() => undefined);
      unbind();
    };
  }, []);

  function stop() {
    wantListenRef.current = false;
    retryingRef.current = false;
    recRef.current?.stop();
    recorderRef.current?.stop();
    void nativeSpeechBridge()?.stop().catch(() => undefined);
  }

  function cancel() {
    wantListenRef.current = false;
    retryingRef.current = false;
    recRef.current?.abort();
    void nativeSpeechBridge()?.cancel().catch(() => undefined);
    setStatus("idle");
  }

  async function begin(lang: string) {
    const Ctor = speechRecognitionCtor();
    if (!Ctor) return;
    const rec = new Ctor();
    const mode = await browserRecognitionMode(Ctor, lang);
    if (mode === "local") (rec as SpeechRecognitionLike & { processLocally?: boolean }).processLocally = true;
    else setNotice("This browser may send speech to its own speech service. You can edit the text before sending.");
    rec.lang = lang;
    rec.interimResults = true;
    rec.continuous = true;
    rec.maxAlternatives = 3;
    rec.onstart = () => {
      setStatus("listening");
      logVoiceEvent("started", { browser_support: true, language: lang });
    };
    rec.onresult = (event) => {
      attemptRef.current = langsRef.current.length;
      const { interim, finalText } = transcriptFromEvent(event);
      if (interim) onInterimRef.current?.(interim);
      if (finalText) onFinalRef.current?.(finalText);
    };
    rec.onerror = (event) => {
      const code = event.error || "error";
      if (code === "aborted") return;
      if (code === "not-allowed") {
        wantListenRef.current = false;
        setStatus("permission_denied");
        setError(voiceErrorMessage("permission_denied"));
        logVoiceEvent("error", { category: code, permission_denied: true });
        return;
      }
      if (code === "network" && wantListenRef.current && transcribeRef.current) {
        wantListenRef.current = false;
        retryingRef.current = false;
        logVoiceEvent("fallback", { category: code });
        void startServerRecording();
        return;
      }
      wantListenRef.current = false;
      setStatus("error");
      setError(voiceErrorMessage("error", code));
      logVoiceEvent("error", { category: code });
    };
    rec.onend = () => {
      recRef.current = null;
      if (wantListenRef.current && retryingRef.current) {
        retryingRef.current = false;
        begin(langsRef.current[attemptRef.current] || lang);
        return;
      }
      setStatus((current) => (current === "listening" ? "idle" : current));
      logVoiceEvent("ended", { browser_support: true });
    };
    recRef.current = rec;
    try {
      rec.start();
    } catch {
      setStatus("error");
      setError(voiceErrorMessage("error"));
      logVoiceEvent("error", { category: "start_failed" });
    }
  }

  async function startServerRecording() {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined" || !transcribeRef.current) {
      setStatus("error");
      setError(voiceErrorMessage("error", "network"));
      return;
    }
    setNotice("Browser speech is unavailable. This recording will be transcribed by Cura, then you can edit it before sending.");
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      const chunks: Blob[] = [];
      recorder.ondataavailable = (event) => {
        if (event.data.size) chunks.push(event.data);
      };
      recorder.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
        const send = transcribeRef.current;
        if (!blob.size || !send) {
          setStatus("error");
          setError("I couldn't hear a question. Please try again or type your message.");
          return;
        }
        void send(blob)
          .then((text) => {
            const spoken = text.trim();
            if (spoken) onFinalRef.current?.(spoken);
            else setError("I couldn't clearly transcribe that. Please try again or type your message.");
            setStatus("idle");
          })
          .catch(() => {
            setStatus("error");
            setError("Voice transcription failed. You can continue by typing your message.");
          });
      };
      recorderRef.current = recorder;
      recorder.start();
      setStatus("listening");
    } catch (err) {
      const name = err instanceof DOMException ? err.name : "";
      setStatus(name === "NotAllowedError" ? "permission_denied" : "error");
      setError(voiceErrorMessage(name === "NotAllowedError" ? "permission_denied" : "error"));
    }
  }

  async function start() {
    setError(null);
    const bridge = nativeSpeechBridge();
    if (bridge) {
      const availability = await bridge.available().catch(() => ({ onDevice: false, languages: [] as string[] }));
      if (!availability.onDevice) {
        wantListenRef.current = false;
        setStatus("unsupported");
        setError("On-device speech recognition isn't available on this device. Dictate with the keyboard or type your question.");
        logVoiceEvent("unsupported", { browser_support: false, on_device: false });
        return;
      }
      const lang = speechLanguage(language);
      wantListenRef.current = true;
      setStatus("listening");
      try {
        await bridge.start(lang);
        logVoiceEvent("started", { browser_support: false, language: lang, on_device: true });
      } catch {
        wantListenRef.current = false;
        setStatus("error");
        setError(voiceErrorMessage("error"));
      }
      return;
    }
    const Ctor = speechRecognitionCtor();
    if (!Ctor) {
      setStatus("unsupported");
      setError(voiceErrorMessage("unsupported"));
      logVoiceEvent("unsupported", { browser_support: false });
      return;
    }
    wantListenRef.current = true;
    retryingRef.current = false;
    langsRef.current = speechRetryLanguages(speechLanguage(language));
    attemptRef.current = 0;
    recRef.current?.abort();
    recRef.current = null;
    begin(langsRef.current[0]);
  }

  return {
    status,
    error,
    supported: Boolean(speechRecognitionCtor() || nativeSpeechBridge()),
    start,
    stop,
    cancel,
    listening: status === "listening",
    notice,
  };
}
