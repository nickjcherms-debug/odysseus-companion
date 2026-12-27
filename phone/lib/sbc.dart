import 'dart:math';
import 'dart:typed_data';

/// The SBC sound format (Bluetooth A2DP specification, appendix B) as the round device uses it: 16 kHz, one channel,
/// 16 blocks, 8 bands, loudness allocation. Pure Dart, so the link needs no native library.
class Sbc {
  static const bitpool = 26, frameBytes = 8 + 2 * bitpool, frameSamples = 128;
  static const _header = 0x31; // 16 kHz, 16 blocks, mono, loudness, 8 bands
  static const _loudness = [-2, 0, 0, 0, 0, 0, 0, 1];

  // The filter's 80 coefficients: the first half; the second mirrors it, and every other 16 are negated.
  static const _half = [
    0.0, 1.56575398e-04, 3.43256425e-04, 5.54620202e-04, 8.23919506e-04, 1.13992507e-03, 1.47640169e-03, 1.78371725e-03,
    2.01182542e-03, 2.10371989e-03, 1.99454554e-03, 1.61656283e-03, 9.02154502e-04, -1.78805361e-04, -1.64973098e-03,
    -3.49717454e-03, 5.65949473e-03, 8.02941163e-03, 1.04584443e-02, 1.27472335e-02, 1.46525263e-02, 1.59045603e-02,
    1.62208471e-02, 1.53184106e-02, 1.29371806e-02, 8.85757540e-03, 2.92408442e-03, -4.91578024e-03, -1.46404076e-02,
    -2.61098752e-02, -3.90751381e-02, -5.31873032e-02, 6.79989431e-02, 8.29847578e-02, 9.75753918e-02, 1.11196689e-01,
    1.23264548e-01, 1.33264415e-01, 1.40753505e-01, 1.45389847e-01, 1.46955068e-01,
  ];
  static final _window = Float64List.fromList([
    for (var i = 0; i < 80; i++) i <= 40 ? _half[i] : _half[80 - i] * (((i >> 4) ^ ((80 - i) >> 4)).isOdd ? -1 : 1),
  ]);
  static final _analysis = [
    for (var i = 0; i < 8; i++) Float64List.fromList([for (var k = 0; k < 16; k++) cos((i + 0.5) * (k - 4) * pi / 8)]),
  ];
  static final _synthesis = [
    for (var k = 0; k < 16; k++) Float64List.fromList([for (var i = 0; i < 8; i++) cos((i + 0.5) * (k + 4) * pi / 8)]),
  ];

  static int _crc(List<int> frame) {
    var crc = 0x0f;
    for (final b in [frame[1], frame[2], ...frame.sublist(4, 8)]) {
      crc ^= b;
      for (var i = 0; i < 8; i++) {
        crc = (crc & 0x80) != 0 ? ((crc << 1) ^ 0x1d) & 0xff : crc << 1;
      }
    }
    return crc;
  }

  /// Bits for each band's samples, from the scale factors; both ends work this out the same way.
  static List<int> _bits(List<int> scale, int pool) {
    final need = List<int>.generate(8, (i) {
      if (scale[i] == 0) return -5;
      final l = scale[i] - _loudness[i];
      return l > 0 ? l ~/ 2 : l;
    });
    var count = 0, slices = 0, slice = need.reduce(max) + 1;
    do {
      slice--;
      count += slices;
      slices = 0;
      for (final n in need) {
        if (n > slice + 1 && n < slice + 16) {
          slices++;
        } else if (n == slice + 1) {
          slices += 2;
        }
      }
    } while (count + slices < pool);
    if (count + slices == pool) {
      count += slices;
      slice--;
    }
    final bits = [for (final n in need) n < slice + 2 ? 0 : min(n - slice, 16)];
    for (var i = 0; i < 8 && count < pool; i++) {
      if (bits[i] >= 2 && bits[i] < 16) {
        bits[i]++;
        count++;
      } else if (need[i] == slice + 1 && pool > count + 1) {
        bits[i] = 2;
        count += 2;
      }
    }
    for (var i = 0; i < 8 && count < pool; i++) {
      if (bits[i] < 16) {
        bits[i]++;
        count++;
      }
    }
    return bits;
  }
}

/// Turns sound into frames. Keeps what doesn't fill one for the next call.
class SbcEncoder {
  final _x = Float64List(80);
  final _left = <int>[];

