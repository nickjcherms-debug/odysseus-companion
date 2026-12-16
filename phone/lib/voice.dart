import 'package:flutter_tts/flutter_tts.dart';
import 'package:speech_to_text/speech_to_text.dart';

/// Speech recognition and read-aloud, both done on the phone.
class VoiceService {
  final SpeechToText _stt = SpeechToText();
  final FlutterTts _tts = FlutterTts();
  bool available = false;
  bool listening = false;
  String partial = '';

  Future<void> init({double rate = 0.5}) async {
    try {
      available = await _stt.initialize(onError: (_) => listening = false);
    } catch (_) {
      available = false;
    }
    await _tts.setSpeechRate(rate);
    await _tts.awaitSpeakCompletion(true);
  }

  Future<void> setRate(double rate) => _tts.setSpeechRate(rate);

  /// Starts listening. [onPartial] gets the words so far; [onDone] the final text.
  Future<bool> start(void Function(String) onPartial, void Function(String) onDone) async {
    if (!available) {
      available = await _stt.initialize();
      if (!available) return false;
    }
    await _tts.stop();
    partial = '';
    listening = true;
    await _stt.listen(
      onResult: (r) {
        partial = r.recognizedWords;
        onPartial(partial);
        if (r.finalResult) {
          listening = false;
          onDone(partial);
        }
      },
      listenFor: const Duration(seconds: 60),
      pauseFor: const Duration(seconds: 4),
      listenOptions: SpeechListenOptions(partialResults: true, cancelOnError: true),
    );
    return true;
  }

  /// Stops listening; the final result still arrives through onDone.
  Future<void> stop() async {
    await _stt.stop();
  }

  Future<void> speak(String text) async {
    if (text.isEmpty) return;
    await _tts.speak(text);
  }

  Future<void> silence() => _tts.stop();
}
