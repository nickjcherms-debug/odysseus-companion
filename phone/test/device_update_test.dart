import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:odie/widgets/device_update.dart';

void main() {
  final now = DateTime(2026, 12, 27, 7);
  Future<void> show(WidgetTester t, Map<String, dynamic> u) =>
      t.pumpWidget(MaterialApp(home: Scaffold(body: DeviceUpdateNote(update: u, now: now))));

  testWidgets('says when the device updated overnight, for a day', (tester) async {
    final midnight = DateTime(2026, 12, 27, 0, 3).millisecondsSinceEpoch;
    await show(tester, {'build': 412, 'from': 405, 'at': midnight});
    expect(find.textContaining('updated itself to build 412'), findsOneWidget);
    await show(tester, {'build': 412, 'at': midnight});  // its first check-in, not an update
    expect(find.byType(Text), findsNothing);
    await show(tester, {'build': 412, 'from': 405, 'at': DateTime(2026, 12, 26, 0, 3).millisecondsSinceEpoch});
    expect(find.byType(Text), findsNothing);
    await show(tester, {});
    expect(find.byType(Text), findsNothing);
    final fresh = now.millisecondsSinceEpoch - 60000;
    await show(tester, {'build': 412, 'status': {'battery': 84, 'charging': true, 'at': fresh}});
    expect(find.text('Round device: Battery 84%, charging'), findsOneWidget);
    await show(tester, {'build': 412, 'status': {'battery': 84, 'at': fresh, 'steps': 4210, 'steps_day': '2026-12-27'}});
    expect(find.text('Round device: Battery 84% · 4,210 steps today'), findsOneWidget);
    await show(tester, {'build': 412, 'status': {'battery': 84, 'at': fresh - 3600000}});
    expect(find.byType(Text), findsNothing, reason: 'an old reading is not shown');
  });
}