  Uint8List encode(Iterable<int> pcm, {bool flush = false}) {
    _left.addAll(pcm);
    if (flush && _left.length % Sbc.frameSamples != 0) {
      _left.addAll(List.filled(Sbc.frameSamples - _left.length % Sbc.frameSamples, 0));
    }
    final out = BytesBuilder();
    var at = 0;
    for (; at + Sbc.frameSamples <= _left.length; at += Sbc.frameSamples) {
      out.add(_frame(at));
    }
    _left.removeRange(0, at);
    return out.takeBytes();
  }

  Uint8List _frame(int at) {
    final bands = List.generate(16, (_) => Float64List(8));
    for (var b = 0; b < 16; b++) {
      _x.setRange(8, 80, Float64List.fromList(_x.sublist(0, 72)));
      for (var i = 0; i < 8; i++) {
        _x[7 - i] = _left[at + b * 8 + i].toDouble();
      }
      final y = Float64List(16);
      for (var i = 0; i < 80; i++) {
        y[i & 15] += _x[i] * Sbc._window[i];
      }
      for (var i = 0; i < 8; i++) {
        var s = 0.0;
        for (var k = 0; k < 16; k++) {
          s += Sbc._analysis[i][k] * y[k];
        }
        bands[b][i] = s;
      }
    }
    final scale = List.generate(8, (i) {
      final top = bands.fold(0.0, (m, b) => max(m, b[i].abs()));
      var f = 0;
      while (f < 15 && top >= (2 << f)) {
        f++;
      }
      return f;
    });
    final bits = Sbc._bits(scale, Sbc.bitpool);
    final out = Uint8List(Sbc.frameBytes)
      ..[0] = 0x9c
      ..[1] = Sbc._header
      ..[2] = Sbc.bitpool;
    var pos = 32;
    void put(int v, int n) {
      for (var i = n - 1; i >= 0; i--, pos++) {
        if ((v >> i) & 1 != 0) out[pos >> 3] |= 0x80 >> (pos & 7);
      }
    }

    for (final f in scale) {
      put(f, 4);
    }
    out[3] = Sbc._crc(out);
    for (final b in bands) {
      for (var i = 0; i < 8; i++) {
        if (bits[i] == 0) continue;
        final levels = (1 << bits[i]) - 1;
        put((((b[i] / (2 << scale[i])) + 1) * levels / 2).floor().clamp(0, levels), bits[i]);
      }
    }
    return out;
  }
}

/// Turns the device's frames back into sound. A damaged frame is played as silence.
class SbcDecoder {
  final _v = Float64List(160);

  Int16List decode(List<int> data) {
    final out = <int>[];
    var at = 0;
    while (at + 8 <= data.length) {
      final pool = data[at + 2], size = 8 + 2 * pool;
      if (data[at] != 0x9c || data[at + 1] != Sbc._header || pool < 2 || at + size > data.length) break;
      out.addAll(_frame(data.sublist(at, at + size), pool));
      at += size;
    }
    return Int16List.fromList(out);
  }

  List<int> _frame(List<int> f, int pool) {
    if (Sbc._crc(f) != f[3]) return List.filled(Sbc.frameSamples, 0);
    var pos = 32;
    int get(int n) {
      var v = 0;
      for (var i = 0; i < n; i++, pos++) {
        v = (v << 1) | ((f[pos >> 3] >> (7 - (pos & 7))) & 1);
      }
      return v;
    }

    final scale = [for (var i = 0; i < 8; i++) get(4)];
    final bits = Sbc._bits(scale, pool), out = <int>[], s = Float64List(8);
    for (var b = 0; b < 16; b++) {
      for (var i = 0; i < 8; i++) {
        s[i] = bits[i] == 0 ? 0 : (2 << scale[i]) * ((2 * get(bits[i]) + 1) / ((1 << bits[i]) - 1) - 1);
      }
      _v.setRange(16, 160, Float64List.fromList(_v.sublist(0, 144)));
      for (var k = 0; k < 16; k++) {
        var t = 0.0;
        for (var i = 0; i < 8; i++) {
          t += Sbc._synthesis[k][i] * s[i];
        }
        _v[k] = t;
      }
      for (var j = 0; j < 8; j++) {
        var t = 0.0;
        for (var i = 0; i < 5; i++) {
          t += _v[i * 32 + j] * Sbc._window[i * 16 + j] + _v[i * 32 + 24 + j] * Sbc._window[i * 16 + 8 + j];
        }
        out.add((-8 * t).round().clamp(-32768, 32767));
      }
    }
    return out;
  }
}
