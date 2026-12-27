import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:cryptography/cryptography.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:odie/gadget.dart';
import 'package:odie/odie_cloud.dart';
import 'package:odie/sbc.dart';

// test/gadget: a sound, the same sound encoded and decoded again by Google's libsbc (which the device runs), and the
// token proof's vectors from Meta's SDK.
Int16List pcm(String f) => Int16List.sublistView(File('test/gadget/$f').readAsBytesSync());
Uint8List hex(String s) => Uint8List.fromList([for (var i = 0; i < s.length; i += 2) int.parse(s.substring(i, i + 2), radix: 16)]);

/// How much louder the sound is than its difference from [b], in dB, with [b] arriving [late] samples later.
double snr(List<int> a, List<int> b, {int late = 0}) {
  var sound = 0.0, noise = 0.0;
  for (var i = 400; i + late < min(a.length, b.length); i++) {
    sound += a[i] * a[i];
    noise += pow(a[i] - b[i + late], 2);
  }
  return 10 * log(sound / max(noise, 1)) / ln10;
}

/// The device's side of the protocol, with a small playback buffer that empties as it plays.
class FakeDevice {
  FakeDevice(this.key, {this.nonce});
  final Uint8List key;
  final Uint8List? nonce;
  late final Gadget g = Gadget(control: _control, data: _data, key: key, random: Random(1));
  final played = BytesBuilder(), states = <int>[], controls = <List<int>>[];
  static const buffer = 960;
  int held = 0, received = 0, overrun = 0;
  bool streaming = false, proven = false, stuck = false;
  Timer? _speaker;

  void say(List<int> m) => scheduleMicrotask(() => g.onControl(m));
  void room() {
    final b = ByteData(10)
      ..setUint8(0, 29)
      ..setUint8(1, 5)
      ..setUint32(2, buffer - held, Endian.little)
      ..setUint32(6, received, Endian.little);
    say(b.buffer.asUint8List());
  }

  Future<List<int>> mac(String who, List<int> a, List<int> b) async =>
      (await Hmac.sha256().calculateMac([...utf8.encode('mg token proof v1 $who'), ...a, ...b], secretKey: SecretKey(key))).bytes;

  List<int> _theirs = [];
  final _mine = List.generate(16, (i) => 240 + i);

  Future<void> _control(Uint8List m) async {
    controls.add(m);
    if (m[0] == 34 && m[1] == 0) {
      _theirs = m.sublist(2);
      say([34, 1, ..._mine, ...await mac('device', _theirs, _mine)]);
    } else if (m[0] == 34 && m[1] == 2) {
      proven = base64Encode(m.sublist(2)) == base64Encode(await mac('client', _theirs, _mine));
      say([34, 3, proven ? 1 : 0]);
    } else if (m[0] == 63) {
      say([63, 10, 55]);
    } else if (m[0] == 0x83) {
      states.add(m[1]);
    } else if (m[0] == 29 && m[1] == 2) {
      expect(m, [29, 2, 4, 1, 1, 2, 0x80, 0x3e, 0, 0, 4, 1, 5, 60, 0]);
      streaming = true;
      held = received = 0;
      room();
      _speaker = Timer.periodic(const Duration(milliseconds: 1), (_) {
        if (held == 0 || stuck) return;
        held -= min(held, 60);
        room();
      });
    } else if (m[0] == 29 && m[1] == 3) {
      streaming = false;
      _speaker?.cancel();
      say([29, 3, m[2]]);
    }
  }

  Future<void> _data(Uint8List d) async {
    expect(d.length % 60, 0, reason: 'whole frames in every write');
    expect(d.length, lessThanOrEqualTo(244));
    if (!streaming) return;
    received += d.length;
    if (held + d.length > buffer) {
      overrun++;
    } else {
      held += d.length;
      played.add(d);
    }
  }
}

