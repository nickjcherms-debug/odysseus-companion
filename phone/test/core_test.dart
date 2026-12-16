import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:odie/e2e.dart';
import 'package:odie/odysseus_api.dart';
import 'package:odie/pet.dart';

void main() {
  test('parses an Odysseus pairing QR payload', () {
    final p = Pairing.parse('{"v":1,"host":"100.101.102.103","port":7000,"token":"ody_abcdefghijkl"}');
    expect(p.base.toString(), 'http://100.101.102.103:7000');
    expect(p.token, 'ody_abcdefghijkl');
  });

  test('refuses plain http to a public address', () {
    expect(() => Pairing.parse('{"v":1,"host":"8.8.8.8","port":7000,"token":"ody_abcdefghijkl"}'),
        throwsFormatException);
  });

  test('accepts home and Tailscale addresses only', () {
    expect(Pairing.isPrivateHost('192.168.1.20'), isTrue);
    expect(Pairing.isPrivateHost('100.64.0.1'), isTrue);
    expect(Pairing.isPrivateHost('100.128.0.1'), isFalse);
    expect(Pairing.isPrivateHost('desktop.tail1234.ts.net'), isTrue);
  });

  test('rejects junk', () {
    expect(() => Pairing.parse('hello'), throwsFormatException);
    expect(() => Pairing.parse('{"v":1,"host":"10.0.0.2","port":7000,"token":"nope"}'), throwsFormatException);
  });

  test('mood rises with conversation and drifts back', () {
    final t0 = DateTime(2026, 12, 16, 12);
    final pet = PetState(mood: 0.55, updated: t0);
    pet.onConversation();
    expect(pet.mood, greaterThan(0.55));
    pet.tick(t0.add(const Duration(hours: 24)));
    expect((pet.mood - 0.55).abs(), lessThan(0.01));
  });

  test('sleepy when energy is low', () {
    expect(PetState(energy: 0.2).feeling, 'sleepy');
    expect(PetState(mood: 0.9, energy: 0.8).feeling, 'happy');
  });

  // Same values as desktop/tests/test_relay.py, so phone and PC agree byte for byte.
  final key = List<int>.generate(32, (i) => i);
  final phoneNonce = List<int>.generate(16, (i) => 100 + i);
  final pcNonce = List<int>.generate(16, (i) => 200 + i);

  test('encryption matches the desktop app', () async {
    final phone = await E2EChannel.create(key, 'device-1234', phoneNonce, pcNonce);
    final frame = jsonDecode(await phone.seal({'hi': 1}));
    expect(frame['d'], 'NmcPNaeWmnlw5dWJRYfnKDkdpxFLP9D1');
    final fromPc = {'t': 'msg', 'c': 1, 'd': 'I9YLHCMnIwKwyx6I78KoxTeM/syelDUb'};
    expect(await phone.open(fromPc), {'hi': 1});
    await expectLater(phone.open(fromPc), throwsStateError); // replay
  });

  test('tampered messages are refused', () async {
    final pc = await E2EChannel.create(key, 'device-1234', phoneNonce, pcNonce, side: 'pc');
    final phone = await E2EChannel.create(key, 'device-1234', phoneNonce, pcNonce);
    final frame = Map<String, dynamic>.from(jsonDecode(await pc.seal({'x': 1})));
    final bytes = base64Decode(frame['d']);
    bytes[0] ^= 1;
    frame['d'] = base64Encode(bytes);
    await expectLater(phone.open(frame), throwsStateError);
  });

  test('parses a relay pairing code', () {
    final p = Pairing.parse(jsonEncode({
      'v': 2,
      'relay': 'https://odie-relay.example.workers.dev',
      'room': '0123456789abcdef0123456789abcdef',
      'dev': 'abcDEF123_-x',
      'rt': 'relay-token-relay-token',
      'k': base64Encode(List<int>.filled(32, 7)),
      'token': 'ody_abcdefghijkl',
    }));
    expect(p.isRelay, isTrue);
    expect(p.where, 'Home PC via relay');
    expect(Pairing.parse(jsonEncode(p.toJson())).room, p.room);
  });

  test('refuses a relay code without https', () {
    expect(
        () => Pairing.parse(jsonEncode({
              'v': 2,
              'relay': 'http://odie-relay.example.workers.dev',
              'room': '0123456789abcdef0123456789abcdef',
              'dev': 'abcDEF123_-x',
              'rt': 'relay-token-relay-token',
              'k': base64Encode(List<int>.filled(32, 7)),
              'token': 'ody_abcdefghijkl',
            })),
        throwsFormatException);
  });
}
