# Native speech bridge for SuperShyft

CURA does not upload microphone audio. The composer uses on-device recognition when the SuperShyft app injects `window.CuraNativeSpeech` before the page loads. The browser Speech Recognition API is only the desktop fallback. The backend `POST /api/voice/transcribe` route remains, and the composer does not call it.

Native integration is not complete until the Android and iOS apps implement this bridge and it is tested on devices.

## Contract

```ts
window.CuraNativeSpeech = {
  available(): Promise<{ onDevice: boolean; languages: string[] }>,
  start(language: string): Promise<void>,
  stop(): Promise<void>,
  cancel(): Promise<void>,
}
```

`language` is a BCP-47 tag. CURA asks for `en-IN` or `hi-IN` first, then other `*-IN` tags it already knows.

`available` must set `onDevice` only when Android `createOnDeviceSpeechRecognizer` or iOS `supportsOnDeviceRecognition` can run for that language. If on-device recognition is unavailable, return `onDevice: false`. Do not start cloud recognition instead.

Results go to the page as `window.__curaSpeech` callbacks, or as `postMessage` from the same main frame and origin:

```json
{ "source": "cura.nativeSpeech", "type": "partial|final|error|end", "text": "", "code": "" }
```

Error codes CURA understands: `not-allowed`, `permission`, `network`, `no-speech`.

The bridge must not expose auth tokens, health records, or other device APIs.

## Android

Use `SpeechRecognizer`. Request `RECORD_AUDIO` at runtime. Check `SpeechRecognizer.isRecognitionAvailable`. Prefer `createOnDeviceSpeechRecognizer` when `isOnDeviceRecognitionAvailable` is true for the selected language. Deliver partial results from `onPartialResults` and the final result from `onResults`. Implement start, stop, and cancel. Release the recognizer in `onDestroy` and when the WebView leaves the CURA screen. Do not fall back to the cloud recognizer.

## iOS

Use `SFSpeechRecognizer` and `AVAudioEngine`. Request microphone permission and `SFSpeechRecognizer.requestAuthorization`. Require `supportsOnDeviceRecognition` and set `requiresOnDeviceRecognition = true`. Add `NSMicrophoneUsageDescription` and `NSSpeechRecognitionUsageDescription`. Handle audio-session interruptions by cancelling recognition. Release the engine and recognizer when the view disappears.

## What stays typed

If the bridge is missing or `onDevice` is false, the person uses the keyboard, including the system dictation key, or the desktop browser recognizer when that browser provides one. Nothing in this path sends audio to CURA.