void main() {
  test('decodes what the device sends, as its own library does', () {
    final out = SbcDecoder().decode(File('test/gadget/speech.sbc').readAsBytesSync());
    expect(out.length, pcm('speech.pcm').length);
    expect(snr(pcm('speech.dec.pcm'), out), greaterThan(50)); // the library rounds to whole numbers on the way
  });

  test('what it encodes comes back as the same sound', () {
    final sound = pcm('speech.pcm'), e = SbcEncoder();
    // In uneven pieces, as an answer arrives.
    final frames = [...e.encode(sound.sublist(0, 1000)), ...e.encode(sound.sublist(1000, 1001)), ...e.encode(sound.sublist(1001), flush: true)];
    expect(frames.length, 3600);
    if (Platform.environment['SBC_OUT'] case final String f) File(f).writeAsBytesSync(frames);
    expect(snr(sound, SbcDecoder().decode(frames), late: 73), greaterThan(15));
  });

  test('a damaged frame is silence, and rubbish is ignored', () {
    final f = File('test/gadget/speech.sbc').readAsBytesSync().sublist(1200, 1260);
    f[5] ^= 0x40;
    expect(SbcDecoder().decode(f).every((x) => x == 0), isTrue);
    expect(SbcDecoder().decode([1, 2, 3, 4, 5, 6, 7, 8, 9]), isEmpty);
    expect(SbcDecoder().decode([0x9c, 0x31, 26, 0, 1]), isEmpty);
  });

  test("proves the key as Meta's test vectors do", () async {
    for (final v in jsonDecode(File('test/gadget/mg-token-proof-v1.json').readAsStringSync())['vectors'] as List) {
      final cn = hex(v['client_nonce']), dn = hex(v['device_nonce']), sent = <String>[];
      late Gadget g;
      g = Gadget(key: hex(v['K']), data: (_) async {}, random: _Fixed(cn), control: (m) async {
        sent.add(m.map((x) => x.toRadixString(16).padLeft(2, '0')).join());
        if (m[0] == 34 && m[1] == 0) scheduleMicrotask(() => g.onControl([34, 1, ...dn, ...hex(v['device_mac'])]));
        if (m[0] == 34 && m[1] == 2) scheduleMicrotask(() => g.onControl([34, 3, 1]));
      });
      await g.start();
      expect(sent, contains('2200${v['client_nonce']}'));
      expect(sent, contains('2202${v['client_mac']}'), reason: '${v['name']}');
    }
  });

  test('refuses a device that does not hold the key, before giving it anything', () async {
    final d = FakeDevice(Uint8List(32)), other = Gadget(key: Uint8List(32)..[0] = 1, control: (m) => d._control(m), data: (_) async {});
    final started = other.start();
    // The stand-in answers its own phone object: pass that on.
    d.g.onControl([]);
    await Future<void>.delayed(const Duration(milliseconds: 50));
    other.onControl([34, 1, ...d._mine, ...await d.mac('device', d._theirs, d._mine)]);
    await expectLater(started, throwsA(isA<GadgetNotPaired>()));
    expect(d.controls.where((m) => m[0] == 65), isEmpty);
  });

  test('a question, its answer, and never more than the device has room for', () async {
    final d = FakeDevice(Uint8List.fromList(List.generate(32, (i) => i)));
    int? volume;
    final asked = Completer<Int16List>();
    d.g
      ..onVolume = ((v) => volume = v)
      ..onSpeech = asked.complete;
    await d.g.start();
    expect(d.proven, isTrue);
    expect(d.controls.any((m) => base64Encode(m) == base64Encode([65, 7, 1, 2, 1])), isTrue);
    await Future<void>.delayed(Duration.zero);
    expect(volume, 55);

    final sbc = File('test/gadget/speech.sbc').readAsBytesSync();
    d.g.onControl([11, 0]);
    d.g.onControl([8, 1, 0x80, 0x3e]);
    for (var i = 0; i < sbc.length; i += 240) {
      d.g.onData(sbc.sublist(i, min(i + 240, sbc.length)));
    }
    d.g.onControl([11, 1]);
    d.g.onControl([2]);
    expect((await asked.future).length, pcm('speech.pcm').length);

    final sound = pcm('speech.pcm');
    expect(await d.g.play(Stream.fromIterable([sound.sublist(0, 3001), sound.sublist(3001)])), isTrue);
    expect(d.overrun, 0);
    expect(snr(sound, SbcDecoder().decode(d.played.toBytes()), late: 73), greaterThan(15));
  });

  test('pressing the button stops the answer', () async {
    final d = FakeDevice(Uint8List(32))..stuck = true;
    await d.g.start();
    final playing = d.g.play(Stream.value(pcm('speech.pcm')));
    await Future<void>.delayed(const Duration(milliseconds: 30));
    expect(d.streaming, isTrue);
    d.g.onControl([11, 0]);
    expect(await playing, isFalse);
    expect(d.controls.last, [29, 3, 1]);
  });

  test("reads the device's code, and nothing else", () {
    final c = readGadgetCode('morph://gadget?n=Morpheus-1A2B3C&k=${'0f' * 32}')!;
    expect(c.name, 'Morpheus-1A2B3C');
    expect(c.key, List.filled(32, 15));
    for (final bad in ['', 'https://example.com', 'morph://gadget?n=x&k=12', 'morph://pair?n=x&k=${'0f' * 32}']) {
      expect(readGadgetCode(bad), isNull, reason: bad);
    }
  });

  test("the Worker's answer is split into words and sound wherever the pieces break", () async {
    List<int> frame(String t, List<int> b) => [t.codeUnitAt(0), b.length & 255, b.length >> 8, 0, 0, ...b];
    final body = [...frame('J', utf8.encode('{"text":"Hi","face":"happy"}')), ...frame('A', [1, 0, 2, 0]), ...frame('J', utf8.encode('{"text":"Hi there"}'))];
    final cloud = OdieCloud(client: MockClient.streaming((r, _) async {
      expect(r.url.path, '/odie/talk');
      return http.StreamedResponse(Stream.fromIterable([for (final b in body) [b]]), 200);
    }))..url = 'https://worker.example';
    final said = <String>[];
    final sound = await cloud.talk(Int16List(8), (m) => said.add('${m['text']}')).toList();
    expect(said, ['Hi', 'Hi there']);
    expect(sound.expand((x) => x), [1, 2]);
  });
}

class _Fixed implements Random {
  _Fixed(this.bytes);
  final List<int> bytes;
  int _i = 0;
  @override
  int nextInt(int max) => bytes[_i++];
  @override
  bool nextBool() => false;
  @override
  double nextDouble() => 0;
}
