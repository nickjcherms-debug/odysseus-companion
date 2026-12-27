import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:pointycastle/export.dart';

/// Espressif's BluFi protocol, phone side: how the Morph app gives the round device a Wi-Fi network over
/// Bluetooth. It doesn't know about Bluetooth itself: [write] sends one frame, and notifications go to [received].
/// Frames, checksums and the DH key exchange follow ESP-IDF's blufi_prf.c and its BluFi example.
class Blufi {
  Blufi(this.write, {this.mtu = 23, Random? random}) : _random = random ?? Random.secure();

  final Future<void> Function(Uint8List frame) write;
  int mtu; // set after the MTU exchange; frames are cut to fit
  final Random _random;
  int _sendSeq = 0;
  Uint8List? _key;
  final _waiting = <int, Completer<Uint8List>>{}; // by frame type
  final _reports = StreamController<Uint8List>.broadcast();
  final _errors = StreamController<BlufiError>.broadcast();
  BytesBuilder? _parts;

  // RFC 2409 group 2: the 1024-bit prime the device accepts (its key buffer is 128 bytes).
  static final BigInt p = BigInt.parse(
      'FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DD'
      'EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED'
      'EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE65381FFFFFFFFFFFFFFFF',
      radix: 16);
  static final BigInt g = BigInt.two;

  static int type(int kind, int subtype) => (kind & 3) | (subtype << 2);
  static final ctrlSecMode = type(0, 0x01), ctrlConnect = type(0, 0x03), ctrlWifiList = type(0, 0x09);
  static final dataNeg = type(1, 0x00), dataSsid = type(1, 0x02), dataPass = type(1, 0x03), dataReport = type(1, 0x0f);
  static final dataList = type(1, 0x11), dataError = type(1, 0x12), dataCustom = type(1, 0x13);

  /// CRC-16 as the ESP32's ROM computes it (poly 0x1021, start and end inverted).
  static int crc16(List<int> data) {
    var crc = 0xffff;
    for (final b in data) {
      crc ^= b << 8;
      for (var i = 0; i < 8; i++) {
        crc = (crc & 0x8000) != 0 ? ((crc << 1) ^ 0x1021) & 0xffff : (crc << 1) & 0xffff;
      }
    }
    return crc ^ 0xffff;
  }

  static Uint8List _bytes(BigInt n, [int? length]) {
    var hex = n.toRadixString(16);
    if (hex.length.isOdd) hex = '0$hex';
    final raw = [for (var i = 0; i < hex.length; i += 2) int.parse(hex.substring(i, i + 2), radix: 16)];
    if (length == null) return Uint8List.fromList(raw);
    return Uint8List(length)..setRange(length - raw.length, length, raw);
  }

  static BigInt _number(List<int> b) => b.fold(BigInt.zero, (n, x) => (n << 8) | BigInt.from(x));

  /// AES-128-CFB with the frame's sequence number as the first byte of an otherwise zero IV, as the device does.
  static Uint8List cfb(Uint8List key, int seq, Uint8List data, bool encrypt) {
    final iv = Uint8List(16)..[0] = seq;
    final c = CFBBlockCipher(AESEngine(), 16)..init(encrypt, ParametersWithIV(KeyParameter(key), iv));
    final out = Uint8List(data.length);
    final block = Uint8List(16), result = Uint8List(16);
    for (var off = 0; off < data.length; off += 16) {
      final n = min(16, data.length - off);
      block.fillRange(0, 16, 0);
      block.setRange(0, n, data, off);
      c.processBlock(block, 0, result, 0);
      out.setRange(off, off + n, result);
    }
    return out;
  }

  Future<void> _send(int t, List<int> payload, {bool secure = false}) async {
    final room = min(250, max(8, mtu - 3 - 4 - 2)); // ATT header, frame header, checksum; one length byte
    var at = 0;
    do {
      final left = payload.length - at;
      final last = left <= room;
      final chunk = last ? payload.sublist(at) : [left & 0xff, left >> 8, ...payload.sublist(at, at + room - 2)];
      at += last ? left : room - 2;
      final seq = _sendSeq++ & 0xff;
      var fc = last ? 0 : 0x10;
      var data = Uint8List.fromList(chunk);
      final tail = <int>[];
      if (secure && _key != null) {
        fc |= 0x03; // encrypted, with checksum
        final sum = crc16([seq, data.length, ...data]);
        tail.addAll([sum & 0xff, sum >> 8]);
        data = cfb(_key!, seq, data, true);
      }
      await write(Uint8List.fromList([t, fc, seq, data.length, ...data, ...tail]));
    } while (at < payload.length);
  }

