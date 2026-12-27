import 'package:flutter/foundation.dart';
import 'package:flutter_tts/flutter_tts.dart';
import 'package:speech_to_text/speech_to_text.dart';

/// Speech recognition and read-aloud, both done on the phone.
class VoiceService {
  final SpeechToText _stt = SpeechToText();
  final FlutterTts _tts = FlutterTts();
  bool available = false;
  bool listening = false;
  String partial = '';
  void Function(String)? _done;
  int _session = 0;

  // Android often stops without a final result (silence, nothing understood, an error), so the end of
  // listening comes from whichever happens first, exactly once.
  void _end() {
    if (!listening) return;
    listening = false;
    final done = _done;
    _done = null;
    done?.call(partial);
  }

  Future<bool> _init() async {
    try {
      return await _stt.initialize(
        onError: (_) => _end(),
        onStatus: (s) {
          if (s == 'done' || s == 'notListening') _end();
        },
      );
    } catch (_) {
      return false;
    }
  }

  Future<void> init({double rate = 0.5}) async {
    available = await _init();
    await _tts.setSpeechRate(rate);
    await _tts.awaitSpeakCompletion(true);
  }

  Future<void> setRate(double rate) => _tts.setSpeechRate(rate);

  /// Starts listening. [onPartial] gets the words so far; [onDone] the final text.
  Future<bool> start(void Function(String) onPartial, void Function(String) onDone) async {
    if (!available) {
      available = await _init();
      if (!available) return false;
    }
    await _tts.stop();
    partial = '';
    listening = true;
    _done = onDone;
    _session++;
    try {
      await _stt.listen(
        onResult: (r) {
          partial = r.recognizedWords;
          onPartial(partial);
          if (r.finalResult) _end();
        },
        listenFor: const Duration(seconds: 60),
        pauseFor: const Duration(seconds: 4),
        listenOptions: SpeechListenOptions(partialResults: true, cancelOnError: true),
      );
    } catch (_) {
      listening = false;
      _done = null;
      return false;
    }
    return true;
  }

  @visibleForTesting
  void beginForTest(void Function(String) onDone) {
    partial = '';
    listening = true;
    _done = onDone;
  }

  @visibleForTesting
  void statusForTest(String s) {
    if (s == 'done' || s == 'notListening') _end();
  }

  @visibleForTesting
  void partialForTest(String words) => partial = words;

  @visibleForTesting
  void errorForTest() => _end();

  /// Stops listening; the final result still arrives through onDone.
  Future<void> stop() async {
    await _stt.stop();
    if (!listening) return;
    // Some phones never report the end after a stop: give the result a moment, then end it ourselves.
    final session = _session;
    Future.delayed(const Duration(seconds: 2), () {
      if (session == _session) _end();
    });
  }

  Future<void> speak(String text) async {
    if (text.isEmpty) return;
    await _tts.speak(text);
  }

  Future<void> silence() => _tts.stop();
}
