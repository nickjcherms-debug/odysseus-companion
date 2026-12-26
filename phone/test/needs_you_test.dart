import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:odie/main.dart';
import 'package:odie/odie_cloud.dart';
import 'package:odie/screens/odie_screen.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('a Studio card shows everything it covers; other cards look as before', (tester) async {
    appState.needsYou = [
      {'id': 'a1', 'kind': 'studio', 'summary': 'Install mermaid-tools', 'details': 'License: MIT\nInternet: no'},
      {'id': 'b2', 'kind': 'send', 'summary': 'Send the email'},
    ];
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: NeedsYouSheet())));
    expect(find.text('Install mermaid-tools'), findsOneWidget);
    expect(find.text('License: MIT\nInternet: no'), findsOneWidget);
    expect(find.byType(SelectableText), findsOneWidget);
    expect(find.text('Approve'), findsNWidgets(2));
  });

  test('Approve reaches the Worker with the card id', () async {
    FlutterSecureStorage.setMockInitialValues({'odie_url': 'https://o.test', 'odie_token': 'T'});
    late http.Request seen;
    final cloud = OdieCloud(client: MockClient((r) async {
      seen = r;
      return http.Response(jsonEncode({'ok': true, 'message': 'Approved. Your PC takes it from here.'}), 200);
    }));
    await cloud.load();
    expect(await cloud.decide('a1', true), 'Approved. Your PC takes it from here.');
    expect(seen.url.path, '/api/approvals/a1');
    expect(jsonDecode(seen.body), {'approve': true});
  });
}
