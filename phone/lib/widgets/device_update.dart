import 'package:flutter/material.dart';

import '../main.dart';

String _today(DateTime d) => '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';
String _thousands(num n) => n.toInt().toString().replaceAllMapped(RegExp(r'\B(?=(\d{3})+$)'), (_) => ',');

/// "The round device updated itself to build 412 last night." Shown for a day after it happens.
class DeviceUpdateNote extends StatelessWidget {
  const DeviceUpdateNote({super.key, required this.update, this.now});
  final Map<String, dynamic> update;
  final DateTime? now;

  @override
  Widget build(BuildContext context) {
    final status = update['status'], battery = status is Map ? status['battery'] : null;
    final fresh = status is Map && status['at'] is num && (now ?? DateTime.now()).millisecondsSinceEpoch - (status['at'] as num) < 600000;
    final steps = status is Map && status['steps'] is num && status['steps_day'] == _today(now ?? DateTime.now()) ? status['steps'] : null;
    final parts = [
      if (battery is num && fresh) 'Battery $battery%${status['charging'] == true ? ', charging' : ''}',
      if (steps != null) '${_thousands(steps as num)} steps today',
    ];
    final power = parts.isEmpty ? null : Text('Round device: ${parts.join(' · ')}', style: const TextStyle(color: muted));
    final at = update['at'], build = update['build'];
    if (at is! num || build is! num || update['from'] == null) return power == null ? const SizedBox.shrink() : Padding(padding: const EdgeInsets.only(top: 10), child: power);
    final when = DateTime.fromMillisecondsSinceEpoch(at.toInt());
    if ((now ?? DateTime.now()).difference(when).inHours >= 24) return const SizedBox.shrink();
    final time = TimeOfDay.fromDateTime(when).format(context);
    return Padding(
      padding: const EdgeInsets.only(top: 10),
      child: Column(children: [
        Text('The round device updated itself to build $build at $time.', style: const TextStyle(color: muted)),
        if (power != null) power,
      ]),
    );
  }
}
