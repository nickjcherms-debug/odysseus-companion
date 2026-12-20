import 'package:flutter_test/flutter_test.dart';
import 'package:odie/app_state.dart';

void main() {
  test('answer tags name the AI and its cost', () {
    expect(brainTag({'brain': 'gemini', 'cost_usd': 0.0021}), r'Gemini, $0.0021');
    expect(brainTag({'brain': 'local', 'cost_usd': 0}), 'Local, free');
    expect(brainTag({'brain': 'rule'}), 'Quick answer, free');
    expect(brainTag({'brain': 'cloud-fallback'}), 'Claude via Cloudflare');
    expect(brainTag({'brain': 'paused'}), '');
  });

  test('tags survive a restart', () {
    final m = ChatMessage.fromJson(ChatMessage(false, 'hi', DateTime(2026), tag: 'Local, free').toJson());
    expect(m.tag, 'Local, free');
    expect(ChatMessage.fromJson({'u': false, 't': 'old'}).tag, '');
  });
}
