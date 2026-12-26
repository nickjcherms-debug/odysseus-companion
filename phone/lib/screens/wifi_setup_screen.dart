import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_reactive_ble/flutter_reactive_ble.dart';
import 'package:permission_handler/permission_handler.dart';

import '../blufi.dart';
import '../main.dart';

/// Gives the round device a Wi-Fi network over Bluetooth. The device shows "Wi-Fi set-up" and a 4-digit code
/// when it has no network, when it can't join its own for a minute, or when you ask Morpheus to "set up Wi-Fi".
class WifiSetupScreen extends StatefulWidget {
  const WifiSetupScreen({super.key});

  @override
  State<WifiSetupScreen> createState() => _WifiSetupScreenState();
}

enum _Step { looking, code, network, joining, done }

class _WifiSetupScreenState extends State<WifiSetupScreen> {
  static final _service = Uuid.parse('ffff'), _toDevice = Uuid.parse('ff01'), _fromDevice = Uuid.parse('ff02');
  final _ble = FlutterReactiveBle();
  final _code = TextEditingController(), _name = TextEditingController(), _password = TextEditingController();
  StreamSubscription<DiscoveredDevice>? _scan;
  StreamSubscription<ConnectionStateUpdate>? _link;
  StreamSubscription<List<int>>? _notes;
  final _found = <String, DiscoveredDevice>{};
  Blufi? _blufi;
  var _step = _Step.looking;
  var _busy = false;
  String _note = '';
  List<WifiNetwork> _networks = [];

  @override
  void initState() {
    super.initState();
    _look();
  }

  @override
  void dispose() {
    _scan?.cancel();
    _notes?.cancel();
    _link?.cancel(); // also disconnects
    super.dispose();
  }

  void _say(String note) => mounted ? setState(() => _note = note) : null;

  Future<void> _look() async {
    final asked = await [Permission.bluetoothScan, Permission.bluetoothConnect, Permission.locationWhenInUse].request();
    bool ok(Permission p) => asked[p]!.isGranted;
    // Android 12 and later ask for "Nearby devices"; older versions need location to find Bluetooth devices.
    if (!(ok(Permission.bluetoothScan) && ok(Permission.bluetoothConnect)) && !ok(Permission.locationWhenInUse)) {
      return _say('Morph needs the Nearby devices permission to find the round device. Allow it in Android settings.');
    }
    _say('Looking for the round device. It shows "Wi-Fi set-up" and a code on its screen.');
    _scan = _ble.scanForDevices(withServices: const []).listen((d) {
      if (d.name.startsWith('Morpheus-') && !_found.containsKey(d.id)) setState(() => _found[d.id] = d);
    }, onError: (Object e) => _say("Couldn't search for Bluetooth devices. Is Bluetooth on?"));
  }

  Future<void> _connect(DiscoveredDevice d) async {
    await _scan?.cancel();
    setState(() => _busy = true);
    _say('Connecting to ${d.name}…');
    final ready = Completer<void>();
    _link = _ble.connectToDevice(id: d.id, connectionTimeout: const Duration(seconds: 15)).listen((u) {
      if (u.connectionState == DeviceConnectionState.connected && !ready.isCompleted) ready.complete();
      if (u.connectionState == DeviceConnectionState.disconnected && _step != _Step.done) {
        if (!ready.isCompleted) ready.completeError(StateError('disconnected'));
        _say('The round device disconnected. If it restarted, it may already be online.');
      }
    }, onError: (Object e) => ready.isCompleted ? null : ready.completeError(e));
    try {
      await ready.future.timeout(const Duration(seconds: 20));
      final mtu = await _ble.requestMtu(deviceId: d.id, mtu: 247);
      final write = QualifiedCharacteristic(serviceId: _service, characteristicId: _toDevice, deviceId: d.id);
      final read = QualifiedCharacteristic(serviceId: _service, characteristicId: _fromDevice, deviceId: d.id);
      final b = Blufi((frame) => _ble.writeCharacteristicWithResponse(write, value: frame), mtu: mtu);
      _notes = _ble.subscribeToCharacteristic(read).listen(b.received);
      await b.negotiate();
      setState(() {
        _blufi = b;
        _step = _Step.code;
      });
      _say('Type the 4-digit code shown on the round device.');
    } catch (e) {
      _say("Couldn't connect. Move closer to the round device and try again.");
      await _link?.cancel();
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _sendCode() async {
    setState(() => _busy = true);
    try {
      if (!await _blufi!.sendCode(_code.text.trim())) {
        _say("That code didn't match. Check the round device's screen; it changes after five wrong tries.");
        return;
      }
      setState(() => _step = _Step.network);
      _say('Choose the Wi-Fi network for the round device.');
      await _refresh();
    } catch (e) {
      _say("The round device didn't answer. Try again.");
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _refresh() async {
    try {
      final n = await _blufi!.networks();
      if (mounted) setState(() => _networks = n);
    } catch (_) {
      _say("The round device couldn't list networks. Type the network's name instead.");
    }
  }

  Future<void> _join() async {
    final name = _name.text.trim();
    if (name.isEmpty) return _say('Choose or type a network name.');
    setState(() {
      _busy = true;
      _step = _Step.joining;
    });
    _say('The round device is joining $name…');
    try {
      final ok = await _blufi!.join(name, _password.text);
      setState(() => _step = ok ? _Step.done : _Step.network);
      _say(ok
          ? "Connected. The round device restarts in a moment. If it hasn't been linked yet, it shows a code to enter on the Morpheus page."
          : "It couldn't join $name. Check the password. The round device only works with 2.4 GHz Wi-Fi.");
    } catch (e) {
      setState(() => _step = _Step.network);
      _say('Something went wrong ($e). Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Round device Wi-Fi')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Text(_note, style: const TextStyle(color: muted)),
        const SizedBox(height: 12),
        if (_busy) const LinearProgressIndicator(color: accent),
        if (_step == _Step.looking)
          for (final d in _found.values)
            Card(color: panel, child: ListTile(
              leading: const Icon(Icons.bluetooth),
              title: Text(d.name),
              subtitle: Text('Signal ${d.rssi} dBm'),
              onTap: _busy ? null : () => _connect(d),
            )),
        if (_step == _Step.code) ...[
          TextField(controller: _code, keyboardType: TextInputType.number, maxLength: 4, autofocus: true,
              decoration: const InputDecoration(labelText: 'Code on the round device')),
          FilledButton(onPressed: _busy ? null : _sendCode, child: const Text('Continue')),
        ],
        if (_step == _Step.network || _step == _Step.joining) ...[
          for (final n in _networks)
            RadioListTile<String>(
              value: n.name, groupValue: _name.text, title: Text(n.name),
              subtitle: Text(n.rssi > -60 ? 'Strong signal' : n.rssi > -75 ? 'Good signal' : 'Weak signal'),
              onChanged: _busy ? null : (v) => setState(() => _name.text = v ?? ''),
            ),
          TextButton(onPressed: _busy ? null : _refresh, child: const Text('Look for networks again')),
          TextField(controller: _name, decoration: const InputDecoration(labelText: 'Network name'), onChanged: (_) => setState(() {})),
          TextField(controller: _password, obscureText: true, decoration: const InputDecoration(labelText: 'Password')),
          const SizedBox(height: 12),
          FilledButton(onPressed: _busy ? null : _join, child: const Text('Connect')),
        ],
        if (_step == _Step.done) FilledButton(onPressed: () => Navigator.pop(context), child: const Text('Done')),
      ]),
    );
  }
}