  /// A notification from the device (one frame).
  void received(List<int> frame) {
    if (frame.length < 4) return;
    final t = frame[0], fc = frame[1], seq = frame[2], len = frame[3];
    if (frame.length < 4 + len) return;
    var data = Uint8List.fromList(frame.sublist(4, 4 + len));
    if (fc & 0x01 != 0) {
      if (_key == null) return;
      data = cfb(_key!, seq, data, false);
    }
    if (fc & 0x02 != 0) {
      if (frame.length < 6 + len) return;
      final sum = frame[4 + len] | (frame[5 + len] << 8);
      if (sum != crc16([seq, len, ...data])) return; // garbled: dropped, so the wait times out
    }
    if (fc & 0x10 != 0) {
      (_parts ??= BytesBuilder()).add(data.sublist(2));
      return;
    }
    if (_parts != null) {
      _parts!.add(data);
      data = _parts!.takeBytes();
      _parts = null;
    }
    if (t == dataReport) _reports.add(data);
    if (t == dataError) {  // whatever is waiting fails at once instead of timing out
      final e = BlufiError(data.isEmpty ? -1 : data[0]);
      _errors.add(e);
      for (final w in _waiting.values) {
        w.completeError(e);
      }
      _waiting.clear();
      return;
    }
    _waiting.remove(t)?.complete(data);
  }

  Future<Uint8List> _await(int t, Duration within) {
    final c = Completer<Uint8List>();
    _waiting[t] = c;
    return c.future.timeout(within, onTimeout: () {
      _waiting.remove(t);
      throw TimeoutException("The round device didn't answer.");
    });
  }

  /// Agrees on an encryption key (Diffie-Hellman), then asks for every data frame to be encrypted and checked.
  Future<void> negotiate() async {
    final x = _number(List.generate(32, (_) => _random.nextInt(256))) | BigInt.one;
    final mine = g.modPow(x, p);
    BytesBuilder part(BigInt n) {
      final b = _bytes(n);
      return BytesBuilder()..add([b.length >> 8, b.length & 0xff])..add(b);
    }
    final params = (BytesBuilder()..add(part(p).takeBytes())..add(part(g).takeBytes())..add(part(mine).takeBytes())).takeBytes();
    final answer = _await(dataNeg, const Duration(seconds: 10));
    await _send(dataNeg, [0x00, params.length >> 8, params.length & 0xff]);
    await _send(dataNeg, [0x01, ...params]);
    final theirs = _number(await answer);
    if (theirs <= BigInt.one || theirs >= p - BigInt.one) throw StateError('The device sent an invalid key.');
    final shared = theirs.modPow(x, p);
    final md5 = MD5Digest();
    _key = md5.process(_bytes(shared));
    await _send(ctrlSecMode, [0x03]);
  }

  /// The code on the device's screen. False if it's wrong (it changes after five wrong tries).
  Future<bool> sendCode(String code) async {
    final answer = _await(dataCustom, const Duration(seconds: 10));
    await _send(dataCustom, utf8.encode('code:$code'), secure: true);
    return utf8.decode(await answer, allowMalformed: true) == 'code ok';
  }

  /// Networks the device can see, strongest first.
  Future<List<WifiNetwork>> networks() async {
    final answer = _await(dataList, const Duration(seconds: 15));
    await _send(ctrlWifiList, const []);
    final data = await answer, out = <String, WifiNetwork>{};
    for (var i = 0; i + 1 < data.length;) {
      final n = data[i], end = i + 1 + n;
      if (n < 1 || end > data.length) break;
      final rssi = data[i + 1].toSigned(8), name = utf8.decode(data.sublist(i + 2, end), allowMalformed: true);
      if (name.isNotEmpty && (out[name]?.rssi ?? -999) < rssi) out[name] = WifiNetwork(name, rssi);
      i = end;
    }
    return out.values.toList()..sort((a, b) => b.rssi.compareTo(a.rssi));
  }

  /// Sends the network and waits for the device to say whether it could join. True once it's online.
  Future<bool> join(String ssid, String password) async {
    final done = Completer<bool>();
    final sub = _reports.stream.listen((r) {
      if (r.length < 2 || done.isCompleted) return;
      if (r[1] == 0) done.complete(true); // connected and has an address
      if (r[1] == 1 || r[1] == 3) done.complete(false); // failed, or no address
    });
    final failed = _errors.stream.listen((e) {
      if (!done.isCompleted) done.completeError(e);
    });
    try {
      await _send(dataSsid, utf8.encode(ssid), secure: true);
      await _send(dataPass, utf8.encode(password), secure: true);
      await _send(ctrlConnect, const []);
      return await done.future.timeout(const Duration(seconds: 40), onTimeout: () => false);
    } finally {
      await sub.cancel();
      await failed.cancel();
    }
  }
}

class WifiNetwork {
  const WifiNetwork(this.name, this.rssi);
  final String name;
  final int rssi;
}

class BlufiError implements Exception {
  BlufiError(this.code);
  final int code;
  @override
  String toString() => 'The round device reported error $code.';
}
