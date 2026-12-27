import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter_reactive_ble/flutter_reactive_ble.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:permission_handler/permission_handler.dart';

import 'gadget.dart';
import 'odie_cloud.dart';

/// Keeps the round device connected over Bluetooth and carries what you say to Morpheus and the answer back.
/// shortcut: works while Morph is open; staying connected in the background needs an Android service (step 3).
class GadgetLink extends ChangeNotifier {
  GadgetLink(this._cloud);

  final OdieCloud _cloud;
  final _secure = const FlutterSecureStorage();
  final _ble = FlutterReactiveBle();
  StreamSubscription<DiscoveredDevice>? _scan;
  StreamSubscription<ConnectionStateUpdate>? _link;
  final _notes = <StreamSubscription<List<int>>>[];
  Timer? _again;
  Gadget? _gadget;
  bool _wanted = false;

  String name = ''; // the paired device, '' before pairing
  String status = '';
  String answer = '';
  bool connected = false;
  int? volume;
  Uint8List? _key;

  void _say(String s) {
    status = s;
    notifyListeners();
  }

  Future<void> load() async {
    name = await _secure.read(key: 'gadget_name') ?? '';
    final k = await _secure.read(key: 'gadget_key');
    _key = k == null ? null : base64Decode(k);
    notifyListeners();
    if (name.isNotEmpty) await connect();
  }

  /// False if [code] isn't a round device's.
  Future<bool> pair(String code) async {
    final c = readGadgetCode(code);
    if (c == null) return false;
    await _drop();
    await _secure.write(key: 'gadget_name', value: name = c.name);
    await _secure.write(key: 'gadget_key', value: base64Encode(_key = c.key));
    await connect();
    return true;
  }

  Future<void> forget() async {
    _wanted = false;
    await _drop();
    name = '';
    _key = null;
    await _secure.delete(key: 'gadget_name');
    await _secure.delete(key: 'gadget_key');
    _say('');
  }

  Future<void> connect() async {
    if (connected || _scan != null || _link != null || _key == null) return;
    _wanted = true;
    final asked = await [Permission.bluetoothScan, Permission.bluetoothConnect, Permission.locationWhenInUse].request();
    bool ok(Permission p) => asked[p]!.isGranted;
    if (!(ok(Permission.bluetoothScan) && ok(Permission.bluetoothConnect)) && !ok(Permission.locationWhenInUse)) {
      return _say('Morph needs the Nearby devices permission to reach the round device. Allow it in Android settings.');
    }
    _say('Looking for $name…');
    _scan = _ble.scanForDevices(withServices: [Uuid.parse(Gadget.service)]).listen((d) {
      if (d.name == name) unawaited(_open(d.id));
    }, onError: (Object e) => _lost("Couldn't search. Is Bluetooth on?"));
  }

  Future<void> _open(String id) async {
    if (_link != null) return;
    await _scan?.cancel();
    _scan = null;
    _say('Connecting…');
    _link = _ble.connectToDevice(id: id, connectionTimeout: const Duration(seconds: 15)).listen((u) {
      if (u.connectionState == DeviceConnectionState.connected) unawaited(_begin(id));
      if (u.connectionState == DeviceConnectionState.disconnected) _lost('Not connected. Trying again…');
    }, onError: (Object e) => _lost('Not connected. Trying again…'));
  }

  Future<void> _begin(String id) async {
    QualifiedCharacteristic c(String u) =>
        QualifiedCharacteristic(serviceId: Uuid.parse(Gadget.service), characteristicId: Uuid.parse(u), deviceId: id);
    try {
      final mtu = await _ble.requestMtu(deviceId: id, mtu: 247);
      await _ble.requestConnectionPriority(deviceId: id, priority: ConnectionPriority.highPerformance);
      final g = Gadget(
        control: (b) => _ble.writeCharacteristicWithoutResponse(c(Gadget.controlId), value: b),
        data: (b) => _ble.writeCharacteristicWithoutResponse(c(Gadget.dataId), value: b),
        key: _key!,
        mtu: mtu,
      );
      _notes.add(_ble.subscribeToCharacteristic(c(Gadget.controlId)).listen(g.onControl, onError: (_) {}));
      _notes.add(_ble.subscribeToCharacteristic(c(Gadget.dataId)).listen(g.onData, onError: (_) {}));
      await Future<void>.delayed(const Duration(milliseconds: 600)); // the subscriptions take a moment to reach the device
      g
        ..onPress = (() => _say('Listening…'))
        ..onSpeech = ((pcm) => unawaited(_answer(g, pcm)))
        ..onVolume = (v) {
          volume = v;
          notifyListeners();
        };
      await g.start();
      _gadget = g;
      connected = true;
      _say('Connected. Hold the top button of the round device to talk.');
    } on GadgetNotPaired catch (e) {
      _wanted = false;
      await _drop();
      _say('$e');
    } catch (_) {
      _lost("The round device didn't answer. Trying again…");
    }
  }

  Future<void> _answer(Gadget g, Int16List pcm) async {
    if (pcm.length < 4000) {
      await g.show(Gadget.error);
      return _say('That was too short. Hold the top button while you talk.');
    }
    if (!_cloud.signedIn) {
      await g.show(Gadget.error);
      return _say('Sign in to Morpheus in this app first.');
    }
    _say('Thinking…');
    try {
      final finished = await g.play(_cloud.talk(pcm, (show) {
        answer = '${show['text'] ?? answer}';
        notifyListeners();
      }));
      if (finished) {
        await g.show(Gadget.done);
        _say('Connected. Hold the top button of the round device to talk.');
      }
    } catch (e) {
      await g.show(Gadget.error).catchError((_) {});
      _say(e is OdieCloudException ? e.message : "Couldn't get an answer. Check this phone's internet connection.");
    }
  }

  void dragVolume(double v) {
    volume = v.round();
    notifyListeners();
  }

  Future<void> setVolume(int v) async {
    volume = v;
    notifyListeners();
    await _gadget?.setVolume(v);
  }

  Future<void> _drop() async {
    _again?.cancel();
    connected = false;
    _gadget = null;
    for (final n in _notes) {
      unawaited(n.cancel());
    }
    _notes.clear();
    final scan = _scan, link = _link;
    _scan = null;
    _link = null;
    await scan?.cancel();
    await link?.cancel(); // also disconnects
  }

  void _lost(String why) {
    unawaited(_drop().then((_) {
      _say(why);
      if (_wanted) _again = Timer(const Duration(seconds: 5), connect);
    }));
  }
}
