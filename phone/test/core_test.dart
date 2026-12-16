import 'package:flutter_test/flutter_test.dart';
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
}
