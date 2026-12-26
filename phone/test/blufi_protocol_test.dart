// Runs the phone's BluFi code against test/blufi/device.py, a stand-in for the device written from ESP-IDF's own code.
// Needs python3 with the cryptography package; skipped without it.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:odie/blufi.dart';

Future<(Blufi, Process, List<String>)> device(String code, {int mtu = 23}) async {
  final p = await Process.start('python3', ['test/blufi/device.py', code, jsonEncode([['Home', -40], ['Neighbor', -80], ['Home', -70], ['Café', -60]])]);
  final log = <String>[];
  late Blufi b;
  b = Blufi((frame) async {
    expect(frame.length, lessThanOrEqualTo(mtu - 3), reason: 'a frame must fit in one Bluetooth write');
    p.stdin.writeln(frame.map((x) => x.toRadixString(16).padLeft(2, '0')).join());
  }, mtu: mtu);
  p.stdout.transform(utf8.decoder).transform(const LineSplitter()).listen((l) => b.received([
        for (var i = 0; i < l.length; i += 2) int.parse(l.substring(i, i + 2), radix: 16)
      ]));
  p.stderr.transform(utf8.decoder).listen(log.add);
  return (b, p, log);
}

void main() {
  final python = Process.runSync('python3', ['-c', 'import cryptography']).exitCode == 0;

  test('CRC matches the ESP32 ROM (CRC-16/GENIBUS check value)', () {
    expect(Blufi.crc16(ascii.encode('123456789')), 0xD64E);
  });

  test('sets up Wi-Fi end to end, encrypted, in small Bluetooth writes', () async {
    final (b, p, log) = await device('4821');
    await b.negotiate();
    expect(await b.sendCode('1234'), isFalse);
    expect(await b.sendCode('4821'), isTrue);
    final nets = await b.networks();
    expect(nets.map((n) => '${n.name} ${n.rssi}'), ['Home -40', 'Café -60', 'Neighbor -80']);
    expect(await b.join('Home', 'wrong'), isFalse);
    expect(await b.join('Home', 'right password'), isTrue);
    await Future<void>.delayed(const Duration(milliseconds: 100));
    expect(log.join(), contains('["Home", "right password"]'));
    p.kill();
  }, skip: python ? false : 'needs python3 with cryptography');

  test('without the screen code, the device takes nothing', () async {
    final (b, p, log) = await device('4821', mtu: 247);
    await b.negotiate();
    await expectLater(b.join('Home', 'right password'), throwsA(isA<BlufiError>()));
    expect(log.join(), isNot(contains('joined')));
    p.kill();
  }, skip: python ? false : 'needs python3 with cryptography');

  test('CFB round-trips, and the IV depends on the sequence number', () {
    final key = Uint8List.fromList(List.generate(16, (i) => i));
    final msg = Uint8List.fromList(utf8.encode('a password of more than one block'));
    final a = Blufi.cfb(key, 7, msg, true);
    expect(Blufi.cfb(key, 7, a, false), msg);
    expect(Blufi.cfb(key, 8, msg, true), isNot(a));
  });
}
