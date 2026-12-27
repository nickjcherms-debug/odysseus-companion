import 'dart:async';
import 'dart:math';
import 'dart:typed_data';

import 'package:cryptography/cryptography.dart';

import 'sbc.dart';

/// The round device's Bluetooth protocol, phone side (mgcommands.h in Meta's muse-gadget-sdk, Apache-2.0). It doesn't
/// know about Bluetooth itself: [control] and [data] send one write each, and notifications go to [onControl] and [onData].
class Gadget {
  Gadget({required this.control, required this.data, required this.key, this.mtu = 247, Random? random})
      : _random = random ?? Random.secure();

  static const service = '65e6635d-174a-4af0-805e-d1eded7c2a63';
  static const controlId = '732ce4ab-9f36-4f11-9147-0bac4fce97c4';
  static const dataId = '5b84afdf-3b31-4fef-89e6-514a4a97abb3';
  static const thinking = 2, responding = 3, done = 4, error = 5; // assistant states the device shows
  static const _stopMic = 2, _dataType = 8, _status = 10, _gesture = 11, _error = 25, _audio = 29, _action = 30, _proof = 34;
  static const _getSettings = 63, _setSettings = 65, _state = 0x83;
  static const _maxSpeech = 20 * 16000; // what the Worker takes in one question

  final Future<void> Function(Uint8List) control, data;
  final Uint8List key; // from the code on the device's screen
  final int mtu;
  final Random _random;

  void Function()? onPress; // the talk button went down: whatever is playing has already stopped
  void Function(Int16List pcm)? onSpeech; // one whole question
  void Function(int percent)? onVolume;

  final _waiting = <int, Completer<List<int>>>{};
  SbcDecoder? _decoder; // while a question arrives
  final _speech = <int>[];
  int _turn = 0, _written = 0, _received = 0, _room = 0;
  bool _streaming = false;
  Completer<void>? _credit;

  static int _slot(int command, int sub) => command << 8 | sub;

  Future<List<int>> _await(int command, int sub, String what) {
    final c = _waiting[_slot(command, sub)] = Completer<List<int>>();
    return c.future.timeout(const Duration(seconds: 8), onTimeout: () {
      _waiting.remove(_slot(command, sub));
      throw TimeoutException("The round device didn't answer ($what).");
    });
  }

  Future<List<int>> _mac(String who, List<int> mine, List<int> theirs) async =>
      (await Hmac.sha256().calculateMac(['mg token proof v1 $who'.codeUnits, mine, theirs].expand((x) => x).toList(), secretKey: SecretKey(key))).bytes;

  static bool _same(List<int> a, List<int> b) {
    if (a.length != b.length) return false;
    var d = 0;
    for (var i = 0; i < a.length; i++) {
      d |= a[i] ^ b[i];
    }
    return d == 0;
  }

  /// Both sides show they hold the key without sending it, then the talk button is handed to this phone.
  Future<void> start() async {
    await control(Uint8List.fromList([_status]));
    final nonce = List.generate(16, (_) => _random.nextInt(256));
    final answer = _await(_proof, 1, 'pairing');
    await control(Uint8List.fromList([_proof, 0, ...nonce]));
    final r = await answer;
    if (r.length < 50) throw GadgetNotPaired();
    final theirs = r.sublist(2, 18);
    if (!_same(r.sublist(18, 50), await _mac('device', nonce, theirs))) throw GadgetNotPaired();
    final result = _await(_proof, 3, 'pairing');
    await control(Uint8List.fromList([_proof, 2, ...await _mac('client', nonce, theirs)]));
    final ok = await result;
    if (ok.length < 3 || ok[2] != 1) throw GadgetNotPaired();
    await control(Uint8List.fromList([_setSettings, 7, 1, 2, 1])); // questions arrive as SBC; the talk button works
    final now = DateTime.now(), time = ByteData(12);
    time.setUint8(0, _action);
    time.setUint8(1, 18);
    time.setUint32(2, now.millisecondsSinceEpoch & 0xffffffff, Endian.little);
    time.setUint32(6, now.millisecondsSinceEpoch ~/ 0x100000000, Endian.little);
    time.setInt16(10, now.timeZoneOffset.inMinutes, Endian.little);
    await control(time.buffer.asUint8List());
    await control(Uint8List.fromList([_getSettings, 10]));
  }

  Future<void> setVolume(int percent) => control(Uint8List.fromList([_setSettings, 10, percent.clamp(0, 100)]));
  Future<void> show(int state) => control(Uint8List.fromList([_state, state]));

  void onControl(List<int> m) {
    if (m.isEmpty) return;
    switch (m[0]) {
      case _gesture when m.length > 1 && m[1] == 0:
        _turn++; // speaking over the answer stops it
        final playing = _streaming;
        _streaming = false;
        _wake();
        if (playing) unawaited(control(Uint8List.fromList([_audio, 3, 1])));
        _decoder = SbcDecoder();
        _speech.clear();
        onPress?.call();
      case _dataType when m.length > 1:
        if (m[1] != 1) _decoder = null; // only SBC was asked for
      case _stopMic when _decoder != null:
        _decoder = null;
        final pcm = Int16List.fromList(_speech);
        _speech.clear();
        onSpeech?.call(pcm);
      case _getSettings when m.length > 2 && m[1] == 10:
        onVolume?.call(m[2]);
      case _audio when m.length >= 10 && m[1] == 5:
        final b = ByteData.sublistView(Uint8List.fromList(m));
        _room = b.getUint32(2, Endian.little);
        _received = b.getUint32(6, Endian.little);
        _waiting.remove(_slot(_audio, 5))?.complete(m);
        _wake();
      case _audio when m.length > 1 && m[1] == 3:
        _streaming = false;
        _waiting.remove(_slot(_audio, 3))?.complete(m);
        _wake();
      case _proof when m.length > 1:
        _waiting.remove(_slot(_proof, m[1]))?.complete(m);
      case _error when m.length > 1:
        final e = m[1] == _proof ? GadgetNotPaired() : StateError('The round device refused command ${m[1]}.');
        for (final s in m[1] == _proof ? [_slot(_proof, 1), _slot(_proof, 3)] : m[1] == _audio ? [_slot(_audio, 5)] : const <int>[]) {
          _waiting.remove(s)?.completeError(e);
        }
    }
  }

  void onData(List<int> d) {
    final decoder = _decoder;
    if (decoder != null && _speech.length < _maxSpeech) _speech.addAll(decoder.decode(d));
  }

  void _wake() {
    _credit?.complete();
    _credit = null;
  }

  /// Plays an answer as it arrives (16 kHz, 16-bit). False if the talk button or the device stopped it.
  Future<bool> play(Stream<Int16List> sound) async {
    final turn = _turn, encoder = SbcEncoder();
    var open = false;
    final writeBytes = (mtu - 3) ~/ Sbc.frameBytes * Sbc.frameBytes;

    Future<bool> send(Uint8List frames) async {
      for (var at = 0; at < frames.length; at += writeBytes) {
        final part = Uint8List.sublistView(frames, at, min(at + writeBytes, frames.length));
        while (turn == _turn && _streaming && _written - _received + part.length > _room) {
          await (_credit ??= Completer<void>()).future.timeout(const Duration(seconds: 2), onTimeout: () {
            _credit = null;
            return control(Uint8List.fromList([_audio, 4])); // ask again how much room there is
          });
        }
        if (turn != _turn || !_streaming) return false;
        _written += part.length;
        await data(part);
      }
      return true;
    }

    Future<bool> feed(Iterable<int> pcm, {bool flush = false}) async {
      final frames = encoder.encode(pcm, flush: flush);
      if (frames.isEmpty) return turn == _turn;
      if (!open) {
        final ready = _await(_audio, 5, 'playback');
        _written = _received = 0;
        _streaming = open = true;
        // Four settings: SBC, 16000 Hz, one channel, the frame size.
        await control(Uint8List.fromList([_audio, 2, 4, 1, 1, 2, 0x80, 0x3e, 0, 0, 4, 1, 5, Sbc.frameBytes, 0]));
        await ready;
      }
      return send(frames);
    }

    await for (final pcm in sound) {
      if (turn != _turn || !await feed(pcm)) return false;
    }
    if (turn != _turn || !await feed(const [], flush: true)) return false;
    if (!open) return true;
    final ended = _waiting[_slot(_audio, 3)] = Completer<List<int>>();
    await control(Uint8List.fromList([_audio, 3, 0])); // play what's left, then say so
    await ended.future.timeout(const Duration(seconds: 60), onTimeout: () => const []);
    return turn == _turn;
  }
}

/// The key doesn't match: the device was reset, or its code was never scanned here.
class GadgetNotPaired implements Exception {
  @override
  String toString() => "This phone isn't paired with the round device. Scan the code on its screen.";
}

/// The link in the device's code: morph://gadget?n=<name>&k=<64 hex digits>.
({String name, Uint8List key})? readGadgetCode(String text) {
  final u = Uri.tryParse(text.trim());
  final n = u?.queryParameters['n'] ?? '', k = u?.queryParameters['k'] ?? '';
  if (u?.scheme != 'morph' || u?.host != 'gadget' || n.isEmpty || !RegExp(r'^[0-9a-f]{64}$').hasMatch(k)) return null;
  return (name: n, key: Uint8List.fromList([for (var i = 0; i < 64; i += 2) int.parse(k.substring(i, i + 2), radix: 16)]));
}
